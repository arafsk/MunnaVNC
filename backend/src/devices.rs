//! Cloud device registry: devices owned by an account and shared per user.
//!
//! A grant is bound to the org it was made through and is re-checked on every
//! read: it only counts while the device owner and the grantee are still
//! members of that org. Removing someone from the team therefore revokes
//! device access at once, and it revokes it *durably* — the grant row is
//! dropped with the membership, so neither re-adding the member nor creating
//! a new team can re-arm it.

use axum::{
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
    routing::{patch, post},
    Json, Router,
};
use serde::{Deserialize, Serialize};
use sqlx::{Row, SqlitePool};

use crate::auth::{self, ApiError, AppState};
use crate::teams::{self, ROLE_OWNER};

const PERM_VIEW: &str = "view";
const PERM_CONTROL: &str = "control";

/// One message for "no such account" and "no team in common": the endpoint
/// must not be an oracle for which addresses have accounts.
const NO_SHARED_TEAM: &str =
    "that address shares no team with you — they have to join one of your teams first";

pub(crate) fn routes() -> Router<AppState> {
    Router::new()
        .route("/devices", post(create_device).get(list_devices))
        .route("/devices/{id}", patch(update_device).delete(delete_device))
        .route("/devices/{id}/shares", post(share_device).get(list_shares))
        .route(
            "/devices/{id}/shares/{user_id}",
            patch(update_share).delete(revoke_share),
        )
        .route("/devices/{id}/relay", post(relay_offer))
        .route("/devices/{id}/relay/ticket", post(relay_ticket))
}

// ---------- types ----------

#[derive(Serialize)]
struct Device {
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
    /// The team to grant through. When omitted the oldest team both of them
    /// belong to is used.
    #[serde(default)]
    org_id: Option<String>,
}

#[derive(Serialize)]
struct Share {
    pub user_id: String,
    pub email: String,
    pub permission: String,
    /// The team the grant was made through.
    pub org_id: String,
    pub org_name: Option<String>,
    /// Whether the grant still grants access.
    pub active: bool,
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

    // A grant counts while the owner and the viewer are still members of the
    // org it was made through. Both joins are on the org_members primary key,
    // so the predicate cannot duplicate a row.
    let shared = sqlx::query(
        "SELECT d.id, d.name, d.host, d.port, d.owner_id, u.email AS owner_email,
                s.permission AS permission
         FROM devices d
         JOIN users u ON u.id = d.owner_id
         JOIN device_shares s ON s.device_id = d.id AND s.user_id = ?
         JOIN org_members viewer ON viewer.org_id = s.org_id AND viewer.user_id = ?
         JOIN org_members owner ON owner.org_id = s.org_id AND owner.user_id = d.owner_id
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

    // Only the fields that were sent are written, so two concurrent patches
    // cannot revert each other's change.
    let name = match req.name {
        Some(name) => Some(clean_name(&name)?),
        None => None,
    };
    let host = match req.host {
        Some(host) => Some(clean_host(&host)?),
        None => None,
    };
    let port = match req.port {
        Some(port) => Some(clean_port(port)?),
        None => None,
    };

    sqlx::query(
        "UPDATE devices
         SET name = COALESCE(?, name),
             host = COALESCE(?, host),
             port = COALESCE(?, port),
             updated_at = ?
         WHERE id = ?",
    )
    .bind(&name)
    .bind(&host)
    .bind(port)
    .bind(auth::now_ms())
    .bind(&id)
    .execute(&state.pool)
    .await
    .map_err(|_| ApiError::Internal)?;

    let row = sqlx::query("SELECT name, host, port FROM devices WHERE id = ?")
        .bind(&id)
        .fetch_optional(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?
        .ok_or(ApiError::NotFound)?;

    Ok(Json(Device {
        id,
        name: row.get("name"),
        host: row.get("host"),
        port: row.get("port"),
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
    // An unknown address and a known address without a shared team answer the
    // same way, so this endpoint cannot be used to probe for accounts.
    let Some(target) = target else {
        return Err(ApiError::BadRequest(NO_SHARED_TEAM.into()));
    };
    let target_id: String = target.get("id");

    if target_id == owner.id {
        return Err(ApiError::BadRequest(
            "the device already belongs to you".into(),
        ));
    }

    // The grant is bound to one org, so it can only be re-armed by joining
    // that same org again — and leaving it deletes the grant outright.
    let org_id = match req.org_id {
        Some(org_id) => {
            let owner_in = teams::is_member(&state.pool, &org_id, &owner.id).await?;
            let target_in = teams::is_member(&state.pool, &org_id, &target_id).await?;
            if !owner_in || !target_in {
                // The team was named, so say what is wrong with it: the
                // address may well share another team with the owner.
                return Err(ApiError::BadRequest(
                    "that address is not in the team this grant was made through".into(),
                ));
            }
            org_id
        }
        None => match teams::common_org(&state.pool, &owner.id, &target_id).await? {
            Some(org_id) => org_id,
            None => return Err(ApiError::BadRequest(NO_SHARED_TEAM.into())),
        },
    };

    // Re-sharing updates the permission and the team instead of failing.
    sqlx::query(
        "INSERT INTO device_shares (device_id, user_id, org_id, permission, created_at)
         VALUES (?, ?, ?, ?, ?)
         ON CONFLICT(device_id, user_id) DO UPDATE SET
             permission = excluded.permission,
             org_id = excluded.org_id",
    )
    .bind(&id)
    .bind(&target_id)
    .bind(&org_id)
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

    // A grant that lost its team (or the owner left it) is listed as inactive
    // rather than silently dropped: the owner has to see that access ended.
    let rows = sqlx::query(
        "SELECT s.user_id, u.email, s.permission, s.org_id, o.name AS org_name,
                CASE WHEN EXISTS (SELECT 1 FROM org_members m
                                  WHERE m.org_id = s.org_id AND m.user_id = s.user_id)
                      AND EXISTS (SELECT 1 FROM org_members m
                                  WHERE m.org_id = s.org_id AND m.user_id = d.owner_id)
                     THEN 1 ELSE 0 END AS active
         FROM device_shares s
         JOIN users u ON u.id = s.user_id
         JOIN devices d ON d.id = s.device_id
         LEFT JOIN orgs o ON o.id = s.org_id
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
                org_id: row.get("org_id"),
                org_name: row.get("org_name"),
                active: row.get::<i64, _>("active") != 0,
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

    let row = sqlx::query("SELECT org_id FROM device_shares WHERE device_id = ? AND user_id = ?")
        .bind(&id)
        .bind(&user_id)
        .fetch_optional(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?;
    let Some(row) = row else {
        return Err(ApiError::NotFound);
    };
    let org_id: String = row.get("org_id");

    // Upgrading someone who has left the team would re-arm the grant the
    // moment they come back.
    if !teams::is_member(&state.pool, &org_id, &user_id).await? {
        return Err(ApiError::BadRequest(
            "that person is no longer in the team this grant was made through".into(),
        ));
    }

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

// ---------- relay pairing ----------

/// How long a pairing ticket is good for.
const TICKET_TTL_SECONDS: i64 = 600;

/// The answer to a pairing request.
#[derive(Serialize)]
struct RelayTicket {
    /// The channel both sides of the session meet on.
    channel: String,
    /// The signed ticket that opens one half of the channel.
    ticket: String,
    /// Which half this ticket opens.
    side: String,
    /// Unix seconds after which the ticket is dead.
    expires_at: i64,
}

/// The answer to a pairing request: the session's own half, and the control
/// half beside it.
///
/// Chat and file transfer are a separate stream from the screen, so they get
/// their own channel: the RFB path then carries nothing but RFB. The control
/// channel id is derived from the session's channel, so the backend still
/// stores exactly one channel per device.
#[derive(Serialize)]
struct RelaySession {
    /// The session's own half, at the top level where it has always been.
    #[serde(flatten)]
    rfb: RelayTicket,
    /// The control half: chat and file transfer.
    control: RelayTicket,
}

/// The channel the control stream of a session meets on.
fn control_channel(channel: &str) -> String {
    format!("{channel}:control")
}

/// Mint one half of a channel.
fn mint_half(
    key: &[u8],
    channel: &str,
    side: munnavnc_ticket::Side,
    device: &str,
    expires_at: i64,
) -> RelayTicket {
    let payload = munnavnc_ticket::TicketPayload {
        channel: channel.to_string(),
        side,
        device: device.to_string(),
        exp: expires_at,
    };
    RelayTicket {
        channel: channel.to_string(),
        ticket: munnavnc_ticket::sign(&payload, key),
        side: side.as_str().to_string(),
        expires_at,
    }
}

/// The key the relay signs with, or a clear reason there is none.
fn relay_key(state: &AppState) -> Result<&[u8], ApiError> {
    state.relay_key.as_deref().ok_or_else(|| {
        ApiError::BadRequest(
            "this server has no relay key: set RELAY_TICKET_KEY to the same value the relay uses"
                .into(),
        )
    })
}

/// Offer a relay session for a device (the owner, or the running server).
///
/// The channel is rotated every time: a channel is used by one session only,
/// so a ticket that leaks cannot be replayed into a second session, and a
/// session that ended cannot be joined late.
async fn relay_offer(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(id): Path<String>,
) -> Result<Json<RelaySession>, ApiError> {
    let owner = auth::authenticate(&state, &headers).await?;
    require_owner(&state.pool, &id, &owner.id).await?;
    let key = relay_key(&state)?;

    let channel = auth::generate_token();
    let now = auth::now_ms();
    let expires_at = now / 1000 + TICKET_TTL_SECONDS;

    sqlx::query("UPDATE devices SET relay_channel = ?, relay_expires_at = ? WHERE id = ?")
        .bind(&channel)
        .bind(expires_at)
        .bind(&id)
        .execute(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?;

    let payload = munnavnc_ticket::TicketPayload {
        channel: channel.clone(),
        side: munnavnc_ticket::Side::Device,
        device: id.clone(),
        exp: expires_at,
    };

    Ok(Json(RelaySession {
        rfb: RelayTicket {
            channel: channel.clone(),
            ticket: munnavnc_ticket::sign(&payload, key),
            side: "device".into(),
            expires_at,
        },
        control: mint_half(
            key,
            &control_channel(&channel),
            munnavnc_ticket::Side::Device,
            &id,
            expires_at,
        ),
    }))
}

/// Ask for the viewer half of a device's relay session.
///
/// Only somebody with a live grant gets one: the grant is the permission, so
/// the check belongs here rather than at the relay.
async fn relay_ticket(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(id): Path<String>,
) -> Result<Json<RelaySession>, ApiError> {
    let user = auth::authenticate(&state, &headers).await?;
    let key = relay_key(&state)?;

    // The caller must have a grant that is live right now.
    let row = sqlx::query(
        "SELECT s.org_id, s.permission, d.relay_channel, d.relay_expires_at
         FROM device_shares s JOIN devices d ON d.id = s.device_id
         JOIN org_members viewer ON viewer.org_id = s.org_id AND viewer.user_id = ?
         JOIN org_members owner ON owner.org_id = s.org_id AND owner.user_id = d.owner_id
         WHERE s.device_id = ? AND s.user_id = ?",
    )
    .bind(&user.id)
    .bind(&id)
    .bind(&user.id)
    .fetch_optional(&state.pool)
    .await
    .map_err(|_| ApiError::Internal)?;

    let Some(row) = row else {
        return Err(ApiError::Forbidden);
    };

    let channel: Option<String> = row.get("relay_channel");
    let expires_at: Option<i64> = row.get("relay_expires_at");
    let now = auth::now_ms() / 1000;

    let (Some(channel), Some(expires_at)) = (channel, expires_at) else {
        return Err(ApiError::Conflict(
            "this device is not offering a relay session yet".into(),
        ));
    };
    if expires_at <= now {
        return Err(ApiError::Conflict(
            "this device's relay session has expired".into(),
        ));
    }

    let payload = munnavnc_ticket::TicketPayload {
        channel: channel.clone(),
        side: munnavnc_ticket::Side::Viewer,
        device: id.clone(),
        exp: expires_at,
    };

    Ok(Json(RelaySession {
        rfb: RelayTicket {
            channel: channel.clone(),
            ticket: munnavnc_ticket::sign(&payload, key),
            side: "viewer".into(),
            expires_at,
        },
        control: mint_half(
            key,
            &control_channel(&channel),
            munnavnc_ticket::Side::Viewer,
            &id,
            expires_at,
        ),
    }))
}
