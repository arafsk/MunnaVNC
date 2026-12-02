//! Tauri session layer: one task per connection, framebuffer shared with the UI.

use crate::cloud::CloudState;
use crate::control::ControlClient;
use crate::rfb::Frame;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter, State};
use tokio::io::{AsyncRead, AsyncWrite};
use vnc::{PixelFormat, VncConnector, VncEncoding, X11Event};

/// Recorder writing to a buffered file.
type FileRecorder = crate::recording::Recorder<std::io::BufWriter<std::fs::File>>;

/// An in-progress recording: the file path plus the writer.
pub(crate) struct ActiveRecording {
    path: String,
    recorder: FileRecorder,
}

pub struct Session {
    pub client: vnc::VncClient,
    pub frame: Arc<Mutex<Frame>>,
    pub alive: Arc<AtomicBool>,
    pub server_name: String,
    /// Our private chat/file channel (rfb_port + 1). Optional: plain VNC servers
    /// have nothing listening there.
    pub control: Arc<tokio::sync::Mutex<Option<crate::control::ControlClient>>>,
    /// Active recording, if any. The reader task tees frames into it.
    pub recorder: Arc<Mutex<Option<ActiveRecording>>>,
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

/// The RFB handshake over an already-open stream.
///
/// The stream is generic on purpose: a TCP connection and a relay channel
/// are the same protocol to the engine, and the framebuffer plumbing does
/// not change at all between them.
async fn handshake_over<S>(stream: S, password: Option<String>) -> Result<vnc::VncClient, String>
where
    S: AsyncRead + AsyncWrite + Unpin + Send + Sync + 'static,
{
    let mut connector = VncConnector::new(stream)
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

    connector
        .build()
        .map_err(|e| format!("RFB handshake failed: {e}"))?
        .try_start()
        .await
        .map_err(|e| format!("RFB handshake failed: {e}"))?
        .finish()
        .map_err(|e| format!("RFB handshake failed: {e}"))
}

/// Put a connected client into the session registry and start pumping frames
/// into the shared framebuffer.
fn start_session(
    app: AppHandle,
    sessions: &Sessions,
    id: String,
    client: vnc::VncClient,
    control_client: Option<ControlClient>,
) -> Result<VncStatus, String> {
    let server_name = client.server_name().to_string();
    let frame = Arc::new(Mutex::new(Frame::new(1, 1)));
    let alive = Arc::new(AtomicBool::new(true));
    let control = Arc::new(tokio::sync::Mutex::new(control_client));
    let recorder: Arc<Mutex<Option<ActiveRecording>>> = Arc::new(Mutex::new(None));

    sessions.0.lock().map_err(lock_err)?.insert(
        id.clone(),
        Session {
            client: client.clone(),
            frame: frame.clone(),
            alive: alive.clone(),
            server_name: server_name.clone(),
            control: control.clone(),
            recorder: recorder.clone(),
        },
    );

    // Reader loop: pump RFB events into the shared framebuffer.
    let loop_frame = frame.clone();
    let loop_alive = alive.clone();
    let loop_id = id.clone();
    let loop_app = app.clone();
    let loop_client = client.clone();
    let loop_recorder = recorder.clone();

    tauri::async_runtime::spawn(async move {
        let mut last_refresh = Instant::now();
        let mut last_record = Instant::now() - Duration::from_secs(1);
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

                        // Recording: tee a throttled snapshot (~10 fps) to disk.
                        if last_record.elapsed() >= Duration::from_millis(100) {
                            last_record = Instant::now();
                            if let Ok(mut guard) = loop_recorder.lock() {
                                if let Some(active) = guard.as_mut() {
                                    let f =
                                        loop_frame.lock().unwrap_or_else(|e| e.into_inner());
                                    // A resize mid-recording (or a write error) stops
                                    // recording rather than producing a corrupt file.
                                    if active.recorder.add_frame(&f.rgba).is_err() {
                                        *guard = None;
                                    }
                                }
                            }
                        }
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

    let client = handshake_over(tcp, password).await?;

    // Best effort: the control channel exists only between MunnaVNC peers.
    let control_client = ControlClient::connect(&host, port.saturating_add(1))
        .await
        .ok();

    start_session(app, &sessions, id, client, control_client)
}

/// Open a session to a device through the relay.
///
/// Neither end needs an open port: both dial out to the relay and the relay
/// pairs them. The ticket is fetched in Rust, so the account token never
/// enters the webview.
#[tauri::command]
pub async fn vnc_connect_relay(
    app: AppHandle,
    sessions: State<'_, Sessions>,
    cloud: State<'_, CloudState>,
    id: String,
    device_id: String,
    password: Option<String>,
) -> Result<VncStatus, String> {
    let session = crate::cloud::viewer_ticket(&app, &cloud, &device_id).await?;
    let relay_url = crate::cloud::relay_url(&app)?;
    let url = crate::relay::channel_url(&relay_url, &session.channel, &session.ticket)?;

    let stream = tokio::time::timeout(
        Duration::from_secs(15),
        crate::relay::RelayStream::connect(&url),
    )
    .await
    .map_err(|_| format!("Connecting to the relay at {relay_url} timed out after 15s"))?
    .map_err(|e| e.to_string())?;

    // Chat and file transfer ride a channel of their own, so the screen path
    // carries nothing but the screen. Best effort: a session without chat is
    // still a session.
    let control_client = match session.control.as_ref() {
        Some(half) => {
            let url = crate::relay::channel_url(&relay_url, &half.channel, &half.ticket)?;
            match tokio::time::timeout(
                Duration::from_secs(15),
                crate::relay::RelayStream::connect(&url),
            )
            .await
            {
                Ok(Ok(stream)) => Some(ControlClient::from_stream(Box::new(stream))),
                Ok(Err(_)) | Err(_) => None,
            }
        }
        None => None,
    };

    let client = handshake_over(stream, password).await?;
    start_session(app, &sessions, id, client, control_client)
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

/// Start recording the current session to a new file under the app data dir.
/// Returns the path of the file being written.
#[tauri::command]
pub fn record_start(
    app: AppHandle,
    sessions: State<'_, Sessions>,
    id: String,
) -> Result<String, String> {
    let guard = sessions.0.lock().map_err(lock_err)?;
    let session = guard.get(&id).ok_or_else(|| format!("no session {id}"))?;

    // Refuse to overwrite an in-progress recording.
    {
        let rec = session.recorder.lock().map_err(lock_err)?;
        if rec.is_some() {
            return Err("recording already in progress for this session".into());
        }
    }

    let (w, h) = {
        let f = session.frame.lock().map_err(lock_err)?;
        (f.width, f.height)
    };

    let dir = crate::data_dir(&app).join("recordings");
    std::fs::create_dir_all(&dir).map_err(|e| format!("create recordings dir: {e}"))?;
    let millis = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    let path = dir.join(format!("recording-{millis}.mvncrec"));
    let file =
        std::fs::File::create(&path).map_err(|e| format!("create {}: {e}", path.display()))?;
    let recorder = crate::recording::Recorder::new(std::io::BufWriter::new(file), w, h)?;

    let path = path.display().to_string();
    *session.recorder.lock().map_err(lock_err)? = Some(ActiveRecording {
        path: path.clone(),
        recorder,
    });
    Ok(path)
}

/// Stop recording and return the path of the finished file.
#[tauri::command]
pub fn record_stop(sessions: State<'_, Sessions>, id: String) -> Result<String, String> {
    let guard = sessions.0.lock().map_err(lock_err)?;
    let session = guard.get(&id).ok_or_else(|| format!("no session {id}"))?;
    let active = session
        .recorder
        .lock()
        .map_err(lock_err)?
        .take()
        .ok_or_else(|| "no recording in progress for this session".to_string())?;
    active
        .recorder
        .finish()
        .map_err(|e| format!("finish recording: {e}"))?;
    Ok(active.path)
}

/// List finished recordings, newest first.
#[tauri::command]
pub fn recording_list(app: AppHandle) -> Result<Vec<String>, String> {
    let dir = crate::data_dir(&app).join("recordings");
    let mut entries = std::fs::read_dir(&dir)
        .map_err(|e| format!("read recordings dir {}: {e}", dir.display()))?
        .filter_map(|e| e.ok())
        .filter(|e| e.path().extension().and_then(|x| x.to_str()) == Some("mvncrec"))
        .map(|e| e.path().display().to_string())
        .collect::<Vec<_>>();
    entries.sort();
    entries.reverse();
    Ok(entries)
}

// ---------- replay ----------

/// Loaded recordings, keyed by path, ready for frame-by-frame replay.
#[derive(Default)]
pub struct RecordingStore(pub Mutex<HashMap<String, Arc<crate::recording::Recording>>>);

#[derive(Serialize, Clone)]
#[serde(rename_all = "camelCase")]
pub struct RecordingMeta {
    pub width: u32,
    pub height: u32,
    pub frame_count: u32,
    pub deltas_ms: Vec<u32>,
}

/// Load a recording for replay and return its metadata.
#[tauri::command]
pub fn recording_load(
    store: State<'_, RecordingStore>,
    path: String,
) -> Result<RecordingMeta, String> {
    let file = std::fs::File::open(&path).map_err(|e| format!("open {path}: {e}"))?;
    let recording =
        crate::recording::Recording::read(std::io::BufReader::new(file))?;
    let meta = RecordingMeta {
        width: recording.width,
        height: recording.height,
        frame_count: recording.frames.len() as u32,
        deltas_ms: recording.frames.iter().map(|f| f.delta_ms).collect(),
    };
    store
        .0
        .lock()
        .map_err(lock_err)?
        .insert(path, Arc::new(recording));
    Ok(meta)
}

/// Raw RGBA8 for one frame of a loaded recording (binary IPC response).
#[tauri::command]
pub fn recording_frame(
    store: State<'_, RecordingStore>,
    path: String,
    index: u32,
) -> Result<tauri::ipc::Response, String> {
    let guard = store.0.lock().map_err(lock_err)?;
    let recording = guard
        .get(&path)
        .ok_or_else(|| format!("recording {path} not loaded"))?;
    let frame = recording
        .frames
        .get(index as usize)
        .ok_or_else(|| format!("frame {index} out of range"))?;
    Ok(tauri::ipc::Response::new(frame.rgba.clone()))
}

/// Drop a loaded recording from memory.
#[tauri::command]
pub fn recording_unload(store: State<'_, RecordingStore>, path: String) -> Result<(), String> {
    store.0.lock().map_err(lock_err)?.remove(&path);
    Ok(())
}
