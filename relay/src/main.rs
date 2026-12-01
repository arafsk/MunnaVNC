//! The MunnaVNC relay.
//!
//! A public service that pairs two byte streams. Both ends dial out, so
//! neither the viewer nor the machine being shared needs an open port:
//!
//!   RELAY_TICKET_KEY=<shared secret> BIND_ADDR=0.0.0.0:8081 cargo run
//!
//! The key is the same one the account backend signs pairing tickets with.

use std::sync::Arc;

use munnavnc_relay::channel::Registry;
use munnavnc_relay::{router, RelayState};
use tracing_subscriber::EnvFilter;

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    tracing_subscriber::fmt()
        .with_env_filter(EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()))
        .init();

    let key = std::env::var("RELAY_TICKET_KEY")
        .map_err(|_| "RELAY_TICKET_KEY must be set: it is the key tickets are signed with")?;
    if key.len() < 32 {
        return Err("RELAY_TICKET_KEY must be at least 32 characters".into());
    }

    let addr = std::env::var("BIND_ADDR").unwrap_or_else(|_| "0.0.0.0:8081".to_string());
    let state = Arc::new(RelayState {
        key: key.into_bytes(),
        registry: Registry::new(),
    });


    let listener = tokio::net::TcpListener::bind(&addr).await?;
    tracing::info!("MunnaVNC relay listening on {addr}");
    axum::serve(listener, router(state)).await?;
    Ok(())
}
