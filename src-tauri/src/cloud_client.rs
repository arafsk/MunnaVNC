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
}
