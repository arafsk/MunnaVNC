//! TOTP multi-factor auth: enroll, confirm, and the second step of login.
//!
//! Hardening: a challenge is single-use and capped at `MAX_MFA_ATTEMPTS`
//! guesses, and each user records the last accepted TOTP step so a captured
//! code cannot be replayed inside its validity window.

use axum::{
    extract::State,
    http::{HeaderMap, StatusCode},
    routing::post,
    Json, Router,
};
use serde::{Deserialize, Serialize};
use sqlx::{Row, SqlitePool};
use totp_rs::{Algorithm, Secret, Totp};

use crate::auth::{self, ApiError, AppState, User};

const MFA_CHALLENGE_TTL_MS: i64 = 5 * 60 * 1000; // 5 minutes
const MAX_MFA_ATTEMPTS: i64 = 5;

/// MFA routes. The caller merges these into the main router before `.with_state`.
pub(crate) fn routes() -> Router<AppState> {
    Router::new()
        .route("/mfa/enroll", post(enroll))
        .route("/mfa/confirm", post(confirm))
        .route("/mfa/login", post(mfa_login))
}

fn totp_for(secret_b32: &str, account: &str) -> Result<Totp, ApiError> {
    let secret = Secret::try_from_base32(secret_b32).map_err(|_| ApiError::Internal)?;
    totp_rs::Builder::new()
        .with_algorithm(Algorithm::SHA1)
        .with_digits(6)
        .with_skew(1)
        .with_step_duration(30)
        .with_secret(secret)
        .with_account_name(account)
        .with_issuer(Some("MunnaVNC"))
        .build()
        .map_err(|_| ApiError::Internal)
}

/// Is TOTP enabled for this user?
pub(crate) async fn enabled_for(pool: &SqlitePool, user_id: &str) -> Result<bool, ApiError> {
    let row = sqlx::query("SELECT enabled FROM totp_secrets WHERE user_id = ?")
        .bind(user_id)
        .fetch_optional(pool)
        .await
        .map_err(|_| ApiError::Internal)?;
    Ok(row
        .map(|r| r.get::<i64, _>("enabled") != 0)
        .unwrap_or(false))
}

/// Issue a short-lived challenge token for the MFA step of login.
pub(crate) async fn issue_challenge(pool: &SqlitePool, user_id: &str) -> Result<String, ApiError> {
    // Opportunistic cleanup so expired challenges do not accumulate.
    let _ = sqlx::query("DELETE FROM mfa_challenges WHERE expires_at <= ?")
        .bind(auth::now_ms())
        .execute(pool)
        .await;

    let token = auth::generate_token();
    sqlx::query("INSERT INTO mfa_challenges (token_hash, user_id, expires_at) VALUES (?, ?, ?)")
        .bind(auth::hash_token(&token))
        .bind(user_id)
        .bind(auth::now_ms() + MFA_CHALLENGE_TTL_MS)
        .execute(pool)
        .await
        .map_err(|_| ApiError::Internal)?;
    Ok(token)
}

/// Complete the MFA login step: verify the code and issue a real session token.
pub(crate) async fn exchange_challenge_for_session(
    pool: &SqlitePool,
    challenge_token: &str,
    code: &str,
) -> Result<(String, User), ApiError> {
    let token_hash = auth::hash_token(challenge_token);
    let row = sqlx::query(
        "SELECT c.user_id, u.email, c.attempts
         FROM mfa_challenges c JOIN users u ON u.id = c.user_id
         WHERE c.token_hash = ? AND c.expires_at > ?",
    )
    .bind(&token_hash)
    .bind(auth::now_ms())
    .fetch_optional(pool)
    .await
    .map_err(|_| ApiError::Internal)?;

    let Some(row) = row else {
        return Err(ApiError::Unauthorized);
    };
    let user_id: String = row.get("user_id");
    let email: String = row.get("email");
    let attempts: i64 = row.get("attempts");

    let secret_row =
        sqlx::query("SELECT secret, last_step FROM totp_secrets WHERE user_id = ? AND enabled = 1")
            .bind(&user_id)
            .fetch_optional(pool)
            .await
            .map_err(|_| ApiError::Internal)?;
    let Some(secret_row) = secret_row else {
        return Err(ApiError::Unauthorized);
    };
    let secret: String = secret_row.get("secret");
    let last_step: i64 = secret_row.get("last_step");

    // Accept only a code from a step newer than the last one we consumed, so a
    // captured code cannot be replayed within the skew window.
    match totp_for(&secret, &email)?.check_current(code) {
        Some(step) if (step as i64) > last_step => {
            sqlx::query("DELETE FROM mfa_challenges WHERE token_hash = ?")
                .bind(&token_hash)
                .execute(pool)
                .await
                .map_err(|_| ApiError::Internal)?;
            sqlx::query("UPDATE totp_secrets SET last_step = ? WHERE user_id = ?")
                .bind(step as i64)
                .bind(&user_id)
                .execute(pool)
                .await
                .map_err(|_| ApiError::Internal)?;

            let session = auth::issue_session(pool, &user_id).await?;
            Ok((session, User { id: user_id, email }))
        }
        _ => {
            // Count the failure; burn the challenge once the cap is reached.
            let attempts = attempts + 1;
            if attempts >= MAX_MFA_ATTEMPTS {
                sqlx::query("DELETE FROM mfa_challenges WHERE token_hash = ?")
                    .bind(&token_hash)
                    .execute(pool)
                    .await
                    .map_err(|_| ApiError::Internal)?;
            } else {
                sqlx::query("UPDATE mfa_challenges SET attempts = ? WHERE token_hash = ?")
                    .bind(attempts)
                    .bind(&token_hash)
                    .execute(pool)
                    .await
                    .map_err(|_| ApiError::Internal)?;
            }
            Err(ApiError::Unauthorized)
        }
    }
}

// ---------- handlers ----------

#[derive(Serialize)]
struct EnrollResp {
    secret: String,
    url: String,
}

async fn enroll(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<EnrollResp>, ApiError> {
    let user = auth::authenticate(&state, &headers).await?;

    // Re-enrolling would otherwise silently disable active MFA. Changing an
    // active factor needs a recovery flow (not implemented), so refuse.
    if enabled_for(&state.pool, &user.id).await? {
        return Err(ApiError::Conflict("MFA is already enabled".into()));
    }

    let secret = Secret::generate();
    let b32 = secret.to_base32();
    let url = totp_for(&b32, &user.email)?
        .to_url()
        .map_err(|_| ApiError::Internal)?;

    // Upsert: an unconfirmed enrollment can be replaced.
    sqlx::query(
        "INSERT INTO totp_secrets (user_id, secret, enabled, last_step) VALUES (?, ?, 0, 0)
         ON CONFLICT(user_id) DO UPDATE SET secret = excluded.secret, enabled = 0, last_step = 0",
    )
    .bind(&user.id)
    .bind(&b32)
    .execute(&state.pool)
    .await
    .map_err(|_| ApiError::Internal)?;

    Ok(Json(EnrollResp { secret: b32, url }))
}

#[derive(Deserialize)]
struct ConfirmReq {
    code: String,
}

async fn confirm(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(req): Json<ConfirmReq>,
) -> Result<StatusCode, ApiError> {
    let user = auth::authenticate(&state, &headers).await?;

    let row = sqlx::query("SELECT secret, enabled FROM totp_secrets WHERE user_id = ?")
        .bind(&user.id)
        .fetch_optional(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?;
    let Some(row) = row else {
        return Err(ApiError::BadRequest("enroll first".into()));
    };
    if row.get::<i64, _>("enabled") != 0 {
        return Err(ApiError::Conflict("MFA already enabled".into()));
    }
    let secret: String = row.get("secret");
    if totp_for(&secret, &user.email)?
        .check_current(&req.code)
        .is_none()
    {
        return Err(ApiError::Unauthorized);
    }

    sqlx::query("UPDATE totp_secrets SET enabled = 1 WHERE user_id = ?")
        .bind(&user.id)
        .execute(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?;

    // Enabling a second factor must also invalidate sessions created with the
    // password alone, or a stolen password keeps a live session forever (and
    // rotation would keep renewing it). The session doing the enrollment stays.
    if let Some(current) = auth::bearer_token(&headers) {
        sqlx::query("DELETE FROM sessions WHERE user_id = ? AND token_hash <> ?")
            .bind(&user.id)
            .bind(auth::hash_token(current))
            .execute(&state.pool)
            .await
            .map_err(|_| ApiError::Internal)?;
    }

    Ok(StatusCode::NO_CONTENT)
}

#[derive(Deserialize)]
struct MfaLoginReq {
    mfa_token: String,
    code: String,
}

#[derive(Serialize)]
struct MfaLoginResp {
    token: String,
    user: User,
}

async fn mfa_login(
    State(state): State<AppState>,
    Json(req): Json<MfaLoginReq>,
) -> Result<Json<MfaLoginResp>, ApiError> {
    let (token, user) =
        exchange_challenge_for_session(&state.pool, &req.mfa_token, &req.code).await?;
    Ok(Json(MfaLoginResp { token, user }))
}
