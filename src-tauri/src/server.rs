//! Tauri commands for the inbound (server) role.

use crate::cloud::CloudState;
use crate::control::{self, ChatMessage, ControlInbox};
use crate::rfb_server::{self, Capture, ScreenCapture, ServerOptions, ServerState, TestPattern};
use serde::Serialize;
use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex};
use tauri::{Manager, State};

#[derive(Default)]
pub struct ServerCtl {
    pub state: Arc<ServerState>,
    pub inbox: Arc<ControlInbox>,
    pub task: Mutex<Option<tauri::async_runtime::JoinHandle<()>>>,
}

#[derive(Serialize, Clone)]
#[serde(rename_all = "camelCase")]
pub struct ServerStatus {
    pub running: bool,
    pub port: u16,
    pub clients: usize,
    pub last_error: Option<String>,
    /// How the machine is reachable: `tcp` (a local listener) or `relay`
    /// (both ends dial out to the relay).
    pub mode: String,
    /// The relay channel currently on offer, when sharing over the relay.
    pub relay_channel: Option<String>,
}

/// Whether an error is just a closed connection rather than a real fault.
///
/// A relay offer that nobody joined expires, and a viewer leaving looks the
/// same. Neither is worth showing as the server's last error.
fn is_disconnect(message: &str) -> bool {
    message.contains("early eof")
        || message.contains("Connection reset")
        || message.contains("failed to fill whole buffer")
        || message.contains("connection closed")
        || message.contains("the relay closed the channel")
}

fn status_of(state: &ServerState) -> ServerStatus {    ServerStatus {
        running: state.running.load(Ordering::Relaxed),
        port: state.port.load(Ordering::Relaxed),
        clients: state.clients.load(Ordering::Relaxed),
        last_error: state
            .last_error
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .clone(),
        mode: state.mode.lock().unwrap_or_else(|e| e.into_inner()).clone(),
        relay_channel: state
            .relay_channel
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .clone(),
    }
}

#[tauri::command]
pub async fn server_start(
    app: tauri::AppHandle,
    ctl: State<'_, ServerCtl>,
    port: u16,
    password: Option<String>,
    view_only: bool,
    test_pattern: bool,
) -> Result<ServerStatus, String> {
    // Atomic claim: two concurrent invocations (React StrictMode double-effect)
    // must not both bind. Compare-exchange closes the window; the loser returns
    // the current status instead of a confusing "address in use" error.
    if ctl
        .state
        .running
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return Ok(status_of(&ctl.state));
    }
    // Loopback only: this is an unauthenticated-by-default listener until a
    // password is set, so never expose it to the LAN implicitly.
    let listener = match tokio::net::TcpListener::bind(("127.0.0.1", port)).await {
        Ok(l) => l,
        Err(e) => {
            ctl.state.running.store(false, Ordering::SeqCst);
            return Err(format!("Cannot bind 127.0.0.1:{port}: {e}"));
        }
    };
    let bound = listener
        .local_addr()
        .map_err(|e| e.to_string())?
        .port();

    *ctl.state.last_error.lock().unwrap_or_else(|e| e.into_inner()) = None;
    *ctl.state.mode.lock().unwrap_or_else(|e| e.into_inner()) = "tcp".into();
    *ctl.state.relay_channel.lock().unwrap_or_else(|e| e.into_inner()) = None;
    let opts = ServerOptions {
        name: "MunnaVNC".into(),
        password,
        view_only,
    };
    let factory: Arc<dyn Fn() -> Box<dyn Capture> + Send + Sync> = if test_pattern {
        Arc::new(|| Box::new(TestPattern::default()) as Box<dyn Capture>)
    } else {
        Arc::new(|| Box::new(ScreenCapture) as Box<dyn Capture>)
    };

    let state = ctl.state.clone();
    let st = state.clone();
    let handle = tauri::async_runtime::spawn(async move {
        rfb_server::serve(listener, opts, st, factory).await;
    });
    *ctl.task.lock().unwrap_or_else(|e| e.into_inner()) = Some(handle);

    // Chat / file-transfer channel lives on port + 1. Optional: if the port is
    // taken the RFB session still works, it just has no side channel.
    let downloads = app
        .path()
        .download_dir()
        .unwrap_or_else(|_| std::env::temp_dir())
        .join("MunnaVNC");
    if let Err(e) = control::serve_control_forever(
        bound.saturating_add(1),
        ctl.inbox.clone(),
        downloads,
        {
            let st = ctl.state.clone();
            move || st.running.load(Ordering::Relaxed)
        },
    )
    .await
    {
        ctl.state.fail(format!("control channel unavailable: {e}"));
    }

    let mut s = status_of(&state);
    s.port = bound;
    s.running = true;
    Ok(s)
}

#[tauri::command]
pub async fn server_stop(ctl: State<'_, ServerCtl>) -> Result<ServerStatus, String> {
    ctl.state.running.store(false, Ordering::Relaxed);
    let task = ctl.task.lock().unwrap_or_else(|e| e.into_inner()).take();
    if let Some(task) = task {
        let _ = tokio::time::timeout(std::time::Duration::from_secs(3), task).await;
    }
    *ctl.state.mode.lock().unwrap_or_else(|e| e.into_inner()) = "tcp".into();
    *ctl.state.relay_channel.lock().unwrap_or_else(|e| e.into_inner()) = None;
    Ok(status_of(&ctl.state))
}

/// Share this machine through the relay.
///
/// The machine mints its own half of a channel through the account backend and
/// dials out to the relay, so nobody has to open a port: the viewer dials out
/// too, and the relay pairs them. The device entry in the registry is then a
/// real reachable identity rather than a typed-in host:port.
///
/// The channel is good for one session: the relay drops it once the two
/// halves are paired, so the machine offers a fresh one for the next viewer.
#[tauri::command]
pub async fn server_start_relay(
    app: tauri::AppHandle,
    ctl: State<'_, ServerCtl>,
    device_id: String,
    password: Option<String>,
    view_only: bool,
    test_pattern: bool,
) -> Result<ServerStatus, String> {
    // Same atomic claim as the TCP path: React StrictMode double-invokes
    // effects, and two binds must not race.
    if ctl
        .state
        .running
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return Ok(status_of(&ctl.state));
    }

    // Mint the first half up front, so a misconfigured backend or relay is
    // reported here rather than silently in the background.
    let ticket = match crate::cloud::device_ticket(&app, &app.state::<CloudState>(), &device_id)
        .await
    {
        Ok(t) => t,
        Err(e) => {
            ctl.state.running.store(false, Ordering::SeqCst);
            return Err(e);
        }
    };
    let relay_url = match crate::cloud::relay_url(&app) {
        Ok(u) => u,
        Err(e) => {
            ctl.state.running.store(false, Ordering::SeqCst);
            return Err(e);
        }
    };

    *ctl.state.last_error.lock().unwrap_or_else(|e| e.into_inner()) = None;
    *ctl.state.mode.lock().unwrap_or_else(|e| e.into_inner()) = "relay".into();
    // The first channel is on offer as soon as the machine is running.
    *ctl.state.relay_channel.lock().unwrap_or_else(|e| e.into_inner()) =
        Some(ticket.channel.clone());

    let opts = ServerOptions {
        name: "MunnaVNC".into(),
        password,
        view_only,
    };
    let factory: Arc<dyn Fn() -> Box<dyn Capture> + Send + Sync> = if test_pattern {
        Arc::new(|| Box::new(TestPattern::default()) as Box<dyn Capture>)
    } else {
        Arc::new(|| Box::new(ScreenCapture) as Box<dyn Capture>)
    };

    let state = ctl.state.clone();
    // Chat and file transfer land in the same place as they do over TCP.
    let downloads = app
        .path()
        .download_dir()
        .unwrap_or_else(|_| std::env::temp_dir())
        .join("MunnaVNC");
    let handle = tauri::async_runtime::spawn(serve_over_relay(
        app,
        state.clone(),
        device_id,
        relay_url,
        ticket,
        opts,
        factory,
        ctl.inbox.clone(),
        downloads,
    ));
    *ctl.task.lock().unwrap_or_else(|e| e.into_inner()) = Some(handle);

    let mut s = status_of(&ctl.state);
    s.running = true;
    Ok(s)
}

/// Keep offering a channel until the server is stopped.
///
/// Each session uses one channel, so a new one is minted for the next
/// viewer. The device half dials out and waits at the relay; the RFB
/// handshake simply blocks until somebody joins.
async fn serve_over_relay(
    app: tauri::AppHandle,
    state: Arc<ServerState>,
    device_id: String,
    relay_url: String,
    first: crate::cloud_client::RelaySession,
    opts: ServerOptions,
    factory: Arc<dyn Fn() -> Box<dyn Capture> + Send + Sync>,
    inbox: Arc<ControlInbox>,
    downloads: std::path::PathBuf,
) {
    state.running.store(true, Ordering::Relaxed);
    let mut session = first;
    loop {
        if !state.running.load(Ordering::Relaxed) {
            break;
        }

        *state.relay_channel.lock().unwrap_or_else(|e| e.into_inner()) =
            Some(session.channel.clone());

        let url = match crate::relay::channel_url(&relay_url, &session.channel, &session.ticket) {
            Ok(u) => u,
            Err(e) => {
                state.fail(format!("relay: {e}"));
                break;
            }
        };
        let stream = match crate::relay::RelayStream::connect(&url).await {
            Ok(s) => s,
            Err(e) => {
                state.fail(format!("relay: {e}"));
                break;
            }
        };

        // Chat and file transfer ride a channel of their own. The device half
        // dials out and waits at the relay, so the viewer can arrive later.
        if let Some(half) = session.control.as_ref() {
            let url = crate::relay::channel_url(&relay_url, &half.channel, &half.ticket).ok();
            match url {
                Some(url) => match crate::relay::RelayStream::connect(&url).await {
                    Ok(stream) => {
                        let inbox = inbox.clone();
                        let downloads = downloads.clone();
                        tokio::spawn(async move {
                            control::serve_control(
                                stream,
                                inbox,
                                downloads,
                                "relay".to_string(),
                            )
                            .await;
                        });
                    }
                    Err(e) => state.fail(format!("relay control channel: {e}")),
                },
                None => {}
            }
        }

        // Serve the session over the paired channel. The handshake blocks
        // here until a viewer joins, which is exactly what should happen.
        let capture = factory();
        rfb_server::serve_client(stream, opts.clone(), capture, state.clone()).await;

        // An offer that nobody joined expires after a few minutes, and a
        // viewer leaving looks the same. Neither is a fault worth showing.
        {
            let mut last_error = state.last_error.lock().unwrap_or_else(|e| e.into_inner());
            if last_error.as_deref().is_some_and(is_disconnect) {
                *last_error = None;
            }
        }

        if !state.running.load(Ordering::Relaxed) {
            break;
        }

        // The channel is used up; offer the next one.
        session = match crate::cloud::device_ticket(&app, &app.state::<CloudState>(), &device_id)
            .await
        {
            Ok(t) => t,
            Err(e) => {
                state.fail(format!("relay: {e}"));
                break;
            }
        };
    }
    *state.relay_channel.lock().unwrap_or_else(|e| e.into_inner()) = None;
    state.running.store(false, Ordering::Relaxed);
}

#[tauri::command]
pub fn server_status(ctl: State<'_, ServerCtl>) -> ServerStatus {
    status_of(&ctl.state)
}

#[tauri::command]
pub fn chat_history(ctl: State<'_, ServerCtl>) -> Vec<ChatMessage> {
    ctl.inbox
        .chat
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone()
}

#[tauri::command]
pub fn server_downloads(ctl: State<'_, ServerCtl>) -> Vec<String> {
    ctl.inbox
        .downloads
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .iter()
        .map(|p| p.display().to_string())
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_closed_connection_is_not_a_fault() {
        // An offer nobody joined expires, and a viewer leaving looks the
        // same. Neither belongs in "last error".
        assert!(is_disconnect("handshake: early eof"));
        assert!(is_disconnect("handshake: Connection reset by peer"));
        assert!(is_disconnect("handshake: failed to fill whole buffer"));
        assert!(is_disconnect("client: the relay closed the channel"));
    }

    #[test]
    fn a_real_fault_stays_a_fault() {
        assert!(!is_disconnect("handshake: bad client version: \"nope\""));
        assert!(!is_disconnect("capture size failed"));
        assert!(!is_disconnect("client failed VNC authentication"));
    }
}
