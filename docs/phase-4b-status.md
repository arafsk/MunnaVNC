# Phase 4b — the relay client half

Working notes for issue [#5](https://github.com/arafsk/MunnaVNC/issues/5). Phase 4a
(the relay service and the pairing tickets) is merged; this is the part that
touches the Tauri client and the RFB server.

**Read this file first if you are picking the work up.** It says what is done,
what is not, and what the open decisions are.

## Where the code is

| Piece | Where | State |
|---|---|---|
| Relay service | `relay/` | done (merged, PR #20) |
| Ticket format | `ticket/` | done (merged, PR #20) |
| Backend mints both halves | `backend/src/devices.rs` | done (merged, PR #20) |
| **Stream adapter** | `src-tauri/src/relay.rs` | **not started** |
| **RFB server over a generic stream** | `src-tauri/src/rfb_server.rs` | **not started** |
| **Account client relay methods** | `src-tauri/src/cloud_client.rs`, `cloud.rs` | **not started** |
| **Viewer connects over the relay** | `src-tauri/src/vnc.rs` | **not started** |
| **Device registers itself** | `src-tauri/src/server.rs` | **not started** |
| **Control channel over the relay** | `src-tauri/src/control.rs` | **not started — decision open** |
| **Frontend** | `src/pages/{Devices,ServerPanel,Account}.tsx`, `src/lib/cloud.ts` | **not started** |

## The backend API is already there

Both halves are minted by the account backend and verified by the relay:

```
POST /devices/{id}/relay          (owner)          -> the device half
POST /devices/{id}/relay/ticket   (with a grant)   -> the viewer half
```

Both answer `{ channel, ticket, side, expires_at }` (snake_case on the wire).
The device half rotates the channel every time, so a channel is good for one
session: a ticket that leaks cannot be replayed into a second one.

The relay accepts `GET /ws?channel=<id>&ticket=<signed>` and pairs the two
halves. It forwards opaque bytes and nothing else.

## Key facts about the code being changed

- `vnc-rs` 0.6's `VncConnector<S, F>` is **already generic over the stream**
  (`S: AsyncRead + AsyncWrite + Unpin + Send + Sync + 'static`). The RFB engine
  and the framebuffer plumbing do not change at all — that is the whole point
  of the adapter.
- `vnc-rs` owns the **whole** stream in one task (`async_connection_process_loop`
  takes `mut stream: S`), so the adapter does not need to support split
  read/write halves. It reads and writes from one place.
- `tokio-tungstenite` 0.30 does **not** implement `AsyncRead`/`AsyncWrite` for
  `WebSocketStream`, so the adapter is ours to write.
- `rfb_server.rs` takes `&mut TcpStream` in `read_exact`, `handshake`,
  `send_frame`, `serve_client` and `client_loop` today. Those five functions
  are the refactor.
- The RFB server sends whole-screen **Raw** frames, so a single WebSocket
  message can be ~14 MB on a 2560x1440 screen. The adapter's inbound buffer
  must not assume small messages.

## Open decision: the control channel over the relay

Chat and file transfer ride a **separate TCP port** (`rfb_port + 1`) today.
Over the relay there is one channel, so the control channel has to go
*somewhere*. Two options:

- **(a) A second ticket pair** — a second channel for control. Simpler client
  code, but the backend has to mint a second channel per device (it stores one
  `relay_channel` column today) and both ends have to open two sockets, so
  there are two failure modes and a race.
- **(b) A 1-byte tag per frame** — multiplex RFB and control over the one
  channel: `[tag][u32 len][payload]`, tag 0 = RFB, tag 1 = control. The relay
  and the backend need no change at all, but the client needs a multiplexer
  and the RFB side needs an adapter that strips the tags.

**Not decided yet.** Whoever finishes this writes the choice and the reason
here, and into the PR.

## Plan (slices, each one lands on its own)

1. `rfb_server.rs` generic over its stream. Loopback tests stay green. Lands
   on its own — it is the risky part.
2. `src-tauri/src/relay.rs`: `RelayStream` (WebSocket → `AsyncRead +
   AsyncWrite`) plus the dial helper.
3. `cloud_client.rs` + `cloud.rs`: the two relay methods and the relay URL as
   configuration, like the backend URL.
4. `vnc.rs`: `vnc_connect_relay` — the viewer half of the session.
5. The device side: the running server mints its own half and serves RFB over
   the relay.
6. The control channel over the relay (the decision above).
7. The frontend: Devices page, ServerPanel, Account page.

## Log

- **2026-12-02** — Status checked, all suites green (`src-tauri`, `backend`,
  `relay`, `ticket`), `tsc` clean, `npm run build` clean. Phase 4b started.
  The parked starter files the issue mentions (`phase4b-relay-stream.rs`,
  `phase4b-client.patch`) are **not on this machine** — they were written on
  another one — so this slice starts from scratch.
