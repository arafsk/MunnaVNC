//! Loopback tests for the M2 server: our RFB server <-> our RFB client.
//!
//! Uses `TestPattern` capture so the protocol is verified without needing the
//! macOS screen-recording permission (which TCC gates per-app).

use std::sync::Arc;
use std::time::{Duration, Instant};

use munnavnc_lib::rfb::Frame;
use munnavnc_lib::rfb_server::{self, Capture, ServerOptions, ServerState, TestPattern};
use tokio::net::TcpListener;
use vnc::{PixelFormat, VncConnector, VncEncoding, X11Event};

async fn start(password: Option<String>) -> (u16, Arc<ServerState>) {
    let listener = TcpListener::bind(("127.0.0.1", 0)).await.expect("bind");
    let port = listener.local_addr().unwrap().port();
    let state = Arc::new(ServerState::default());
    let st = state.clone();
    let factory: Arc<dyn Fn() -> Box<dyn Capture> + Send + Sync> =
        Arc::new(|| Box::new(TestPattern::default()) as Box<dyn Capture>);
    let opts = ServerOptions {
        name: "loopback".into(),
        password,
        view_only: true, // never move the developer's cursor during tests
    };
    tokio::spawn(async move { rfb_server::serve(listener, opts, st, factory).await });
    tokio::time::sleep(Duration::from_millis(100)).await;
    (port, state)
}

async fn connect(port: u16, password: &str) -> Result<vnc::VncClient, String> {
    let pw = password.to_string();
    let tcp = tokio::net::TcpStream::connect(("127.0.0.1", port))
        .await
        .map_err(|e| e.to_string())?;
    VncConnector::new(tcp)
        .set_auth_method(async move { Ok(pw) })
        .set_pixel_format(PixelFormat::rgba())
        .add_encoding(VncEncoding::Raw)
        .add_encoding(VncEncoding::CopyRect)
        .build()
        .map_err(|e| e.to_string())?
        .try_start()
        .await
        .map_err(|e| e.to_string())?
        .finish()
        .map_err(|e| e.to_string())
}

#[tokio::test]
async fn server_sends_expected_frames_to_a_real_client() {
    let (port, state) = start(None).await;
    let client = connect(port, "").await.expect("handshake without auth");

    let mut frame = Frame::new(1, 1);
    let deadline = Instant::now() + Duration::from_secs(10);
    while Instant::now() < deadline {
        if let Ok(Some(ev)) = client.poll_event().await {
            frame.apply(&ev);
            if frame.width >= 120 && frame.height >= 80 && frame.rgba.iter().any(|b| *b != 0) {
                break;
            }
        }
        let _ = client.input(X11Event::Refresh).await;
        tokio::time::sleep(Duration::from_millis(20)).await;
    }

    assert_eq!((frame.width, frame.height), (120, 80), "ServerInit size");
    let px = |x: u32, y: u32| {
        let i = ((y * frame.width + x) * 4) as usize;
        (frame.rgba[i], frame.rgba[i + 1], frame.rgba[i + 2])
    };
    assert_eq!(px(0, 0), (255, 0, 0), "first bar red");
    assert_eq!(px(15, 0), (0, 255, 0), "second bar green");
    assert_eq!(px(30, 0), (0, 0, 255), "third bar blue");

    let _ = client.close().await;
    state.running.store(false, std::sync::atomic::Ordering::Relaxed);
}

#[tokio::test]
async fn server_accepts_correct_vnc_password() {
    let (port, state) = start(Some("secret".into())).await;
    // Interop check: vnc-rs builds its own DES response, so this proves our
    // challenge/response agrees with an independent implementation.
    connect(port, "secret")
        .await
        .expect("correct password must authenticate");
    state.running.store(false, std::sync::atomic::Ordering::Relaxed);
}

#[tokio::test]
async fn server_rejects_wrong_vnc_password() {
    let (port, state) = start(Some("secret".into())).await;
    let result = connect(port, "wrongpw").await;
    assert!(
        result.is_err(),
        "wrong password must not complete the handshake"
    );
    state.running.store(false, std::sync::atomic::Ordering::Relaxed);
}
