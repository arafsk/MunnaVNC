//! Cloud device registry: devices owned by an account and shared per user.
//!
//! Access is re-checked on every read: a share only counts while the owner and
//! the viewer still belong to a common org. Removing someone from a team
//! therefore revokes device access immediately, with nothing to clean up.

use axum::{
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
    routing::{patch, post},
    Json, Router,
};
use serde::{Deserialize, Serialize};
use sqlx::{Row, SqlitePool};

use crate::auth::{self, ApiError, AppState};
use crate::teams;

pub(crate) const ROLE_OWNER: &str = "owner";
pub(crate) const PERM_VIEW: &str = "view";
pub(crate) const PERM_CONTROL: &str = "control";

pub(crate) fn routes() -> Router<AppState> {
    Router::new()
        .route("/devices", post(create_device).get(list_devices))
        .route("/devices/{id}", patch(update_device).delete(delete_device))
        .route("/devices/{id}/shares", post(share_device).get(list_shares))
        .route(
            "/devices/{id}/shares/{user_id}",
            patch(update_share).delete(revoke_share),
        )
}

// ---------- types ----------

#[derive(Serialize)]
pub(crate) struct Device {
    pub id: String,
    pub name: String,
    pub host: String,
    pub port: i64,
    pub owner_id: String,
    pub owner_email: String,
    /// `owner`, or the permission granted to the viewer (`view` / `control`).
    pub role: String,
}

#[derive(Deserialize)]
struct CreateDeviceReq {
    name: String,
    host: String,
    port: i64,
}

#[derive(Deserialize)]
struct UpdateDeviceReq {
    name: Option<String>,
    host: Option<String>,
    port: Option<i64>,
}

#[derive(Deserialize)]
struct ShareReq {
    email: String,
    permission: String,
}

#[derive(Serialize)]
pub(crate) struct Share {
    pub user_id: String,
    pub email: String,
    pub permission: String,
}

#[derive(Deserialize)]
struct UpdateShareReq {
    permission: String,
}

// ---------- validation ----------

fn clean_name(raw: &str) -> Result<String, ApiError> {
    let name = raw.trim();
    if name.is_empty() {
        return Err(ApiError::BadRequest("device name required".into()));
    }
    if name.chars().count() > 100 {
        return Err(ApiError::BadRequest(
            "device name must be at most 100 characters".into(),
        ));
    }
    Ok(name.to_string())
}

fn clean_host(raw: &str) -> Result<String, ApiError> {
    let host = raw.trim();
    if host.is_empty() {
        return Err(ApiError::BadRequest("device host required".into()));
    }
    if host.chars().count() > 255 {
        return Err(ApiError::BadRequest(
            "device host must be at most 255 characters".into(),
        ));
    }
    Ok(host.to_string())
}

fn clean_port(port: i64) -> Result<i64, ApiError> {
    if (1..=65535).contains(&port) {
        Ok(port)
    } else {
        Err(ApiError::BadRequest(
            "port must be between 1 and 65535".into(),
        ))
    }
}

fn clean_permission(raw: &str) -> Result<String, ApiError> {
    match raw {
        PERM_VIEW | PERM_CONTROL => Ok(raw.to_string()),
        _ => Err(ApiError::BadRequest(
            "permission must be view or control".into(),
        )),
    }
}

// ---------- helpers ----------

fn device_from_row(row: &sqlx::sqlite::SqliteRow, role: &str) -> Device {
    Device {
        id: row.get("id"),
        name: row.get("name"),
        host: row.get("host"),
        port: row.get("port"),
        owner_id: row.get("owner_id"),
        owner_email: row.get("owner_email"),
        role: role.to_string(),
    }
}

/// 404 for an unknown device, 403 when it exists but belongs to someone else.
async fn require_owner(pool: &SqlitePool, device_id: &str, user_id: &str) -> Result<(), ApiError> {
    let row = sqlx::query("SELECT owner_id FROM devices WHERE id = ?")
        .bind(device_id)
        .fetch_optional(pool)
        .await
        .map_err(|_| ApiError::Internal)?;
    let Some(row) = row else {
        return Err(ApiError::NotFound);
    };
    if row.get::<String, _>("owner_id") != user_id {
        return Err(ApiError::Forbidden);
    }
    Ok(())
}

// ---------- handlers ----------

async fn create_device(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(req): Json<CreateDeviceReq>,
) -> Result<(StatusCode, Json<Device>), ApiError> {
    let user = auth::authenticate(&state, &headers).await?;
    let name = clean_name(&req.name)?;
    let host = clean_host(&req.host)?;
    let port = clean_port(req.port)?;
    let id = auth::generate_token();
    let now = auth::now_ms();

    sqlx::query(
        "INSERT INTO devices (id, owner_id, name, host, port, created_at, updated_at)
         VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
    .bind(&id)
    .bind(&user.id)
    .bind(&name)
    .bind(&host)
    .bind(port)
    .bind(now)
    .bind(now)
    .execute(&state.pool)
    .await
    .map_err(|_| ApiError::Internal)?;

    Ok((
        StatusCode::CREATED,
        Json(Device {
            id,
            name,
            host,
            port,
            owner_id: user.id,
            owner_email: user.email,
            role: ROLE_OWNER.to_string(),
        }),
    ))
}

async fn list_devices(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<Vec<Device>>, ApiError> {
    let user = auth::authenticate(&state, &headers).await?;

    let owned = sqlx::query(
        "SELECT d.id, d.name, d.host, d.port, d.owner_id, u.email AS owner_email
         FROM devices d JOIN users u ON u.id = d.owner_id
         WHERE d.owner_id = ?
         ORDER BY d.name",
    )
    .bind(&user.id)
    .fetch_all(&state.pool)
    .await
    .map_err(|_| ApiError::Internal)?;

    // A share only counts while owner and viewer still share an org.
    let shared = sqlx::query(
        "SELECT d.id, d.name, d.host, d.port, d.owner_id, u.email AS owner_email,
                s.permission AS permission
         FROM devices d
         JOIN users u ON u.id = d.owner_id
         JOIN device_shares s ON s.device_id = d.id AND s.user_id = ?
         WHERE EXISTS (
             SELECT 1 FROM org_members a
             JOIN org_members b ON a.org_id = b.org_id
             WHERE a.user_id = d.owner_id AND b.user_id = ?
         )
         ORDER BY d.name",
    )
    .bind(&user.id)
    .bind(&user.id)
    .fetch_all(&state.pool)
    .await
    .map_err(|_| ApiError::Internal)?;

    let mut devices: Vec<Device> = owned
        .iter()
        .map(|row| device_from_row(row, ROLE_OWNER))
        .collect();
    devices.extend(shared.iter().map(|row| {
        let role: String = row.get("permission");
        device_from_row(row, &role)
    }));
    Ok(Json(devices))
}

async fn update_device(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(id): Path<String>,
    Json(req): Json<UpdateDeviceReq>,
) -> Result<Json<Device>, ApiError> {
    let user = auth::authenticate(&state, &headers).await?;
    require_owner(&state.pool, &id, &user.id).await?;

    let row = sqlx::query("SELECT name, host, port FROM devices WHERE id = ?")
        .bind(&id)
        .fetch_one(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?;
    let name: String = match req.name {
        Some(name) => clean_name(&name)?,
        None => row.get("name"),
    };
    let host: String = match req.host {
        Some(host) => clean_host(&host)?,
        None => row.get("host"),
    };
    let port: i64 = match req.port {
        Some(port) => clean_port(port)?,
        None => row.get("port"),
    };

    sqlx::query("UPDATE devices SET name = ?, host = ?, port = ?, updated_at = ? WHERE id = ?")
        .bind(&name)
        .bind(&host)
        .bind(port)
        .bind(auth::now_ms())
        .bind(&id)
        .execute(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?;

    Ok(Json(Device {
        id,
        name,
        host,
        port,
        owner_id: user.id,
        owner_email: user.email,
        role: ROLE_OWNER.to_string(),
    }))
}

async fn delete_device(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(id): Path<String>,
) -> Result<StatusCode, ApiError> {
    let user = auth::authenticate(&state, &headers).await?;
    require_owner(&state.pool, &id, &user.id).await?;

    // SQLite foreign keys are off by default, so drop the shares explicitly.
    let mut tx = state.pool.begin().await.map_err(|_| ApiError::Internal)?;
    sqlx::query("DELETE FROM device_shares WHERE device_id = ?")
        .bind(&id)
        .execute(&mut *tx)
        .await
        .map_err(|_| ApiError::Internal)?;
    sqlx::query("DELETE FROM devices WHERE id = ?")
        .bind(&id)
        .execute(&mut *tx)
        .await
        .map_err(|_| ApiError::Internal)?;
    tx.commit().await.map_err(|_| ApiError::Internal)?;

    Ok(StatusCode::NO_CONTENT)
}

async fn share_device(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(id): Path<String>,
    Json(req): Json<ShareReq>,
) -> Result<StatusCode, ApiError> {
    let owner = auth::authenticate(&state, &headers).await?;
    require_owner(&state.pool, &id, &owner.id).await?;
    let permission = clean_permission(&req.permission)?;

    let email = req.email.trim().to_lowercase();
    let target = sqlx::query("SELECT id FROM users WHERE email = ?")
        .bind(&email)
        .fetch_optional(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?;
    let Some(target) = target else {
        return Err(ApiError::NotFound);
    };
    let target_id: String = target.get("id");

    if target_id == owner.id {
        return Err(ApiError::BadRequest(
            "the device already belongs to you".into(),
        ));
    }
    if !teams::shares_org(&state.pool, &owner.id, &target_id).await? {
        return Err(ApiError::BadRequest(
            "devices can only be shared with members of a shared team".into(),
        ));
    }

    // Re-sharing updates the permission instead of failing.
    sqlx::query(
        "INSERT INTO device_shares (device_id, user_id, permission, created_at)
         VALUES (?, ?, ?, ?)
         ON CONFLICT(device_id, user_id) DO UPDATE SET permission = excluded.permission",
    )
    .bind(&id)
    .bind(&target_id)
    .bind(&permission)
    .bind(auth::now_ms())
    .execute(&state.pool)
    .await
    .map_err(|_| ApiError::Internal)?;

    Ok(StatusCode::NO_CONTENT)
}

/// Existing shares for a device. Owner-only: a viewer does not need the guest
/// list, and it would leak the team's other members.
async fn list_shares(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(id): Path<String>,
) -> Result<Json<Vec<Share>>, ApiError> {
    let owner = auth::authenticate(&state, &headers).await?;
    require_owner(&state.pool, &id, &owner.id).await?;

    let rows = sqlx::query(
        "SELECT s.user_id, u.email, s.permission
         FROM device_shares s JOIN users u ON u.id = s.user_id
         WHERE s.device_id = ?
         ORDER BY u.email",
    )
    .bind(&id)
    .fetch_all(&state.pool)
    .await
    .map_err(|_| ApiError::Internal)?;

    Ok(Json(
        rows.iter()
            .map(|row| Share {
                user_id: row.get("user_id"),
                email: row.get("email"),
                permission: row.get("permission"),
            })
            .collect(),
    ))
}

async fn update_share(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path((id, user_id)): Path<(String, String)>,
    Json(req): Json<UpdateShareReq>,
) -> Result<StatusCode, ApiError> {
    let owner = auth::authenticate(&state, &headers).await?;
    require_owner(&state.pool, &id, &owner.id).await?;
    let permission = clean_permission(&req.permission)?;

    let result = sqlx::query("UPDATE device_shares SET permission = ? WHERE device_id = ? AND user_id = ?")
        .bind(&permission)
        .bind(&id)
        .bind(&user_id)
        .execute(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?;
    if result.rows_affected() == 0 {
        return Err(ApiError::NotFound);
    }
    Ok(StatusCode::NO_CONTENT)
}

async fn revoke_share(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path((id, user_id)): Path<(String, String)>,
) -> Result<StatusCode, ApiError> {
    let owner = auth::authenticate(&state, &headers).await?;
    require_owner(&state.pool, &id, &owner.id).await?;

    let result = sqlx::query("DELETE FROM device_shares WHERE device_id = ? AND user_id = ?")
        .bind(&id)
        .bind(&user_id)
        .execute(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?;
    if result.rows_affected() == 0 {
        return Err(ApiError::NotFound);
    }
    Ok(StatusCode::NO_CONTENT)
}
