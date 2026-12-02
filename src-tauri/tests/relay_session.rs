//! The whole chain, end to end, through the app's own code.
//!
//! The account backend mints the pairing tickets, the relay verifies them,
//! and RFB bytes flow between the two ends — and every step goes through the
//! code the app uses: `cloud_client` for the HTTP calls, `RelayStream` for
//! the transport, `rfb_server` for the machine being shared.
//!
//! This is the acceptance criterion of issue #5: a viewer reaches a server
//! through the relay, with no open port on either side.

use std::sync::Arc;
use std::sync::atomic::Ordering;

use munnavnc_lib::cloud_client::Client;
use munnavnc_lib::relay::{RelayStream, channel_url};
use munnavnc_lib::rfb_server;
use munnavnc_relay::channel::Registry;
use munnavnc_relay::router;
use munnavnc_relay::server::RelayState;
use serde_json::json;

const KEY: &[u8] = b"a-shared-secret-of-at-least-32-bytes-long";

/// Start the account backend on a free port.
async fn start_backend() -> String {
    let pool = munnavnc_server::db::connect_in_memory().await.unwrap();
    munnavnc_server::db::migrate(&pool).await.unwrap();
    let app = munnavnc_server::auth::router(munnavnc_server::auth::AppState {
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

/// Register an account and return its session token.
///
/// Registration is not something the app does — there is no sign-up screen —
/// so this test talks to the backend directly and then uses the app's own
/// client for everything else.
async fn signup(base: &str, email: &str) -> String {
    let http = reqwest::Client::new();
    http.post(format!("{base}/register"))
        .json(&json!({"email": email, "password": "password123"}))
        .send()
        .await
        .unwrap();
    let body: serde_json::Value = http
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
async fn a_viewer_reaches_a_shared_machine_through_the_relay() {
    let backend = start_backend().await;
    let relay = start_relay().await;
    let client = Client::new(&backend).unwrap();

    // Two accounts in one team; Alice's machine is shared with Bob.
    let alice = signup(&backend, "alice@example.com").await;
    let bob = signup(&backend, "bob@example.com").await;

    let team = client.create_team(&alice, "Studio").await.unwrap();
    client
        .add_team_member(&alice, &team.id, "bob@example.com", None)
        .await
        .unwrap();

    let device = client
        .create_device(&alice, "Studio Mac", "192.168.1.10", 5900)
        .await
        .unwrap();
    client
        .share_device(
            &alice,
            &device.id,
            "bob@example.com",
            "control",
            Some(&team.id),
        )
        .await
        .unwrap();

    // The machine offers a session: the device half of a channel.
    let offer = client.relay_offer(&alice, &device.id).await.unwrap();
    assert_eq!(offer.side, "device");

    // The viewer asks for the other half. The grant is the permission, and
    // the backend is the only thing that knows about grants.
    let viewer = client.relay_ticket(&bob, &device.id).await.unwrap();
    assert_eq!(viewer.side, "viewer");
    assert_eq!(viewer.channel, offer.channel);

    // Both ends dial out; neither has an open port.
    let device_stream =
        RelayStream::connect(&channel_url(&relay, &offer.channel, &offer.ticket).unwrap())
            .await
            .unwrap();
    let viewer_stream =
        RelayStream::connect(&channel_url(&relay, &viewer.channel, &viewer.ticket).unwrap())
            .await
            .unwrap();

    // The machine serves RFB over the relay channel.
    let state = Arc::new(rfb_server::ServerState::default());
    state.running.store(true, Ordering::Relaxed);
    let opts = rfb_server::ServerOptions {
        name: "Studio Mac".into(),
        password: None,
        view_only: true,
    };
    tokio::spawn(async move {
        let capture = Box::new(rfb_server::TestPattern::default());
        rfb_server::serve_client(device_stream, opts, capture, state).await;
    });

    // The viewer speaks the RFB handshake over the relay.
    use tokio::io::AsyncReadExt;
    let mut viewer_stream = viewer_stream;
    let mut buf = [0u8; 12];
    tokio::time::timeout(
        std::time::Duration::from_secs(10),
        viewer_stream.read_exact(&mut buf),
    )
    .await
    .expect("the machine should greet over the relay")
    .unwrap();
    assert_eq!(&buf, b"RFB 003.008\n");
}

#[tokio::test]
async fn the_machine_offers_a_fresh_channel_for_the_next_viewer() {
    use tokio::io::AsyncReadExt;

    let backend = start_backend().await;
    let relay = start_relay().await;
    let client = Client::new(&backend).unwrap();

    let alice = signup(&backend, "alice@example.com").await;
    let bob = signup(&backend, "bob@example.com").await;
    let team = client.create_team(&alice, "Studio").await.unwrap();
    client
        .add_team_member(&alice, &team.id, "bob@example.com", None)
        .await
        .unwrap();
    let device = client
        .create_device(&alice, "Studio Mac", "192.168.1.10", 5900)
        .await
        .unwrap();
    client
        .share_device(
            &alice,
            &device.id,
            "bob@example.com",
            "control",
            Some(&team.id),
        )
        .await
        .unwrap();

    // Two sessions, the way the machine offers them: a channel, a viewer, and
    // then a fresh channel for whoever comes next.
    let mut channels = Vec::new();
    for round in 0..2 {
        let offer = client.relay_offer(&alice, &device.id).await.unwrap();
        channels.push(offer.channel.clone());

        let device_stream =
            RelayStream::connect(&channel_url(&relay, &offer.channel, &offer.ticket).unwrap())
                .await
                .unwrap();
        let state = Arc::new(rfb_server::ServerState::default());
        state.running.store(true, Ordering::Relaxed);
        let opts = rfb_server::ServerOptions {
            name: "Studio Mac".into(),
            password: None,
            view_only: true,
        };
        tokio::spawn(async move {
            let capture = Box::new(rfb_server::TestPattern::default());
            rfb_server::serve_client(device_stream, opts, capture, state).await;
        });

        // The viewer asks for the half of the channel that is on offer.
        let viewer = client.relay_ticket(&bob, &device.id).await.unwrap();
        assert_eq!(viewer.channel, offer.channel);
        let mut viewer_stream =
            RelayStream::connect(&channel_url(&relay, &viewer.channel, &viewer.ticket).unwrap())
                .await
                .unwrap();

        let mut buf = [0u8; 12];
        tokio::time::timeout(
            std::time::Duration::from_secs(10),
            viewer_stream.read_exact(&mut buf),
        )
        .await
        .unwrap_or_else(|_| panic!("round {round}: the machine should greet over the relay"))
        .unwrap();
        assert_eq!(&buf, b"RFB 003.008\n");

        // The viewer leaves; the channel is used up.
        drop(viewer_stream);
    }

    // Each session gets its own channel, so a ticket that leaks cannot be
    // replayed into a second session.
    assert_ne!(channels[0], channels[1]);
}

#[tokio::test]
async fn chat_rides_the_relay_on_a_channel_of_its_own() {
    use std::sync::Arc;
    use std::time::Duration;

    let backend = start_backend().await;
    let relay = start_relay().await;
    let client = Client::new(&backend).unwrap();

    let alice = signup(&backend, "alice@example.com").await;
    let bob = signup(&backend, "bob@example.com").await;
    let team = client.create_team(&alice, "Studio").await.unwrap();
    client
        .add_team_member(&alice, &team.id, "bob@example.com", None)
        .await
        .unwrap();
    let device = client
        .create_device(&alice, "Studio Mac", "192.168.1.10", 5900)
        .await
        .unwrap();
    client
        .share_device(
            &alice,
            &device.id,
            "bob@example.com",
            "control",
            Some(&team.id),
        )
        .await
        .unwrap();

    // One call mints both halves of the session: the screen and the chat.
    let offer = client.relay_offer(&alice, &device.id).await.unwrap();
    let viewer = client.relay_ticket(&bob, &device.id).await.unwrap();
    let device_control = offer.control.expect("a control half");
    let viewer_control = viewer.control.expect("a control half");
    assert_eq!(device_control.channel, viewer_control.channel);
    assert_ne!(device_control.channel, offer.channel);

    // The machine serves the control channel over the relay.
    let device_stream = RelayStream::connect(
        &channel_url(&relay, &device_control.channel, &device_control.ticket).unwrap(),
    )
    .await
    .unwrap();
    let inbox = Arc::new(munnavnc_lib::control::ControlInbox::default());
    let downloads = std::env::temp_dir().join("munnavnc-relay-test");
    let serve_inbox = inbox.clone();
    let serve_downloads = downloads.clone();
    tokio::spawn(async move {
        munnavnc_lib::control::serve_control(
            device_stream,
            serve_inbox,
            serve_downloads,
            "relay".into(),
        )
        .await;
    });

    // The viewer opens the other half and says something.
    let viewer_stream = RelayStream::connect(
        &channel_url(&relay, &viewer_control.channel, &viewer_control.ticket).unwrap(),
    )
    .await
    .unwrap();
    let mut control = munnavnc_lib::control::ControlClient::from_stream(Box::new(viewer_stream));
    control.chat("hello over the relay").await.unwrap();

    // The machine hears it.
    let mut got = None;
    for _ in 0..100 {
        if let Some(message) = inbox.chat.lock().unwrap().first().cloned() {
            got = Some(message);
            break;
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let message = got.expect("the chat should arrive over the relay");
    assert_eq!(message.text, "hello over the relay");
    assert!(!message.mine);
}

#[tokio::test]
async fn somebody_without_a_grant_cannot_get_a_viewer_half() {    let backend = start_backend().await;
    let client = Client::new(&backend).unwrap();

    let alice = signup(&backend, "alice@example.com").await;
    let stranger = signup(&backend, "stranger@example.com").await;

    let device = client
        .create_device(&alice, "Studio Mac", "192.168.1.10", 5900)
        .await
        .unwrap();
    // The machine offers a session...
    client.relay_offer(&alice, &device.id).await.unwrap();

    // ...but a stranger has no grant, so the backend refuses.
    let refused = client.relay_ticket(&stranger, &device.id).await;
    assert!(refused.is_err(), "a stranger must not get a viewer half");
}
