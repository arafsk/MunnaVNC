//! Minimal RFB 3.8 server: capture a screen, encode Raw, accept input.
//!
//! Design notes:
//! - Capture sits behind the `Capture` trait so the protocol can be exercised
//!   without OS screen-recording permission (which macOS gates behind TCC).
//! - Auth supports None or VNC password (DES challenge/response, RFC 6143 §7.2.2).
//! - Input injection is skipped entirely when `view_only` is set.

use des::cipher::{generic_array::GenericArray, BlockEncrypt, KeyInit};
use des::Des;
use std::io;
use std::sync::atomic::{AtomicBool, AtomicU16, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};
use tokio::net::TcpListener;

pub const RFB_VERSION: &[u8; 12] = b"RFB 003.008\n";

/// Consecutive failed VNC auths before new connections are put on hold.
const MAX_AUTH_FAILURES: usize = 5;
/// How long new connections are delayed once the failure threshold is hit.
const AUTH_LOCKOUT: Duration = Duration::from_secs(30);

// ---------- capture ----------

pub trait Capture: Send + 'static {
    fn size(&mut self) -> Result<(u32, u32), String>;
    fn grab(&mut self) -> Result<(u32, u32, Vec<u8>), String>;
}

/// Deterministic colour bars — used by tests and as a fallback when the OS
/// denies screen capture.
pub struct TestPattern {
    pub tick: u32,
}

impl Default for TestPattern {
    fn default() -> Self {
        Self { tick: 0 }
    }
}

impl Capture for TestPattern {
    fn size(&mut self) -> Result<(u32, u32), String> {
        Ok((120, 80))
    }

    fn grab(&mut self) -> Result<(u32, u32, Vec<u8>), String> {
        const BARS: [(u8, u8, u8); 8] = [
            (255, 0, 0),
            (0, 255, 0),
            (0, 0, 255),
            (255, 255, 0),
            (255, 0, 255),
            (0, 255, 255),
            (255, 255, 255),
            (64, 64, 64),
        ];
        let (w, h) = (120usize, 80usize);
        let mut buf = vec![0u8; w * h * 4];
        let bar = w / BARS.len();
        for y in 0..h {
            for x in 0..w {
                let (r, g, b) = BARS[(x / bar).min(BARS.len() - 1)];
                let i = (y * w + x) * 4;
                buf[i..i + 4].copy_from_slice(&[r, g, b, 255]);
            }
        }
        self.tick = self.tick.wrapping_add(1);
        Ok((w as u32, h as u32, buf))
    }
}

/// Real screen capture. Requires screen-recording permission at runtime.
pub struct ScreenCapture;

impl Capture for ScreenCapture {
    fn size(&mut self) -> Result<(u32, u32), String> {
        let monitors = xcap::Monitor::all().map_err(|e| format!("list monitors: {e}"))?;
        let m = monitors.first().ok_or("no monitors found")?;
        Ok((
            m.width().map_err(|e| e.to_string())?,
            m.height().map_err(|e| e.to_string())?,
        ))
    }

    fn grab(&mut self) -> Result<(u32, u32, Vec<u8>), String> {
        let monitors = xcap::Monitor::all().map_err(|e| format!("list monitors: {e}"))?;
        let m = monitors.first().ok_or("no monitors found")?;
        let img = m
            .capture_image()
            .map_err(|e| format!("capture (screen-recording permission?): {e}"))?;
        let (w, h) = img.dimensions();
        Ok((w, h, img.into_raw()))
    }
}

// ---------- auth ----------

/// VNC authentication: DES-encrypt the challenge with the password as key,
/// using bit-reversed password bytes (an RFB quirk).
pub fn auth_response(password: &str, challenge: &[u8; 16]) -> [u8; 16] {
    let mut key = [0u8; 8];
    for (i, b) in password.as_bytes().iter().take(8).enumerate() {
        key[i] = b.reverse_bits();
    }
    let cipher = Des::new_from_slice(&key).expect("DES key");
    let mut out = [0u8; 16];
    for block in 0..2 {
        let mut b = GenericArray::clone_from_slice(&challenge[block * 8..block * 8 + 8]);
        cipher.encrypt_block(&mut b);
        out[block * 8..block * 8 + 8].copy_from_slice(&b);
    }
    out
}

// ---------- input ----------

fn keysym_to_key(keysym: u32) -> Option<enigo::Key> {
    use enigo::Key;
    Some(match keysym {
        0xff08 => Key::Backspace,
        0xff09 => Key::Tab,
        0xff0d => Key::Return,
        0xff1b => Key::Escape,
        0xffff => Key::Delete,
        0xff50 => Key::Home,
        0xff57 => Key::End,
        0xff55 => Key::PageUp,
        0xff56 => Key::PageDown,
        0xff51 => Key::LeftArrow,
        0xff52 => Key::UpArrow,
        0xff53 => Key::RightArrow,
        0xff54 => Key::DownArrow,
        0xffe1 | 0xffe2 => Key::Shift,
        0xffe3 | 0xffe4 => Key::Control,
        0xffe9 | 0xffea => Key::Alt,
        0xffeb | 0xffec => Key::Meta,
        0xffe5 => Key::CapsLock,
        k @ 0x20..=0x7e => Key::Unicode(char::from_u32(k)?),
        _ => return None,
    })
}

fn inject_pointer(x: u16, y: u16, mask: u8) {
    use enigo::{Button, Coordinate, Direction, Mouse};
    let Ok(mut e) = enigo::Enigo::new(&enigo::Settings::default()) else {
        return;
    };
    let _ = e.move_mouse(x as i32, y as i32, Coordinate::Abs);
    for (bit, btn) in [(1u8, Button::Left), (2, Button::Middle), (4, Button::Right)] {
        let pressed = mask & bit != 0;
        let _ = e.button(btn, if pressed { Direction::Press } else { Direction::Release });
    }
}

fn inject_key(keysym: u32, down: bool) {
    use enigo::{Direction, Keyboard};
    let Some(key) = keysym_to_key(keysym) else {
        return;
    };
    let Ok(mut e) = enigo::Enigo::new(&enigo::Settings::default()) else {
        return;
    };
    let _ = e.key(
        key,
        if down { Direction::Press } else { Direction::Release },
    );
}

// ---------- server ----------

#[derive(Clone)]
pub struct ServerOptions {
    pub name: String,
    pub password: Option<String>,
    pub view_only: bool,
}

#[derive(Default)]
pub struct ServerState {
    pub running: AtomicBool,
    pub clients: AtomicUsize,
    pub port: AtomicU16,
    pub last_error: Mutex<Option<String>>,
    pub failed_auths: AtomicUsize,
    pub locked_until: Mutex<Option<Instant>>,
    /// How the machine is reachable: `tcp` or `relay`.
    pub mode: Mutex<String>,
    /// The relay channel currently on offer.
    pub relay_channel: Mutex<Option<String>>,
}

impl ServerState {
    pub fn fail(&self, msg: impl Into<String>) {
        *self.last_error.lock().unwrap_or_else(|e| e.into_inner()) = Some(msg.into());
    }

    /// Record a failed VNC auth. Returns true when this failure trips the
    /// lockout (i.e. new connections should now be held off).
    pub fn record_auth_failure(&self) -> bool {
        let n = self.failed_auths.fetch_add(1, Ordering::Relaxed) + 1;
        if n >= MAX_AUTH_FAILURES {
            let until = Instant::now() + AUTH_LOCKOUT;
            *self.locked_until.lock().unwrap_or_else(|e| e.into_inner()) = Some(until);
            self.failed_auths.store(0, Ordering::Relaxed);
            true
        } else {
            false
        }
    }

    /// Clear the failure counter and any active lockout after a successful auth.
    pub fn clear_auth(&self) {
        self.failed_auths.store(0, Ordering::Relaxed);
        *self.locked_until.lock().unwrap_or_else(|e| e.into_inner()) = None;
    }

    /// Remaining lockout time, if any. Zero when no lockout is active.
    pub fn auth_lockout_remaining(&self) -> Duration {
        let guard = self.locked_until.lock().unwrap_or_else(|e| e.into_inner());
        match *guard {
            Some(until) => {
                let now = Instant::now();
                if now < until {
                    until.duration_since(now)
                } else {
                    Duration::ZERO
                }
            }
            None => Duration::ZERO,
        }
    }
}

/// Read exactly `n` bytes.
///
/// Generic over the stream so the same server code runs over a TCP socket and
/// over a relay channel: the protocol must not know how the bytes arrive.
async fn read_exact<S: AsyncRead + Unpin>(s: &mut S, n: usize) -> io::Result<Vec<u8>> {
    let mut buf = vec![0u8; n];
    s.read_exact(&mut buf).await?;
    Ok(buf)
}

fn pixel_format_bytes() -> [u8; 16] {
    // bpp, depth, big-endian, true-colour, maxes, shifts, pad
    let mut pf = [0u8; 16];
    pf[0] = 32;
    pf[1] = 24;
    pf[2] = 0;
    pf[3] = 1;
    pf[4..6].copy_from_slice(&255u16.to_be_bytes());
    pf[6..8].copy_from_slice(&255u16.to_be_bytes());
    pf[8..10].copy_from_slice(&255u16.to_be_bytes());
    pf[10] = 0; // red shift
    pf[11] = 8; // green
    pf[12] = 16; // blue
    pf
}

/// Handshake. Returns the client's shared flag, or None if it refused.
async fn handshake<S: AsyncRead + AsyncWrite + Unpin>(
    stream: &mut S,
    opts: &ServerOptions,
    state: &Arc<ServerState>,
    (w, h): (u32, u32),
) -> Result<Option<bool>, String> {
    stream.write_all(RFB_VERSION).await.map_err(|e| e.to_string())?;
    let client_version = read_exact(stream, 12).await.map_err(|e| e.to_string())?;
    let v = String::from_utf8_lossy(&client_version).trim().to_string();
    if !v.starts_with("RFB ") {
        return Err(format!("bad client version: {v:?}"));
    }

    let use_auth = opts.password.as_deref().map(|p| !p.is_empty()).unwrap_or(false);
    // Advertise exactly the type we will accept: 2 = VNC auth, 1 = none.
    let security_type: u8 = if use_auth { 2 } else { 1 };
    stream
        .write_all(&[1, security_type])
        .await
        .map_err(|e| e.to_string())?;
    let choice = read_exact(stream, 1).await.map_err(|e| e.to_string())?[0];

    match choice {
        1 => {
            stream
                .write_all(&0u32.to_be_bytes())
                .await
                .map_err(|e| e.to_string())?;
        }
        2 => {
            let password = opts.password.clone().unwrap_or_default();
            let mut challenge = [0u8; 16];
            getrandom::getrandom(&mut challenge)
                .map_err(|e| format!("challenge rng: {e}"))?;
            stream
                .write_all(&challenge)
                .await
                .map_err(|e| e.to_string())?;
            let response = read_exact(stream, 16).await.map_err(|e| e.to_string())?;
            let expected = auth_response(&password, &challenge);
            if response != expected {
                state.record_auth_failure();
                stream.write_all(&1u32.to_be_bytes()).await.ok();
                // RFB 3.8 appends a reason string
                let reason = b"Authentication failed";
                stream.write_all(&(reason.len() as u32).to_be_bytes()).await.ok();
                stream.write_all(reason).await.ok();
                return Err("client failed VNC authentication".into());
            }
            state.clear_auth();
            stream
                .write_all(&0u32.to_be_bytes())
                .await
                .map_err(|e| e.to_string())?;
        }
        0 => {
            let reason = b"No security types supported";
            stream.write_all(&[0u8]).await.ok();
            stream.write_all(&(reason.len() as u32).to_be_bytes()).await.ok();
            stream.write_all(reason).await.ok();
            return Err("client rejected security types".into());
        }
        other => return Err(format!("unsupported security type {other}")),
    }

    let shared = read_exact(stream, 1).await.map_err(|e| e.to_string())?[0] != 0;

    let mut init = Vec::new();
    init.extend_from_slice(&(w as u16).to_be_bytes());
    init.extend_from_slice(&(h as u16).to_be_bytes());
    init.extend_from_slice(&pixel_format_bytes());
    let name = opts.name.as_bytes();
    init.extend_from_slice(&(name.len() as u32).to_be_bytes());
    init.extend_from_slice(name);
    stream.write_all(&init).await.map_err(|e| e.to_string())?;

    Ok(Some(shared))
}

async fn send_frame<S: AsyncWrite + Unpin>(
    stream: &mut S,
    w: u32,
    h: u32,
    rgba: &[u8],
) -> io::Result<()> {
    let mut msg = Vec::with_capacity(16 + rgba.len());
    msg.push(0); // FramebufferUpdate
    msg.push(0); // padding
    msg.extend_from_slice(&1u16.to_be_bytes()); // one rect
    msg.extend_from_slice(&0u16.to_be_bytes()); // x
    msg.extend_from_slice(&0u16.to_be_bytes()); // y
    msg.extend_from_slice(&(w as u16).to_be_bytes());
    msg.extend_from_slice(&(h as u16).to_be_bytes());
    msg.extend_from_slice(&0i32.to_be_bytes()); // Raw encoding
    msg.extend_from_slice(rgba);
    stream.write_all(&msg).await
}

/// Serve one client over an already-established stream.
///
/// The stream is generic on purpose: a TCP connection and a relay channel are
/// the same protocol to this server, and the relay path reuses this code
/// unchanged rather than growing a second implementation of the RFB server.
pub async fn serve_client<S: AsyncRead + AsyncWrite + Unpin + Send + 'static>(
    mut stream: S,
    opts: ServerOptions,
    mut capture: Box<dyn Capture>,
    state: Arc<ServerState>,
) {
    let Ok((w, h)) = capture.size() else {
        state.fail("capture size failed");
        return;
    };

    // Hold off new connections while a lockout from repeated failed auths is
    // active, so a brute-force client can't keep the listener busy.
    let lockout = state.auth_lockout_remaining();
    if !lockout.is_zero() {
        tokio::time::sleep(lockout).await;
    }

    match handshake(&mut stream, &opts, &state, (w, h)).await {
        Ok(_) => {}
        Err(e) => {
            state.fail(format!("handshake: {e}"));
            return;
        }
    }

    state.clients.fetch_add(1, Ordering::Relaxed);
    let result = client_loop(&mut stream, &opts, &mut *capture, state.clone()).await;
    state.clients.fetch_sub(1, Ordering::Relaxed);
    if let Err(e) = result {
        state.fail(format!("client: {e}"));
    }
    let _ = stream.shutdown().await;
}

async fn client_loop<S: AsyncRead + AsyncWrite + Unpin>(
    stream: &mut S,
    opts: &ServerOptions,
    capture: &mut dyn Capture,
    state: Arc<ServerState>,
) -> Result<(), String> {
    loop {
        let msg = read_exact(stream, 1).await.map_err(|e| e.to_string())?[0];
        match msg {
            0 => {
                read_exact(stream, 19).await.map_err(|e| e.to_string())?;
            }
            2 => {
                let rest = read_exact(stream, 3).await.map_err(|e| e.to_string())?;
                let n = u16::from_be_bytes([rest[1], rest[2]]) as usize;
                read_exact(stream, n * 4).await.map_err(|e| e.to_string())?;
            }
            3 => {
                read_exact(stream, 9).await.map_err(|e| e.to_string())?;
                let (w, h, rgba) = capture.grab().map_err(|e| e)?;
                send_frame(stream, w, h, &rgba)
                    .await
                    .map_err(|e| format!("send frame: {e}"))?;
            }
            4 => {
                let data = read_exact(stream, 7).await.map_err(|e| e.to_string())?;
                if !opts.view_only {
                    let down = data[0] != 0;
                    let keysym = u32::from_be_bytes([data[3], data[4], data[5], data[6]]);
                    inject_key(keysym, down);
                }
            }
            5 => {
                let data = read_exact(stream, 5).await.map_err(|e| e.to_string())?;
                if !opts.view_only {
                    let mask = data[0];
                    let x = u16::from_be_bytes([data[1], data[2]]);
                    let y = u16::from_be_bytes([data[3], data[4]]);
                    inject_pointer(x, y, mask);
                }
            }
            6 => {
                let head = read_exact(stream, 7).await.map_err(|e| e.to_string())?;
                let len = u32::from_be_bytes([head[3], head[4], head[5], head[6]]) as usize;
                read_exact(stream, len).await.map_err(|e| e.to_string())?;
            }
            other => return Err(format!("unsupported client message {other}")),
        }
        if !state.running.load(Ordering::Relaxed) {
            return Ok(());
        }
    }
}

/// Accept loop. Runs until `state.running` is cleared.
pub async fn serve(
    listener: TcpListener,
    opts: ServerOptions,
    state: Arc<ServerState>,
    capture_factory: Arc<dyn Fn() -> Box<dyn Capture> + Send + Sync>,
) {
    state.running.store(true, Ordering::Relaxed);
    if let Ok(addr) = listener.local_addr() {
        state.port.store(addr.port(), Ordering::Relaxed);
    }

    loop {
        if !state.running.load(Ordering::Relaxed) {
            break;
        }
        match tokio::time::timeout(Duration::from_millis(500), listener.accept()).await {
            Ok(Ok((stream, _peer))) => {
                let _ = stream.set_nodelay(true);
                let opts = opts.clone();
                let cap = capture_factory();
                let st = state.clone();
                tokio::spawn(async move { serve_client(stream, opts, cap, st).await });
            }
            Ok(Err(e)) => {
                state.fail(format!("accept: {e}"));
                break;
            }
            Err(_) => continue, // timeout tick, re-check running
        }
    }
    state.running.store(false, Ordering::Relaxed);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn auth_response_is_deterministic_and_key_sensitive() {
        let challenge = [7u8; 16];
        let a = auth_response("secret", &challenge);
        assert_eq!(a, auth_response("secret", &challenge));
        assert_ne!(a, auth_response("secreu", &challenge));
        assert_ne!(a, auth_response("", &challenge));
    }

    #[test]
    fn test_pattern_has_expected_bars() {
        let mut cap = TestPattern::default();
        let (w, h, px) = cap.grab().unwrap();
        assert_eq!((w, h), (120, 80));
        let at = |x: usize, y: usize| {
            let i = (y * 120 + x) * 4;
            (px[i], px[i + 1], px[i + 2])
        };
        assert_eq!(at(0, 0), (255, 0, 0));
        assert_eq!(at(15, 0), (0, 255, 0));
        assert_eq!(at(30, 0), (0, 0, 255));
    }

    #[test]
    fn auth_lockout_trips_then_clears() {
        let state = ServerState::default();
        for _ in 0..MAX_AUTH_FAILURES - 1 {
            assert!(!state.record_auth_failure(), "lockout before threshold");
        }
        assert!(state.record_auth_failure(), "threshold should trip lockout");
        assert!(!state.auth_lockout_remaining().is_zero(), "lockout should be active");

        state.clear_auth();
        assert!(state.auth_lockout_remaining().is_zero(), "success should clear lockout");
        assert!(!state.record_auth_failure(), "counter should restart after clear");
    }
}
