//! Integration tests for the account-auth endpoints.

use axum::body::Body;
use axum::http::{header, Request, StatusCode};
use axum::Router;
use http_body_util::BodyExt;
use munnavnc_server::{auth, db};
use serde_json::{json, Value};
use sqlx::Row;
use tower::ServiceExt;

async fn test_app_and_pool() -> (Router, sqlx::SqlitePool) {
    let pool = db::connect_in_memory().await.expect("in-memory db");
    db::migrate(&pool).await.expect("migrate");
    (
        auth::router(auth::AppState { pool: pool.clone() }),
        pool,
    )
}

async fn test_app() -> Router {
    test_app_and_pool().await.0
}

fn post_json(uri: &str, body: Value) -> Request<Body> {
    Request::builder()
        .method("POST")
        .uri(uri)
        .header(header::CONTENT_TYPE, "application/json")
        .body(Body::from(body.to_string()))
        .unwrap()
}

fn get_auth(uri: &str, token: &str) -> Request<Body> {
    Request::builder()
        .uri(uri)
        .header(header::AUTHORIZATION, format!("Bearer {token}"))
        .body(Body::empty())
        .unwrap()
}

fn post_auth(uri: &str, token: &str) -> Request<Body> {
    Request::builder()
        .method("POST")
        .uri(uri)
        .header(header::AUTHORIZATION, format!("Bearer {token}"))
        .body(Body::empty())
        .unwrap()
}

async fn body_json(response: axum::response::Response) -> Value {
    let bytes = response.into_body().collect().await.unwrap().to_bytes();
    serde_json::from_slice(&bytes).unwrap_or(Value::Null)
}

#[tokio::test]
async fn health_ok() {
    let app = test_app().await;
    let res = app
        .oneshot(Request::builder().uri("/health").body(Body::empty()).unwrap())
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
}

#[tokio::test]
async fn register_login_me_flow() {
    let app = test_app().await;

    let res = app
        .clone()
        .oneshot(post_json(
            "/register",
            json!({"email": "a@b.c", "password": "password123"}),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::CREATED);

    let res = app
        .clone()
        .oneshot(post_json(
            "/login",
            json!({"email": "a@b.c", "password": "password123"}),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let token = body_json(res).await["token"].as_str().unwrap().to_string();

    let res = app
        .clone()
        .oneshot(get_auth("/me", &token))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    assert_eq!(body_json(res).await["email"], "a@b.c");
}

#[tokio::test]
async fn wrong_password_rejected() {
    let app = test_app().await;
    let _ = app
        .clone()
        .oneshot(post_json(
            "/register",
            json!({"email": "x@y.z", "password": "password123"}),
        ))
        .await
        .unwrap();

    let res = app
        .oneshot(post_json(
            "/login",
            json!({"email": "x@y.z", "password": "wrongwrong"}),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn duplicate_email_conflict() {
    let app = test_app().await;
    let body = json!({"email": "dup@d.d", "password": "password123"});
    assert_eq!(
        app.clone()
            .oneshot(post_json("/register", body.clone()))
            .await
            .unwrap()
            .status(),
        StatusCode::CREATED
    );
    assert_eq!(
        app.oneshot(post_json("/register", body))
            .await
            .unwrap()
            .status(),
        StatusCode::CONFLICT
    );
}

/// Register and log in, returning a live session token.
async fn signed_in(app: &Router, email: &str) -> String {
    let credentials = json!({"email": email, "password": "password123"});
    app.clone()
        .oneshot(post_json("/register", credentials.clone()))
        .await
        .unwrap();
    let res = app
        .clone()
        .oneshot(post_json("/login", credentials))
        .await
        .unwrap();
    body_json(res).await["token"].as_str().unwrap().to_string()
}

#[tokio::test]
async fn refresh_rotates_the_token() {
    let app = test_app().await;
    let old = signed_in(&app, "r@r.r").await;

    let res = app
        .clone()
        .oneshot(post_auth("/refresh", &old))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let body = body_json(res).await;
    let new = body["token"].as_str().unwrap().to_string();
    assert_ne!(new, old);
    assert_eq!(body["user"]["email"], "r@r.r");

    // The replacement works; the token it replaced does not.
    assert_eq!(
        app.clone()
            .oneshot(get_auth("/me", &new))
            .await
            .unwrap()
            .status(),
        StatusCode::OK
    );
    assert_eq!(
        app.clone()
            .oneshot(get_auth("/me", &old))
            .await
            .unwrap()
            .status(),
        StatusCode::UNAUTHORIZED
    );
}

#[tokio::test]
async fn refresh_keeps_the_original_expiry() {
    let (app, pool) = test_app_and_pool().await;
    let old = signed_in(&app, "e@e.e").await;

    let before = sqlx::query("SELECT created_at, expires_at FROM sessions")
        .fetch_one(&pool)
        .await
        .unwrap();

    let res = app
        .clone()
        .oneshot(post_auth("/refresh", &old))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);

    let after = sqlx::query("SELECT created_at, expires_at FROM sessions")
        .fetch_one(&pool)
        .await
        .unwrap();
    // Rotation is a new secret for the same session, not a fresh 30 days.
    assert_eq!(
        before.get::<i64, _>("created_at"),
        after.get::<i64, _>("created_at")
    );
    assert_eq!(
        before.get::<i64, _>("expires_at"),
        after.get::<i64, _>("expires_at")
    );
}

#[tokio::test]
async fn refresh_requires_a_token() {
    let app = test_app().await;
    let res = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/refresh")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn refresh_is_single_use() {
    let app = test_app().await;
    let old = signed_in(&app, "s@s.s").await;
    assert_eq!(
        app.clone()
            .oneshot(post_auth("/refresh", &old))
            .await
            .unwrap()
            .status(),
        StatusCode::OK
    );
    // A rotated token cannot be exchanged a second time.
    assert_eq!(
        app.oneshot(post_auth("/refresh", &old))
            .await
            .unwrap()
            .status(),
        StatusCode::UNAUTHORIZED
    );
}
