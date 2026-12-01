//! Integration tests for organizations and role-based membership.

use axum::http::StatusCode;
use axum::Router;
use serde_json::json;
use tower::ServiceExt;

mod common;
use common::*;

/// The user id behind a session token.
async fn me_id(app: &Router, token: &str) -> String {
    let res = app
        .clone()
        .oneshot(get_auth("/me", token))
        .await
        .unwrap();
    body_json(res).await["id"].as_str().unwrap().to_string()
}

/// Add a member with a specific role; returns the status.
async fn add_member_with_role(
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
async fn adding_an_unknown_address_does_not_reveal_whether_it_exists() {
    let app = test_app().await;
    let owner = signup(&app, "owner@example.com").await;
    let org_id = create_org(&app, &owner, "Acme").await;

    // An address with no account here gets a plain "not on this server"
    // answer rather than a 404 that would distinguish it from a real one.
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            &format!("/orgs/{org_id}/members"),
            Some(&owner),
            Some(json!({"email": "nobody@example.com"})),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::BAD_REQUEST);
    let body = body_json(res).await;
    assert!(body["error"].as_str().unwrap().contains("not on this server"), "{body}");

    // A known address is added.
    signup(&app, "member@example.com").await;
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            &format!("/orgs/{org_id}/members"),
            Some(&owner),
            Some(json!({"email": "member@example.com"})),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::CREATED);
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
        add_member_with_role(&app, &owner, &org_id, "member@example.com", None).await,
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
        add_member_with_role(&app, &owner, &org_id, "admin@example.com", Some("admin")).await,
        StatusCode::CREATED
    );

    assert_eq!(
        add_member_with_role(&app, &admin, &org_id, "target@example.com", Some("admin")).await,
        StatusCode::FORBIDDEN
    );
    assert_eq!(
        add_member_with_role(&app, &admin, &org_id, "target@example.com", None).await,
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
    add_member_with_role(&app, &owner, &org_id, "admin1@example.com", Some("admin")).await;
    add_member_with_role(&app, &owner, &org_id, "admin2@example.com", Some("admin")).await;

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
    add_member_with_role(&app, &owner, &org_id, "member@example.com", None).await;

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
    add_member_with_role(&app, &owner, &org_id, "admin@example.com", Some("admin")).await;
    add_member_with_role(&app, &owner, &org_id, "member@example.com", None).await;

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
    add_member_with_role(&app, &owner, &org_id, "heir@example.com", None).await;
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
