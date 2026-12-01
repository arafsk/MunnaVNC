//! Tauri session layer: one task per connection, framebuffer shared with the UI.

use crate::rfb::Frame;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter, State};
use vnc::{PixelFormat, VncConnector, VncEncoding, X11Event};

pub struct Session {
    pub client: vnc::VncClient,
    pub frame: Arc<Mutex<Frame>>,
    pub alive: Arc<AtomicBool>,
    pub server_name: String,
    /// Our private chat/file channel (rfb_port + 1). Optional: plain VNC servers
    /// have nothing listening there.
    pub control: Arc<tokio::sync::Mutex<Option<crate::control::ControlClient>>>,
}

#[derive(Default)]
pub struct Sessions(pub Mutex<HashMap<String, Session>>);

#[derive(Serialize, Clone)]
#[serde(rename_all = "camelCase")]
pub struct VncStatus {
    pub connected: bool,
    pub width: u32,
    pub height: u32,
    pub version: u64,
    pub server_name: String,
}

#[derive(Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct InputEvent {
    /// "pointer" | "key" | "text"
    pub kind: String,
    pub x: Option<u16>,
    pub y: Option<u16>,
    pub buttons: Option<u8>,
    pub key: Option<u32>,
    pub down: Option<bool>,
    pub text: Option<String>,
}

fn lock_err<T>(e: std::sync::PoisonError<T>) -> String {
    format!("session state poisoned: {e}")
}

#[tauri::command]
pub async fn vnc_connect(
    app: AppHandle,
    sessions: State<'_, Sessions>,
    id: String,
    host: String,
    port: u16,
    password: Option<String>,
) -> Result<VncStatus, String> {
    let addr = format!("{host}:{port}");
    let tcp = tokio::time::timeout(
        Duration::from_secs(8),
        tokio::net::TcpStream::connect(&addr),
    )
    .await
    .map_err(|_| format!("Connecting to {addr} timed out after 8s"))?
    .map_err(|e| format!("Cannot reach {addr}: {e}"))?;

    let mut connector = VncConnector::new(tcp)
        .set_pixel_format(PixelFormat::rgba())
        .add_encoding(VncEncoding::Zrle)
        .add_encoding(VncEncoding::Trle)
        .add_encoding(VncEncoding::CopyRect)
        .add_encoding(VncEncoding::Raw)
        .add_encoding(VncEncoding::DesktopSizePseudo)
        .allow_shared(true);

    // Always install a callback: servers offering VNC authentication need one,
    // and an empty password is legitimate for servers with auth disabled.
    let pw = password.unwrap_or_default();
    connector = connector.set_auth_method(async move { Ok(pw) });

    let client = connector
        .build()
        .map_err(|e| format!("RFB handshake failed: {e}"))?
        .try_start()
        .await
        .map_err(|e| format!("RFB handshake failed: {e}"))?
        .finish()
        .map_err(|e| format!("RFB handshake failed: {e}"))?;

    let server_name = client.server_name().to_string();
    let frame = Arc::new(Mutex::new(Frame::new(1, 1)));
    let alive = Arc::new(AtomicBool::new(true));

    // Best effort: the control channel exists only between MunnaVNC peers.
    let control_client = crate::control::ControlClient::connect(&host, port.saturating_add(1))
        .await
        .ok();
    let control = Arc::new(tokio::sync::Mutex::new(control_client));

    sessions.0.lock().map_err(lock_err)?.insert(
        id.clone(),
        Session {
            client: client.clone(),
            frame: frame.clone(),
            alive: alive.clone(),
            server_name: server_name.clone(),
            control: control.clone(),
        },
    );

    // Reader loop: pump RFB events into the shared framebuffer.
    let loop_frame = frame.clone();
    let loop_alive = alive.clone();
    let loop_id = id.clone();
    let loop_app = app.clone();
    let loop_client = client.clone();

    tauri::async_runtime::spawn(async move {
        let mut last_refresh = Instant::now();
        loop {
            if !loop_alive.load(Ordering::Relaxed) {
                break;
            }
            match loop_client.poll_event().await {
                Ok(Some(event)) => {
                    if let vnc::VncEvent::Text(text) = &event {
                        let _ = loop_app.emit("vnc://clipboard", (&loop_id, text.clone()));
                        continue;
                    }
                    let changed = {
                        let mut f = loop_frame.lock().unwrap_or_else(|e| e.into_inner());
                        f.apply(&event)
                    };
                    if changed {
                        let (w, h) = {
                            let f = loop_frame.lock().unwrap_or_else(|e| e.into_inner());
                            (f.width, f.height)
                        };
                        let _ = loop_app.emit("vnc://frame-changed", (&loop_id, w, h));
                    }
                }
                Ok(None) => {}
                Err(e) => {
                    loop_alive.store(false, Ordering::Relaxed);
                    let _ = loop_app.emit("vnc://disconnected", (&loop_id, e.to_string()));
                    break;
                }
            }

            // Ask for an incremental update roughly 60x/second.
            if last_refresh.elapsed() >= Duration::from_millis(16) {
                if loop_client.input(X11Event::Refresh).await.is_err() {
                    continue;
                }
                last_refresh = Instant::now();
            } else {
                tokio::time::sleep(Duration::from_millis(4)).await;
            }
        }
    });

    let (width, height, version) = {
        let f = frame.lock().map_err(lock_err)?;
        (f.width, f.height, f.version)
    };

    Ok(VncStatus {
        connected: true,
        width,
        height,
        version,
        server_name,
    })
}

#[tauri::command]
pub fn vnc_status(sessions: State<'_, Sessions>, id: String) -> Result<VncStatus, String> {
    let guard = sessions.0.lock().map_err(lock_err)?;
    let session = guard.get(&id).ok_or_else(|| format!("no session {id}"))?;
    let f = session.frame.lock().map_err(lock_err)?;
    Ok(VncStatus {
        connected: session.alive.load(Ordering::Relaxed),
        width: f.width,
        height: f.height,
        version: f.version,
        server_name: session.server_name.clone(),
    })
}

/// Raw RGBA8 for the current framebuffer, delivered as a binary IPC response.
#[tauri::command]
pub fn vnc_frame(
    sessions: State<'_, Sessions>,
    id: String,
) -> Result<tauri::ipc::Response, String> {
    let guard = sessions.0.lock().map_err(lock_err)?;
    let session = guard.get(&id).ok_or_else(|| format!("no session {id}"))?;
    let f = session.frame.lock().map_err(lock_err)?;
    Ok(tauri::ipc::Response::new(f.rgba.clone()))
}

#[tauri::command]
pub async fn vnc_input(
    sessions: State<'_, Sessions>,
    id: String,
    event: InputEvent,
) -> Result<(), String> {
    let client = {
        let guard = sessions.0.lock().map_err(lock_err)?;
        let session = guard.get(&id).ok_or_else(|| format!("no session {id}"))?;
        session.client.clone()
    };

    let x11 = match event.kind.as_str() {
        "pointer" => X11Event::PointerEvent(vnc::ClientMouseEvent {
            position_x: event.x.unwrap_or(0),
            position_y: event.y.unwrap_or(0),
            bottons: event.buttons.unwrap_or(0),
        }),
        "key" => X11Event::KeyEvent(vnc::ClientKeyEvent {
            keycode: event.key.unwrap_or(0),
            down: event.down.unwrap_or(false),
        }),
        "text" => X11Event::CopyText(event.text.unwrap_or_default()),
        other => return Err(format!("unknown input kind: {other}")),
    };

    client.input(x11).await.map_err(|e| e.to_string())
}

/// Send a file by path. The path comes from the native dialog, so file bytes
/// never travel through JSON IPC.
#[tauri::command]
pub async fn file_send_path(
    sessions: State<'_, Sessions>,
    id: String,
    path: String,
) -> Result<String, String> {
    let ctrl = {
        let guard = sessions.0.lock().map_err(lock_err)?;
        guard
            .get(&id)
            .map(|s| s.control.clone())
            .ok_or_else(|| format!("no session {id}"))?
    };
    let bytes = tokio::fs::read(&path)
        .await
        .map_err(|e| format!("read {path}: {e}"))?;
    let name = std::path::Path::new(&path)
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_else(|| "file.bin".into());
    let total = bytes.len();

    let mut guard = ctrl.lock().await;
    match guard.as_mut() {
        Some(c) => {
            c.send_file(&name, &bytes).await?;
            Ok(format!("sent {name} ({total} bytes)"))
        }
        None => Err("No MunnaVNC control channel on this server".into()),
    }
}

#[tauri::command]
pub async fn chat_send(
    sessions: State<'_, Sessions>,
    id: String,
    text: String,
) -> Result<(), String> {
    let ctrl = {
        let guard = sessions.0.lock().map_err(lock_err)?;
        guard
            .get(&id)
            .map(|s| s.control.clone())
            .ok_or_else(|| format!("no session {id}"))?
    };
    let mut guard = ctrl.lock().await;
    match guard.as_mut() {
        Some(c) => c.chat(&text).await,
        None => Err(
            "No MunnaVNC control channel on this server. Chat and file transfer are our own \
             extension and need a MunnaVNC peer on port+1."
                .into(),
        ),
    }
}

#[tauri::command]
pub async fn file_send(
    sessions: State<'_, Sessions>,
    id: String,
    name: String,
    data: Vec<u8>,
) -> Result<(), String> {
    let ctrl = {
        let guard = sessions.0.lock().map_err(lock_err)?;
        guard
            .get(&id)
            .map(|s| s.control.clone())
            .ok_or_else(|| format!("no session {id}"))?
    };
    let mut guard = ctrl.lock().await;
    match guard.as_mut() {
        Some(c) => c.send_file(&name, &data).await,
        None => Err("No MunnaVNC control channel on this server".into()),
    }
}

#[tauri::command]
pub async fn vnc_disconnect(sessions: State<'_, Sessions>, id: String) -> Result<(), String> {
    let removed = sessions.0.lock().map_err(lock_err)?.remove(&id);
    if let Some(session) = removed {
        session.alive.store(false, Ordering::Relaxed);
        let _ = session.client.close().await;
    }
    Ok(())
}
