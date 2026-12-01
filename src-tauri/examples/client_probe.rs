//! Minimal client probe: connect, print the negotiated size and a pixel.
//! Usage: cargo run --example client_probe -- 5951

use std::time::{Duration, Instant};

use munnavnc_lib::rfb::Frame;
use vnc::{PixelFormat, VncConnector, X11Event};

#[tokio::main]
async fn main() {
    let port: u16 = std::env::args().nth(1).and_then(|p| p.parse().ok()).unwrap_or(5951);
    let tcp = match tokio::net::TcpStream::connect(("127.0.0.1", port)).await {
        Ok(t) => t,
        Err(e) => {
            println!("CONNECT_ERROR {e}");
            return;
        }
    };

    let client = VncConnector::new(tcp)
        .set_auth_method(async { Ok(String::new()) })
        .set_pixel_format(PixelFormat::rgba())
        .add_encoding(vnc::VncEncoding::Raw)
        .build()
        .and_then(|c| Ok(c))
        .expect("build")
        .try_start()
        .await
        .expect("handshake")
        .finish()
        .expect("finish");

    println!("HANDSHAKE_OK server={}", client.server_name());

    let mut frame = Frame::new(1, 1);
    let deadline = Instant::now() + Duration::from_secs(15);
    while Instant::now() < deadline {
        if let Ok(Some(ev)) = client.poll_event().await {
            frame.apply(&ev);
            if frame.width > 1 && frame.rgba.iter().any(|b| *b != 0) {
                break;
            }
        }
        let _ = client.input(X11Event::Refresh).await;
        tokio::time::sleep(Duration::from_millis(20)).await;
    }

    if frame.width <= 1 {
        println!("NO_FRAME");
        return;
    }
    let i = ((frame.height as usize / 2) * frame.width as usize + frame.width as usize / 2) * 4;
    println!(
        "FRAME {}x{} center=({},{},{}) version={}",
        frame.width, frame.height, frame.rgba[i], frame.rgba[i + 1], frame.rgba[i + 2], frame.version
    );
    let _ = client.close().await;
}
