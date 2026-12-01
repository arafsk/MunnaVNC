//! Live end-to-end test: real TCP, real RFB handshake, real pixel data.
//!
//! Spawns a minimal RFB server (tests/rfb_test_server.py), connects with the
//! same vnc-rs configuration the app uses, checks the decoded framebuffer pixel
//! by pixel, then proves keyboard/pointer events reach the server.

use std::process::Command;
use std::time::{Duration, Instant};

use munnavnc_lib::rfb::Frame;
use vnc::{ClientKeyEvent, ClientMouseEvent, PixelFormat, VncConnector, VncEncoding, X11Event};

const PORT: u16 = 5911;
const LOG: &str = "/tmp/rfb-events-test.log";

async fn wait_for_port(port: u16) -> bool {
    let deadline = Instant::now() + Duration::from_secs(10);
    while Instant::now() < deadline {
        if tokio::net::TcpStream::connect(("127.0.0.1", port)).await.is_ok() {
            return true;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    false
}

#[tokio::test]
async fn viewer_receives_pixels_and_sends_input() {
    let _ = std::fs::remove_file(LOG);

    let script = format!("{}/tests/rfb_test_server.py", env!("CARGO_MANIFEST_DIR"));
    let mut server = Command::new("python3")
        .arg(&script)
        .arg(PORT.to_string())
        .arg(LOG)
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .spawn()
        .expect("failed to spawn python3 test server");

    assert!(
        wait_for_port(PORT).await,
        "test server never started listening on {PORT}"
    );

    let tcp = tokio::net::TcpStream::connect(("127.0.0.1", PORT))
        .await
        .expect("connect to test server");
    let client = VncConnector::new(tcp)
        .set_auth_method(async { Ok(String::new()) })
        .set_pixel_format(PixelFormat::rgba())
        .add_encoding(VncEncoding::Raw)
        .add_encoding(VncEncoding::CopyRect)
        .add_encoding(VncEncoding::DesktopSizePseudo)
        .allow_shared(true)
        .build()
        .expect("build connector")
        .try_start()
        .await
        .expect("RFB handshake")
        .finish()
        .expect("finish handshake");

    let mut frame = Frame::new(1, 1);
    let deadline = Instant::now() + Duration::from_secs(15);
    while Instant::now() < deadline {
        if let Ok(Some(event)) = client.poll_event().await {
            frame.apply(&event);
            // Wait for real pixel data, not just the size announcement.
            let sized = frame.width >= 120 && frame.height >= 80;
            let has_pixels = frame.rgba.iter().any(|b| *b != 0);
            if sized && has_pixels {
                break;
            }
        }
        let _ = client.input(X11Event::Refresh).await;
        tokio::time::sleep(Duration::from_millis(20)).await;
    }

    assert_eq!(
        (frame.width, frame.height),
        (120, 80),
        "framebuffer size should follow the server's ServerInit"
    );

    let px = |x: u32, y: u32| {
        let i = ((y * frame.width + x) * 4) as usize;
        (frame.rgba[i], frame.rgba[i + 1], frame.rgba[i + 2])
    };

    // 8 colour bars, 15 px wide: red, green, blue, ...
    assert_eq!(px(0, 0), (255, 0, 0), "first bar must be red");
    assert_eq!(px(20, 0), (0, 255, 0), "second bar must be green");
    assert_eq!(px(30, 0), (0, 0, 255), "third bar must be blue");
    // Row 60 is the dark band — proves rows map to the right offset.
    assert_eq!(px(119, 60), (16, 16, 16), "dark band row must be addressed correctly");

    // Input round-trip.
    client
        .input(X11Event::KeyEvent(ClientKeyEvent { keycode: 65, down: true }))
        .await
        .expect("send key");
    client
        .input(X11Event::PointerEvent(ClientMouseEvent {
            position_x: 42,
            position_y: 24,
            bottons: 1,
        }))
        .await
        .expect("send pointer");
    tokio::time::sleep(Duration::from_millis(400)).await;

    let log = std::fs::read_to_string(LOG).unwrap_or_default();
    assert!(
        log.contains("KEY down=1 keycode=65"),
        "server did not receive the key event; log was:\n{log}"
    );
    assert!(
        log.contains("POINTER buttons=1 x=42 y=24"),
        "server did not receive the pointer event; log was:\n{log}"
    );

    let _ = client.close().await;
    let _ = server.kill();
    let _ = server.wait();
}
