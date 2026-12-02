//! Tauri glue for the account client: config file, keychain-backed token, and
//! the commands the frontend calls. Protocol logic lives in `cloud_client`.

use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, State};

use crate::cloud_client::{
    Client, CloudDevice, CloudError, DeviceShare, LoginResult, RelaySession, Team, TeamDetail,
    TeamMember, User, normalize_base_url,
};
use crate::relay::{DEFAULT_RELAY_URL, normalize_relay_url};
use crate::{data_dir, read_json, write_json};

const KEYCHAIN_SERVICE: &str = "MunnaVNC";
const DEFAULT_BASE_URL: &str = "http://127.0.0.1:8080";

/// One wording for "your session is gone, sign in again".
const SESSION_EXPIRED: &str = "session expired — sign in again";

/// One wording for "there is no session".
const NOT_SIGNED_IN: &str = "not signed in";

// ---------- token storage ----------

/// Where bearer tokens live. Abstracted so the caching logic is unit-tested
/// without touching the OS keychain, which may prompt and is absent in CI.
pub trait TokenStore: Send + Sync + 'static {
    /// The token for `account`, or `None` when there is none.
    fn load(&self, account: &str) -> Result<Option<String>, String>;
    fn save(&self, account: &str, token: &str) -> Result<(), String>;
    fn clear(&self, account: &str) -> Result<(), String>;
}

/// The real store: macOS Keychain, Windows Credential Manager, Secret Service.
pub struct KeychainStore;

impl KeychainStore {
    fn entry(account: &str) -> Result<keyring::Entry, String> {
        keyring::Entry::new(KEYCHAIN_SERVICE, account)
            .map_err(|e| format!("open the OS keychain: {e}"))
    }
}

impl TokenStore for KeychainStore {
    fn load(&self, account: &str) -> Result<Option<String>, String> {
        match Self::entry(account)?.get_password() {
            Ok(token) => Ok(Some(token)),
            Err(keyring::Error::NoEntry) => Ok(None),
            Err(e) => Err(format!(
                "read the saved session from the OS keychain: {e}"
            )),
        }
    }

    fn save(&self, account: &str, token: &str) -> Result<(), String> {
        Self::entry(account)?
            .set_password(token)
            .map_err(|e| format!("save the session to the OS keychain: {e}"))
    }

    fn clear(&self, account: &str) -> Result<(), String> {
        match Self::entry(account)?.delete_credential() {
            Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
            Err(e) => Err(format!(
                "remove the saved session from the OS keychain: {e}"
            )),
        }
    }
}

/// Shared stores (the tests use this to inspect call counts after moving the
/// store into a cache).
impl<T: TokenStore + ?Sized> TokenStore for std::sync::Arc<T> {
    fn load(&self, account: &str) -> Result<Option<String>, String> {
        (**self).load(account)
    }

    fn save(&self, account: &str, token: &str) -> Result<(), String> {
        (**self).save(account, token)
    }

    fn clear(&self, account: &str) -> Result<(), String> {
        (**self).clear(account)
    }
}

/// Token cache keyed by backend URL, so pointing the app at another server
/// never reuses the previous server's session. A keychain failure is reported
/// as an error and deliberately not cached: a locked keychain must not look
/// like "signed out" for the rest of the process.
pub struct TokenCache<S: TokenStore> {
    store: S,
    cached: Mutex<Option<(String, Option<String>)>>,
}

impl<S: TokenStore> TokenCache<S> {
    pub fn new(store: S) -> Self {
        Self {
            store,
            cached: Mutex::new(None),
        }
    }

    fn cached(&self) -> std::sync::MutexGuard<'_, Option<(String, Option<String>)>> {
        self.cached.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// The token for `url`, or `None` when the keychain holds none.
    pub fn get(&self, url: &str) -> Result<Option<String>, String> {
        if let Some((cached_url, token)) = self.cached().as_ref()
            && cached_url == url
        {
            return Ok(token.clone());
        }
        let token = self.store.load(url)?;
        *self.cached() = Some((url.to_string(), token.clone()));
        Ok(token)
    }

    /// Persist `token` for `url`. If the keychain refuses the write, the token
    /// is still kept in memory for this run and the error is returned so the
    /// caller can warn instead of discarding a live session.
    pub fn set(&self, url: &str, token: &str) -> Result<(), String> {
        *self.cached() = Some((url.to_string(), Some(token.to_string())));
        self.store.save(url, token)
    }

    /// Drop the token for `url` from memory and the keychain.
    pub fn clear(&self, url: &str) -> Result<(), String> {
        *self.cached() = Some((url.to_string(), None));
        self.store.clear(url)
    }
}

/// App-wide account state. The token is cached in memory but the source of
/// truth is the OS keychain, so it survives restarts.
pub struct CloudState {
    tokens: TokenCache<KeychainStore>,
}

impl Default for CloudState {
    fn default() -> Self {
        Self {
            tokens: TokenCache::new(KeychainStore),
        }
    }
}

#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(rename_all = "camelCase")]
pub struct CloudConfig {
    /// The account backend.
    #[serde(default)]
    pub base_url: String,
    /// The relay that pairs the two ends of a session.
    #[serde(default = "default_relay_url")]
    pub relay_url: String,
}

/// The relay the app talks to when nothing says otherwise.
fn default_relay_url() -> String {
    DEFAULT_RELAY_URL.to_string()
}

impl Default for CloudConfig {
    fn default() -> Self {
        Self {
            base_url: String::new(),
            relay_url: default_relay_url(),
        }
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LoginOutcome {
    pub mfa_required: bool,
    pub mfa_token: Option<String>,
    pub user: Option<User>,
    /// Set when the session is live but could not be saved to the keychain.
    pub warning: Option<String>,
}

/// Outcome of a command that always ends with a session: the MFA second step and
/// token rotation. Unlike [`LoginOutcome`] there is no MFA branch to report.
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SessionOutcome {
    pub user: User,
    /// Set when the session is live but could not be saved to the keychain.
    pub warning: Option<String>,
}

fn config_file(app: &AppHandle) -> std::path::PathBuf {
    data_dir(app).join("cloud.json")
}

/// The candidate base URL: `MUNNAVNC_API_URL` wins, then `cloud.json`, then the
/// local default. Validation and slash-trimming happen in [`target`], so a
/// hand-edited bad value is reported when it is used and can still be corrected
/// from the Account page.
fn effective_base_url(app: &AppHandle) -> String {
    if let Ok(url) = std::env::var("MUNNAVNC_API_URL") {
        let url = url.trim();
        if !url.is_empty() {
            return url.to_string();
        }
    }
    let configured = read_json::<CloudConfig>(&config_file(app)).base_url;
    if configured.trim().is_empty() {
        DEFAULT_BASE_URL.to_string()
    } else {
        configured.trim().to_string()
    }
}

/// The candidate relay URL: `MUNNAVNC_RELAY_URL` wins, then `cloud.json`, then
/// the local default. The relay is configuration, like the backend URL.
fn effective_relay_url(app: &AppHandle) -> String {
    if let Ok(url) = std::env::var("MUNNAVNC_RELAY_URL") {
        let url = url.trim();
        if !url.is_empty() {
            return url.to_string();
        }
    }
    let configured = read_json::<CloudConfig>(&config_file(app)).relay_url;
    if configured.trim().is_empty() {
        DEFAULT_RELAY_URL.to_string()
    } else {
        configured.trim().to_string()
    }
}

/// The normalised backend URL (also the keychain account) plus a client for it.
fn target(app: &AppHandle) -> Result<(String, Client), String> {
    let url = normalize_base_url(&effective_base_url(app)).map_err(|e| e.to_string())?;
    let client = Client::new(&url).map_err(|e| e.to_string())?;
    Ok((url, client))
}

// ---------- commands ----------

#[tauri::command]
pub fn cloud_config(app: AppHandle) -> CloudConfig {
    CloudConfig {
        base_url: effective_base_url(&app),
        relay_url: effective_relay_url(&app),
    }
}

#[tauri::command]
pub fn cloud_set_base_url(app: AppHandle, base_url: String) -> Result<CloudConfig, String> {
    let normalized = normalize_base_url(&base_url).map_err(|e| e.to_string())?;
    // Keep the relay URL: it is its own setting.
    let mut config = read_json::<CloudConfig>(&config_file(&app));
    config.base_url = normalized;
    write_json(&config_file(&app), &config)?;
    Ok(CloudConfig {
        base_url: effective_base_url(&app),
        relay_url: effective_relay_url(&app),
    })
}

/// Point the app at a relay.
#[tauri::command]
pub fn cloud_set_relay_url(app: AppHandle, relay_url: String) -> Result<CloudConfig, String> {
    let normalized = normalize_relay_url(&relay_url)?;
    let mut config = read_json::<CloudConfig>(&config_file(&app));
    config.relay_url = normalized;
    write_json(&config_file(&app), &config)?;
    Ok(CloudConfig {
        base_url: effective_base_url(&app),
        relay_url: effective_relay_url(&app),
    })
}

#[tauri::command]
pub async fn auth_login(
    app: AppHandle,
    state: State<'_, CloudState>,
    email: String,
    password: String,
) -> Result<LoginOutcome, String> {
    let (url, client) = target(&app)?;
    match client
        .login(&email, &password)
        .await
        .map_err(|e| e.to_string())?
    {
        LoginResult::Mfa { mfa_token } => Ok(LoginOutcome {
            mfa_required: true,
            mfa_token: Some(mfa_token),
            user: None,
            warning: None,
        }),
        LoginResult::Session { token, user } => Ok(LoginOutcome {
            mfa_required: false,
            mfa_token: None,
            user: Some(user),
            warning: state.tokens.set(&url, &token).err(),
        }),
    }
}

#[tauri::command]
pub async fn auth_mfa_login(
    app: AppHandle,
    state: State<'_, CloudState>,
    mfa_token: String,
    code: String,
) -> Result<SessionOutcome, String> {
    let (url, client) = target(&app)?;
    let (token, user) = client
        .mfa_login(&mfa_token, &code)
        .await
        .map_err(|e| e.to_string())?;
    Ok(SessionOutcome {
        user,
        warning: state.tokens.set(&url, &token).err(),
    })
}

#[tauri::command]
pub async fn auth_me(
    app: AppHandle,
    state: State<'_, CloudState>,
) -> Result<Option<User>, String> {
    let (url, client) = target(&app)?;
    let Some(token) = state.tokens.get(&url)? else {
        return Ok(None);
    };
    match client.me(&token).await {
        Ok(Some(user)) => Ok(Some(user)),
        Ok(None) => {
            // The token expired or was revoked server-side. The in-memory cache
            // is already cleared; a keychain failure here has nothing left to
            // report, since the token is known dead.
            let _ = state.tokens.clear(&url);
            Ok(None)
        }
        Err(e) => Err(e.to_string()),
    }
}

/// Rotate the session token: the server revokes the old one and returns a fresh
/// one, which replaces the keychain entry.
#[tauri::command]
pub async fn auth_refresh(
    app: AppHandle,
    state: State<'_, CloudState>,
) -> Result<SessionOutcome, String> {
    let (url, client) = target(&app)?;
    let Some(token) = state.tokens.get(&url)? else {
        return Err(NOT_SIGNED_IN.into());
    };
    match client.refresh(&token).await {
        Ok((fresh, user)) => Ok(SessionOutcome {
            user,
            warning: state.tokens.set(&url, &fresh).err(),
        }),
        Err(CloudError::Unauthorized) => {
            // The token was already rotated or revoked elsewhere.
            let _ = state.tokens.clear(&url);
            Err(SESSION_EXPIRED.into())
        }
        Err(e) => Err(e.to_string()),
    }
}

#[tauri::command]
pub async fn auth_logout(
    app: AppHandle,
    state: State<'_, CloudState>,
) -> Result<(), String> {
    let url = normalize_base_url(&effective_base_url(&app)).map_err(|e| e.to_string())?;
    if let Ok(Some(token)) = state.tokens.get(&url)
        && let Ok(client) = Client::new(&url)
    {
        // Best effort: the local token is cleared even if the server is down.
        let _ = client.logout(&token).await;
    }
    state.tokens.clear(&url)
}

// ---------- cloud devices ----------

/// The signed-in client plus the token, or a plain "sign in" error.
fn signed_in(app: &AppHandle, state: &CloudState) -> Result<(String, Client, String), String> {
    let (url, client) = target(app)?;
    let Some(token) = state.tokens.get(&url)? else {
        return Err(NOT_SIGNED_IN.into());
    };
    Ok((url, client, token))
}

/// A 401 means the token is dead: drop it so the UI stops pretending otherwise.
///
/// Generic over the store so the rule is unit-tested without the OS keychain.
fn device_error<S: TokenStore>(url: &str, state: &TokenCache<S>, error: CloudError) -> String {
    if matches!(error, CloudError::Unauthorized) {
        let _ = state.clear(url);
        return SESSION_EXPIRED.into();
    }
    error.to_string()
}

/// The devices in the account registry.
///
/// `None` means "not signed in" — the same signal `auth_me` uses, so the UI
/// never has to guess from an error string. A failure keeps the error and
/// leaves the caller's last good list alone.
#[tauri::command]
pub async fn cloud_devices(
    app: AppHandle,
    state: State<'_, CloudState>,
) -> Result<Option<Vec<CloudDevice>>, String> {
    let (url, client) = target(&app)?;
    let Some(token) = state.tokens.get(&url)? else {
        return Ok(None);
    };
    match client.list_devices(&token).await {
        Ok(devices) => Ok(Some(devices)),
        Err(CloudError::Unauthorized) => {
            // The token is dead: drop it and report "signed out" rather than
            // an empty registry.
            let _ = state.tokens.clear(&url);
            Ok(None)
        }
        Err(e) => Err(device_error(&url, &state.tokens, e)),
    }
}

#[tauri::command]
pub async fn cloud_device_create(
    app: AppHandle,
    state: State<'_, CloudState>,
    name: String,
    host: String,
    port: i64,
) -> Result<CloudDevice, String> {
    let (url, client, token) = signed_in(&app, &state)?;
    client
        .create_device(&token, &name, &host, port)
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

#[tauri::command]
pub async fn cloud_device_update(
    app: AppHandle,
    state: State<'_, CloudState>,
    id: String,
    name: String,
    host: String,
    port: i64,
) -> Result<CloudDevice, String> {
    let (url, client, token) = signed_in(&app, &state)?;
    client
        .update_device(&token, &id, &name, &host, port)
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

#[tauri::command]
pub async fn cloud_device_delete(
    app: AppHandle,
    state: State<'_, CloudState>,
    id: String,
) -> Result<(), String> {
    let (url, client, token) = signed_in(&app, &state)?;
    client
        .delete_device(&token, &id)
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

#[tauri::command]
pub async fn cloud_device_share(
    app: AppHandle,
    state: State<'_, CloudState>,
    id: String,
    email: String,
    permission: String,
    org_id: Option<String>,
) -> Result<(), String> {
    let (url, client, token) = signed_in(&app, &state)?;
    client
        .share_device(&token, &id, &email, &permission, org_id.as_deref())
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

#[tauri::command]
pub async fn cloud_device_shares(
    app: AppHandle,
    state: State<'_, CloudState>,
    id: String,
) -> Result<Vec<DeviceShare>, String> {
    let (url, client, token) = signed_in(&app, &state)?;
    client
        .list_shares(&token, &id)
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

#[tauri::command]
pub async fn cloud_device_update_share(
    app: AppHandle,
    state: State<'_, CloudState>,
    id: String,
    user_id: String,
    permission: String,
) -> Result<(), String> {
    let (url, client, token) = signed_in(&app, &state)?;
    client
        .update_share(&token, &id, &user_id, &permission)
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

#[tauri::command]
pub async fn cloud_device_revoke_share(
    app: AppHandle,
    state: State<'_, CloudState>,
    id: String,
    user_id: String,
) -> Result<(), String> {
    let (url, client, token) = signed_in(&app, &state)?;
    client
        .revoke_share(&token, &id, &user_id)
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

// ---------- relay pairing ----------

/// The relay this app talks to, validated.
///
/// The relay URL is configuration, so a hand-edited bad value is reported
/// when it is used and can still be corrected from the Account page.
pub(crate) fn relay_url(app: &AppHandle) -> Result<String, String> {
    normalize_relay_url(&effective_relay_url(app))
}

/// The viewer half of a relay session for `device_id`.
///
/// The account token stays in Rust: it never enters the webview.
pub(crate) async fn viewer_ticket(
    app: &AppHandle,
    state: &CloudState,
    device_id: &str,
) -> Result<RelaySession, String> {
    let (url, client, token) = signed_in(app, state)?;
    client
        .relay_ticket(&token, device_id)
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

/// The device half of a relay session for `device_id`: this machine offering
/// itself to whoever has a grant.
pub(crate) async fn device_ticket(
    app: &AppHandle,
    state: &CloudState,
    device_id: &str,
) -> Result<RelaySession, String> {
    let (url, client, token) = signed_in(app, state)?;
    client
        .relay_offer(&token, device_id)
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

/// The device half of a relay session for `device_id` (the owner offering this
/// machine).
#[tauri::command]
pub async fn cloud_relay_offer(
    app: AppHandle,
    state: State<'_, CloudState>,
    id: String,
) -> Result<RelaySession, String> {
    let (url, client, token) = signed_in(&app, &state)?;
    client
        .relay_offer(&token, &id)
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

/// The viewer half of a relay session: somebody with a live grant.
#[tauri::command]
pub async fn cloud_relay_ticket(
    app: AppHandle,
    state: State<'_, CloudState>,
    id: String,
) -> Result<RelaySession, String> {
    let (url, client, token) = signed_in(&app, &state)?;
    client
        .relay_ticket(&token, &id)
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

// ---------- teams ----------
/// The teams the signed-in user belongs to.
#[tauri::command]
pub async fn cloud_teams(
    app: AppHandle,
    state: State<'_, CloudState>,
) -> Result<Vec<Team>, String> {
    let (url, client, token) = signed_in(&app, &state)?;
    client
        .list_teams(&token)
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

/// Create a team; the caller becomes its owner.
#[tauri::command]
pub async fn cloud_team_create(
    app: AppHandle,
    state: State<'_, CloudState>,
    name: String,
) -> Result<Team, String> {
    let (url, client, token) = signed_in(&app, &state)?;
    client
        .create_team(&token, &name)
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

/// A team with its member list.
#[tauri::command]
pub async fn cloud_team_detail(
    app: AppHandle,
    state: State<'_, CloudState>,
    id: String,
) -> Result<TeamDetail, String> {
    let (url, client, token) = signed_in(&app, &state)?;
    client
        .team_detail(&token, &id)
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

/// Add a member by email. The role defaults to `member`.
#[tauri::command]
pub async fn cloud_team_add_member(
    app: AppHandle,
    state: State<'_, CloudState>,
    id: String,
    email: String,
    role: Option<String>,
) -> Result<TeamMember, String> {
    let (url, client, token) = signed_in(&app, &state)?;
    client
        .add_team_member(&token, &id, &email, role.as_deref())
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

/// Remove a member from a team. Grants made through that team die with it.
#[tauri::command]
pub async fn cloud_team_remove_member(
    app: AppHandle,
    state: State<'_, CloudState>,
    id: String,
    user_id: String,
) -> Result<(), String> {
    let (url, client, token) = signed_in(&app, &state)?;
    client
        .remove_team_member(&token, &id, &user_id)
        .await
        .map_err(|e| device_error(&url, &state.tokens, e))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;
    use std::sync::Arc;
    use std::sync::atomic::{AtomicUsize, Ordering};

    /// In-memory stand-in for the OS keychain.
    #[derive(Default)]
    struct MemoryStore {
        tokens: Mutex<HashMap<String, String>>,
        loads: AtomicUsize,
        fail: Mutex<Option<&'static str>>,
    }

    impl MemoryStore {
        fn failing(message: &'static str) -> Self {
            Self {
                fail: Mutex::new(Some(message)),
                ..Self::default()
            }
        }

        fn recover(&self) {
            *self.fail.lock().unwrap() = None;
        }
    }

    impl TokenStore for MemoryStore {
        fn load(&self, account: &str) -> Result<Option<String>, String> {
            self.loads.fetch_add(1, Ordering::SeqCst);
            if let Some(message) = *self.fail.lock().unwrap() {
                return Err(message.into());
            }
            Ok(self.tokens.lock().unwrap().get(account).cloned())
        }

        fn save(&self, account: &str, token: &str) -> Result<(), String> {
            if let Some(message) = *self.fail.lock().unwrap() {
                return Err(message.into());
            }
            self.tokens
                .lock()
                .unwrap()
                .insert(account.to_string(), token.to_string());
            Ok(())
        }

        fn clear(&self, account: &str) -> Result<(), String> {
            if let Some(message) = *self.fail.lock().unwrap() {
                return Err(message.into());
            }
            self.tokens.lock().unwrap().remove(account);
            Ok(())
        }
    }

    const URL: &str = "http://127.0.0.1:8080";

    #[test]
    fn token_survives_a_restart() {
        let store = Arc::new(MemoryStore::default());
        TokenCache::new(store.clone()).set(URL, "t1").unwrap();
        // A new cache over the same store is what a restart looks like.
        assert_eq!(TokenCache::new(store).get(URL).unwrap().as_deref(), Some("t1"));
    }

    #[test]
    fn absent_token_is_none_not_an_error() {
        let cache = TokenCache::new(Arc::new(MemoryStore::default()));
        assert_eq!(cache.get(URL).unwrap(), None);
    }

    #[test]
    fn loads_are_cached() {
        let store = Arc::new(MemoryStore::default());
        let cache = TokenCache::new(store.clone());
        cache.get(URL).unwrap();
        cache.get(URL).unwrap();
        assert_eq!(store.loads.load(Ordering::SeqCst), 1);
    }

    #[test]
    fn keychain_failure_is_not_cached_as_signed_out() {
        let store = Arc::new(MemoryStore::failing("keychain is locked"));
        let cache = TokenCache::new(store.clone());
        assert!(cache.get(URL).is_err());

        // Once the keychain is usable again the real token must reappear.
        store.recover();
        cache.set(URL, "t1").unwrap();
        assert_eq!(cache.get(URL).unwrap().as_deref(), Some("t1"));
        assert_eq!(store.loads.load(Ordering::SeqCst), 1);
    }

    #[test]
    fn tokens_are_scoped_to_the_server_url() {
        let cache = TokenCache::new(Arc::new(MemoryStore::default()));
        cache.set("http://a.example", "token-a").unwrap();
        assert_eq!(cache.get("http://b.example").unwrap(), None);
        assert_eq!(
            cache.get("http://a.example").unwrap().as_deref(),
            Some("token-a")
        );
    }

    #[test]
    fn save_failure_keeps_the_session_for_this_run() {
        let cache = TokenCache::new(Arc::new(MemoryStore::failing("keychain is locked")));
        assert!(cache.set(URL, "t1").is_err());
        // The login still works for this run; the caller warns about restarts.
        assert_eq!(cache.get(URL).unwrap().as_deref(), Some("t1"));
    }

    #[test]
    fn clear_removes_the_token_everywhere() {
        let store = Arc::new(MemoryStore::default());
        let cache = TokenCache::new(store.clone());
        cache.set(URL, "t1").unwrap();
        cache.clear(URL).unwrap();
        assert_eq!(cache.get(URL).unwrap(), None);
        assert_eq!(TokenCache::new(store).get(URL).unwrap(), None);
    }

    #[test]
    fn clear_failure_is_reported() {
        let store = Arc::new(MemoryStore::default());
        let cache = TokenCache::new(store.clone());
        cache.set(URL, "t1").unwrap();
        *store.fail.lock().unwrap() = Some("keychain is locked");
        assert!(cache.clear(URL).is_err());
        // The in-memory cache is still cleared, so the UI can sign out.
        assert_eq!(cache.get(URL).unwrap(), None);
    }

    #[test]
    fn a_config_file_written_before_the_relay_still_parses() {
        // The relay setting must not cost an existing user their backend URL.
        let config: CloudConfig =
            serde_json::from_str(r#"{"baseUrl":"http://127.0.0.1:8080"}"#).unwrap();
        assert_eq!(config.base_url, "http://127.0.0.1:8080");
        assert_eq!(config.relay_url, DEFAULT_RELAY_URL);
    }

    #[test]
    fn the_two_settings_do_not_clobber_each_other() {
        // Setting one must not silently reset the other.
        let config = CloudConfig {
            base_url: "http://127.0.0.1:8080".into(),
            relay_url: "wss://relay.example".into(),
        };
        let json = serde_json::to_string(&config).unwrap();
        let back: CloudConfig = serde_json::from_str(&json).unwrap();
        assert_eq!(back.base_url, "http://127.0.0.1:8080");
        assert_eq!(back.relay_url, "wss://relay.example");
    }

    #[test]
    fn a_401_drops_the_token() {
        let store = Arc::new(MemoryStore::default());
        let cache = TokenCache::new(store.clone());
        cache.set(URL, "t1").unwrap();

        let message = device_error(URL, &cache, CloudError::Unauthorized);
        assert_eq!(message, SESSION_EXPIRED);
        // Gone from memory and from the keychain: a dead token must not be
        // reused on the next request.
        assert_eq!(cache.get(URL).unwrap(), None);
        assert_eq!(TokenCache::new(store).get(URL).unwrap(), None);
    }

    #[test]
    fn other_errors_keep_the_token() {
        let store = Arc::new(MemoryStore::default());
        let cache = TokenCache::new(store.clone());
        cache.set(URL, "t1").unwrap();

        let message = device_error(URL, &cache, CloudError::Transport("no route".into()));
        assert!(message.contains("no route"));
        assert_eq!(cache.get(URL).unwrap().as_deref(), Some("t1"));
    }

    /// Touches the real OS keychain, which can prompt, so it is opt-in:
    /// `cargo test --lib keychain_round_trip -- --ignored --nocapture`
    #[test]
    #[ignore = "uses the real OS keychain; run manually"]
    fn keychain_round_trip() {
        let account = "munna-test-round-trip";
        let store = KeychainStore;
        store.clear(account).unwrap();
        assert_eq!(store.load(account).unwrap(), None);
        store.save(account, "secret-token").unwrap();
        assert_eq!(store.load(account).unwrap().as_deref(), Some("secret-token"));
        store.clear(account).unwrap();
        assert_eq!(store.load(account).unwrap(), None);
    }
}
