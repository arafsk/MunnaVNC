//! Tauri glue for the account client: config file, keychain-backed token, and
//! the commands the frontend calls. Protocol logic lives in `cloud_client`.

use std::sync::{Arc, Mutex};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, State};

use crate::cloud_client::{Client, LoginResult, User};
use crate::{data_dir, read_json, write_json};

const KEYCHAIN_SERVICE: &str = "MunnaVNC";
const KEYCHAIN_ACCOUNT: &str = "api-token";
const DEFAULT_BASE_URL: &str = "http://127.0.0.1:8080";

/// App-wide account state. The token is cached in memory but the source of
/// truth is the OS keychain, so it survives restarts.
#[derive(Default)]
pub struct CloudState {
    /// `None` = not loaded from the keychain yet; `Some(None)` = known absent.
    token: Arc<Mutex<Option<Option<String>>>>,
}

#[derive(Serialize, Deserialize, Clone, Debug, Default)]
#[serde(rename_all = "camelCase")]
pub struct CloudConfig {
    pub base_url: String,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LoginOutcome {
    pub mfa_required: bool,
    pub mfa_token: Option<String>,
    pub user: Option<User>,
}

fn config_file(app: &AppHandle) -> std::path::PathBuf {
    data_dir(app).join("cloud.json")
}

/// The effective base URL: `MUNNAVNC_API_URL` wins, then `cloud.json`, then the
/// local default.
fn base_url(app: &AppHandle) -> String {
    if let Ok(url) = std::env::var("MUNNAVNC_API_URL") {
        let url = url.trim();
        if !url.is_empty() {
            return url.trim_end_matches('/').to_string();
        }
    }
    let configured = read_json::<CloudConfig>(&config_file(app)).base_url;
    let configured = configured.trim_end_matches('/');
    if configured.is_empty() {
        DEFAULT_BASE_URL.to_string()
    } else {
        configured.to_string()
    }
}

fn client(app: &AppHandle) -> Result<Client, String> {
    Client::new(&base_url(app)).map_err(|e| e.to_string())
}

// ---------- keychain ----------

fn token_entry() -> Result<keyring::Entry, String> {
    keyring::Entry::new(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT).map_err(|e| format!("keychain: {e}"))
}

fn read_token(state: &CloudState) -> Option<String> {
    let mut cache = state.token.lock().unwrap();
    if let Some(value) = cache.as_ref() {
        return value.clone();
    }
    let value = token_entry().ok().and_then(|e| e.get_password().ok());
    *cache = Some(value.clone());
    value
}

fn write_token(state: &CloudState, token: &str) -> Result<(), String> {
    token_entry()?
        .set_password(token)
        .map_err(|e| format!("keychain: {e}"))?;
    *state.token.lock().unwrap() = Some(Some(token.to_string()));
    Ok(())
}

fn clear_token(state: &CloudState) {
    if let Ok(entry) = token_entry() {
        let _ = entry.delete_credential();
    }
    *state.token.lock().unwrap() = Some(None);
}

// ---------- commands ----------

#[tauri::command]
pub fn cloud_config(app: AppHandle) -> CloudConfig {
    CloudConfig {
        base_url: base_url(&app),
    }
}

#[tauri::command]
pub fn cloud_set_base_url(app: AppHandle, base_url: String) -> Result<CloudConfig, String> {
    let normalized =
        crate::cloud_client::normalize_base_url(&base_url).map_err(|e| e.to_string())?;
    write_json(
        &config_file(&app),
        &CloudConfig {
            base_url: normalized.clone(),
        },
    )?;
    Ok(CloudConfig {
        base_url: normalized,
    })
}

#[tauri::command]
pub async fn auth_login(
    app: AppHandle,
    state: State<'_, CloudState>,
    email: String,
    password: String,
) -> Result<LoginOutcome, String> {
    let client = client(&app)?;
    match client
        .login(&email, &password)
        .await
        .map_err(|e| e.to_string())?
    {
        LoginResult::Mfa { mfa_token } => Ok(LoginOutcome {
            mfa_required: true,
            mfa_token: Some(mfa_token),
            user: None,
        }),
        LoginResult::Session { token, user } => {
            write_token(&state, &token)?;
            Ok(LoginOutcome {
                mfa_required: false,
                mfa_token: None,
                user: Some(user),
            })
        }
    }
}

#[tauri::command]
pub async fn auth_mfa_login(
    app: AppHandle,
    state: State<'_, CloudState>,
    mfa_token: String,
    code: String,
) -> Result<User, String> {
    let client = client(&app)?;
    let (token, user) = client
        .mfa_login(&mfa_token, &code)
        .await
        .map_err(|e| e.to_string())?;
    write_token(&state, &token)?;
    Ok(user)
}

#[tauri::command]
pub async fn auth_me(
    app: AppHandle,
    state: State<'_, CloudState>,
) -> Result<Option<User>, String> {
    let Some(token) = read_token(&state) else {
        return Ok(None);
    };
    let client = client(&app)?;
    match client.me(&token).await {
        Ok(Some(user)) => Ok(Some(user)),
        Ok(None) => {
            // The token expired or was revoked server-side.
            clear_token(&state);
            Ok(None)
        }
        Err(e) => Err(e.to_string()),
    }
}

#[tauri::command]
pub async fn auth_logout(
    app: AppHandle,
    state: State<'_, CloudState>,
) -> Result<(), String> {
    if let Some(token) = read_token(&state) {
        if let Ok(client) = client(&app) {
            // Best-effort: always clear the local token even if the server is down.
            let _ = client.logout(&token).await;
        }
    }
    clear_token(&state);
    Ok(())
}
