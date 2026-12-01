//! SQLite storage: connection and schema migrations.

use std::str::FromStr;

use sqlx::sqlite::{SqliteConnectOptions, SqlitePoolOptions};
use sqlx::{Row, SqlitePool};

pub async fn connect(url: &str) -> Result<SqlitePool, sqlx::Error> {
    // `create_if_missing` so a fresh deployment can start with an empty path.
    let options = SqliteConnectOptions::from_str(url)?.create_if_missing(true);
    SqlitePool::connect_with(options).await
}

/// In-memory database for tests. A single connection is required so every
/// query sees the same in-memory database (SQLite's default is one DB per
/// connection).
pub async fn connect_in_memory() -> Result<SqlitePool, sqlx::Error> {
    SqlitePoolOptions::new()
        .max_connections(1)
        .connect("sqlite::memory:")
        .await
}

/// Create tables if they do not exist. Idempotent.
pub async fn migrate(pool: &SqlitePool) -> Result<(), sqlx::Error> {
    sqlx::query(
        "CREATE TABLE IF NOT EXISTS users (
            id            TEXT PRIMARY KEY,
            email         TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            created_at    INTEGER NOT NULL
        )",
    )
    .execute(pool)
    .await?;

    sqlx::query(
        "CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id    TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL
        )",
    )
    .execute(pool)
    .await?;

    sqlx::query(
        "CREATE TABLE IF NOT EXISTS totp_secrets (
            user_id   TEXT PRIMARY KEY,
            secret    TEXT NOT NULL,
            enabled   INTEGER NOT NULL DEFAULT 0,
            last_step INTEGER NOT NULL DEFAULT 0
        )",
    )
    .execute(pool)
    .await?;

    sqlx::query(
        "CREATE TABLE IF NOT EXISTS mfa_challenges (
            token_hash TEXT PRIMARY KEY,
            user_id    TEXT NOT NULL,
            expires_at INTEGER NOT NULL,
            attempts   INTEGER NOT NULL DEFAULT 0
        )",
    )
    .execute(pool)
    .await?;

    // Bring older databases (pre-replay / pre-attempt-cap) up to date.
    ensure_totp_last_step(pool).await?;
    ensure_mfa_attempts(pool).await?;

    sqlx::query(
        "CREATE TABLE IF NOT EXISTS orgs (
            id         TEXT PRIMARY KEY,
            name       TEXT NOT NULL,
            created_at INTEGER NOT NULL
        )",
    )
    .execute(pool)
    .await?;

    sqlx::query(
        "CREATE TABLE IF NOT EXISTS org_members (
            org_id     TEXT NOT NULL,
            user_id    TEXT NOT NULL,
            role       TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            PRIMARY KEY (org_id, user_id)
        )",
    )
    .execute(pool)
    .await?;

    sqlx::query(
        "CREATE TABLE IF NOT EXISTS devices (
            id         TEXT PRIMARY KEY,
            owner_id   TEXT NOT NULL,
            name       TEXT NOT NULL,
            host       TEXT NOT NULL,
            port       INTEGER NOT NULL,
            created_at INTEGER NOT NULL,
            -- Maintained on every edit for auditing. The API does not expose
            -- it yet, but a registry row without it cannot say when it last
            -- changed.
            updated_at INTEGER NOT NULL
        )",
    )
    .execute(pool)
    .await?;

    sqlx::query("CREATE INDEX IF NOT EXISTS devices_owner ON devices(owner_id)")
        .execute(pool)
        .await?;

    // The relay channel a device is currently offering. Added after the fact,
    // so an existing database needs the columns.
    ensure_relay_columns(pool).await?;

    sqlx::query(
        "CREATE TABLE IF NOT EXISTS device_shares (
            device_id  TEXT NOT NULL,
            user_id    TEXT NOT NULL,
            org_id     TEXT NOT NULL,
            permission TEXT NOT NULL CHECK (permission IN ('view','control')),
            created_at INTEGER NOT NULL,
            PRIMARY KEY (device_id, user_id)
        )",
    )
    .execute(pool)
    .await?;

    // Databases created before the grant was bound to an org are rebuilt, so
    // the permission constraint and the org column exist everywhere.
    ensure_device_shares(pool).await?;

    sqlx::query("CREATE INDEX IF NOT EXISTS device_shares_user ON device_shares(user_id)")
        .execute(pool)
        .await?;

    Ok(())
}

/// Add the relay columns to `devices` if they are not there yet.
///
/// SQLite cannot add a column to a table with `CREATE TABLE IF NOT EXISTS`,
/// and `sqlx::query` only takes static SQL, so the check is a literal
/// `PRAGMA table_info` and the additions are literal statements.
async fn ensure_relay_columns(pool: &SqlitePool) -> Result<(), sqlx::Error> {
    let rows = sqlx::query("PRAGMA table_info(devices)")
        .fetch_all(pool)
        .await?;
    let has = |name: &str| rows.iter().any(|row| row.get::<String, _>("name") == name);

    if !has("relay_channel") {
        sqlx::query("ALTER TABLE devices ADD COLUMN relay_channel TEXT")
            .execute(pool)
            .await?;
    }
    if !has("relay_expires_at") {
        sqlx::query("ALTER TABLE devices ADD COLUMN relay_expires_at INTEGER")
            .execute(pool)
            .await?;
    }
    Ok(())
}

/// Bring `device_shares` up to the current shape.
///
/// The table gained two things after it was introduced: `org_id` (the team a
/// grant was made through, which is what makes a revoke durable) and a
/// `CHECK` on the permission. SQLite cannot add a constraint to an existing
/// table, so the table is rebuilt. Rows from the old shape keep their
/// permission but get an empty `org_id`, which matches no team: they are
/// dormant, never live.
async fn ensure_device_shares(pool: &SqlitePool) -> Result<(), sqlx::Error> {
    let row = sqlx::query(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'device_shares'",
    )
    .fetch_optional(pool)
    .await?;
    let Some(row) = row else {
        return Ok(());
    };
    let sql: String = row.get("sql");
    if sql.contains("org_id") && sql.contains("CHECK") {
        return Ok(());
    }

    let mut tx = pool.begin().await?;
    sqlx::query("ALTER TABLE device_shares RENAME TO device_shares_old")
        .execute(&mut *tx)
        .await?;
    sqlx::query(
        "CREATE TABLE device_shares (
            device_id  TEXT NOT NULL,
            user_id    TEXT NOT NULL,
            org_id     TEXT NOT NULL,
            permission TEXT NOT NULL CHECK (permission IN ('view','control')),
            created_at INTEGER NOT NULL,
            PRIMARY KEY (device_id, user_id)
        )",
    )
    .execute(&mut *tx)
    .await?;
    // A legacy row with a permission outside the allowed set would fail the
    // new CHECK and abort the whole migration, so it is folded down to
    // `view`: the safest reading of a grant we cannot interpret.
    sqlx::query(
        "INSERT INTO device_shares (device_id, user_id, org_id, permission, created_at)
         SELECT device_id, user_id, '',
                CASE WHEN permission IN ('view','control') THEN permission ELSE 'view' END,
                created_at
         FROM device_shares_old",
    )
    .execute(&mut *tx)
    .await?;
    sqlx::query("DROP TABLE device_shares_old")
        .execute(&mut *tx)
        .await?;
    tx.commit().await?;
    Ok(())
}

/// Add `last_step` to `totp_secrets` if an older database predates it.
async fn ensure_totp_last_step(pool: &SqlitePool) -> Result<(), sqlx::Error> {
    let rows = sqlx::query("PRAGMA table_info(totp_secrets)")
        .fetch_all(pool)
        .await?;
    if !rows.iter().any(|r| r.get::<String, _>("name") == "last_step") {
        sqlx::query("ALTER TABLE totp_secrets ADD COLUMN last_step INTEGER NOT NULL DEFAULT 0")
            .execute(pool)
            .await?;
    }
    Ok(())
}

/// Add `attempts` to `mfa_challenges` if an older database predates it.
async fn ensure_mfa_attempts(pool: &SqlitePool) -> Result<(), sqlx::Error> {
    let rows = sqlx::query("PRAGMA table_info(mfa_challenges)")
        .fetch_all(pool)
        .await?;
    if !rows.iter().any(|r| r.get::<String, _>("name") == "attempts") {
        sqlx::query("ALTER TABLE mfa_challenges ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
            .execute(pool)
            .await?;
    }
    Ok(())
}
