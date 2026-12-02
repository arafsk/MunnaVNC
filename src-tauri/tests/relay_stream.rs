//! The relay transport, end to end.
//!
//! The real relay service, the real adapter, real bytes in both directions —
//! and the RFB server serving a session over a relay channel, which is the
//! whole point of the adapter: the protocol must not know a WebSocket is
//! underneath.

use std::sync::Arc;
use std::sync::atomic::Ordering;
use std::time::Duration;

use munnavnc_lib::relay::{RelayStream, channel_url};
use munnavnc_lib::rfb_server;
use munnavnc_relay::channel::Registry;
use munnavnc_relay::router;
use munnavnc_relay::server::RelayState;
use munnavnc_relay::ticket::{Side, TicketPayload, sign};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use vnc as vnc_crate;

const KEY: &[u8] = b"a-shared-secret-of-at-least-32-bytes-long";

/// Start the real relay on a free port.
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

fn now_seconds() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs() as i64
}

/// A signed ticket for one half of a channel.
fn ticket(side: Side, channel: &str) -> String {
    let payload = TicketPayload {
        channel: channel.to_string(),
        side,
        device: "dev-1".into(),
        exp: now_seconds() + 600,
    };
    sign(&payload, KEY)
}

/// Connect one half of a channel.
async fn one_half(relay: &str, channel: &str, side: Side) -> RelayStream {
    let url = channel_url(relay, channel, &ticket(side, channel)).unwrap();
    RelayStream::connect(&url).await.unwrap()
}

/// Connect both halves of a channel.
async fn pair(relay: &str, channel: &str) -> (RelayStream, RelayStream) {
    let device = one_half(relay, channel, Side::Device).await;
    let viewer = one_half(relay, channel, Side::Viewer).await;
    (device, viewer)
}

#[tokio::test]
async fn bytes_flow_both_ways_over_the_relay() {
    let relay = start_relay().await;
    let (mut device, mut viewer) = pair(&relay, "chan-1").await;

    // The device speaks first.
    device.write_all(b"RFB 003.008\n").await.unwrap();
    device.flush().await.unwrap();
    let mut buf = [0u8; 12];
    tokio::time::timeout(Duration::from_secs(5), viewer.read_exact(&mut buf))
        .await
        .expect("the viewer should hear the device")
        .unwrap();
    assert_eq!(&buf, b"RFB 003.008\n");

    // And the other way.
    viewer.write_all(b"\x01\x01").await.unwrap();
    viewer.flush().await.unwrap();
    let mut buf = [0u8; 2];
    tokio::time::timeout(Duration::from_secs(5), device.read_exact(&mut buf))
        .await
        .expect("the device should hear the viewer")
        .unwrap();
    assert_eq!(&buf, b"\x01\x01");
}

#[tokio::test]
async fn a_payload_larger_than_one_websocket_message_arrives_intact() {
    let relay = start_relay().await;
    let (mut device, mut viewer) = pair(&relay, "chan-2").await;

    // Bigger than the 64 KiB chunk the adapter puts in one message, so it
    // takes several messages and the peer has to reassemble them.
    let payload: Vec<u8> = (0..300_000u32).map(|i| (i % 251) as u8).collect();

    let writer = tokio::spawn(async move {
        device.write_all(&payload).await.unwrap();
        device.flush().await.unwrap();
    });

    let mut received = vec![0u8; 300_000];
    tokio::time::timeout(Duration::from_secs(20), viewer.read_exact(&mut received))
        .await
        .expect("the whole payload should arrive")
        .unwrap();
    writer.await.unwrap();

    let expected: Vec<u8> = (0..300_000u32).map(|i| (i % 251) as u8).collect();
    assert_eq!(received, expected);
}

#[tokio::test]
async fn the_rfb_server_serves_a_session_over_the_relay() {
    let relay = start_relay().await;
    let (device, mut viewer) = pair(&relay, "chan-3").await;

    // The device side runs the ordinary RFB server over the relay channel.
    let state = Arc::new(rfb_server::ServerState::default());
    state.running.store(true, Ordering::Relaxed);
    let opts = rfb_server::ServerOptions {
        name: "Relay Test".into(),
        password: None,
        view_only: true,
    };
    tokio::spawn(async move {
        let capture = Box::new(rfb_server::TestPattern::default());
        rfb_server::serve_client(device, opts, capture, state).await;
    });

    // The viewer side speaks the RFB handshake by hand, so the test says
    // exactly which bytes crossed the relay.
    let mut buf = [0u8; 12];
    viewer.read_exact(&mut buf).await.unwrap();
    assert_eq!(&buf, b"RFB 003.008\n");

    // The client answers with its version.
    viewer.write_all(b"RFB 003.008\n").await.unwrap();

    // The server offers its security types: one type, and it is None.
    let mut types = [0u8; 2];
    viewer.read_exact(&mut types).await.unwrap();
    assert_eq!(types[0], 1, "one security type");
    assert_eq!(types[1], 1, "None");

    // The client picks None, and the server confirms with a zero result.
    viewer.write_all(&[1u8]).await.unwrap();
    let mut result = [0u8; 4];
    viewer.read_exact(&mut result).await.unwrap();
    assert_eq!(&result, &[0, 0, 0, 0], "the security result is ok");

    // ClientShared, then ServerInit: the size, the pixel format and the name.
    viewer.write_all(&[1u8]).await.unwrap();
    let mut size = [0u8; 4];
    viewer.read_exact(&mut size).await.unwrap();
    assert_eq!(u16::from_be_bytes([size[0], size[1]]), 120);
    assert_eq!(u16::from_be_bytes([size[2], size[3]]), 80);
    let mut pixel_format = [0u8; 16];
    viewer.read_exact(&mut pixel_format).await.unwrap();
    let mut name_len = [0u8; 4];
    viewer.read_exact(&mut name_len).await.unwrap();
    let mut name = vec![0u8; u32::from_be_bytes(name_len) as usize];
    viewer.read_exact(&mut name).await.unwrap();
    assert_eq!(name, b"Relay Test");

    // Ask for a frame and check that real pixels come back over the relay.
    // FramebufferUpdateRequest: type, incremental, x, y, width, height.
    viewer
        .write_all(&[3, 0, 0, 0, 0, 0, 120, 0, 80, 0])
        .await
        .unwrap();
    let mut header = [0u8; 4];
    viewer.read_exact(&mut header).await.unwrap();
    assert_eq!(header[0], 0, "FramebufferUpdate");
    assert_eq!(u16::from_be_bytes([header[2], header[3]]), 1, "one rectangle");
    let mut rect = [0u8; 12];
    viewer.read_exact(&mut rect).await.unwrap();
    assert_eq!(u16::from_be_bytes([rect[4], rect[5]]), 120);
    assert_eq!(u16::from_be_bytes([rect[6], rect[7]]), 80);
    assert_eq!(
        i32::from_be_bytes([rect[8], rect[9], rect[10], rect[11]]),
        0,
        "Raw encoding"
    );
    let mut pixels = vec![0u8; 120 * 80 * 4];
    viewer.read_exact(&mut pixels).await.unwrap();
    // The test pattern starts with a red bar.
    assert_eq!(&pixels[..4], &[255, 0, 0, 255]);
}

#[tokio::test]
async fn the_real_viewer_engine_runs_over_the_relay() {
    let relay = start_relay().await;
    let device = one_half(&relay, "chan-4", Side::Device).await;

    // The device side runs the ordinary RFB server over the relay channel.
    let state = Arc::new(rfb_server::ServerState::default());
    state.running.store(true, Ordering::Relaxed);
    let opts = rfb_server::ServerOptions {
        name: "Relay Engine".into(),
        password: None,
        view_only: true,
    };
    tokio::spawn(async move {
        let capture = Box::new(rfb_server::TestPattern::default());
        rfb_server::serve_client(device, opts, capture, state).await;
    });

    // The viewer side is the real engine — the same one the app uses. It
    // must not know that the bytes are crossing a relay.
    let stream = one_half(&relay, "chan-4", Side::Viewer).await;

    let client = tokio::time::timeout(
        Duration::from_secs(10),
        vnc_crate::VncConnector::new(stream)
            .set_pixel_format(vnc_crate::PixelFormat::rgba())
            .add_encoding(vnc_crate::VncEncoding::CopyRect)
            .add_encoding(vnc_crate::VncEncoding::Raw)
            .set_auth_method(async { Ok(String::new()) })
            .build()
            .unwrap()
            .try_start(),
    )
    .await
    .expect("the handshake should finish")
    .unwrap()
    .finish()
    .unwrap();

    assert_eq!(client.server_name(), "Relay Engine");

    // The engine asks for frames; a frame must arrive over the relay.
    // `poll_event` never blocks, so the test waits for one.
    let deadline = std::time::Instant::now() + Duration::from_secs(10);
    let mut saw_frame = false;
    while std::time::Instant::now() < deadline {
        match client.poll_event().await.unwrap() {
            Some(vnc_crate::VncEvent::SetResolution(screen)) => {
                assert_eq!(screen.width, 120);
                assert_eq!(screen.height, 80);
            }
            Some(vnc_crate::VncEvent::RawImage(_, _)) => {
                saw_frame = true;
                break;
            }
            _ => {}
        }
        tokio::time::sleep(Duration::from_millis(10)).await;
    }
    assert!(saw_frame, "the engine should receive a frame over the relay");
}
