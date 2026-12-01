use munnavnc_server::{auth, db};

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    tracing_subscriber::fmt().init();

    let db_url =
        std::env::var("DATABASE_URL").unwrap_or_else(|_| "sqlite://munnavnc.db".to_string());
    let pool = db::connect(&db_url).await?;
    db::migrate(&pool).await?;

    let addr = std::env::var("BIND_ADDR").unwrap_or_else(|_| "0.0.0.0:8080".to_string());
    // The relay key is optional: without it the relay endpoints say so
    // instead of minting tickets nobody can verify.
    let relay_key = munnavnc_ticket::key_from_env().ok();
    if relay_key.is_none() {
        tracing::warn!("RELAY_TICKET_KEY is not set: relay pairing is unavailable");
    }
    let app = auth::router(auth::AppState { pool, relay_key });
    let listener = tokio::net::TcpListener::bind(&addr).await?;
    tracing::info!("MunnaVNC backend listening on {addr}");
    axum::serve(listener, app).await?;
    Ok(())
}
