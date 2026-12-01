//! HTTP client for the MunnaVNC account backend.
//!
//! Tauri-free on purpose: the protocol logic is unit-testable and the Tauri
//! command layer in `cloud.rs` only adds keychain storage and config.

use std::time::Duration;

use serde::{Deserialize, Serialize};

/// A user as returned by the backend.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct User {
    pub id: String,
    pub email: String,
}

/// A device in the cloud registry. The backend speaks snake_case; the Tauri IPC
/// layer serialises camelCase to match the rest of the app.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all(serialize = "camelCase"))]
pub struct CloudDevice {
    pub id: String,
    pub name: String,
    pub host: String,
    pub port: i64,
    pub owner_id: String,
    pub owner_email: String,
    /// `owner`, or the permission granted to the caller (`view` / `control`).
    pub role: String,
}

/// One grant on a device, as listed to its owner.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all(serialize = "camelCase"))]
pub struct DeviceShare {
    pub user_id: String,
    pub email: String,
    pub permission: String,
}

/// Result of the password step of login.
#[derive(Clone, Debug)]
pub enum LoginResult {
    /// No MFA: the session token is ready.
    Session { token: String, user: User },
    /// MFA is enabled: exchange this token plus a TOTP code at `mfa_login`.
    Mfa { mfa_token: String },
}

#[derive(Debug)]
pub enum CloudError {
    Unauthorized,
    /// The server answered, but with an error or something we could not parse.
    Rejected(String),
    /// The request never completed (DNS, connection, timeout).
    Transport(String),
    /// The configured server URL is unusable.
    Config(String),
}

impl std::fmt::Display for CloudError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            CloudError::Unauthorized => write!(f, "invalid email or password"),
            CloudError::Rejected(m) | CloudError::Config(m) => write!(f, "{m}"),
            CloudError::Transport(m) => write!(f, "cannot reach server: {m}"),
        }
    }
}

impl std::error::Error for CloudError {}

#[derive(Deserialize)]
struct LoginResp {
    token: Option<String>,
    user: Option<User>,
    mfa_required: Option<bool>,
    mfa_token: Option<String>,
}

#[derive(Deserialize)]
struct SessionResp {
    token: String,
    user: User,
}

#[derive(Deserialize)]
struct ErrorResp {
    error: Option<String>,
}

/// Trim and validate a base URL, dropping any trailing slash.
pub fn normalize_base_url(raw: &str) -> Result<String, CloudError> {
    let trimmed = raw.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        return Err(CloudError::Config("server URL is empty".into()));
    }
    if !(trimmed.starts_with("http://") || trimmed.starts_with("https://")) {
        return Err(CloudError::Config(
            "server URL must start with http:// or https://".into(),
        ));
    }
    Ok(trimmed.to_string())
}

pub struct Client {
    http: reqwest::Client,
    base_url: String,
}

impl Client {
    pub fn new(base_url: &str) -> Result<Self, CloudError> {
        let http = reqwest::Client::builder()
            .timeout(Duration::from_secs(15))
            .build()
            .map_err(|e| CloudError::Transport(format!("http client: {e}")))?;
        Ok(Self {
            http,
            base_url: normalize_base_url(base_url)?,
        })
    }

    fn url(&self, path: &str) -> String {
        format!("{}{path}", self.base_url)
    }

    async fn error_for(resp: reqwest::Response) -> CloudError {
        let status = resp.status();
        if status == reqwest::StatusCode::UNAUTHORIZED {
            return CloudError::Unauthorized;
        }
        let message = resp
            .json::<ErrorResp>()
            .await
            .ok()
            .and_then(|e| e.error);
        CloudError::Rejected(message.unwrap_or_else(|| format!("server returned {status}")))
    }

    /// Password step. Returns a session token, or an MFA challenge token.
    pub async fn login(&self, email: &str, password: &str) -> Result<LoginResult, CloudError> {
        let resp = self
            .http
            .post(self.url("/login"))
            .json(&serde_json::json!({ "email": email, "password": password }))
            .send()
            .await
            .map_err(|e| CloudError::Transport(e.to_string()))?;
        if !resp.status().is_success() {
            return Err(Self::error_for(resp).await);
        }
        let body: LoginResp = resp
            .json()
            .await
            .map_err(|e| CloudError::Rejected(format!("bad login response: {e}")))?;

        if body.mfa_required.unwrap_or(false) {
            let mfa_token = body
                .mfa_token
                .ok_or_else(|| CloudError::Rejected("server requested MFA without a token".into()))?;
            Ok(LoginResult::Mfa { mfa_token })
        } else {
            let token = body
                .token
                .ok_or_else(|| CloudError::Rejected("server returned no token".into()))?;
            let user = body
                .user
                .ok_or_else(|| CloudError::Rejected("server returned no user".into()))?;
            Ok(LoginResult::Session { token, user })
        }
    }

    /// Second login step: exchange the MFA challenge plus a TOTP code.
    pub async fn mfa_login(
        &self,
        mfa_token: &str,
        code: &str,
    ) -> Result<(String, User), CloudError> {
        let resp = self
            .http
            .post(self.url("/mfa/login"))
            .json(&serde_json::json!({ "mfa_token": mfa_token, "code": code }))
            .send()
            .await
            .map_err(|e| CloudError::Transport(e.to_string()))?;
        if !resp.status().is_success() {
            return Err(Self::error_for(resp).await);
        }
        let body: SessionResp = resp
            .json()
            .await
            .map_err(|e| CloudError::Rejected(format!("bad MFA response: {e}")))?;
        Ok((body.token, body.user))
    }

    /// Exchange `token` for a fresh one. The old token is revoked server-side.
    pub async fn refresh(&self, token: &str) -> Result<(String, User), CloudError> {
        let resp = self
            .http
            .post(self.url("/refresh"))
            .bearer_auth(token)
            .send()
            .await
            .map_err(|e| CloudError::Transport(e.to_string()))?;
        if !resp.status().is_success() {
            return Err(Self::error_for(resp).await);
        }
        let body: SessionResp = resp
            .json()
            .await
            .map_err(|e| CloudError::Rejected(format!("bad refresh response: {e}")))?;
        Ok((body.token, body.user))
    }

    /// The user behind `token`, or `None` if the token is no longer valid.
    pub async fn me(&self, token: &str) -> Result<Option<User>, CloudError> {
        let resp = self
            .http
            .get(self.url("/me"))
            .bearer_auth(token)
            .send()
            .await
            .map_err(|e| CloudError::Transport(e.to_string()))?;
        if resp.status() == reqwest::StatusCode::UNAUTHORIZED {
            return Ok(None);
        }
        if !resp.status().is_success() {
            return Err(Self::error_for(resp).await);
        }
        let user = resp
            .json()
            .await
            .map_err(|e| CloudError::Rejected(format!("bad /me response: {e}")))?;
        Ok(Some(user))
    }

    /// Invalidate `token` server-side. A token the server already forgot is fine.
    pub async fn logout(&self, token: &str) -> Result<(), CloudError> {
        let resp = self
            .http
            .post(self.url("/logout"))
            .bearer_auth(token)
            .send()
            .await
            .map_err(|e| CloudError::Transport(e.to_string()))?;
        if resp.status().is_success() || resp.status() == reqwest::StatusCode::UNAUTHORIZED {
            Ok(())
        } else {
            Err(Self::error_for(resp).await)
        }
    }

    // ---------- devices ----------

    /// Devices the user owns plus the ones shared with them, each tagged with the
    /// caller's `role` (`owner` / `view` / `control`).
    pub async fn list_devices(&self, token: &str) -> Result<Vec<CloudDevice>, CloudError> {
        let resp = self
            .http
            .get(self.url("/devices"))
            .bearer_auth(token)
            .send()
            .await
            .map_err(|e| CloudError::Transport(e.to_string()))?;
        Self::parse_json(resp, "device list").await
    }

    pub async fn create_device(
        &self,
        token: &str,
        name: &str,
        host: &str,
        port: u16,
    ) -> Result<CloudDevice, CloudError> {
        let resp = self
            .http
            .post(self.url("/devices"))
            .bearer_auth(token)
            .json(&serde_json::json!({ "name": name, "host": host, "port": port }))
            .send()
            .await
            .map_err(|e| CloudError::Transport(e.to_string()))?;
        Self::parse_json(resp, "device").await
    }

    pub async fn update_device(
        &self,
        token: &str,
        id: &str,
        name: &str,
        host: &str,
        port: u16,
    ) -> Result<CloudDevice, CloudError> {
        let resp = self
            .http
            .patch(self.url(&format!("/devices/{id}")))
            .bearer_auth(token)
            .json(&serde_json::json!({ "name": name, "host": host, "port": port }))
            .send()
            .await
            .map_err(|e| CloudError::Transport(e.to_string()))?;
        Self::parse_json(resp, "device").await
    }

    pub async fn delete_device(&self, token: &str, id: &str) -> Result<(), CloudError> {
        let resp = self
            .http
            .delete(self.url(&format!("/devices/{id}")))
            .bearer_auth(token)
            .send()
            .await
            .map_err(|e| CloudError::Transport(e.to_string()))?;
        Self::expect_empty(resp).await
    }

    /// Grant (or change) `email`'s permission on a device.
    pub async fn share_device(
        &self,
        token: &str,
        id: &str,
        email: &str,
        permission: &str,
    ) -> Result<(), CloudError> {
        let resp = self
            .http
            .post(self.url(&format!("/devices/{id}/shares")))
            .bearer_auth(token)
            .json(&serde_json::json!({ "email": email, "permission": permission }))
            .send()
            .await
            .map_err(|e| CloudError::Transport(e.to_string()))?;
        Self::expect_empty(resp).await
    }

    pub async fn list_shares(&self, token: &str, id: &str) -> Result<Vec<DeviceShare>, CloudError> {
        let resp = self
            .http
            .get(self.url(&format!("/devices/{id}/shares")))
            .bearer_auth(token)
            .send()
            .await
            .map_err(|e| CloudError::Transport(e.to_string()))?;
        Self::parse_json(resp, "share list").await
    }

    pub async fn update_share(
        &self,
        token: &str,
        id: &str,
        user_id: &str,
        permission: &str,
    ) -> Result<(), CloudError> {
        let resp = self
            .http
            .patch(self.url(&format!("/devices/{id}/shares/{user_id}")))
            .bearer_auth(token)
            .json(&serde_json::json!({ "permission": permission }))
            .send()
            .await
            .map_err(|e| CloudError::Transport(e.to_string()))?;
        Self::expect_empty(resp).await
    }

    pub async fn revoke_share(
        &self,
        token: &str,
        id: &str,
        user_id: &str,
    ) -> Result<(), CloudError> {
        let resp = self
            .http
            .delete(self.url(&format!("/devices/{id}/shares/{user_id}")))
            .bearer_auth(token)
            .send()
            .await
            .map_err(|e| CloudError::Transport(e.to_string()))?;
        Self::expect_empty(resp).await
    }

    async fn parse_json<T: serde::de::DeserializeOwned>(
        resp: reqwest::Response,
        what: &str,
    ) -> Result<T, CloudError> {
        if !resp.status().is_success() {
            return Err(Self::error_for(resp).await);
        }
        resp.json()
            .await
            .map_err(|e| CloudError::Rejected(format!("bad {what} response: {e}")))
    }

    async fn expect_empty(resp: reqwest::Response) -> Result<(), CloudError> {
        if resp.status().is_success() {
            Ok(())
        } else {
            Err(Self::error_for(resp).await)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalizes_trailing_slashes() {
        assert_eq!(
            normalize_base_url("  http://127.0.0.1:8080/  ").unwrap(),
            "http://127.0.0.1:8080"
        );
        assert_eq!(
            normalize_base_url("https://vnc.example.com").unwrap(),
            "https://vnc.example.com"
        );
    }

    #[test]
    fn rejects_missing_scheme_or_empty() {
        assert!(normalize_base_url("127.0.0.1:8080").is_err());
        assert!(normalize_base_url("   ").is_err());
        assert!(normalize_base_url("ftp://example.com").is_err());
    }

    #[test]
    fn parses_session_login_response() {
        let body: LoginResp =
            serde_json::from_str(r#"{"token":"t","user":{"id":"u","email":"a@b.c"}}"#).unwrap();
        assert_eq!(body.token.as_deref(), Some("t"));
        assert_eq!(body.mfa_required.unwrap_or(false), false);
        assert_eq!(body.user.unwrap().email, "a@b.c");
    }

    #[test]
    fn parses_mfa_login_response() {
        let body: LoginResp =
            serde_json::from_str(r#"{"mfa_required":true,"mfa_token":"m"}"#).unwrap();
        assert!(body.mfa_required.unwrap_or(false));
        assert_eq!(body.mfa_token.as_deref(), Some("m"));
        assert!(body.token.is_none());
    }

    #[test]
    fn device_list_reads_snake_case_and_serialises_camel_case() {
        let raw = r#"[
            {"id":"d1","name":"Studio Mac","host":"10.0.0.5","port":5900,
             "owner_id":"u1","owner_email":"alice@example.com","role":"view"}
        ]"#;
        let devices: Vec<CloudDevice> = serde_json::from_str(raw).unwrap();
        assert_eq!(devices[0].owner_id, "u1");
        assert_eq!(devices[0].role, "view");

        // The webview side sees camelCase, like every other IPC struct.
        let json = serde_json::to_string(&devices[0]).unwrap();
        assert!(json.contains("\"ownerEmail\":\"alice@example.com\""));
        assert!(json.contains("\"ownerId\":\"u1\""));
    }

    #[test]
    fn parses_device_shares() {
        let raw = r#"[{"user_id":"u2","email":"bob@example.com","permission":"control"}]"#;
        let shares: Vec<DeviceShare> = serde_json::from_str(raw).unwrap();
        assert_eq!(shares[0].user_id, "u2");
        assert_eq!(shares[0].permission, "control");
    }
}
