//! The whole chain, end to end: the account backend mints the pairing
//! tickets, the relay verifies them, and bytes flow between the two ends.
//!
//! This is the test that says the two services agree: the backend signs with
//! the shared key, the relay checks the same key, and a channel id that one
//! minted is the channel the other pairs on.

use std::sync::Arc;

use futures_util::{SinkExt, StreamExt};
use munnavnc_relay::channel::Registry;
use munnavnc_relay::router;
use munnavnc_relay::server::RelayState;
use munnavnc_server::{auth, db};
use serde_json::{json, Value};
use tokio_tungstenite::tungstenite::Message;

const KEY: &[u8] = b"a-shared-secret-of-at-least-32-bytes-long";

/// Start the relay on a free port.
async fn start_relay() -> String {
    let state = Arc::new(RelayState {
        key: KEY.to_vec(),
        registry: Registry::new(),
    });
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let app = router(state);
    tokio::spawn(async move {
        axum::serve(listener, app).await.unwrap();
    });
    format!("ws://{addr}")
}

/// Start the account backend on a free port.
async fn start_backend() -> String {
    let pool = db::connect_in_memory().await.unwrap();
    db::migrate(&pool).await.unwrap();
    let app = auth::router(auth::AppState {
        pool,
        relay_key: Some(KEY.to_vec()),
    });
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(listener, app).await.unwrap();
    });
    format!("http://{addr}")
}

/// Register an account and return its session token.
async fn signup(base: &str, email: &str) -> String {
    let client = reqwest::Client::new();
    client
        .post(format!("{base}/register"))
        .json(&json!({"email": email, "password": "password123"}))
        .send()
        .await
        .unwrap();
    let body: Value = client
        .post(format!("{base}/login"))
        .json(&json!({"email": email, "password": "password123"}))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    body["token"].as_str().unwrap().to_string()
}

#[tokio::test]
async fn a_session_runs_over_the_relay() {
    let relay = start_relay().await;
    let backend = start_backend().await;
    let client = reqwest::Client::new();

    // Two accounts in one team; Alice's device is shared with Bob.
    let alice = signup(&backend, "alice@example.com").await;
    let bob = signup(&backend, "bob@example.com").await;

    let org: Value = client
        .post(format!("{backend}/orgs"))
        .bearer_auth(&alice)
        .json(&json!({"name": "Studio"}))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    let org_id = org["id"].as_str().unwrap();

    client
        .post(format!("{backend}/orgs/{org_id}/members"))
        .bearer_auth(&alice)
        .json(&json!({"email": "bob@example.com"}))
        .send()
        .await
        .unwrap();

    let device: Value = client
        .post(format!("{backend}/devices"))
        .bearer_auth(&alice)
        .json(&json!({"name": "Studio Mac", "host": "192.168.1.10", "port": 5900}))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    let device_id = device["id"].as_str().unwrap();

    client
        .post(format!("{backend}/devices/{device_id}/shares"))
        .bearer_auth(&alice)
        .json(&json!({"email": "bob@example.com", "permission": "control"}))
        .send()
        .await
        .unwrap();

    // The device side offers a session; the viewer side gets the other half.
    let offer: Value = client
        .post(format!("{backend}/devices/{device_id}/relay"))
        .bearer_auth(&alice)
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    let viewer: Value = client
        .post(format!("{backend}/devices/{device_id}/relay/ticket"))
        .bearer_auth(&bob)
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();

    assert_eq!(offer["channel"], viewer["channel"]);
    assert_eq!(offer["side"], "device");
    assert_eq!(viewer["side"], "viewer");

    // Both ends dial out to the relay.
    let channel = offer["channel"].as_str().unwrap();
    let (device_socket, _) = tokio_tungstenite::connect_async(format!(
        "{relay}/ws?channel={channel}&ticket={}",
        offer["ticket"].as_str().unwrap()
    ))
    .await
    .unwrap();
    let (viewer_socket, _) = tokio_tungstenite::connect_async(format!(
        "{relay}/ws?channel={channel}&ticket={}",
        viewer["ticket"].as_str().unwrap()
    ))
    .await
    .unwrap();
    let (mut device_tx, mut device_rx) = device_socket.split();
    let (mut viewer_tx, mut viewer_rx) = viewer_socket.split();

    // The device speaks RFB; the viewer hears it.
    device_tx
        .send(Message::Binary(b"RFB 003.008\n".to_vec().into()))
        .await
        .unwrap();
    let received = tokio::time::timeout(std::time::Duration::from_secs(5), viewer_rx.next())
        .await
        .expect("the viewer should hear the device")
        .unwrap()
        .unwrap();
    assert_eq!(received.into_data().as_ref(), b"RFB 003.008\n");

    // And the other way.
    viewer_tx
        .send(Message::Binary(b"RFB 003.008\n".to_vec().into()))
        .await
        .unwrap();
    let received = tokio::time::timeout(std::time::Duration::from_secs(5), device_rx.next())
        .await
        .expect("the device should hear the viewer")
        .unwrap()
        .unwrap();
    assert_eq!(received.into_data().as_ref(), b"RFB 003.008\n");
}
