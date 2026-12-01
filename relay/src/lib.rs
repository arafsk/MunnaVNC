//! The MunnaVNC relay.
//!
//! A public service that pairs two byte streams. Both ends dial out, so
//! neither the viewer nor the machine being shared needs an open port:
//!
//!   RELAY_TICKET_KEY=<shared secret> BIND_ADDR=0.0.0.0:8081 cargo run
//!
//! The key is the same one the account backend signs pairing tickets with.
//!
//! The relay is deliberately ignorant: it does not speak RFB, does not know
//! who is on either end of a channel, and keeps nothing about a session once
//! the sockets close. That is what lets the E2E phase encrypt a channel end to
//! end — the relay only ever sees opaque bytes.

pub mod channel;
pub mod server;

pub use munnavnc_ticket as ticket;
pub use server::{router, RelayState};
