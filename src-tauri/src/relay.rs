//! The relay transport: one half of a relay channel, as a byte stream.
//!
//! The relay pairs two byte streams and forwards them opaquely — it does not
//! speak RFB. This module turns a paired half into an `AsyncRead +
//! AsyncWrite` byte stream, so the RFB engine (viewer side) and the RFB
//! server (device side) run over a relay **unchanged**. The protocol never
//! learns that a WebSocket is underneath.
//!
//! Tauri-free on purpose, so the framing can be unit-tested without a browser.

use std::io;
use std::pin::Pin;
use std::task::{Context, Poll};

use futures_util::{Sink, Stream};
use tokio::io::{AsyncRead, AsyncWrite, ReadBuf};
use tokio::net::TcpStream;
use tokio_tungstenite::tungstenite::Message;
use tokio_tungstenite::{MaybeTlsStream, WebSocketStream, connect_async};

/// Where the relay lives when nothing else is configured. Matches the relay
/// service's own default bind address.
pub const DEFAULT_RELAY_URL: &str = "ws://127.0.0.1:8081";

/// The biggest chunk we put in one WebSocket message.
///
/// The RFB server sends whole-screen Raw frames, so a single write can be
/// tens of megabytes. tungstenite caps a frame at 16 MiB and the relay's own
/// WebSocket has the same cap, so the byte stream is chunked on the way out.
/// The channel is a byte stream, so the peer simply reassembles it.
const MAX_MESSAGE: usize = 64 * 1024;

/// How many received bytes may sit unread before we give up on the peer.
///
/// A peer that stops reading must not be able to make us hold an unbounded
/// amount of memory. 64 MiB is well past a 4K screen's largest frame.
const MAX_BUFFERED: usize = 64 * 1024 * 1024;

/// One half of a relay channel, presented as a byte stream.
pub struct RelayStream {
    ws: WebSocketStream<MaybeTlsStream<TcpStream>>,
    /// Bytes received but not yet read by the protocol.
    rx: Vec<u8>,
    /// How far into `rx` the reader has got.
    pos: usize,
    /// A message already handed to the sink whose bytes are not on the wire
    /// yet, and how many bytes it holds.
    ///
    /// The RFB handshake deadlocks without this: neither the viewer nor the
    /// server ever calls `flush` — `write_all` does not — so the adapter has
    /// to put the bytes on the wire itself, the way a socket does.
    queued: Option<usize>,
}

impl RelayStream {
    /// Open one half of a relay channel.
    ///
    /// `url` is the relay's WebSocket URL including the channel and the
    /// ticket — see [`channel_url`].
    pub async fn connect(url: &str) -> Result<Self, String> {
        let (ws, _response) = connect_async(url)
            .await
            .map_err(|e| format!("cannot reach the relay at {url}: {e}"))?;
        Ok(Self {
            ws,
            rx: Vec::new(),
            pos: 0,
            queued: None,
        })
    }
}

/// The relay's WebSocket URL for one half of a channel.
///
/// The channel and the ticket go in the query string, because that is the
/// shape the relay serves (`GET /ws?channel=<id>&ticket=<signed>`).
pub fn channel_url(relay_url: &str, channel: &str, ticket: &str) -> Result<String, String> {
    let base = normalize_relay_url(relay_url)?;
    Ok(format!(
        "{base}/ws?channel={}&ticket={}",
        encode(channel),
        encode(ticket)
    ))
}

/// Trim and validate a relay URL, dropping any trailing slash.
///
/// The relay is meant to run behind TLS, so `wss://` is a first-class
/// scheme here rather than an afterthought.
pub fn normalize_relay_url(raw: &str) -> Result<String, String> {
    let trimmed = raw.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        return Err("the relay URL is empty".into());
    }
    if !(trimmed.starts_with("ws://") || trimmed.starts_with("wss://")) {
        return Err(format!(
            "the relay URL must start with ws:// or wss:// (got {trimmed})"
        ));
    }
    Ok(trimmed.to_string())
}

/// Percent-encode a query-string value.
///
/// The channel is hex and the ticket is base64url, so neither needs encoding
/// in practice — but the relay URL is configuration and a hand-edited value
/// should not be able to produce a broken request.
fn encode(value: &str) -> String {
    let mut out = String::with_capacity(value.len());
    for byte in value.as_bytes() {
        match byte {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                out.push(*byte as char)
            }
            other => out.push_str(&format!("%{other:02X}")),
        }
    }
    out
}

impl AsyncRead for RelayStream {
    fn poll_read(
        self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &mut ReadBuf<'_>,
    ) -> Poll<io::Result<()>> {
        let me = self.get_mut();
        loop {
            if me.pos < me.rx.len() {
                let available = &me.rx[me.pos..];
                let n = available.len().min(buf.remaining());
                buf.put_slice(&available[..n]);
                me.pos += n;
                if me.pos == me.rx.len() {
                    me.rx.clear();
                    me.pos = 0;
                }
                return Poll::Ready(Ok(()));
            }

            match Pin::new(&mut me.ws).poll_next(cx) {
                Poll::Ready(Some(Ok(Message::Binary(data)))) => {
                    if me.rx.len() + data.len() > MAX_BUFFERED {
                        return Poll::Ready(Err(io::Error::other(
                            "the relay peer sent more than we are willing to buffer",
                        )));
                    }
                    me.rx.extend_from_slice(&data);
                }
                Poll::Ready(Some(Ok(Message::Text(_)))) => {
                    // The relay forwards opaque bytes; text means something is
                    // speaking the wrong protocol.
                    return Poll::Ready(Err(io::Error::new(
                        io::ErrorKind::InvalidData,
                        "the relay sent text where bytes were expected",
                    )));
                }
                Poll::Ready(Some(Ok(Message::Close(_)))) | Poll::Ready(None) => {
                    return Poll::Ready(Err(io::Error::new(
                        io::ErrorKind::UnexpectedEof,
                        "the relay closed the channel",
                    )));
                }
                // A ping or a pong: tungstenite answers the ping itself and
                // neither is part of the byte stream.
                Poll::Ready(Some(Ok(_))) => continue,
                Poll::Ready(Some(Err(e))) => {
                    return Poll::Ready(Err(io::Error::other(e)));
                }
                Poll::Pending => return Poll::Pending,
            }
        }
    }
}

impl AsyncWrite for RelayStream {
    fn poll_write(
        self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &[u8],
    ) -> Poll<io::Result<usize>> {
        let me = self.get_mut();

        // A message we started earlier is still waiting for the wire. Finish
        // it before anything else: the caller is owed those bytes, and it
        // must not be sent twice.
        if let Some(pending) = me.queued {
            match Pin::new(&mut me.ws).poll_flush(cx) {
                Poll::Ready(Ok(())) => {
                    me.queued = None;
                    return Poll::Ready(Ok(pending));
                }
                Poll::Ready(Err(e)) => return Poll::Ready(Err(io::Error::other(e))),
                Poll::Pending => return Poll::Pending,
            }
        }

        if buf.is_empty() {
            return Poll::Ready(Ok(0));
        }

        // The sink has to be ready before it takes a message. Returning
        // Pending here accepts nothing, so the caller retries with the same
        // buffer and no bytes are duplicated.
        match Pin::new(&mut me.ws).poll_ready(cx) {
            Poll::Ready(Ok(())) => {}
            Poll::Ready(Err(e)) => return Poll::Ready(Err(io::Error::other(e))),
            Poll::Pending => return Poll::Pending,
        }

        // A short write is allowed: the caller comes back with the rest.
        let n = buf.len().min(MAX_MESSAGE);
        let message = Message::Binary(buf[..n].to_vec().into());
        if let Err(e) = Pin::new(&mut me.ws).start_send(message) {
            return Poll::Ready(Err(io::Error::other(e)));
        }
        me.queued = Some(n);

        // Put the bytes on the wire before we claim them. A caller that never
        // flushes — and neither the viewer nor the server does — would
        // otherwise wait forever for a message that is sitting in a buffer.
        match Pin::new(&mut me.ws).poll_flush(cx) {
            Poll::Ready(Ok(())) => {
                me.queued = None;
                Poll::Ready(Ok(n))
            }
            Poll::Ready(Err(e)) => Poll::Ready(Err(io::Error::other(e))),
            // The message is queued; the next call finishes it.
            Poll::Pending => Poll::Pending,
        }
    }

    fn poll_flush(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        match Pin::new(&mut self.get_mut().ws).poll_flush(cx) {
            Poll::Ready(Ok(())) => Poll::Ready(Ok(())),
            Poll::Ready(Err(e)) => Poll::Ready(Err(io::Error::other(e))),
            Poll::Pending => Poll::Pending,
        }
    }

    fn poll_shutdown(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        match Pin::new(&mut self.get_mut().ws).poll_close(cx) {
            Poll::Ready(Ok(())) => Poll::Ready(Ok(())),
            Poll::Ready(Err(e)) => Poll::Ready(Err(io::Error::other(e))),
            Poll::Pending => Poll::Pending,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_channel_url_looks_like_the_relay_expects() {
        let url = channel_url("ws://relay.example:8081", "abc123", "sig.part").unwrap();
        assert_eq!(
            url,
            "ws://relay.example:8081/ws?channel=abc123&ticket=sig.part"
        );
    }

    #[test]
    fn a_trailing_slash_is_not_doubled() {
        let url = channel_url("wss://relay.example/", "c", "t").unwrap();
        assert_eq!(url, "wss://relay.example/ws?channel=c&ticket=t");
    }

    #[test]
    fn a_url_that_is_not_a_websocket_is_refused() {
        let err = channel_url("https://relay.example", "c", "t").unwrap_err();
        assert!(err.contains("ws://"), "{err}");
        assert!(channel_url("", "c", "t").is_err());
    }

    #[test]
    fn a_query_value_cannot_smuggle_in_a_parameter() {
        let url = channel_url("ws://relay.example", "c&evil=1", "t").unwrap();
        assert_eq!(url, "ws://relay.example/ws?channel=c%26evil%3D1&ticket=t");
    }

    #[test]
    fn the_chunk_size_fits_in_a_websocket_frame() {
        // tungstenite caps a frame at 16 MiB; the relay's socket has the same
        // cap, so a chunk must stay well under it.
        assert!(MAX_MESSAGE < 16 * 1024 * 1024);
    }
}
