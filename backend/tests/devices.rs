//! Integration tests for the cloud device registry and per-user shares.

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

fn req(method: &str, uri: &str, token: Option<&str>, body: Option<Value>) -> Request<Body> {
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

async fn body_json(response: axum::response::Response) -> Value {
    let bytes = response.into_body().collect().await.unwrap().to_bytes();
    serde_json::from_slice(&bytes).unwrap_or(Value::Null)
}

/// Register `email` and return a session token.
async fn signup(app: &Router, email: &str) -> String {
    let _ = app
        .clone()
        .oneshot(req(
            "POST",
            "/register",
            None,
            Some(json!({"email": email, "password": "password123"})),
        ))
        .await
        .unwrap();
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            "/login",
            None,
            Some(json!({"email": email, "password": "password123"})),
        ))
        .await
        .unwrap();
    body_json(res).await["token"].as_str().unwrap().to_string()
}

async fn create_org(app: &Router, token: &str, name: &str) -> String {
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            "/orgs",
            Some(token),
            Some(json!({"name": name})),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::CREATED);
    body_json(res).await["id"].as_str().unwrap().to_string()
}

/// Add `email` to `org` as a plain member; returns the new member's user id.
async fn add_member(app: &Router, token: &str, org: &str, email: &str) -> String {
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            &format!("/orgs/{org}/members"),
            Some(token),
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

async fn create_device(app: &Router, token: &str, name: &str) -> Value {
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            "/devices",
            Some(token),
            Some(json!({"name": name, "host": "192.168.1.10", "port": 5900})),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::CREATED);
    body_json(res).await
}

async fn devices_of(app: &Router, token: &str) -> Vec<Value> {
    let res = app
        .clone()
        .oneshot(req("GET", "/devices", Some(token), None))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    body_json(res).await.as_array().unwrap().clone()
}

async fn share(app: &Router, token: &str, device: &str, email: &str, permission: &str) -> StatusCode {
    app.clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device}/shares"),
            Some(token),
            Some(json!({"email": email, "permission": permission})),
        ))
        .await
        .unwrap()
        .status()
}

#[tokio::test]
async fn own_device_is_listed_as_owner() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    assert_eq!(device["role"], "owner");
    assert_eq!(device["owner_email"], "alice@example.com");

    let list = devices_of(&app, &alice).await;
    assert_eq!(list.len(), 1);
    assert_eq!(list[0]["name"], "Studio Mac");
    assert_eq!(list[0]["port"], 5900);
}

#[tokio::test]
async fn teammate_sees_shared_device_with_permission() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let bob = signup(&app, "bob@example.com").await;
    let carol = signup(&app, "carol@example.com").await;

    let org = create_org(&app, &alice, "Studio").await;
    add_member(&app, &alice, &org, "bob@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();

    assert_eq!(
        share(&app, &alice, device_id, "bob@example.com", "view").await,
        StatusCode::NO_CONTENT
    );

    let bob_devices = devices_of(&app, &bob).await;
    assert_eq!(bob_devices.len(), 1);
    assert_eq!(bob_devices[0]["role"], "view");
    assert_eq!(bob_devices[0]["owner_email"], "alice@example.com");

    // Someone outside the team sees nothing, even with the same URL.
    assert!(devices_of(&app, &carol).await.is_empty());
}

#[tokio::test]
async fn revoking_a_share_is_immediate() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let bob = signup(&app, "bob@example.com").await;
    let org = create_org(&app, &alice, "Studio").await;
    let bob_id = add_member(&app, &alice, &org, "bob@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();

    share(&app, &alice, device_id, "bob@example.com", "control").await;
    assert_eq!(devices_of(&app, &bob).await.len(), 1);

    let res = app
        .clone()
        .oneshot(req(
            "DELETE",
            &format!("/devices/{device_id}/shares/{bob_id}"),
            Some(&alice),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NO_CONTENT);
    assert!(devices_of(&app, &bob).await.is_empty());
}

#[tokio::test]
async fn leaving_the_team_revokes_access() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let bob = signup(&app, "bob@example.com").await;
    let org = create_org(&app, &alice, "Studio").await;
    let bob_id = add_member(&app, &alice, &org, "bob@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();

    share(&app, &alice, device_id, "bob@example.com", "view").await;
    assert_eq!(devices_of(&app, &bob).await.len(), 1);

    // The share row still exists; membership is what grants access.
    let res = app
        .clone()
        .oneshot(req(
            "DELETE",
            &format!("/orgs/{org}/members/{bob_id}"),
            Some(&alice),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NO_CONTENT);
    assert!(devices_of(&app, &bob).await.is_empty());
}

#[tokio::test]
async fn sharing_requires_a_shared_team() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let _carol = signup(&app, "carol@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();

    assert_eq!(
        share(&app, &alice, device_id, "carol@example.com", "view").await,
        StatusCode::BAD_REQUEST
    );
    // The owner cannot share with themselves either.
    assert_eq!(
        share(&app, &alice, device_id, "alice@example.com", "view").await,
        StatusCode::BAD_REQUEST
    );
}

#[tokio::test]
async fn only_the_owner_can_share_or_delete() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let bob = signup(&app, "bob@example.com").await;
    let org = create_org(&app, &alice, "Studio").await;
    add_member(&app, &alice, &org, "bob@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();
    share(&app, &alice, device_id, "bob@example.com", "view").await;

    assert_eq!(
        share(&app, &bob, device_id, "bob@example.com", "control").await,
        StatusCode::FORBIDDEN
    );
    let res = app
        .clone()
        .oneshot(req(
            "DELETE",
            &format!("/devices/{device_id}"),
            Some(&bob),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::FORBIDDEN);
}

#[tokio::test]
async fn permission_can_be_upgraded() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let bob = signup(&app, "bob@example.com").await;
    let org = create_org(&app, &alice, "Studio").await;
    let bob_id = add_member(&app, &alice, &org, "bob@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();
    share(&app, &alice, device_id, "bob@example.com", "view").await;

    let res = app
        .clone()
        .oneshot(req(
            "PATCH",
            &format!("/devices/{device_id}/shares/{bob_id}"),
            Some(&alice),
            Some(json!({"permission": "control"})),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NO_CONTENT);
    assert_eq!(devices_of(&app, &bob).await[0]["role"], "control");
}

#[tokio::test]
async fn deleting_a_device_removes_it_for_everyone() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let bob = signup(&app, "bob@example.com").await;
    let org = create_org(&app, &alice, "Studio").await;
    add_member(&app, &alice, &org, "bob@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();
    share(&app, &alice, device_id, "bob@example.com", "view").await;

    let res = app
        .clone()
        .oneshot(req(
            "DELETE",
            &format!("/devices/{device_id}"),
            Some(&alice),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NO_CONTENT);
    assert!(devices_of(&app, &alice).await.is_empty());
    assert!(devices_of(&app, &bob).await.is_empty());
}

#[tokio::test]
async fn owner_lists_shares_and_others_cannot() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let bob = signup(&app, "bob@example.com").await;
    let org = create_org(&app, &alice, "Studio").await;
    let bob_id = add_member(&app, &alice, &org, "bob@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();
    share(&app, &alice, device_id, "bob@example.com", "control").await;

    let res = app
        .clone()
        .oneshot(req(
            "GET",
            &format!("/devices/{device_id}/shares"),
            Some(&alice),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let shares = body_json(res).await;
    assert_eq!(shares.as_array().unwrap().len(), 1);
    assert_eq!(shares[0]["user_id"], bob_id);
    assert_eq!(shares[0]["email"], "bob@example.com");
    assert_eq!(shares[0]["permission"], "control");

    // The viewer can use the device but does not get the guest list.
    let res = app
        .oneshot(req(
            "GET",
            &format!("/devices/{device_id}/shares"),
            Some(&bob),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::FORBIDDEN);
}

#[tokio::test]
async fn rejects_invalid_device_fields() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;

    for body in [
        json!({"name": "  ", "host": "h", "port": 5900}),
        json!({"name": "n", "host": "", "port": 5900}),
        json!({"name": "n", "host": "h", "port": 0}),
        json!({"name": "n", "host": "h", "port": 70000}),
    ] {
        let res = app
            .clone()
            .oneshot(req("POST", "/devices", Some(&alice), Some(body)))
            .await
            .unwrap();
        assert_eq!(res.status(), StatusCode::BAD_REQUEST);
    }
}
