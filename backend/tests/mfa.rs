//! Integration tests for TOTP enrollment and the two-step login.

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

fn post_auth(uri: &str, token: &str, body: Value) -> Request<Body> {
    Request::builder()
        .method("POST")
        .uri(uri)
        .header(header::CONTENT_TYPE, "application/json")
        .header(header::AUTHORIZATION, format!("Bearer {token}"))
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

/// Mint the current TOTP code for a base32 secret using the same parameters the
/// server uses (SHA1, 6 digits, 30s step, 1 step skew).
fn current_code(secret_b32: &str) -> String {
    let secret = totp_rs::Secret::try_from_base32(secret_b32).expect("base32 secret");
    totp_rs::Builder::new()
        .with_algorithm(totp_rs::Algorithm::SHA1)
        .with_digits(6)
        .with_skew(1)
        .with_step_duration(30)
        .with_secret(secret)
        .with_account_name("user@example.com")
        .with_issuer(Some("MunnaVNC"))
        .build()
        .expect("build totp")
        .generate_current()
        .to_string()
}

/// Register a user and log in without MFA, returning the session token.
async fn register_and_login(app: &Router) -> String {
    let _ = app
        .clone()
        .oneshot(post_json(
            "/register",
            json!({"email": "user@example.com", "password": "password123"}),
        ))
        .await
        .unwrap();
    let res = app
        .clone()
        .oneshot(post_json(
            "/login",
            json!({"email": "user@example.com", "password": "password123"}),
        ))
        .await
        .unwrap();
    body_json(res).await["token"].as_str().unwrap().to_string()
}

/// Log in with the password and return the MFA challenge token.
async fn mfa_challenge(app: &Router) -> String {
    let res = app
        .clone()
        .oneshot(post_json(
            "/login",
            json!({"email": "user@example.com", "password": "password123"}),
        ))
        .await
        .unwrap();
    body_json(res).await["mfa_token"]
        .as_str()
        .unwrap()
        .to_string()
}

/// Enroll and confirm TOTP, returning the base32 secret.
async fn enable_mfa(app: &Router, token: &str) -> String {
    let res = app
        .clone()
        .oneshot(post_auth("/mfa/enroll", token, json!({})))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let body = body_json(res).await;
    let secret = body["secret"].as_str().unwrap().to_string();
    assert!(body["url"].as_str().unwrap().starts_with("otpauth://totp/"));

    let res = app
        .clone()
        .oneshot(post_auth(
            "/mfa/confirm",
            token,
            json!({"code": current_code(&secret)}),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NO_CONTENT);
    secret
}

#[tokio::test]
async fn enroll_confirm_then_login_requires_mfa() {
    let app = test_app().await;
    let token = register_and_login(&app).await;
    let secret = enable_mfa(&app, &token).await;

    // Password-only login now stops at the challenge step.
    let res = app
        .clone()
        .oneshot(post_json(
            "/login",
            json!({"email": "user@example.com", "password": "password123"}),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let body = body_json(res).await;
    assert_eq!(body["mfa_required"], true);
    assert!(body["token"].is_null());
    let mfa_token = body["mfa_token"].as_str().unwrap().to_string();

    // Exchange the challenge plus a valid code for a real session token.
    let res = app
        .clone()
        .oneshot(post_json(
            "/mfa/login",
            json!({"mfa_token": mfa_token, "code": current_code(&secret)}),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let body = body_json(res).await;
    let session = body["token"].as_str().unwrap().to_string();
    assert_eq!(body["user"]["email"], "user@example.com");

    // The new session token works on /me.
    let res = app
        .oneshot(get_auth("/me", &session))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    assert_eq!(body_json(res).await["email"], "user@example.com");
}

#[tokio::test]
async fn mfa_login_rejects_wrong_code() {
    let app = test_app().await;
    let token = register_and_login(&app).await;
    enable_mfa(&app, &token).await;

    let res = app
        .clone()
        .oneshot(post_json(
            "/login",
            json!({"email": "user@example.com", "password": "password123"}),
        ))
        .await
        .unwrap();
    let mfa_token = body_json(res).await["mfa_token"]
        .as_str()
        .unwrap()
        .to_string();

    let res = app
        .oneshot(post_json(
            "/mfa/login",
            json!({"mfa_token": mfa_token, "code": "000000"}),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn confirm_rejects_wrong_code() {
    let app = test_app().await;
    let token = register_and_login(&app).await;

    let res = app
        .clone()
        .oneshot(post_auth("/mfa/enroll", &token, json!({})))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);

    let res = app
        .oneshot(post_auth(
            "/mfa/confirm",
            &token,
            json!({"code": "000000"}),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn mfa_login_rejects_unknown_challenge() {
    let app = test_app().await;
    let res = app
        .oneshot(post_json(
            "/mfa/login",
            json!({"mfa_token": "not-a-real-challenge", "code": "123456"}),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn reenroll_refused_while_enabled() {
    let app = test_app().await;
    let token = register_and_login(&app).await;
    enable_mfa(&app, &token).await;

    // Re-enrolling must not be able to silently disable an active factor.
    let res = app
        .oneshot(post_auth("/mfa/enroll", &token, json!({})))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::CONFLICT);
}

#[tokio::test]
async fn mfa_login_caps_attempts() {
    let app = test_app().await;
    let token = register_and_login(&app).await;
    let secret = enable_mfa(&app, &token).await;
    let mfa_token = mfa_challenge(&app).await;

    for _ in 0..5 {
        let res = app
            .clone()
            .oneshot(post_json(
                "/mfa/login",
                json!({"mfa_token": mfa_token, "code": "000000"}),
            ))
            .await
            .unwrap();
        assert_eq!(res.status(), StatusCode::UNAUTHORIZED);
    }

    // The challenge is burned after the cap, so even a valid code fails.
    let res = app
        .oneshot(post_json(
            "/mfa/login",
            json!({"mfa_token": mfa_token, "code": current_code(&secret)}),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn mfa_code_cannot_be_replayed() {
    let app = test_app().await;
    let token = register_and_login(&app).await;
    let secret = enable_mfa(&app, &token).await;
    let code = current_code(&secret);

    let first = mfa_challenge(&app).await;
    let res = app
        .clone()
        .oneshot(post_json(
            "/mfa/login",
            json!({"mfa_token": first, "code": code}),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);

    // A second challenge with the same code is a replay and must be refused.
    let second = mfa_challenge(&app).await;
    let res = app
        .oneshot(post_json(
            "/mfa/login",
            json!({"mfa_token": second, "code": code}),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn enabling_mfa_revokes_other_sessions() {
    let app = test_app().await;
    let enrolling = register_and_login(&app).await;
    // A second session from the same password, as an attacker would hold.
    let other = register_and_login(&app).await;
    assert_ne!(enrolling, other);

    enable_mfa(&app, &enrolling).await;

    // The session that enabled MFA stays signed in; the other one is gone.
    assert_eq!(
        app.clone()
            .oneshot(get_auth("/me", &enrolling))
            .await
            .unwrap()
            .status(),
        StatusCode::OK
    );
    assert_eq!(
        app.oneshot(get_auth("/me", &other))
            .await
            .unwrap()
            .status(),
        StatusCode::UNAUTHORIZED
    );
}
