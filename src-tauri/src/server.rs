//! Tauri commands for the inbound (server) role.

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
}

fn status_of(state: &ServerState) -> ServerStatus {
    ServerStatus {
        running: state.running.load(Ordering::Relaxed),
        port: state.port.load(Ordering::Relaxed),
        clients: state.clients.load(Ordering::Relaxed),
        last_error: state
            .last_error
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
    Ok(status_of(&ctl.state))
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
