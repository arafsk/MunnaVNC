//! End-to-end test for the relay: two sockets that meet on a channel carry
//! bytes in both directions, and a ticket that was not signed here gets
//! nothing.

use std::sync::Arc;

use futures_util::{SinkExt, StreamExt};
use munnavnc_relay::channel::Registry;
use munnavnc_relay::server::RelayState;
use munnavnc_relay::ticket::{self, Side, TicketPayload};
use munnavnc_relay::router;
use tokio::net::TcpStream;
use tokio_tungstenite::{MaybeTlsStream, WebSocketStream};
use tokio_tungstenite::tungstenite::Message;

const KEY: &[u8] = b"a-shared-secret-of-at-least-32-bytes-long";

/// Start the relay on a free port and return its address.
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

/// A ticket for one half of a channel.
fn ticket_for(channel: &str, side: Side) -> String {
    ticket::sign(
        &TicketPayload {
            channel: channel.to_string(),
            side,
            device: "dev-1".to_string(),
            exp: now() + 60,
        },
        KEY,
    )
}

fn now() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

/// Open one half of a channel.
async fn open(
    base: &str,
    channel: &str,
    side: Side,
) -> WebSocketStream<MaybeTlsStream<TcpStream>> {
    let url = format!(
        "{base}/ws?channel={channel}&ticket={}",
        ticket_for(channel, side)
    );
    let (stream, _response) = tokio_tungstenite::connect_async(url).await.unwrap();
    stream
}

#[tokio::test]
async fn bytes_flow_in_both_directions() {
    let base = start_relay().await;
    let channel = "chan-1";

    let device = open(&base, channel, Side::Device).await;
    let viewer = open(&base, channel, Side::Viewer).await;
    let (mut device_tx, mut device_rx) = device.split();
    let (mut viewer_tx, mut viewer_rx) = viewer.split();

    // The device sends; the viewer receives.
    device_tx
        .send(Message::Binary(b"rfb-hello".to_vec().into()))
        .await
        .unwrap();
    let received = viewer_rx.next().await.unwrap().unwrap();
    assert_eq!(received.into_data().as_ref(), b"rfb-hello");

    // And the other way.
    viewer_tx
        .send(Message::Binary(b"rfb-reply".to_vec().into()))
        .await
        .unwrap();
    let received = device_rx.next().await.unwrap().unwrap();
    assert_eq!(received.into_data().as_ref(), b"rfb-reply");
}

#[tokio::test]
async fn a_ticket_signed_with_another_key_is_refused() {
    let base = start_relay().await;
    let channel = "chan-2";
    let ticket = ticket::sign(
        &TicketPayload {
            channel: channel.to_string(),
            side: Side::Device,
            device: "dev-1".to_string(),
            exp: now() + 60,
        },
        b"a-completely-different-key-of-32-bytes",
    );

    let result =
        tokio_tungstenite::connect_async(format!("{base}/ws?channel={channel}&ticket={ticket}"))
            .await;
    assert!(result.is_err(), "the relay must not accept a foreign ticket");
}

#[tokio::test]
async fn an_expired_ticket_is_refused() {
    let base = start_relay().await;
    let channel = "chan-3";
    let ticket = ticket::sign(
        &TicketPayload {
            channel: channel.to_string(),
            side: Side::Device,
            device: "dev-1".to_string(),
            exp: now() - 1,
        },
        KEY,
    );

    let result =
        tokio_tungstenite::connect_async(format!("{base}/ws?channel={channel}&ticket={ticket}"))
            .await;
    assert!(result.is_err(), "the relay must not accept an expired ticket");
}

#[tokio::test]
async fn a_channel_only_pairs_the_two_halves() {
    let base = start_relay().await;
    let channel = "chan-4";

    // Two device halves do not make a session.
    let first = open(&base, channel, Side::Device).await;
    let second = open(&base, channel, Side::Device).await;

    let (mut first_tx, _first_rx) = first.split();
    let (_second_tx, mut second_rx) = second.split();

    // Nothing is paired, so what the first sends does not reach the second.
    first_tx
        .send(Message::Binary(b"stray".to_vec().into()))
        .await
        .unwrap();
    // The viewer half joins: now the two device halves are not a pair, so
    // the viewer waits and the bytes stay where they are.
    let viewer = open(&base, channel, Side::Viewer).await;
    let (_viewer_tx, mut viewer_rx) = viewer.split();

    // Give the relay a moment to pair whatever it can.
    tokio::time::sleep(std::time::Duration::from_millis(200)).await;

    // The viewer is still waiting for a device half that is not there in the
    // right place, so it has received nothing.
    let still_waiting = tokio::time::timeout(
        std::time::Duration::from_millis(200),
        viewer_rx.next(),
    )
    .await
    .is_err();
    assert!(still_waiting, "the viewer must not receive a stray message");

    // The second device half is not connected to the first either.
    let stray_reached_second = tokio::time::timeout(
        std::time::Duration::from_millis(200),
        second_rx.next(),
    )
    .await
    .is_ok();
    assert!(!stray_reached_second, "two device halves are not a session");
}
