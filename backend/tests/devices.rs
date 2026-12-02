//! Integration tests for the cloud device registry and per-user shares.

use axum::http::StatusCode;
use axum::Router;
use munnavnc_server::db;
use serde_json::{json, Value};
use sqlx::Row;
use tower::ServiceExt;

mod common;
use common::*;

/// Seconds since the epoch, for ticket expiry.
fn now_seconds() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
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

/// Share through one specific team.
async fn share_in(
    app: &Router,
    token: &str,
    device: &str,
    email: &str,
    permission: &str,
    org: &str,
) -> StatusCode {
    app.clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device}/shares"),
            Some(token),
            Some(json!({"email": email, "permission": permission, "org_id": org})),
        ))
        .await
        .unwrap()
        .status()
}

/// Remove a member from a team. Grants made through it die with it.
async fn remove_member(app: &Router, token: &str, org: &str, user_id: &str) -> StatusCode {
    app.clone()
        .oneshot(req(
            "DELETE",
            &format!("/orgs/{org}/members/{user_id}"),
            Some(token),
            None,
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

    // The grant is deleted with the membership, so it cannot come back.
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

#[tokio::test]
async fn the_owner_can_rename_a_device() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();

    let res = app
        .clone()
        .oneshot(req(
            "PATCH",
            &format!("/devices/{device_id}"),
            Some(&alice),
            Some(json!({"name": "Studio Mac mini"})),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let updated = body_json(res).await;
    assert_eq!(updated["name"], "Studio Mac mini");
    // A partial update keeps the fields it did not mention.
    assert_eq!(updated["host"], "192.168.1.10");
    assert_eq!(updated["port"], 5900);
    assert_eq!(updated["role"], "owner");

    assert_eq!(devices_of(&app, &alice).await[0]["name"], "Studio Mac mini");
}

#[tokio::test]
async fn a_viewer_cannot_update_the_device() {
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
            "PATCH",
            &format!("/devices/{device_id}"),
            Some(&bob),
            Some(json!({"name": "Mine now"})),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::FORBIDDEN);
    assert_eq!(devices_of(&app, &alice).await[0]["name"], "Studio Mac");
}

#[tokio::test]
async fn update_rejects_an_invalid_port() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();

    for port in [0, 70000] {
        let res = app
            .clone()
            .oneshot(req(
                "PATCH",
                &format!("/devices/{device_id}"),
                Some(&alice),
                Some(json!({"port": port})),
            ))
            .await
            .unwrap();
        assert_eq!(res.status(), StatusCode::BAD_REQUEST);
    }
}

#[tokio::test]
async fn unauthenticated_requests_are_rejected() {
    let app = test_app().await;

    for (method, uri) in [
        ("GET", "/devices"),
        ("POST", "/devices"),
        ("GET", "/orgs"),
    ] {
        let res = app
            .clone()
            .oneshot(req(
                method,
                uri,
                None,
                if method == "POST" {
                    Some(json!({"name": "x", "host": "h", "port": 5900}))
                } else {
                    None
                },
            ))
            .await
            .unwrap();
        assert_eq!(res.status(), StatusCode::UNAUTHORIZED, "{method} {uri}");
    }
}

#[tokio::test]
async fn a_revoked_grant_does_not_come_back() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let bob = signup(&app, "bob@example.com").await;
    let org = create_org(&app, &alice, "Studio").await;
    let bob_id = add_member(&app, &alice, &org, "bob@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();

    share(&app, &alice, device_id, "bob@example.com", "view").await;
    assert_eq!(devices_of(&app, &bob).await.len(), 1);

    assert_eq!(
        remove_member(&app, &alice, &org, &bob_id).await,
        StatusCode::NO_CONTENT
    );
    assert!(devices_of(&app, &bob).await.is_empty());

    // Being added back to the same team does not restore the old grant.
    add_member(&app, &alice, &org, "bob@example.com").await;
    assert!(devices_of(&app, &bob).await.is_empty());

    // Nor does a team that did not exist when the grant was made.
    let other = create_org(&app, &bob, "Bob Inc").await;
    add_member(&app, &bob, &other, "alice@example.com").await;
    assert!(devices_of(&app, &bob).await.is_empty());

    // A fresh grant works again.
    share(&app, &alice, device_id, "bob@example.com", "view").await;
    assert_eq!(devices_of(&app, &bob).await.len(), 1);
}

#[tokio::test]
async fn a_grant_follows_the_team_it_was_made_through() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let bob = signup(&app, "bob@example.com").await;
    let studio = create_org(&app, &alice, "Studio").await;
    let lab = create_org(&app, &alice, "Lab").await;
    let bob_id = add_member(&app, &alice, &studio, "bob@example.com").await;
    add_member(&app, &alice, &lab, "bob@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();

    // Bound to the Lab team only.
    assert_eq!(
        share_in(&app, &alice, device_id, "bob@example.com", "view", &lab).await,
        StatusCode::NO_CONTENT
    );
    assert_eq!(devices_of(&app, &bob).await.len(), 1);

    // Leaving the Studio team does not touch a grant bound to the Lab team.
    assert_eq!(
        remove_member(&app, &alice, &studio, &bob_id).await,
        StatusCode::NO_CONTENT
    );
    assert_eq!(devices_of(&app, &bob).await.len(), 1);

    // Leaving the Lab team does.
    assert_eq!(
        remove_member(&app, &alice, &lab, &bob_id).await,
        StatusCode::NO_CONTENT
    );
    assert!(devices_of(&app, &bob).await.is_empty());
}

#[tokio::test]
async fn a_departed_member_cannot_be_upgraded() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    // Bob needs an account for the membership to exist.
    let _bob = signup(&app, "bob@example.com").await;
    let org = create_org(&app, &alice, "Studio").await;
    let bob_id = add_member(&app, &alice, &org, "bob@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();
    share(&app, &alice, device_id, "bob@example.com", "view").await;

    remove_member(&app, &alice, &org, &bob_id).await;

    // The grant is gone, not just inactive: there is nothing to upgrade, and
    // nothing that could come back when the member is added again.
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
    assert_eq!(res.status(), StatusCode::NOT_FOUND);
}

#[tokio::test]
async fn sharing_does_not_reveal_whether_an_account_exists() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let _carol = signup(&app, "carol@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();

    let unknown = app
        .clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device_id}/shares"),
            Some(&alice),
            Some(json!({"email": "nobody@example.com", "permission": "view"})),
        ))
        .await
        .unwrap();
    assert_eq!(unknown.status(), StatusCode::BAD_REQUEST);
    let unknown_body = body_json(unknown).await;

    // An account that exists but shares no team with the caller answers the
    // same way, with the same message.
    let known = app
        .clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device_id}/shares"),
            Some(&alice),
            Some(json!({"email": "carol@example.com", "permission": "view"})),
        ))
        .await
        .unwrap();
    assert_eq!(known.status(), StatusCode::BAD_REQUEST);
    assert_eq!(body_json(known).await, unknown_body);
}

#[tokio::test]
async fn an_old_database_is_rebuilt_and_its_grants_stay_dormant() {
    let pool = db::connect_in_memory().await.expect("in-memory db");
    // The shape from before grants were bound to a team.
    sqlx::query(
        "CREATE TABLE device_shares (
            device_id  TEXT NOT NULL,
            user_id    TEXT NOT NULL,
            permission TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            PRIMARY KEY (device_id, user_id)
        )",
    )
    .execute(&pool)
    .await
    .unwrap();
    sqlx::query(
        "INSERT INTO device_shares (device_id, user_id, permission, created_at)
         VALUES ('d1', 'u1', 'control', 1)",
    )
    .execute(&pool)
    .await
    .unwrap();

    db::migrate(&pool).await.expect("migrate");

    let sql: String = sqlx::query(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'device_shares'",
    )
    .fetch_one(&pool)
    .await
    .unwrap()
    .get("sql");
    assert!(sql.contains("org_id"), "{sql}");
    assert!(sql.contains("CHECK"), "{sql}");

    // The old row survives with its permission, but it is bound to no team, so
    // it can never grant access again.
    let row: (String, String, String) = sqlx::query_as(
        "SELECT org_id, user_id, permission FROM device_shares WHERE device_id = 'd1'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    assert_eq!(row.0, "");
    assert_eq!(row.1, "u1");
    assert_eq!(row.2, "control");
}

#[tokio::test]
async fn naming_a_team_the_target_is_not_in_says_so() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    // Bob needs an account for the membership to exist.
    let _bob = signup(&app, "bob@example.com").await;
    let studio = create_org(&app, &alice, "Studio").await;
    let lab = create_org(&app, &alice, "Lab").await;
    add_member(&app, &alice, &studio, "bob@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();

    // Bob is in Studio, not Lab. Naming Lab must say so rather than claiming
    // the two of them share no team at all.
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device_id}/shares"),
            Some(&alice),
            Some(json!({"email": "bob@example.com", "permission": "view", "org_id": lab})),
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::BAD_REQUEST);
    let body = body_json(res).await;
    assert!(
        body["error"].as_str().unwrap().contains("not in the team"),
        "{body}"
    );
}

#[tokio::test]
async fn an_old_database_with_a_broken_permission_still_migrates() {
    let pool = db::connect_in_memory().await.expect("in-memory db");
    sqlx::query(
        "CREATE TABLE device_shares (
            device_id  TEXT NOT NULL,
            user_id    TEXT NOT NULL,
            permission TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            PRIMARY KEY (device_id, user_id)
        )",
    )
    .execute(&pool)
    .await
    .unwrap();
    sqlx::query(
        "INSERT INTO device_shares (device_id, user_id, permission, created_at)
         VALUES ('d1', 'u1', 'full-access', 1)",
    )
    .execute(&pool)
    .await
    .unwrap();

    // A permission the new CHECK rejects must not abort the migration: the
    // server has to be able to start on its own old database.
    db::migrate(&pool).await.expect("migrate");

    let permission: String =
        sqlx::query("SELECT permission FROM device_shares WHERE device_id = 'd1'")
            .fetch_one(&pool)
            .await
            .unwrap()
            .get("permission");
    assert_eq!(permission, "view");
}

#[tokio::test]
async fn the_owner_offers_a_relay_session_and_the_viewer_gets_the_other_half() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let bob = signup(&app, "bob@example.com").await;
    let org = create_org(&app, &alice, "Studio").await;
    add_member(&app, &alice, &org, "bob@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();
    share(&app, &alice, device_id, "bob@example.com", "view").await;

    // The device side offers a session.
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device_id}/relay"),
            Some(&alice),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let offer = body_json(res).await;
    assert_eq!(offer["side"], "device");
    let channel = offer["channel"].as_str().unwrap().to_string();

    // The viewer side gets the other half of the same channel.
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device_id}/relay/ticket"),
            Some(&bob),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let viewer = body_json(res).await;
    assert_eq!(viewer["side"], "viewer");
    assert_eq!(viewer["channel"], channel);

    // Both tickets are signed with the relay key and name the same channel.
    for (ticket, side) in [
        (offer["ticket"].as_str().unwrap(), munnavnc_ticket::Side::Device),
        (viewer["ticket"].as_str().unwrap(), munnavnc_ticket::Side::Viewer),
    ] {
        let payload =
            munnavnc_ticket::verify(ticket, RELAY_KEY, now_seconds()).expect("valid ticket");
        assert_eq!(payload.channel, channel);
        assert_eq!(payload.side, side);
        assert_eq!(payload.device, device_id);
    }
}

#[tokio::test]
async fn a_session_comes_with_a_control_channel_of_its_own() {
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
            "POST",
            &format!("/devices/{device_id}/relay"),
            Some(&alice),
            None,
        ))
        .await
        .unwrap();
    let offer = body_json(res).await;
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device_id}/relay/ticket"),
            Some(&bob),
            None,
        ))
        .await
        .unwrap();
    let viewer = body_json(res).await;

    let channel = offer["channel"].as_str().unwrap().to_string();
    let control_channel = format!("{channel}:control");

    // Chat and file transfer ride their own channel, so the RFB path carries
    // nothing but RFB. The two halves of it meet on the same channel.
    assert_eq!(viewer["control"]["channel"], control_channel);
    assert_eq!(offer["control"]["side"], "device");
    assert_eq!(viewer["control"]["side"], "viewer");

    for (ticket, side) in [
        (
            offer["control"]["ticket"].as_str().unwrap(),
            munnavnc_ticket::Side::Device,
        ),
        (
            viewer["control"]["ticket"].as_str().unwrap(),
            munnavnc_ticket::Side::Viewer,
        ),
    ] {
        let payload =
            munnavnc_ticket::verify(ticket, RELAY_KEY, now_seconds()).expect("valid ticket");
        assert_eq!(payload.channel, control_channel);
        assert_eq!(payload.side, side);
        assert_eq!(payload.device, device_id);
    }
}

#[tokio::test]
async fn only_the_owner_or_a_grantee_gets_a_relay_ticket() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let bob = signup(&app, "bob@example.com").await;
    let carol = signup(&app, "carol@example.com").await;
    let org = create_org(&app, &alice, "Studio").await;
    add_member(&app, &alice, &org, "bob@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();
    share(&app, &alice, device_id, "bob@example.com", "view").await;

    app.clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device_id}/relay"),
            Some(&alice),
            None,
        ))
        .await
        .unwrap();

    // A viewer with a grant gets a ticket.
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device_id}/relay/ticket"),
            Some(&bob),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);

    // Someone outside the team does not.
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device_id}/relay/ticket"),
            Some(&carol),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::FORBIDDEN);

    // And a viewer cannot offer a session on someone else's device.
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device_id}/relay"),
            Some(&bob),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::FORBIDDEN);
}

#[tokio::test]
async fn a_revoked_grant_ends_the_relay_ticket() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let bob = signup(&app, "bob@example.com").await;
    let org = create_org(&app, &alice, "Studio").await;
    let bob_id = add_member(&app, &alice, &org, "bob@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();

    app.clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device_id}/relay"),
            Some(&alice),
            None,
        ))
        .await
        .unwrap();
    share(&app, &alice, device_id, "bob@example.com", "view").await;

    let res = app
        .clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device_id}/relay/ticket"),
            Some(&bob),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);

    // The grant goes away: so does the ticket.
    remove_member(&app, &alice, &org, &bob_id).await;
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device_id}/relay/ticket"),
            Some(&bob),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::FORBIDDEN);
}

#[tokio::test]
async fn a_viewer_ticket_needs_a_session_to_join() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let bob = signup(&app, "bob@example.com").await;
    let org = create_org(&app, &alice, "Studio").await;
    add_member(&app, &alice, &org, "bob@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();
    share(&app, &alice, device_id, "bob@example.com", "view").await;

    // The device is not offering a session yet.
    let res = app
        .clone()
        .oneshot(req(
            "POST",
            &format!("/devices/{device_id}/relay/ticket"),
            Some(&bob),
            None,
        ))
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::CONFLICT);
}

#[tokio::test]
async fn each_offer_uses_a_fresh_channel() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    let device = create_device(&app, &alice, "Studio Mac").await;
    let device_id = device["id"].as_str().unwrap();

    let mut channels = Vec::new();
    for _ in 0..2 {
        let res = app
            .clone()
            .oneshot(req(
                "POST",
                &format!("/devices/{device_id}/relay"),
                Some(&alice),
                None,
            ))
            .await
            .unwrap();
        assert_eq!(res.status(), StatusCode::OK);
        channels.push(body_json(res).await["channel"].as_str().unwrap().to_string());
    }
    // A channel is good for one session, so a new offer means a new channel.
    assert_ne!(channels[0], channels[1]);
}

#[tokio::test]
async fn the_share_list_names_the_team_and_the_state() {
    let app = test_app().await;
    let alice = signup(&app, "alice@example.com").await;
    // Bob needs an account for the membership to exist.
    let _bob = signup(&app, "bob@example.com").await;
    let org = create_org(&app, &alice, "Studio").await;
    add_member(&app, &alice, &org, "bob@example.com").await;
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
    let shares = body_json(res).await;
    assert_eq!(shares[0]["email"], "bob@example.com");
    assert_eq!(shares[0]["org_id"], org);
    assert_eq!(shares[0]["org_name"], "Studio");
    assert_eq!(shares[0]["active"], true);
}
