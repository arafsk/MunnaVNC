//! Loopback test for the M3 control channel: chat + file transfer over real TCP.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use munnavnc_lib::control::{serve_control_forever, ControlClient, ControlInbox};

#[tokio::test]
async fn chat_and_file_round_trip() {
    let dir = std::env::temp_dir().join(format!("mvnc-ctl-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);

    let inbox = Arc::new(ControlInbox::default());
    let running = Arc::new(AtomicBool::new(true));
    let flag = running.clone();
    let port = serve_control_forever(0, inbox.clone(), dir.clone(), move || {
        flag.load(Ordering::Relaxed)
    })
    .await
    .expect("start control listener");

    let mut client = ControlClient::connect("127.0.0.1", port)
        .await
        .expect("connect control channel");

    client.chat("hello from the test").await.expect("send chat");

    // 100 KB proves multi-chunk, offset-addressed transfer.
    let payload: Vec<u8> = (0..100_000).map(|i| (i % 251) as u8).collect();
    client
        .send_file("payload.bin", &payload)
        .await
        .expect("send file");

    let deadline = Instant::now() + Duration::from_secs(10);
    let mut got_chat = false;
    let mut got_file = false;
    while Instant::now() < deadline {
        if !got_chat
            && inbox
                .chat
                .lock()
                .unwrap()
                .iter()
                .any(|m| m.text == "hello from the test")
        {
            got_chat = true;
        }
        if !got_file && dir.join("payload.bin").exists() {
            if let Ok(bytes) = std::fs::read(dir.join("payload.bin")) {
                if bytes.len() == payload.len() {
                    assert_eq!(bytes, payload, "file bytes must match exactly");
                    got_file = true;
                }
            }
        }
        if got_chat && got_file {
            break;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }

    assert!(got_chat, "chat message was not received");
    assert!(got_file, "file was not received in full");
    assert!(
        inbox.error.lock().unwrap().is_none(),
        "control channel reported: {:?}",
        inbox.error.lock().unwrap()
    );

    running.store(false, Ordering::Relaxed);
    let _ = std::fs::remove_dir_all(&dir);
}

#[tokio::test]
async fn filenames_cannot_escape_the_download_directory() {
    let dir = std::env::temp_dir().join(format!("mvnc-ctl-esc-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);

    let inbox = Arc::new(ControlInbox::default());
    let running = Arc::new(AtomicBool::new(true));
    let flag = running.clone();
    let port = serve_control_forever(0, inbox.clone(), dir.clone(), move || {
        flag.load(Ordering::Relaxed)
    })
    .await
    .expect("start control listener");

    let mut client = ControlClient::connect("127.0.0.1", port).await.unwrap();
    client
        .send_file("../../escape.bin", b"nope")
        .await
        .expect("send");

    tokio::time::sleep(Duration::from_millis(400)).await;

    // The receiver strips directories, so nothing may land outside the download dir.
    assert!(
        !std::env::temp_dir().join("escape.bin").exists(),
        "path traversal escaped the download directory"
    );
    assert!(
        dir.join("escape.bin").exists(),
        "file should be stored under its basename"
    );

    running.store(false, Ordering::Relaxed);
    let _ = std::fs::remove_dir_all(&dir);
}
