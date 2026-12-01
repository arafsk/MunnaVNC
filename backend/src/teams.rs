//! Teams: organizations, memberships, and role-based access.
//!
//! Roles are ordered `owner > admin > member`:
//! - `owner`  — everything, including deleting the org and changing roles.
//! - `admin`  — add and remove non-admin members.
//! - `member` — read the org and its member list.
//!
//! A member may always remove themselves (leave), except the owner.

use axum::{
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
    routing::{get, patch, post},
    Json, Router,
};
use serde::{Deserialize, Serialize};
use sqlx::{Row, SqlitePool};

use crate::auth::{self, ApiError, AppState};

pub(crate) const ROLE_OWNER: &str = "owner";
const ROLE_ADMIN: &str = "admin";
const ROLE_MEMBER: &str = "member";

/// Routes for org/team management, merged into the main router before state.
pub(crate) fn routes() -> Router<AppState> {
    Router::new()
        .route("/orgs", post(create_org).get(list_orgs))
        .route("/orgs/{id}", get(get_org).patch(rename_org).delete(delete_org))
        .route("/orgs/{id}/members", post(add_member))
        .route(
            "/orgs/{id}/members/{user_id}",
            patch(change_role).delete(remove_member),
        )
}

fn rank(role: &str) -> u8 {
    match role {
        ROLE_OWNER => 3,
        ROLE_ADMIN => 2,
        ROLE_MEMBER => 1,
        _ => 0,
    }
}

async fn member_role(
    pool: &SqlitePool,
    org_id: &str,
    user_id: &str,
) -> Result<Option<String>, ApiError> {
    let row = sqlx::query("SELECT role FROM org_members WHERE org_id = ? AND user_id = ?")
        .bind(org_id)
        .bind(user_id)
        .fetch_optional(pool)
        .await
        .map_err(|_| ApiError::Internal)?;
    Ok(row.map(|r| r.get::<String, _>("role")))
}

/// The caller's role in the org, or `Forbidden` if they are not a member.
async fn require_member(
    pool: &SqlitePool,
    org_id: &str,
    user_id: &str,
) -> Result<String, ApiError> {
    let role = member_role(pool, org_id, user_id)
        .await?
        .ok_or(ApiError::Forbidden)?;
    // A stored role outside the known set is corruption, not a low rank.
    if rank(&role) == 0 {
        return Err(ApiError::Internal);
    }
    Ok(role)
}

/// Validate a role that can be assigned to a member (not `owner`).
fn assignable_role(role: &str) -> Result<(), ApiError> {
    if matches!(role, ROLE_ADMIN | ROLE_MEMBER) {
        Ok(())
    } else {
        Err(ApiError::BadRequest(
            "role must be admin or member".into(),
        ))
    }
}

/// The id of an org both users belong to, if any.
///
/// This is the single "do they share a team" predicate in the backend: the
/// device registry binds every grant to one such org, so a grant can never be
/// re-armed by a team that did not exist when it was made. The oldest common
/// org wins, so the same pair always resolves to the same team.
pub(crate) async fn common_org(
    pool: &SqlitePool,
    a: &str,
    b: &str,
) -> Result<Option<String>, ApiError> {
    let row = sqlx::query(
        "SELECT o.id FROM orgs o
         JOIN org_members x ON x.org_id = o.id AND x.user_id = ?
         JOIN org_members y ON y.org_id = o.id AND y.user_id = ?
         ORDER BY o.created_at, o.id
         LIMIT 1",
    )
    .bind(a)
    .bind(b)
    .fetch_optional(pool)
    .await
    .map_err(|_| ApiError::Internal)?;
    Ok(row.map(|r| r.get::<String, _>("id")))
}

/// Whether `user_id` is a member of `org_id`.
pub(crate) async fn is_member(
    pool: &SqlitePool,
    org_id: &str,
    user_id: &str,
) -> Result<bool, ApiError> {
    Ok(member_role(pool, org_id, user_id).await?.is_some())
}

async fn org_exists(pool: &SqlitePool, org_id: &str) -> Result<bool, ApiError> {
    let row = sqlx::query("SELECT 1 FROM orgs WHERE id = ?")
        .bind(org_id)
        .fetch_optional(pool)
        .await
        .map_err(|_| ApiError::Internal)?;
    Ok(row.is_some())
}

// ---------- types ----------

#[derive(Serialize)]
struct Org {
    id: String,
    name: String,
    role: String,
    created_at: i64,
}

#[derive(Serialize)]
struct Member {
    user_id: String,
    email: String,
    role: String,
}

#[derive(Serialize)]
struct OrgDetail {
    id: String,
    name: String,
    role: String,
    members: Vec<Member>,
}

// ---------- handlers ----------

#[derive(Deserialize)]
struct CreateOrgReq {
    name: String,
}

async fn create_org(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(req): Json<CreateOrgReq>,
) -> Result<(StatusCode, Json<Org>), ApiError> {
    let user = auth::authenticate(&state, &headers).await?;
    let name = req.name.trim().to_string();
    if name.is_empty() {
        return Err(ApiError::BadRequest("org name required".into()));
    }

    let id = auth::generate_token();
    let now = auth::now_ms();

    let mut tx = state.pool.begin().await.map_err(|_| ApiError::Internal)?;
    sqlx::query("INSERT INTO orgs (id, name, created_at) VALUES (?, ?, ?)")
        .bind(&id)
        .bind(&name)
        .bind(now)
        .execute(&mut *tx)
        .await
        .map_err(|_| ApiError::Internal)?;
    sqlx::query(
        "INSERT INTO org_members (org_id, user_id, role, created_at) VALUES (?, ?, ?, ?)",
    )
    .bind(&id)
    .bind(&user.id)
    .bind(ROLE_OWNER)
    .bind(now)
    .execute(&mut *tx)
    .await
    .map_err(|_| ApiError::Internal)?;
    tx.commit().await.map_err(|_| ApiError::Internal)?;

    Ok((
        StatusCode::CREATED,
        Json(Org {
            id,
            name,
            role: ROLE_OWNER.to_string(),
            created_at: now,
        }),
    ))
}

async fn list_orgs(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<Vec<Org>>, ApiError> {
    let user = auth::authenticate(&state, &headers).await?;
    let rows = sqlx::query(
        "SELECT o.id, o.name, o.created_at, m.role
         FROM orgs o JOIN org_members m ON m.org_id = o.id
         WHERE m.user_id = ?
         ORDER BY o.created_at",
    )
    .bind(&user.id)
    .fetch_all(&state.pool)
    .await
    .map_err(|_| ApiError::Internal)?;

    let orgs = rows
        .into_iter()
        .map(|r| Org {
            id: r.get("id"),
            name: r.get("name"),
            role: r.get("role"),
            created_at: r.get("created_at"),
        })
        .collect();
    Ok(Json(orgs))
}

async fn get_org(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(id): Path<String>,
) -> Result<Json<OrgDetail>, ApiError> {
    let user = auth::authenticate(&state, &headers).await?;
    let Some(role) = member_role(&state.pool, &id, &user.id).await? else {
        return if org_exists(&state.pool, &id).await? {
            Err(ApiError::Forbidden)
        } else {
            Err(ApiError::NotFound)
        };
    };

    let name: String = sqlx::query("SELECT name FROM orgs WHERE id = ?")
        .bind(&id)
        .fetch_one(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?
        .get("name");

    let rows = sqlx::query(
        "SELECT m.user_id, u.email, m.role
         FROM org_members m JOIN users u ON u.id = m.user_id
         WHERE m.org_id = ?
         ORDER BY m.created_at",
    )
    .bind(&id)
    .fetch_all(&state.pool)
    .await
    .map_err(|_| ApiError::Internal)?;

    let members = rows
        .into_iter()
        .map(|r| Member {
            user_id: r.get("user_id"),
            email: r.get("email"),
            role: r.get("role"),
        })
        .collect();

    Ok(Json(OrgDetail {
        id,
        name,
        role,
        members,
    }))
}

#[derive(Deserialize)]
struct RenameOrgReq {
    name: String,
}

async fn rename_org(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(id): Path<String>,
    Json(req): Json<RenameOrgReq>,
) -> Result<StatusCode, ApiError> {
    let user = auth::authenticate(&state, &headers).await?;
    let role = require_member(&state.pool, &id, &user.id).await?;
    if rank(&role) < rank(ROLE_ADMIN) {
        return Err(ApiError::Forbidden);
    }

    let name = req.name.trim();
    if name.is_empty() {
        return Err(ApiError::BadRequest("org name required".into()));
    }
    sqlx::query("UPDATE orgs SET name = ? WHERE id = ?")
        .bind(name)
        .bind(&id)
        .execute(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?;

    Ok(StatusCode::NO_CONTENT)
}

#[derive(Deserialize)]
struct AddMemberReq {
    email: String,
    #[serde(default)]
    role: Option<String>,
}

async fn add_member(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(org_id): Path<String>,
    Json(req): Json<AddMemberReq>,
) -> Result<(StatusCode, Json<Member>), ApiError> {
    let caller = auth::authenticate(&state, &headers).await?;
    let caller_role = require_member(&state.pool, &org_id, &caller.id).await?;
    if rank(&caller_role) < rank(ROLE_ADMIN) {
        return Err(ApiError::Forbidden);
    }

    let role = req.role.unwrap_or_else(|| ROLE_MEMBER.to_string());
    assignable_role(&role)?;
    // An admin cannot grant admin; the caller must strictly outrank the role.
    if rank(&caller_role) <= rank(&role) {
        return Err(ApiError::Forbidden);
    }

    let email = req.email.trim().to_lowercase();
    let target = sqlx::query("SELECT id, email FROM users WHERE email = ?")
        .bind(&email)
        .fetch_optional(&state.pool)
        .await
        .map_err(|_| ApiError::Internal)?;
    // The address may not have an account here. That is a plain "not on this
    // server" answer rather than a 404: an admin of some team should not be
    // able to use this endpoint to find out which addresses have accounts.
    let Some(target) = target else {
        return Err(ApiError::BadRequest(
            "that address is not on this server yet — they have to sign up first".into(),
        ));
    };
    let target_id: String = target.get("id");
    let target_email: String = target.get("email");

    if member_role(&state.pool, &org_id, &target_id)
        .await?
        .is_some()
    {
        return Err(ApiError::Conflict("already a member".into()));
    }

    sqlx::query(
        "INSERT INTO org_members (org_id, user_id, role, created_at) VALUES (?, ?, ?, ?)",
    )
    .bind(&org_id)
    .bind(&target_id)
    .bind(&role)
    .bind(auth::now_ms())
    .execute(&state.pool)
    .await
    .map_err(|_| ApiError::Internal)?;

    Ok((
        StatusCode::CREATED,
        Json(Member {
            user_id: target_id,
            email: target_email,
            role,
        }),
    ))
}

#[derive(Deserialize)]
struct ChangeRoleReq {
    role: String,
}

async fn change_role(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path((org_id, user_id)): Path<(String, String)>,
    Json(req): Json<ChangeRoleReq>,
) -> Result<StatusCode, ApiError> {
    let caller = auth::authenticate(&state, &headers).await?;
    let caller_role = require_member(&state.pool, &org_id, &caller.id).await?;
    // Only the owner can change roles.
    if caller_role != ROLE_OWNER {
        return Err(ApiError::Forbidden);
    }

    let target_role = member_role(&state.pool, &org_id, &user_id)
        .await?
        .ok_or(ApiError::NotFound)?;

    match req.role.as_str() {
        ROLE_OWNER => {
            // Transfer ownership: the target becomes owner, the caller steps
            // down to admin, so an org always has exactly one owner.
            if user_id == caller.id || target_role == ROLE_OWNER {
                return Err(ApiError::Conflict("already the owner".into()));
            }
            let mut tx = state.pool.begin().await.map_err(|_| ApiError::Internal)?;
            sqlx::query("UPDATE org_members SET role = ? WHERE org_id = ? AND user_id = ?")
                .bind(ROLE_OWNER)
                .bind(&org_id)
                .bind(&user_id)
                .execute(&mut *tx)
                .await
                .map_err(|_| ApiError::Internal)?;
            sqlx::query("UPDATE org_members SET role = ? WHERE org_id = ? AND user_id = ?")
                .bind(ROLE_ADMIN)
                .bind(&org_id)
                .bind(&caller.id)
                .execute(&mut *tx)
                .await
                .map_err(|_| ApiError::Internal)?;
            tx.commit().await.map_err(|_| ApiError::Internal)?;
        }
        role => {
            assignable_role(role)?;
            if target_role == ROLE_OWNER {
                return Err(ApiError::Conflict("cannot change the owner's role".into()));
            }
            sqlx::query("UPDATE org_members SET role = ? WHERE org_id = ? AND user_id = ?")
                .bind(role)
                .bind(&org_id)
                .bind(&user_id)
                .execute(&state.pool)
                .await
                .map_err(|_| ApiError::Internal)?;
        }
    }

    Ok(StatusCode::NO_CONTENT)
}

async fn remove_member(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path((org_id, user_id)): Path<(String, String)>,
) -> Result<StatusCode, ApiError> {
    let caller = auth::authenticate(&state, &headers).await?;
    let caller_role = require_member(&state.pool, &org_id, &caller.id).await?;

    let target_role = member_role(&state.pool, &org_id, &user_id)
        .await?
        .ok_or(ApiError::NotFound)?;

    if target_role == ROLE_OWNER {
        return Err(ApiError::Conflict("cannot remove the owner".into()));
    }

    // Leaving is always allowed; otherwise you need admin and must outrank the target.
    if caller.id != user_id {
        if rank(&caller_role) < rank(ROLE_ADMIN) {
            return Err(ApiError::Forbidden);
        }
        if caller_role != ROLE_OWNER && rank(&caller_role) <= rank(&target_role) {
            return Err(ApiError::Forbidden);
        }
    }

    let mut tx = state.pool.begin().await.map_err(|_| ApiError::Internal)?;
    sqlx::query("DELETE FROM org_members WHERE org_id = ? AND user_id = ?")
        .bind(&org_id)
        .bind(&user_id)
        .execute(&mut *tx)
        .await
        .map_err(|_| ApiError::Internal)?;
    // A grant made through this org dies with the membership. Dropping the row
    // (instead of only ignoring it) is what makes the revoke durable: neither
    // re-adding the member nor creating a new team can re-arm it.
    sqlx::query(
        "DELETE FROM device_shares
         WHERE org_id = ?
           AND (user_id = ? OR device_id IN (SELECT id FROM devices WHERE owner_id = ?))",
    )
    .bind(&org_id)
    .bind(&user_id)
    .bind(&user_id)
    .execute(&mut *tx)
    .await
    .map_err(|_| ApiError::Internal)?;
    tx.commit().await.map_err(|_| ApiError::Internal)?;

    Ok(StatusCode::NO_CONTENT)
}

async fn delete_org(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(id): Path<String>,
) -> Result<StatusCode, ApiError> {
    let user = auth::authenticate(&state, &headers).await?;
    let role = require_member(&state.pool, &id, &user.id).await?;
    if role != ROLE_OWNER {
        return Err(ApiError::Forbidden);
    }

    let mut tx = state.pool.begin().await.map_err(|_| ApiError::Internal)?;
    sqlx::query("DELETE FROM org_members WHERE org_id = ?")
        .bind(&id)
        .execute(&mut *tx)
        .await
        .map_err(|_| ApiError::Internal)?;
    // Grants bound to this org go with it.
    sqlx::query("DELETE FROM device_shares WHERE org_id = ?")
        .bind(&id)
        .execute(&mut *tx)
        .await
        .map_err(|_| ApiError::Internal)?;
    sqlx::query("DELETE FROM orgs WHERE id = ?")
        .bind(&id)
        .execute(&mut *tx)
        .await
        .map_err(|_| ApiError::Internal)?;
    tx.commit().await.map_err(|_| ApiError::Internal)?;

    Ok(StatusCode::NO_CONTENT)
}
