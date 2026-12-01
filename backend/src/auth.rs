//! Account auth: register, login, logout, and the current-user endpoint.
//!
//! Passwords are hashed with Argon2. Sessions use opaque bearer tokens whose
//! SHA-256 hash is stored (so a database leak does not leak usable tokens).

use std::time::{SystemTime, UNIX_EPOCH};

use argon2::{Argon2, PasswordHasher, PasswordVerifier};
use axum::{
    extract::State,
    http::{HeaderMap, StatusCode},
    response::{IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use sqlx::{Row, SqlitePool};

/// Shared application state handed to every handler.
#[derive(Clone)]
pub struct AppState {
    pub pool: SqlitePool,
    /// The key pairing tickets are signed with, shared with the relay.
    ///
    /// `None` when the server was not given a key: the relay endpoints then
    /// say so instead of minting tickets nobody can verify.
    pub relay_key: Option<Vec<u8>>,
}

pub fn router(state: AppState) -> Router {
    Router::new()
        .route("/health", get(health))
        .route("/register", post(register))
        .route("/login", post(login))
        .route("/refresh", post(refresh))
        .route("/logout", post(logout))
        .route("/me", get(me))
        .merge(crate::mfa::routes())
        .merge(crate::teams::routes())
        .merge(crate::devices::routes())
        .with_state(state)
}

// ---------- types ----------

#[derive(Serialize, Clone)]
pub struct User {
    pub id: String,
    pub email: String,
}

#[derive(Deserialize)]
struct RegisterReq {
    email: String,
    password: String,
}

#[derive(Deserialize)]
struct LoginReq {
    email: String,
    password: String,
}

/// Login response. When the account has MFA enabled the password check succeeds
/// but no session is issued yet: the body carries `mfa_required: true` and a
/// short-lived `mfa_token` to exchange at `POST /mfa/login`.
#[derive(Serialize)]
struct LoginResp {
    #[serde(skip_serializing_if = "Option::is_none")]
    token: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    user: Option<User>,
    #[serde(skip_serializing_if = "Option::is_none")]
    mfa_required: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    mfa_token: Option<String>,
}

#[derive(Serialize)]
struct ErrorResp {
    error: String,
}

/// Response to `POST /refresh`: the replacement token and the user it belongs to.
#[derive(Serialize)]
struct TokenResp {
    token: String,
    user: User,
}

pub(crate) enum ApiError {
    Unauthorized,
    Forbidden,
    NotFound,
    BadRequest(String),
    Conflict(String),
    Internal,
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let (status, msg) = match self {
            ApiError::Unauthorized => (StatusCode::UNAUTHORIZED, "unauthorized".to_string()),
            ApiError::Forbidden => (StatusCode::FORBIDDEN, "forbidden".to_string()),
            ApiError::NotFound => (StatusCode::NOT_FOUND, "not found".to_string()),
            ApiError::BadRequest(m) => (StatusCode::BAD_REQUEST, m),
            ApiError::Conflict(m) => (StatusCode::CONFLICT, m),
            ApiError::Internal => (StatusCode::INTERNAL_SERVER_ERROR, "internal error".to_string()),
        };
        (status, Json(ErrorResp { error: msg })).into_response()
    }
}

// ---------- helpers ----------

pub(crate) fn now_ms() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as i64)
        .unwrap_or(0)
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

pub(crate) fn generate_token() -> String {
    let mut bytes = [0u8; 32];
    getrandom::getrandom(&mut bytes).expect("os rng");
    hex(&bytes)
}

pub(crate) fn hash_token(token: &str) -> String {
    hex(&Sha256::digest(token.as_bytes()))
}

pub(crate) const SESSION_TTL_MS: i64 = 30 * 24 * 60 * 60 * 1000; // 30 days

/// Mint a session token for `user_id` with a fresh 30-day window.
pub(crate) async fn issue_session<'e, E>(executor: E, user_id: &str) -> Result<String, ApiError>
where
    E: sqlx::Executor<'e, Database = sqlx::Sqlite>,
{
    let now = now_ms();
    issue_session_with(executor, user_id, now, now + SESSION_TTL_MS).await
}

/// Mint a token with an explicit validity window. Rotation uses this to keep the
/// session's original expiry: a renewed token is a new secret for the same
/// session, not a fresh 30 days.
pub(crate) async fn issue_session_with<'e, E>(
    executor: E,
    user_id: &str,
    created_at: i64,
    expires_at: i64,
) -> Result<String, ApiError>
where
    E: sqlx::Executor<'e, Database = sqlx::Sqlite>,
{
    let token = generate_token();
    sqlx::query(
        "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
    )
    .bind(hash_token(&token))
    .bind(user_id)
    .bind(created_at)
    .bind(expires_at)
    .execute(executor)
    .await
    .map_err(|_| ApiError::Internal)?;
    Ok(token)
}

fn hash_password(password: &str) -> Result<String, ApiError> {
    Argon2::default()
        .hash_password(password.as_bytes())
        .map(|h| h.to_string())
        .map_err(|_| ApiError::Internal)
}

fn verify_password(password: &str, hash: &str) -> bool {
    Argon2::default()
        .verify_password(password.as_bytes(), hash)
        .is_ok()
}

/// Resolve the bearer token in `Authorization: Bearer <token>` to a user.
pub(crate) async fn authenticate(state: &AppState, headers: &HeaderMap) -> Result<User, ApiError> {
    let token = bearer_token(headers).ok_or(ApiError::Unauthorized)?;

    let row = sqlx::query(
        "SELECT u.id, u.email
         FROM sessions s JOIN users u ON u.id = s.user_id
         WHERE s.token_hash = ? AND s.expires_at > ?",
    )
    .bind(hash_token(token))
    .bind(now_ms())
    .fetch_optional(&state.pool)
    .await
    .map_err(|_| ApiError::Internal)?;

    let Some(row) = row else {
        return Err(ApiError::Unauthorized);
    };
    Ok(User {
        id: row.get("id"),
        email: row.get("email"),
    })
}

pub(crate) fn bearer_token(headers: &HeaderMap) -> Option<&str> {
    headers
        .get("authorization")
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.strip_prefix("Bearer "))
}

// ---------- handlers ----------

async fn health() -> &'static str {
    "ok"
}

async fn register(
    State(state): State<AppState>,
    Json(req): Json<RegisterReq>,
) -> Result<(StatusCode, Json<User>), ApiError> {
    let email = req.email.trim().to_lowercase();
    if email.is_empty() || !email.contains('@') {
        return Err(ApiError::BadRequest("valid email required".into()));
    }
    if req.password.len() < 8 {
        return Err(ApiError::BadRequest("password must be at least 8 characters".into()));
    }

    let existing = sqlx::query("SELECT id FROM users WHERE email = ?")
        .bind(&email)
        .fetch_optional(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?;
    if existing.is_some() {
        return Err(ApiError::Conflict("email already registered".into()));
    }

    let hash = hash_password(&req.password)?;
    let id = generate_token();
    sqlx::query("INSERT INTO users (id, email, password_hash, created_at) VALUES (?, ?, ?, ?)")
        .bind(&id)
        .bind(&email)
        .bind(&hash)
        .bind(now_ms())
        .execute(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?;

    Ok((StatusCode::CREATED, Json(User { id, email })))
}

async fn login(
    State(state): State<AppState>,
    Json(req): Json<LoginReq>,
) -> Result<Json<LoginResp>, ApiError> {
    let email = req.email.trim().to_lowercase();
    let row = sqlx::query("SELECT id, email, password_hash FROM users WHERE email = ?")
        .bind(&email)
        .fetch_optional(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?;

    // Same error whether the email is unknown or the password is wrong.
    let Some(row) = row else {
        return Err(ApiError::Unauthorized);
    };
    let id: String = row.get("id");
    let email: String = row.get("email");
    let hash: String = row.get("password_hash");
    if !verify_password(&req.password, &hash) {
        return Err(ApiError::Unauthorized);
    }

    // Password is correct. If MFA is enabled, stop here and hand back a
    // short-lived challenge instead of a session token.
    if crate::mfa::enabled_for(&state.pool, &id).await? {
        let mfa_token = crate::mfa::issue_challenge(&state.pool, &id).await?;
        return Ok(Json(LoginResp {
            token: None,
            user: None,
            mfa_required: Some(true),
            mfa_token: Some(mfa_token),
        }));
    }

    let token = issue_session(&state.pool, &id).await?;

    Ok(Json(LoginResp {
        token: Some(token),
        user: Some(User { id, email }),
        mfa_required: None,
        mfa_token: None,
    }))
}

async fn me(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<User>, ApiError> {
    Ok(Json(authenticate(&state, &headers).await?))
}

/// Exchange a valid session token for a fresh one. The old token is deleted in
/// the same transaction, so rotation is single-use: two concurrent callers can
/// never both come away with a live token, and a copied token dies at the first
/// legitimate refresh.
async fn refresh(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<TokenResp>, ApiError> {
    let user = authenticate(&state, &headers).await?;
    let old = bearer_token(&headers).ok_or(ApiError::Unauthorized)?;

    let mut tx = state.pool.begin().await.map_err(|_| ApiError::Internal)?;

    // Read the current window before deleting: the replacement inherits it, so
    // renewing does not extend the session's lifetime.
    let row = sqlx::query("SELECT created_at, expires_at FROM sessions WHERE token_hash = ?")
        .bind(hash_token(old))
        .fetch_optional(&mut *tx)
        .await
        .map_err(|_| ApiError::Internal)?;
    let Some(row) = row else {
        return Err(ApiError::Unauthorized);
    };
    let created_at: i64 = row.get("created_at");
    let expires_at: i64 = row.get("expires_at");

    let deleted = sqlx::query("DELETE FROM sessions WHERE token_hash = ?")
        .bind(hash_token(old))
        .execute(&mut *tx)
        .await
        .map_err(|_| ApiError::Internal)?;
    if deleted.rows_affected() == 0 {
        // A concurrent refresh already spent this token. `tx` is dropped
        // without commit, so the DELETE rolls back and nothing is left live.
        return Err(ApiError::Unauthorized);
    }

    let token = issue_session_with(&mut *tx, &user.id, created_at, expires_at).await?;
    tx.commit().await.map_err(|_| ApiError::Internal)?;

    Ok(Json(TokenResp { token, user }))
}

async fn logout(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<StatusCode, ApiError> {
    let Some(token) = bearer_token(&headers) else {
        return Err(ApiError::Unauthorized);
    };
    sqlx::query("DELETE FROM sessions WHERE token_hash = ?")
        .bind(hash_token(token))
        .execute(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?;
    Ok(StatusCode::NO_CONTENT)
}
