//! MunnaVNC control channel: chat + file transfer alongside an RFB session.
//!
//! This is a **private extension**, not RFB. It runs on `rfb_port + 1` and only
//! interoperates between MunnaVNC peers — RealVNC/TigerVNC know nothing of it.
//!
//! Framing: `[u32 big-endian body length][body]`, where `body[0]` is the type:
//!   1 = JSON control message (`CtrlMsg`)
//!   2 = file chunk: `[u32 file_id][u64 offset][bytes...]`

use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{SystemTime, UNIX_EPOCH};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};
use tokio::net::TcpListener;

pub const TYPE_JSON: u8 = 1;
pub const TYPE_CHUNK: u8 = 2;
pub const CHUNK_SIZE: usize = 64 * 1024;
const MAX_FRAME: usize = 8 * 1024 * 1024;

#[derive(Serialize, Deserialize, Debug, Clone)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum CtrlMsg {
    Chat { from: String, text: String, ts: u64 },
    FileOffer { name: String, size: u64 },
    FileDone { name: String, bytes: u64 },
    Ack { note: String },
    Error { message: String },
}

#[derive(Serialize, Clone, Debug)]
#[serde(rename_all = "camelCase")]
pub struct ChatMessage {
    pub from: String,
    pub text: String,
    pub ts: u64,
    pub mine: bool,
}

pub fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

// ---------- framing ----------

/// The control stream: bytes in, bytes out.
///
/// It is a TCP socket today and a relay channel over the relay, so every
/// function that touches it is generic over the stream.
pub trait ControlStream: AsyncRead + AsyncWrite + Unpin + Send {}
impl<T: AsyncRead + AsyncWrite + Unpin + Send> ControlStream for T {}

/// The stream itself, boxed so one type covers both transports.
pub type ControlBox = Box<dyn ControlStream>;

pub async fn write_json<S: AsyncWrite + Unpin>(stream: &mut S, msg: &CtrlMsg) -> Result<(), String> {
    let body = serde_json::to_vec(msg).map_err(|e| e.to_string())?;
    let mut frame = Vec::with_capacity(body.len() + 5);
    frame.extend_from_slice(&((body.len() + 1) as u32).to_be_bytes());
    frame.push(TYPE_JSON);
    frame.extend_from_slice(&body);
    stream.write_all(&frame).await.map_err(|e| e.to_string())
}

pub async fn write_chunk<S: AsyncWrite + Unpin>(
    stream: &mut S,
    file_id: u32,
    offset: u64,
    data: &[u8],
) -> Result<(), String> {
    let mut frame = Vec::with_capacity(data.len() + 13);
    frame.extend_from_slice(&((data.len() + 13) as u32).to_be_bytes());
    frame.push(TYPE_CHUNK);
    frame.extend_from_slice(&file_id.to_be_bytes());
    frame.extend_from_slice(&offset.to_be_bytes());
    frame.extend_from_slice(data);
    stream.write_all(&frame).await.map_err(|e| e.to_string())
}

pub enum Incoming {
    Json(CtrlMsg),
    Chunk { file_id: u32, offset: u64, data: Vec<u8> },
}

pub async fn read_frame<S: AsyncRead + Unpin>(stream: &mut S) -> Result<Incoming, String> {
    let mut len_buf = [0u8; 4];
    stream
        .read_exact(&mut len_buf)
        .await
        .map_err(|e| format!("read length: {e}"))?;
    let len = u32::from_be_bytes(len_buf) as usize;
    if len == 0 || len > MAX_FRAME {
        return Err(format!("frame length {len} out of range"));
    }
    let mut body = vec![0u8; len];
    stream
        .read_exact(&mut body)
        .await
        .map_err(|e| format!("read body: {e}"))?;

    match body[0] {
        TYPE_JSON => {
            let msg: CtrlMsg =
                serde_json::from_slice(&body[1..]).map_err(|e| format!("bad json: {e}"))?;
            Ok(Incoming::Json(msg))
        }
        TYPE_CHUNK => {
            if body.len() < 13 {
                return Err("short chunk".into());
            }
            let file_id = u32::from_be_bytes([body[1], body[2], body[3], body[4]]);
            let offset = u64::from_be_bytes([
                body[5], body[6], body[7], body[8], body[9], body[10], body[11], body[12],
            ]);
            Ok(Incoming::Chunk {
                file_id,
                offset,
                data: body[13..].to_vec(),
            })
        }
        other => Err(format!("unknown frame type {other}")),
    }
}

// ---------- receiving side ----------

/// Shared state for the side that accepts files and chat.
#[derive(Default)]
pub struct ControlInbox {
    pub chat: Mutex<Vec<ChatMessage>>,
    pub downloads: Mutex<Vec<PathBuf>>,
    pub error: Mutex<Option<String>>,
}

impl ControlInbox {
    fn push_chat(&self, msg: ChatMessage) {
        self.chat
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .push(msg);
    }

    fn fail(&self, e: impl Into<String>) {
        *self.error.lock().unwrap_or_else(|e| e.into_inner()) = Some(e.into());
    }
}

/// Serve one control connection: chat in, files written to `dir`.
pub async fn serve_control<S: AsyncRead + AsyncWrite + Unpin>(
    mut stream: S,
    inbox: Arc<ControlInbox>,
    downloads_dir: PathBuf,
    peer: String,
) {
    let mut open: HashMap<u32, (PathBuf, std::fs::File, u64)> = HashMap::new();
    let mut next_id: u32 = 1;

    loop {
        match read_frame(&mut stream).await {
            Ok(Incoming::Json(CtrlMsg::Chat { text, ts, .. })) => {
                inbox.push_chat(ChatMessage {
                    from: peer.clone(),
                    text,
                    ts,
                    mine: false,
                });
            }
            Ok(Incoming::Json(CtrlMsg::FileOffer { name, .. })) => {
                // Never trust a client-supplied path: keep only the file name.
                let safe = name
                    .rsplit(['/', '\\'])
                    .next()
                    .unwrap_or("received.bin")
                    .replace("..", "_");
                let dir = downloads_dir.clone();
                if std::fs::create_dir_all(&dir).is_err() {
                    inbox.fail(format!("cannot create {}", dir.display()));
                    continue;
                }
                let path = dir.join(&safe);
                match std::fs::File::create(&path) {
                    Ok(f) => {
                        open.insert(next_id, (path, f, 0));
                        let ack = CtrlMsg::Ack {
                            note: format!("accepting {safe}"),
                        };
                        if let Err(e) = write_json(&mut stream, &ack).await {
                            inbox.fail(e);
                        }
                        next_id += 1;
                    }
                    Err(e) => inbox.fail(format!("create {}: {e}", path.display())),
                }
            }
            Ok(Incoming::Chunk {
                file_id,
                offset,
                data,
            }) => {
                use std::io::{Seek, SeekFrom, Write};
                if let Some((_, file, written)) = open.get_mut(&file_id) {
                    if file.seek(SeekFrom::Start(offset)).is_ok()
                        && file.write_all(&data).is_ok()
                    {
                        *written += data.len() as u64;
                    }
                }
            }
            Ok(Incoming::Json(CtrlMsg::FileDone { name, bytes })) => {
                if let Some(id) = open.keys().copied().max() {
                    if let Some((path, _, _)) = open.remove(&id) {
                        inbox
                            .downloads
                            .lock()
                            .unwrap_or_else(|e| e.into_inner())
                            .push(path);
                    }
                }
                let ack = CtrlMsg::Ack {
                    note: format!("received {name} ({bytes} bytes)"),
                };
                if let Err(e) = write_json(&mut stream, &ack).await {
                    inbox.fail(e);
                }
            }
            Ok(_) => {}
            Err(e) => {
                if !e.contains("early eof") && !e.contains("Connection reset") {
                    inbox.fail(format!("control channel: {e}"));
                }
                break;
            }
        }
    }
}

/// Accept loop for control connections, bound to `rfb_port + 1`.
pub async fn serve_control_forever<F>(
    port: u16,
    inbox: Arc<ControlInbox>,
    downloads_dir: PathBuf,
    is_running: F,
) -> Result<u16, String>
where
    F: Fn() -> bool + Send + Sync + 'static,
{
    let listener = TcpListener::bind(("127.0.0.1", port))
        .await
        .map_err(|e| format!("bind control 127.0.0.1:{port}: {e}"))?;
    let bound = listener.local_addr().map_err(|e| e.to_string())?.port();

    tokio::spawn(async move {
        loop {
            if !is_running() {
                break;
            }
            match tokio::time::timeout(std::time::Duration::from_millis(500), listener.accept())
                .await
            {
                Ok(Ok((stream, peer))) => {
                    let inbox = inbox.clone();
                    let dir = downloads_dir.clone();
                    tokio::spawn(async move {
                        serve_control(stream, inbox, dir, peer.ip().to_string()).await
                    });
                }
                Ok(Err(_)) => break,
                Err(_) => continue,
            }
        }
    });

    Ok(bound)
}

// ---------- sending side ----------

pub struct ControlClient {
    /// The control stream: a TCP socket, or a relay channel.
    pub stream: ControlBox,
}

impl ControlClient {
    pub async fn connect(host: &str, control_port: u16) -> Result<Self, String> {
        let stream = tokio::net::TcpStream::connect((host, control_port))
            .await
            .map_err(|e| format!("control connect {host}:{control_port}: {e}"))?;
        Ok(Self {
            stream: Box::new(stream),
        })
    }

    /// Use an already-open stream — a relay channel, for instance.
    pub fn from_stream(stream: ControlBox) -> Self {
        Self { stream }
    }

    pub async fn chat(&mut self, text: &str) -> Result<(), String> {
        write_json(
            &mut self.stream,
            &CtrlMsg::Chat {
                from: "me".into(),
                text: text.to_string(),
                ts: now_ms(),
            },
        )
        .await
    }

    /// Send a whole file, chunked. Offset-addressed so a resume path is possible.
    pub async fn send_file(&mut self, name: &str, data: &[u8]) -> Result<(), String> {
        write_json(
            &mut self.stream,
            &CtrlMsg::FileOffer {
                name: name.to_string(),
                size: data.len() as u64,
            },
        )
        .await?;
        let file_id = 1u32;
        let mut offset = 0usize;
        while offset < data.len() {
            let end = (offset + CHUNK_SIZE).min(data.len());
            write_chunk(&mut self.stream, file_id, offset as u64, &data[offset..end]).await?;
            offset = end;
        }
        write_json(
            &mut self.stream,
            &CtrlMsg::FileDone {
                name: name.to_string(),
                bytes: data.len() as u64,
            },
        )
        .await
    }
}
