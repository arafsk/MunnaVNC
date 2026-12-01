//! Signed pairing tickets — the wire format two MunnaVNC services share.
//!
//! The account backend mints these; the relay only verifies them. That split
//! keeps the policy (who may reach which device) in one place — the backend,
//! which knows about teams and grants — and leaves the relay with no account
//! database and no rules of its own.
//!
//! A ticket is `base64url(payload_json) "." base64url(HMAC-SHA256(key, payload))`.
//! The payload names the channel both sides of a session meet on, which half
//! of it the ticket opens, and when the ticket dies.
//!
//! This crate exists because the format is a contract: the backend and the
//! relay are separate services with separate lock files, and a copy of this
//! code in each would be a copy that drifts.

use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use hmac::{Hmac, KeyInit, Mac};
use serde::{Deserialize, Serialize};
use sha2::Sha256;

type HmacSha256 = Hmac<Sha256>;

/// Which end of a channel a ticket opens.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Side {
    /// The machine being shared.
    Device,
    /// The person watching.
    Viewer,
}

impl Side {
    pub fn as_str(self) -> &'static str {
        match self {
            Side::Device => "device",
            Side::Viewer => "viewer",
        }
    }
}

/// What a ticket says.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct TicketPayload {
    /// The channel both sides of a session meet on.
    pub channel: String,
    /// Which half of the channel this ticket opens.
    pub side: Side,
    /// The device the channel belongs to. The relay only logs it.
    pub device: String,
    /// Unix seconds after which the ticket is dead.
    pub exp: i64,
}

/// Why a ticket was refused.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TicketError {
    /// Not the shape we mint.
    Malformed,
    /// Not signed with our key.
    BadSignature,
    /// Signed, but too old.
    Expired,
}

impl std::fmt::Display for TicketError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            TicketError::Malformed => write!(f, "the ticket is malformed"),
            TicketError::BadSignature => write!(f, "the ticket is not signed by this server"),
            TicketError::Expired => write!(f, "the ticket has expired"),
        }
    }
}

/// Sign a payload with the shared key.
pub fn sign(payload: &TicketPayload, key: &[u8]) -> String {
    let json = serde_json::to_vec(payload).expect("ticket payload serialises");
    let mut mac = HmacSha256::new_from_slice(key).expect("HMAC accepts any key length");
    mac.update(&json);
    let signature = mac.finalize().into_bytes();
    format!(
        "{}.{}",
        URL_SAFE_NO_PAD.encode(json),
        URL_SAFE_NO_PAD.encode(signature)
    )
}

/// The key the ticket service signs with, from the environment.
///
/// Both the account backend and the relay read the same variable, so they
/// agree on the key without a network call. A short key is refused: the
/// signature is the only thing standing between a stranger and a session.
pub fn key_from_env() -> Result<Vec<u8>, String> {
    let key = std::env::var("RELAY_TICKET_KEY")
        .map_err(|_| "RELAY_TICKET_KEY must be set: it is the key pairing tickets are signed with")?;
    if key.len() < 32 {
        return Err("RELAY_TICKET_KEY must be at least 32 characters".into());
    }
    Ok(key.into_bytes())
}

/// Check a ticket: right key, not expired.
pub fn verify(ticket: &str, key: &[u8], now: i64) -> Result<TicketPayload, TicketError> {
    let (json_b64, sig_b64) = ticket.split_once('.').ok_or(TicketError::Malformed)?;
    let json = URL_SAFE_NO_PAD
        .decode(json_b64)
        .map_err(|_| TicketError::Malformed)?;
    let signature = URL_SAFE_NO_PAD
        .decode(sig_b64)
        .map_err(|_| TicketError::Malformed)?;

    let mut mac = HmacSha256::new_from_slice(key).expect("HMAC accepts any key length");
    mac.update(&json);
    // Constant time: a wrong signature must not leak how wrong it was.
    mac.verify_slice(&signature)
        .map_err(|_| TicketError::BadSignature)?;

    let payload: TicketPayload =
        serde_json::from_slice(&json).map_err(|_| TicketError::Malformed)?;
    if payload.exp <= now {
        return Err(TicketError::Expired);
    }
    Ok(payload)
}

#[cfg(test)]
mod tests {
    use super::*;

    const KEY: &[u8] = b"a-shared-secret-of-at-least-32-bytes-long";

    fn payload() -> TicketPayload {
        TicketPayload {
            channel: "chan-1".into(),
            side: Side::Device,
            device: "dev-1".into(),
            exp: 1_000,
        }
    }

    #[test]
    fn a_signed_ticket_verifies() {
        let ticket = sign(&payload(), KEY);
        assert_eq!(verify(&ticket, KEY, 999).unwrap(), payload());
    }

    #[test]
    fn another_key_does_not_verify() {
        let ticket = sign(&payload(), KEY);
        assert_eq!(
            verify(&ticket, b"another-shared-secret-of-32-bytes-ok", 999),
            Err(TicketError::BadSignature)
        );
    }

    #[test]
    fn an_expired_ticket_is_refused() {
        let ticket = sign(&payload(), KEY);
        assert_eq!(verify(&ticket, KEY, 1_000), Err(TicketError::Expired));
        assert_eq!(verify(&ticket, KEY, 2_000), Err(TicketError::Expired));
    }

    #[test]
    fn a_tampered_ticket_is_refused() {
        let ticket = sign(&payload(), KEY);
        let (json, sig) = ticket.split_once('.').unwrap();
        let mut bytes = URL_SAFE_NO_PAD.decode(json).unwrap();
        bytes[0] ^= 0xff;
        let tampered = format!(
            "{}.{}",
            URL_SAFE_NO_PAD.encode(&bytes),
            sig
        );
        assert!(verify(&tampered, KEY, 999).is_err());
    }

    #[test]
    fn rubbish_is_refused() {
        assert_eq!(verify("", KEY, 0), Err(TicketError::Malformed));
        assert_eq!(verify("nodot", KEY, 0), Err(TicketError::Malformed));
        assert_eq!(verify("!!!.???", KEY, 0), Err(TicketError::Malformed));
    }
}
