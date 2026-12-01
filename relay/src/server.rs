//! The relay service.
//!
//! One job: pair two byte streams that present tickets for the same channel.
//! It is deliberately ignorant — it does not speak RFB, it does not know who
//! is on either end, and it keeps nothing about a session once the sockets
//! close. That is what lets the E2E phase encrypt the channel end to end: the
//! relay only ever sees opaque bytes.

use std::sync::Arc;

use axum::extract::ws::{Message, WebSocket, WebSocketUpgrade};
use axum::extract::{Query, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use axum::Router;
use serde::Deserialize;
use tokio::sync::Mutex;

use crate::channel::{Arrival, Counters, Registry, CHANNEL_TTL};
use crate::ticket::{self, TicketError};

/// The shared state of the relay.
pub struct RelayState {
    /// The key tickets are signed with. The account backend holds the same one.
    pub key: Vec<u8>,
    /// The channels waiting for a peer.
    pub registry: Arc<Registry>,
}

/// The query a client opens the socket with.
#[derive(Deserialize)]
pub struct ConnectQuery {
    /// The channel both sides meet on.
    channel: String,
    /// The signed ticket that opens this half of the channel.
    ticket: String,
}

/// Build the relay's routes.
pub fn router(state: Arc<RelayState>) -> Router {
    Router::new()
        .route("/ws", get(connect))
        .route("/health", get(health))
        .with_state(state)
}

async fn health() -> &'static str {
    "ok"
}

/// Open a socket on a channel.
async fn connect(
    State(state): State<Arc<RelayState>>,
    Query(query): Query<ConnectQuery>,
    upgrade: WebSocketUpgrade,
) -> Response {
    let payload = match ticket::verify(&query.ticket, &state.key, now_seconds()) {
        Ok(payload) => payload,
        Err(e) => return refuse(e),
    };

    if payload.channel != query.channel {
        // The signed channel is the one that counts; the query parameter only
        // has to agree with it.
        return refuse(TicketError::Malformed);
    }

    upgrade
        .on_upgrade(move |socket| serve(state, socket, payload))
        .into_response()
}

/// Refuse a connection, without saying which part of the ticket was wrong.
fn refuse(error: TicketError) -> Response {
    let body = format!("relay: {error}");
    tracing::warn!("connection refused: {error}");
    (StatusCode::UNAUTHORIZED, body).into_response()
}

/// The socket's whole life: park it, then splice it with its peer.
async fn serve(
    state: Arc<RelayState>,
    socket: WebSocket,
    payload: ticket::TicketPayload,
) {
    let counters = Arc::new(Mutex::new(Counters::default()));
    match state
        .registry
        .arrive(&payload.channel, payload.side, socket)
        .await
    {
        Arrival::Paired(device, viewer) => {
            tracing::info!(
                channel = %payload.channel,
                device = %payload.device,
                "session paired"
            );
            crate::channel::splice(device, viewer, counters.clone()).await;
            let counters = counters.lock().await;
            tracing::info!(
                channel = %payload.channel,
                device = %payload.device,
                to_device = counters.to_device,
                to_viewer = counters.to_viewer,
                "session closed"
            );
        }
        Arrival::Waiting => {
            // The peer has not arrived. The socket stays in the registry, and
            // the channel is dropped if nobody turns up.
            let registry = state.registry.clone();
            let channel = payload.channel.clone();
            tokio::spawn(async move {
                tokio::time::sleep(CHANNEL_TTL).await;
                registry.expire(&channel).await;
                tracing::info!(channel = %channel, "channel expired without a peer");
            });
            tracing::info!(
                channel = %payload.channel,
                side = payload.side.as_str(),
                device = %payload.device,
                "waiting for the other side"
            );
        }
    }
}

/// Seconds since the epoch, for ticket expiry.
fn now_seconds() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

/// A ping frame, for clients that want to check the relay is alive.
pub fn pong() -> Message {
    Message::Ping(axum::body::Bytes::new())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ticket::{Side, TicketPayload, sign};

    const KEY: &[u8] = b"a-shared-secret-of-at-least-32-bytes-long";

    #[test]
    fn a_valid_ticket_passes_the_check() {
        let payload = TicketPayload {
            channel: "c1".into(),
            side: Side::Device,
            device: "d1".into(),
            exp: now_seconds() + 60,
        };
        let ticket = sign(&payload, KEY);
        assert!(ticket::verify(&ticket, KEY, now_seconds()).is_ok());
    }

    #[test]
    fn a_ticket_for_another_key_is_refused() {
        let payload = TicketPayload {
            channel: "c1".into(),
            side: Side::Device,
            device: "d1".into(),
            exp: now_seconds() + 60,
        };
        let ticket = sign(&payload, b"a-different-secret-of-32-bytes-long");
        assert!(ticket::verify(&ticket, KEY, now_seconds()).is_err());
    }
}
