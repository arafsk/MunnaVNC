//! Helpers shared by the integration tests.
//!
//! Each test file is its own binary, so the request builders live here rather
//! than being copied into every file.

// Each binary compiles this module, so a helper only one of them uses is
// still "unused" in the others.
#![allow(dead_code)]

use axum::body::Body;
use axum::http::{header, Request, StatusCode};
use axum::Router;
use http_body_util::BodyExt;
use munnavnc_server::{auth, db};
use serde_json::{json, Value};
use tower::ServiceExt;

/// The key the tests sign relay tickets with.
pub const RELAY_KEY: &[u8] = b"a-shared-secret-of-at-least-32-bytes-long";

/// A fresh backend with an in-memory database.
pub async fn test_app() -> Router {
    let pool = db::connect_in_memory().await.expect("in-memory db");
    db::migrate(&pool).await.expect("migrate");
    auth::router(auth::AppState {
        pool,
        relay_key: Some(RELAY_KEY.to_vec()),
    })
}

/// A request, optionally authenticated with `token`.
pub fn req(method: &str, uri: &str, token: Option<&str>, body: Option<Value>) -> Request<Body> {
    let mut builder = Request::builder().method(method).uri(uri);
    if let Some(token) = token {
        builder = builder.header(header::AUTHORIZATION, format!("Bearer {token}"));
    }
    match body {
        Some(body) => builder
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(body.to_string()))
            .unwrap(),
        None => builder.body(Body::empty()).unwrap(),
    }
}

/// A JSON request without a token.
pub fn post_json(uri: &str, body: Value) -> Request<Body> {
    req("POST", uri, None, Some(body))
}

/// A JSON request with a bearer token.
pub fn post_auth(uri: &str, token: &str, body: Option<Value>) -> Request<Body> {
    req("POST", uri, Some(token), body)
}

/// A GET with a bearer token.
pub fn get_auth(uri: &str, token: &str) -> Request<Body> {
    req("GET", uri, Some(token), None)
}

/// The response body as JSON. An empty body reads as `null`.
pub async fn body_json(response: axum::response::Response) -> Value {
    let bytes = response.into_body().collect().await.unwrap().to_bytes();
    serde_json::from_slice(&bytes).unwrap_or(Value::Null)
}

/// Register `email` and return a session token.
pub async fn signup(app: &Router, email: &str) -> String {
    let credentials = json!({"email": email, "password": "password123"});
    let _ = app
        .clone()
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

/// Create a team and return its id.
pub async fn create_org(app: &Router, token: &str, name: &str) -> String {
    let res = app
        .clone()
        .oneshot(post_auth("/orgs", token, Some(json!({"name": name}))))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::CREATED);
    body_json(res).await["id"].as_str().unwrap().to_string()
}

/// Add `email` to `org` as a plain member; returns the new member's user id.
pub async fn add_member(app: &Router, token: &str, org: &str, email: &str) -> String {
    let res = app
        .clone()
        .oneshot(post_auth(
            &format!("/orgs/{org}/members"),
            token,
            Some(json!({"email": email})),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::CREATED);
    body_json(res).await["user_id"]
        .as_str()
        .unwrap()
        .to_string()
}
