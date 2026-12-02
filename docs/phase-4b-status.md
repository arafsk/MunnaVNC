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
| **Stream adapter** | `src-tauri/src/relay.rs` | **done** |
| **RFB server over a generic stream** | `src-tauri/src/rfb_server.rs` | **done** |
| **Account client relay methods** | `src-tauri/src/cloud_client.rs`, `cloud.rs` | **done** |
| **Viewer connects over the relay** | `src-tauri/src/vnc.rs` | **done** |
| **Device registers itself** | `src-tauri/src/server.rs` | **done** |
| **Relay in the UI** | `src/pages/*`, `src/lib/*` | **done** |
| **Control channel over the relay** | `src-tauri/src/control.rs`, `backend/src/devices.rs` | **done** |

**Phase 4b is complete.** Everything in the table above is landed and tested.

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
- The RFB server sends whole-screen **Raw** frames, so a single WebSocket
  message can be ~14 MB on a 2560x1440 screen. The adapter's inbound buffer
  must not assume small messages, and the outbound side is chunked at 64 KiB
  because tungstenite caps a frame at 16 MiB.
- **Neither the viewer nor the server ever calls `flush`** — tokio's
  `write_all` does not — so the adapter puts the bytes on the wire itself.
  Without that the RFB handshake deadlocks on both sides. This was found by
  the end-to-end test, not by reading.

## The decision: the control channel over the relay

Chat and file transfer ride a **separate TCP port** (`rfb_port + 1`) today.
Over the relay there is one channel, so the control channel has to go
*somewhere*.

**Chosen: a second ticket pair — a second channel.**

Why:

- The RFB path stays exactly as it is: one adapter, one byte stream, no
  multiplexer between the protocol and the wire. The RFB path is the critical
  one, and it is now covered end to end by tests. The alternative — a 1-byte
  tag per frame — would put a new concurrent layer under *both* protocols:
  two readers on one socket, a shared write lock, and tag framing the RFB byte
  stream has to be threaded through. That is where subtle deadlocks live, and
  the RFB path has no reason to carry that risk.
- The cost is one extra WebSocket connection per session and one extra ticket
  pair. The relay and the ticket format need **no change at all**.

How it lands: the backend mints both halves from one channel, so the control
channel id is derived from the stored one (no new column, no migration). The
answer to the two relay endpoints gains a `control` object.

## Plan (slices, each one lands on its own)

1. ✅ `rfb_server.rs` generic over its stream. Loopback tests stayed green.
2. ✅ `src-tauri/src/relay.rs`: `RelayStream` (WebSocket → `AsyncRead +
   AsyncWrite`) plus the dial helper.
3. ✅ `cloud_client.rs` + `cloud.rs`: the two relay methods and the relay URL
   as configuration, like the backend URL.
4. ✅ `vnc.rs`: `vnc_connect_relay` — the viewer half of the session.
5. ✅ The device side: the running server mints its own half and serves RFB
   over the relay.
6. ✅ The frontend: Devices page, ServerPanel, Account page.
7. ✅ The control channel over the relay (the decision above).

## What is still open

Phase 4b closed issue #5, so the relay phase is done. What is left on the
board:

- **#6 — E2E.** The relay forwards opaque bytes, so a channel can be
  encrypted end to end without changing it. The grant still does not reach
  the host: the RFB server on the device side does not know who is on the
  other end. This is the natural next phase, and it is the one the relay's
  design was made for.
- **#2 and #10 — audio** (M3 completion). Untouched.
- **#7 — polish, WebAuthn, cross-platform release.**
- **The Windows CI does not run the new relay tests.** `test.yml` runs
  `cargo test --lib` on Windows because `rfb_live` needs python3, but the
  relay tests are plain Rust and would run there. Tightening that means
  editing a workflow file, which needs the `workflow` token scope — left
  alone deliberately.

## How it is used

```bash
# The relay, with the same key the backend uses.
RELAY_TICKET_KEY=<at least 32 characters> BIND_ADDR=0.0.0.0:8081 cargo run   # in relay/

# The account backend.
cd backend && RELAY_TICKET_KEY=<the same key> cargo run                        # http://127.0.0.1:8080

# The app, pointed at both.
MUNNAVNC_API_URL=http://127.0.0.1:8080 MUNNAVNC_RELAY_URL=ws://127.0.0.1:8081 npm run tauri dev
```

Then: sign in on the Account page, add a device to your account on the
Devices page, share it from Settings → *Share this machine*, and pick *Over
relay* on the device from the other account.

## Tests

- `src-tauri/tests/relay_stream.rs` — the real relay and the real adapter:
  bytes both ways, a payload larger than one WebSocket message, the RFB
  server serving a session over a channel, and the actual `vnc-rs` engine
  receiving a frame across it.
- `src-tauri/tests/relay_session.rs` — the whole chain through the app's own
  code (`cloud_client`, `RelayStream`, `rfb_server`) against the real backend
  and the real relay: a viewer reaches a shared machine with no open port on
  either side, a stranger with no grant gets no viewer half, and each session
  gets its own channel.

Both suites pull the `relay/` and `backend/` crates in as dev-dependencies of
`src-tauri`, so they test the real services rather than stand-ins.

## Log

- **2026-12-02** — Status checked, all suites green (`src-tauri`, `backend`,
  `relay`, `ticket`), `tsc` clean, `npm run build` clean. Phase 4b started.
  The parked starter files the issue mentions (`phase4b-relay-stream.rs`,
  `phase4b-client.patch`) are **not on this machine** — they were written on
  another one — so this slice starts from scratch.
- **2026-12-02, slices 1–6 landed.** Commits: `25ec493` (server generic over
  its stream), `22d6df0` (the transport), `0d8f893` (account client + relay
  URL), `b752dcf` (the viewer), `971d55f` (the device registers itself),
  `4a638b5` (the UI).
- **2026-12-02, slice 7 landed** (`560313b`): the control channel over the
  relay, on a channel of its own. The backend mints both halves from one
  channel; the control channel id is derived as `<channel>:control`.
- **2026-12-02** — Two things fixed after the first cut: an expired offer is
  no longer reported as a server fault (`cc4c361`), and the docs were brought
  in line (`d3119a5`).
- **2026-12-02** — Issue #5 closed with a summary of the phase, including the
  control-channel decision. The next phase is #6 (E2E).

## Where the work is

The commits are **local, on `main`** — nothing has been pushed. The repo's
convention is a branch and a PR (`phase-4-relay` → PR #20), so the work
probably wants the same: `git checkout -b phase-4b-relay-client` from the
current `main`, push that, and open a PR against it.
