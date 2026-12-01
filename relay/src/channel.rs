//! The channel registry: pairing two sockets that meet on the same channel.
//!
//! The relay keeps no session state beyond the two live sockets. It does not
//! speak RFB, does not parse frames and does not know who is on either end —
//! the tickets it verified already said which channel and which half of it
//! this connection may open.

use std::collections::HashMap;
use std::sync::Arc;
use std::time::Duration;

use axum::extract::ws::{Message, WebSocket};
use futures_util::{SinkExt, StreamExt};
use tokio::sync::Mutex;

use crate::ticket::Side;

/// How long a half-open channel waits for its peer.
pub const CHANNEL_TTL: Duration = Duration::from_secs(300);

/// The two halves of one session.
struct Channel<S> {
    device: Option<S>,
    viewer: Option<S>,
}

/// Every channel the relay is holding open.
pub struct Registry<S = WebSocket> {
    channels: Mutex<HashMap<String, Channel<S>>>,
}

impl<S> Default for Registry<S> {
    fn default() -> Self {
        Self {
            channels: Mutex::new(HashMap::new()),
        }
    }
}

/// What happened to a connection that arrived.
pub enum Arrival<S> {
    /// The peer was already there: this task owns both sockets.
    Paired(S, S),
    /// The peer has not arrived yet; this socket waits in the registry.
    Waiting,
}

impl<S> Registry<S> {
    pub fn new() -> Arc<Self> {
        Arc::new(Self::default())
    }

    /// Put a socket in its half of the channel and take the peer out if it is
    /// already there.
    pub async fn arrive(&self, channel: &str, side: Side, socket: S) -> Arrival<S> {
        let mut channels = self.channels.lock().await;
        let entry = channels.entry(channel.to_string()).or_insert(Channel {
            device: None,
            viewer: None,
        });

        match side {
            Side::Device => entry.device = Some(socket),
            Side::Viewer => entry.viewer = Some(socket),
        }

        // Only pair when both halves are here. A half that arrives first
        // stays in the registry until its peer turns up.
        let (device, viewer) = (entry.device.take(), entry.viewer.take());
        match (device, viewer) {
            (Some(device), Some(viewer)) => {
                // The channel is used up: a leaked ticket must not be able to
                // open a second session on it.
                channels.remove(channel);
                Arrival::Paired(device, viewer)
            }
            (Some(device), None) => {
                entry.device = Some(device);
                Arrival::Waiting
            }
            (None, Some(viewer)) => {
                entry.viewer = Some(viewer);
                Arrival::Waiting
            }
            (None, None) => Arrival::Waiting,
        }
    }

    /// Drop a channel that never got its peer.
    pub async fn expire(&self, channel: &str) {
        let mut channels = self.channels.lock().await;
        channels.remove(channel);
    }

    /// How many channels are waiting for a peer.
    pub async fn open_channels(&self) -> usize {
        self.channels.lock().await.len()
    }
}

/// Counted bytes in both directions, for the relay's own logs.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Counters {
    pub to_device: u64,
    pub to_viewer: u64,
}

/// Copy bytes between two sockets until either side goes away.
pub async fn splice(device: WebSocket, viewer: WebSocket, counters: Arc<Mutex<Counters>>) {
    let (device_tx, device_rx) = device.split();
    let (viewer_tx, viewer_rx) = viewer.split();

    let up = {
        let counters = counters.clone();
        async move {
            pump(device_rx, viewer_tx, counters, true).await;
        }
    };
    let down = {
        let counters = counters.clone();
        async move {
            pump(viewer_rx, device_tx, counters, false).await;
        }
    };

    tokio::join!(up, down);
}

/// Move messages from one socket to the other, counting the bytes.
async fn pump<R, W>(
    mut from: R,
    mut to: W,
    counters: Arc<Mutex<Counters>>,
    to_device: bool,
) where
    R: futures_util::Stream<Item = Result<Message, axum::Error>> + Unpin,
    W: futures_util::Sink<Message, Error = axum::Error> + Unpin,
{
    while let Some(message) = from.next().await {
        let message = match message {
            Ok(message) => message,
            Err(_) => break,
        };
        match message {
            Message::Binary(bytes) => {
                {
                    let mut counters = counters.lock().await;
                    if to_device {
                        counters.to_device += bytes.len() as u64;
                    } else {
                        counters.to_viewer += bytes.len() as u64;
                    }
                }
                if to.send(Message::Binary(bytes)).await.is_err() {
                    break;
                }
            }
            Message::Text(text) => {
                if to.send(Message::Text(text)).await.is_err() {
                    break;
                }
            }
            Message::Close(_) => break,
            // Ping and Pong are handled by the WebSocket itself.
            _ => {}
        }
    }
    let _ = to.close().await;
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The registry is generic over the socket, so the pairing rules can be
    /// tested without a WebSocket.
    type Slot = u8;

    #[tokio::test]
    async fn a_channel_waits_for_its_peer() {
        let registry = Registry::<Slot>::new();
        assert!(matches!(
            registry.arrive("c1", Side::Device, 1).await,
            Arrival::Waiting
        ));
        assert_eq!(registry.open_channels().await, 1);
    }

    #[tokio::test]
    async fn the_second_half_pairs_the_channel() {
        let registry = Registry::<Slot>::new();
        assert!(matches!(
            registry.arrive("c1", Side::Device, 1).await,
            Arrival::Waiting
        ));
        match registry.arrive("c1", Side::Viewer, 2).await {
            Arrival::Paired(device, viewer) => {
                assert_eq!(device, 1);
                assert_eq!(viewer, 2);
            }
            Arrival::Waiting => panic!("the peer was there"),
        }
        // The channel is used up, so a replayed ticket finds nothing.
        assert_eq!(registry.open_channels().await, 0);
    }

    #[tokio::test]
    async fn the_viewer_may_arrive_first() {
        let registry = Registry::<Slot>::new();
        assert!(matches!(
            registry.arrive("c1", Side::Viewer, 2).await,
            Arrival::Waiting
        ));
        assert!(matches!(
            registry.arrive("c1", Side::Device, 1).await,
            Arrival::Paired(1, 2)
        ));
    }

    #[tokio::test]
    async fn channels_do_not_mix() {
        let registry = Registry::<Slot>::new();
        assert!(matches!(
            registry.arrive("c1", Side::Device, 1).await,
            Arrival::Waiting
        ));
        assert!(matches!(
            registry.arrive("c2", Side::Viewer, 2).await,
            Arrival::Waiting
        ));
        assert_eq!(registry.open_channels().await, 2);
    }

    #[tokio::test]
    async fn an_unclaimed_channel_expires() {
        let registry = Registry::<Slot>::new();
        registry.arrive("c1", Side::Device, 1).await;
        registry.expire("c1").await;
        assert_eq!(registry.open_channels().await, 0);
    }
}
