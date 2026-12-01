//! Integration tests for the account-auth endpoints.

use axum::body::Body;
use axum::http::{header, Request, StatusCode};
use axum::Router;
use http_body_util::BodyExt;
use munnavnc_server::{auth, db};
use serde_json::{json, Value};
use tower::ServiceExt;

async fn test_app() -> Router {
    let pool = db::connect_in_memory().await.expect("in-memory db");
    db::migrate(&pool).await.expect("migrate");
    auth::router(auth::AppState { pool })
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
