pub mod cloud;
pub mod cloud_client;
pub mod control;
pub mod recording;
pub mod relay;
pub mod rfb;
pub mod rfb_server;
mod server;
mod vnc;

use serde::{Deserialize, Serialize};
use std::fs;
use std::io;
use std::net::{SocketAddr, TcpStream, ToSocketAddrs};
use std::path::{Path, PathBuf};
use std::time::Duration;
use tauri::{AppHandle, Manager};

// ---------- model ----------

#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(rename_all = "camelCase")]
pub struct Device {
    pub id: String,
    pub name: String,
    pub host: String,
    pub port: u16,
    pub group: Option<String>,
    /// "online" | "offline" | "unknown"
    pub status: String,
    pub last_connected: Option<String>,
}

#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(rename_all = "camelCase")]
pub struct OutboundSettings {
    pub scaling: String,
    pub colour_level: String,
    pub view_only: bool,
    pub share_clipboard: bool,
}

impl Default for OutboundSettings {
    fn default() -> Self {
        Self {
            scaling: "fit".into(),
            colour_level: "full".into(),
            view_only: false,
            share_clipboard: true,
        }
    }
}

#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(rename_all = "camelCase")]
pub struct InboundSettings {
    pub enabled: bool,
    pub mode: String,
    pub allow_view_only: bool,
    pub require_approval: bool,
}

impl Default for InboundSettings {
    fn default() -> Self {
        Self {
            enabled: false,
            mode: "service".into(),
            allow_view_only: true,
            require_approval: true,
        }
    }
}

#[derive(Serialize, Deserialize, Clone, Debug, Default)]
#[serde(rename_all = "camelCase")]
pub struct Settings {
    pub outbound: OutboundSettings,
    pub inbound: InboundSettings,
}

#[derive(Serialize, Clone, Debug)]
#[serde(rename_all = "camelCase")]
pub struct AppInfo {
    pub name: String,
    pub version: String,
    pub platform: String,
    pub arch: String,
    pub engine: String,
}

// ---------- storage ----------

pub(crate) fn data_dir(app: &AppHandle) -> PathBuf {    let dir = app
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let _ = fs::create_dir_all(&dir);
    dir
}

pub(crate) fn read_json<T: for<'de> Deserialize<'de> + Default>(path: &Path) -> T {
    fs::read_to_string(path)
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or_default()
}

pub(crate) fn write_json<T: Serialize>(path: &Path, value: &T) -> Result<(), String> {
    let body = serde_json::to_string_pretty(value).map_err(|e| e.to_string())?;
    fs::write(path, body).map_err(|e| format!("write {}: {e}", path.display()))
}

fn devices_file(app: &AppHandle) -> PathBuf {
    data_dir(app).join("devices.json")
}

fn settings_file(app: &AppHandle) -> PathBuf {
    data_dir(app).join("settings.json")
}

// ---------- commands ----------

#[tauri::command]
fn app_info() -> AppInfo {
    AppInfo {
        name: "MunnaVNC".into(),
        version: env!("CARGO_PKG_VERSION").into(),
        platform: std::env::consts::OS.into(),
        arch: std::env::consts::ARCH.into(),
        engine: "rfb-core (RFB 3.8 viewer + server, MunnaVNC relay)".into(),
    }
}

#[tauri::command]
fn list_devices(app: AppHandle) -> Vec<Device> {
    read_json(&devices_file(&app))
}

#[tauri::command]
fn upsert_device(app: AppHandle, mut device: Device) -> Result<Vec<Device>, String> {
    let mut devices: Vec<Device> = read_json(&devices_file(&app));
    if device.name.trim().is_empty() {
        return Err("Device name is required".into());
    }
    if device.host.trim().is_empty() {
        return Err("Host is required".into());
    }
    if device.port == 0 {
        device.port = 5900;
    }
    match devices.iter_mut().find(|d| d.id == device.id) {
        Some(existing) => *existing = device,
        None => devices.push(device),
    }
    devices.sort_by(|a, b| a.name.to_lowercase().cmp(&b.name.to_lowercase()));
    write_json(&devices_file(&app), &devices)?;
    Ok(devices)
}

#[tauri::command]
fn delete_device(app: AppHandle, id: String) -> Result<Vec<Device>, String> {
    let mut devices: Vec<Device> = read_json(&devices_file(&app));
    devices.retain(|d| d.id != id);
    write_json(&devices_file(&app), &devices)?;
    Ok(devices)
}

/// Real TCP reachability probe — no simulated status.
#[tauri::command]
fn probe_device(app: AppHandle, id: String) -> Result<Device, String> {
    let mut devices: Vec<Device> = read_json(&devices_file(&app));
    let idx = devices
        .iter()
        .position(|d| d.id == id)
        .ok_or_else(|| format!("unknown device {id}"))?;

    let host = devices[idx].host.clone();
    let port = devices[idx].port;
    let status = match (host.as_str(), port).to_socket_addrs() {
        Ok(addrs) => {
            let mut reachable = false;
            for addr in addrs {
                let sock: SocketAddr = addr;
                if TcpStream::connect_timeout(&sock, Duration::from_millis(1500)).is_ok() {
                    reachable = true;
                    break;
                }
            }
            if reachable { "online" } else { "offline" }
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => "offline",
        Err(_) => "offline",
    };
    devices[idx].status = status.into();
    write_json(&devices_file(&app), &devices)?;
    Ok(devices[idx].clone())
}

#[tauri::command]
fn get_settings(app: AppHandle) -> Settings {
    read_json(&settings_file(&app))
}

#[tauri::command]
fn save_settings(app: AppHandle, settings: Settings) -> Result<Settings, String> {
    write_json(&settings_file(&app), &settings)?;
    Ok(settings)
}

/// Kept for API compatibility; the viewer uses `vnc_connect` directly.
#[tauri::command]
fn connect_device(_app: AppHandle, id: String) -> Result<String, String> {
    Err(format!(
        "Use vnc_connect for {id}: the viewer engine opens sessions with a host and port, \
         not by stored device id alone."
    ))
}

/// Dev hook: `MUNNAVNC_AUTOCONNECT=host:port` opens a session on launch.
/// Used to exercise the real webview↔Rust path headlessly.
#[tauri::command]
fn autoconnect_target() -> Option<String> {
    std::env::var("MUNNAVNC_AUTOCONNECT").ok().filter(|v| !v.trim().is_empty())
}

/// Dev hook: `MUNNAVNC_AUTOSERVE=<port>` starts the inbound listener on launch.
#[tauri::command]
fn autoserve_target() -> Option<u16> {
    std::env::var("MUNNAVNC_AUTOSERVE")
        .ok()
        .and_then(|v| v.trim().parse::<u16>().ok())
}

/// Dev hook: append a line to a log file so a headless run can be inspected.
#[tauri::command]
fn debug_log(message: String) -> Result<(), String> {
    use std::io::Write;
    let path = std::env::var("MUNNAVNC_DEBUG_LOG")
        .unwrap_or_else(|_| "/tmp/munnavnc-debug.log".to_string());
    let mut f = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&path)
        .map_err(|e| format!("open {path}: {e}"))?;
    writeln!(f, "{message}").map_err(|e| e.to_string())
}

// ---------- entry ----------

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_dialog::init())
        .manage(vnc::Sessions::default())
        .manage(vnc::RecordingStore::default())
        .manage(server::ServerCtl::default())
        .manage(cloud::CloudState::default())
        .invoke_handler(tauri::generate_handler![
            app_info,
            list_devices,
            upsert_device,
            delete_device,
            probe_device,
            get_settings,
            save_settings,
            connect_device,
            autoconnect_target,
            autoserve_target,
            debug_log,
            cloud::cloud_config,
            cloud::cloud_set_base_url,
            cloud::cloud_set_relay_url,
            cloud::auth_login,
            cloud::auth_mfa_login,
            cloud::auth_me,
            cloud::auth_refresh,
            cloud::auth_logout,
            cloud::cloud_devices,
            cloud::cloud_device_create,
            cloud::cloud_device_update,
            cloud::cloud_device_delete,
            cloud::cloud_device_share,
            cloud::cloud_device_shares,
            cloud::cloud_device_update_share,
            cloud::cloud_device_revoke_share,
            cloud::cloud_relay_offer,
            cloud::cloud_relay_ticket,
            cloud::cloud_teams,
            cloud::cloud_team_create,
            cloud::cloud_team_detail,
            cloud::cloud_team_add_member,
            cloud::cloud_team_remove_member,
            vnc::vnc_connect,
            vnc::vnc_connect_relay,
            vnc::vnc_status,
            vnc::vnc_frame,
            vnc::vnc_input,
            vnc::vnc_disconnect,
            vnc::record_start,
            vnc::record_stop,
            vnc::recording_list,
            vnc::recording_load,
            vnc::recording_frame,
            vnc::recording_unload,
            vnc::chat_send,
            vnc::file_send,
            vnc::file_send_path,
            server::server_start,
            server::server_start_relay,
            server::server_stop,
            server::server_status,
            server::chat_history,
            server::server_downloads
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
