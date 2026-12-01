//! Integration tests for organizations and role-based membership.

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

/// The user id behind a session token.
async fn me_id(app: &Router, token: &str) -> String {
    let res = app
        .clone()
        .oneshot(req("GET", "/me", Some(token), None))
        .await
        .unwrap();
    body_json(res).await["id"].as_str().unwrap().to_string()
}

/// Create an org as `owner_token` and return its id.
async fn create_org(app: &Router, owner_token: &str, name: &str) -> String {
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            "/orgs",
            Some(owner_token),
            Some(json!({"name": name})),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::CREATED);
    body_json(res).await["id"].as_str().unwrap().to_string()
}

async fn add_member(
    app: &Router,
    token: &str,
    org_id: &str,
    email: &str,
    role: Option<&str>,
) -> StatusCode {
    let body = match role {
        Some(role) => json!({"email": email, "role": role}),
        None => json!({"email": email}),
    };
    app.clone()
        .oneshot(req(
            "POST",
            &format!("/orgs/{org_id}/members"),
            Some(token),
            Some(body),
        ))
        .await
        .unwrap()
        .status()
}

#[tokio::test]
async fn create_and_list_org() {
    let app = test_app().await;
    let token = signup(&app, "owner@example.com").await;
    let org_id = create_org(&app, &token, "Acme").await;

    let res = app
        .clone()
        .oneshot(req("GET", "/orgs", Some(&token), None))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let orgs = body_json(res).await;
    assert_eq!(orgs.as_array().unwrap().len(), 1);
    assert_eq!(orgs[0]["id"], org_id.as_str());
    assert_eq!(orgs[0]["role"], "owner");
}

#[tokio::test]
async fn owner_can_add_member_who_can_read_org() {
    let app = test_app().await;
    let owner = signup(&app, "owner@example.com").await;
    let member = signup(&app, "member@example.com").await;
    let org_id = create_org(&app, &owner, "Acme").await;

    assert_eq!(
        add_member(&app, &owner, &org_id, "member@example.com", None).await,
        StatusCode::CREATED
    );

    let res = app
        .clone()
        .oneshot(req(
            "GET",
            &format!("/orgs/{org_id}"),
            Some(&member),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let detail = body_json(res).await;
    assert_eq!(detail["members"].as_array().unwrap().len(), 2);
    assert_eq!(detail["role"], "member");
}

#[tokio::test]
async fn non_member_cannot_read_org() {
    let app = test_app().await;
    let owner = signup(&app, "owner@example.com").await;
    let outsider = signup(&app, "outsider@example.com").await;
    let org_id = create_org(&app, &owner, "Acme").await;

    let res = app
        .clone()
        .oneshot(req(
            "GET",
            &format!("/orgs/{org_id}"),
            Some(&outsider),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::FORBIDDEN);
}

#[tokio::test]
async fn admin_cannot_grant_admin() {
    let app = test_app().await;
    let owner = signup(&app, "owner@example.com").await;
    let admin = signup(&app, "admin@example.com").await;
    let _target = signup(&app, "target@example.com").await;
    let org_id = create_org(&app, &owner, "Acme").await;
    assert_eq!(
        add_member(&app, &owner, &org_id, "admin@example.com", Some("admin")).await,
        StatusCode::CREATED
    );

    assert_eq!(
        add_member(&app, &admin, &org_id, "target@example.com", Some("admin")).await,
        StatusCode::FORBIDDEN
    );
    assert_eq!(
        add_member(&app, &admin, &org_id, "target@example.com", None).await,
        StatusCode::CREATED
    );
}

#[tokio::test]
async fn admin_cannot_remove_admin_but_owner_can() {
    let app = test_app().await;
    let owner = signup(&app, "owner@example.com").await;
    let admin1 = signup(&app, "admin1@example.com").await;
    let admin2 = signup(&app, "admin2@example.com").await;
    let org_id = create_org(&app, &owner, "Acme").await;
    add_member(&app, &owner, &org_id, "admin1@example.com", Some("admin")).await;
    add_member(&app, &owner, &org_id, "admin2@example.com", Some("admin")).await;

    let admin2_id = {
        let res = app
            .clone()
            .oneshot(req("GET", "/me", Some(&admin2), None))
            .await
            .unwrap();
        body_json(res).await["id"].as_str().unwrap().to_string()
    };

    let res = app
        .clone()
        .oneshot(req(
            "DELETE",
            &format!("/orgs/{org_id}/members/{admin2_id}"),
            Some(&admin1),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::FORBIDDEN);

    let res = app
        .clone()
        .oneshot(req(
            "DELETE",
            &format!("/orgs/{org_id}/members/{admin2_id}"),
            Some(&owner),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NO_CONTENT);
}

#[tokio::test]
async fn owner_cannot_be_removed_or_demoted() {
    let app = test_app().await;
    let owner = signup(&app, "owner@example.com").await;
    let org_id = create_org(&app, &owner, "Acme").await;

    let owner_id = {
        let res = app
            .clone()
            .oneshot(req("GET", "/me", Some(&owner), None))
            .await
            .unwrap();
        body_json(res).await["id"].as_str().unwrap().to_string()
    };

    let res = app
        .clone()
        .oneshot(req(
            "DELETE",
            &format!("/orgs/{org_id}/members/{owner_id}"),
            Some(&owner),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::CONFLICT);

    let res = app
        .clone()
        .oneshot(req(
            "PATCH",
            &format!("/orgs/{org_id}/members/{owner_id}"),
            Some(&owner),
            Some(json!({"role": "member"})),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::CONFLICT);
}

#[tokio::test]
async fn member_can_leave_and_only_owner_can_delete() {
    let app = test_app().await;
    let owner = signup(&app, "owner@example.com").await;
    let member = signup(&app, "member@example.com").await;
    let org_id = create_org(&app, &owner, "Acme").await;
    add_member(&app, &owner, &org_id, "member@example.com", None).await;

    let member_id = {
        let res = app
            .clone()
            .oneshot(req("GET", "/me", Some(&member), None))
            .await
            .unwrap();
        body_json(res).await["id"].as_str().unwrap().to_string()
    };

    // A plain member cannot delete the org.
    let res = app
        .clone()
        .oneshot(req("DELETE", &format!("/orgs/{org_id}"), Some(&member), None))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::FORBIDDEN);

    // But can leave.
    let res = app
        .clone()
        .oneshot(req(
            "DELETE",
            &format!("/orgs/{org_id}/members/{member_id}"),
            Some(&member),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NO_CONTENT);

    // The owner can delete the org.
    let res = app
        .oneshot(req("DELETE", &format!("/orgs/{org_id}"), Some(&owner), None))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NO_CONTENT);
}

#[tokio::test]
async fn admin_can_rename_org_but_member_cannot() {
    let app = test_app().await;
    let owner = signup(&app, "owner@example.com").await;
    let admin = signup(&app, "admin@example.com").await;
    let member = signup(&app, "member@example.com").await;
    let org_id = create_org(&app, &owner, "Acme").await;
    add_member(&app, &owner, &org_id, "admin@example.com", Some("admin")).await;
    add_member(&app, &owner, &org_id, "member@example.com", None).await;

    let res = app
        .clone()
        .oneshot(req(
            "PATCH",
            &format!("/orgs/{org_id}"),
            Some(&admin),
            Some(json!({"name": "Acme Renamed"})),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NO_CONTENT);

    let res = app
        .clone()
        .oneshot(req("GET", &format!("/orgs/{org_id}"), Some(&owner), None))
        .await
        .unwrap();
    assert_eq!(body_json(res).await["name"], "Acme Renamed");

    let res = app
        .oneshot(req(
            "PATCH",
            &format!("/orgs/{org_id}"),
            Some(&member),
            Some(json!({"name": "Nope"})),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::FORBIDDEN);
}

#[tokio::test]
async fn owner_can_transfer_ownership() {
    let app = test_app().await;
    let owner = signup(&app, "owner@example.com").await;
    let heir = signup(&app, "heir@example.com").await;
    let org_id = create_org(&app, &owner, "Acme").await;
    add_member(&app, &owner, &org_id, "heir@example.com", None).await;
    let heir_id = me_id(&app, &heir).await;

    let res = app
        .clone()
        .oneshot(req(
            "PATCH",
            &format!("/orgs/{org_id}/members/{heir_id}"),
            Some(&owner),
            Some(json!({"role": "owner"})),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::NO_CONTENT);

    let res = app
        .clone()
        .oneshot(req("GET", &format!("/orgs/{org_id}"), Some(&heir), None))
        .await
        .unwrap();
    assert_eq!(body_json(res).await["role"], "owner");

    // The previous owner steps down to admin.
    let res = app
        .oneshot(req("GET", &format!("/orgs/{org_id}"), Some(&owner), None))
        .await
        .unwrap();
    assert_eq!(body_json(res).await["role"], "admin");
}
