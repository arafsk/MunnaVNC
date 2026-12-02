# MunnaVNC

Cross-platform remote desktop (VNC client + server) on Tauri 2 + React 19 + TypeScript, with the RFB protocol handled in Rust via `vnc-rs`. Repo: `github.com/arafsk/MunnaVNC`. The folder name matches the product name; it was previously called `RealVNC Connect`, so ignore stale paths of that name.

## Layout

- `src-tauri/src/rfb.rs` — pure RFB framebuffer engine (blit/clip, CopyRect, resize). No Tauri types, so it is unit-testable.
- `src-tauri/src/vnc.rs` — Tauri command layer: session registry, one reader task per connection, event emission.
- `src-tauri/src/rfb_server.rs` — RFB 3.8 server: `Capture` trait (real screen or `TestPattern`), None/VNC-password auth, input injection.
- `src-tauri/src/control.rs` — MunnaVNC control channel (chat + file transfer) on `rfb_port + 1`. Private extension; only speaks to MunnaVNC peers.
- `src-tauri/src/relay.rs` — the relay transport: one half of a relay channel as an `AsyncRead + AsyncWrite` byte stream. Tauri-free, so the framing is unit-testable.
- `src-tauri/src/server.rs` — Tauri commands `server_start` / `server_start_relay` / `server_stop` / `server_status` / `chat_history` / `server_downloads`.
- `src-tauri/src/lib.rs` — device/settings commands, JSON persistence, app state wiring.
- `src-tauri/src/cloud_client.rs` — Tauri-free account HTTP client (login, MFA step, `/me`, logout, devices, teams, relay tickets); unit-tested.
- `src-tauri/src/cloud.rs` — keychain-backed token + account commands (`auth_login`, `auth_me`, `cloud_devices`, `cloud_teams`, …); backend URL and relay URL in `cloud.json`.
- `backend/src/devices.rs` — cloud device registry: owned devices + per-user `view`/`control` grants. Every grant is bound to the team it was made through, and validity is re-checked against that team on every read (no cache, no cleanup job). Leaving a team deletes the grants made through it, so a revoke is durable: re-adding the member — or creating a new team — cannot revive it. `GET /devices/{id}/shares` is owner-only. Also mints the relay pairing tickets.
- `relay/` — `munnavnc-relay`, a separate crate (own `Cargo.lock`): the public service that pairs two byte streams over WebSocket. It knows nothing about RFB, accounts or permissions; it verifies a signed pairing ticket and copies bytes.
- `ticket/` — `munnavnc-ticket`, a separate crate (own `Cargo.lock`): the pairing ticket format the account backend signs and the relay verifies. It is a contract between two services, so it lives in one crate both depend on by path.
- `src-tauri/tests/` — `rfb_live.rs` (end-to-end viewer vs `rfb_test_server.py`), `server_loopback.rs`, `control_loopback.rs`, `relay_stream.rs` (the transport against the real relay service), `relay_session.rs` (the whole chain against the real backend and the real relay).
- `backend/` — `munnavnc-server`, a separate crate (own `Cargo.lock`): axum + SQLite account service for M4 (register/login, TOTP MFA, orgs/teams with roles). Run its tests from `backend/`.
- `src/lib/{api,vnc,keysym,cloud}.ts` — typed IPC wrappers; `src/pages/*` — Home, Devices, Settings, Session, ServerPanel, Recordings, Account; `src/styles.css` — all styling.
- `docker/linux-build.Dockerfile` — headless Linux `.deb` + `.AppImage` build.

## Commands (verified)

| Task | Command |
|---|---|
| Install deps | `npm install` |
| Dev app (Vite 1420 + native window) | `npm run tauri dev` |
| Typecheck | `npx tsc --noEmit` |
| Frontend build | `npm run build` (`tsc && vite build`) |
| All tests | `cd src-tauri && cargo test` |
| Backend tests | `cd backend && cargo test` |
| Relay tests | `cd relay && cargo test` |
| Ticket tests | `cd ticket && cargo test` |
| Unit tests only | `cd src-tauri && cargo test --lib` |
| Viewer live test | `cd src-tauri && cargo test --test rfb_live` |
| Server loopback tests | `cd src-tauri && cargo test --test server_loopback` |
| Control-channel tests | `cd src-tauri && cargo test --test control_loopback` |
| Relay transport tests | `cd src-tauri && cargo test --test relay_stream` |
| Relay end-to-end tests | `cd src-tauri && cargo test --test relay_session` |
| macOS bundle | `npm run tauri build` |
| Linux bundles | `docker build -f docker/linux-build.Dockerfile -t munnavnc-linux .` |
| Demo server (manual viewer test) | `cd src-tauri && python3 tests/rfb_test_server.py 5901 /tmp/rfb-events-app.log` |

No linter or formatter is configured for TS or Rust; do not invent one.

## Conventions

- IPC structs use `#[serde(rename_all = "camelCase")]`; mirror the shapes in `src/types.ts` or `src/lib/*.ts`.
- Commands return `Result<T, String>` with an actionable message. Never return fake success for an unimplemented path (`connect_device` is a stub that errors and redirects callers to `vnc_connect`).
- Device status is only ever `online | offline | unknown`, set only by a real TCP probe (1.5 s timeout). Do not simulate presence.
- Keep protocol/logic in `rfb.rs` (Tauri-free) and Tauri glue in `vnc.rs`; that split is what makes the engine testable.
- Components never call `invoke` directly — add a typed wrapper in `src/lib/` first.
- Theme works through `html[data-theme="dark|light"]` and CSS variables; use existing tokens, do not hardcode colours.

## Pitfalls

- Fixed ports collide: Vite uses 1420 with `strictPort` (a second `tauri dev` fails), the live test uses 5911, the manual demo server 5901. A stale `rfb_test_server` on 5911 makes the live test silently talk to the wrong process — `pkill -f rfb_test_server` before running it.
- Rust edits here show bogus `async fn is not permitted in Rust 2015` diagnostics from the standalone LSP; the crate is edition 2024. Trust `cargo check`, not the file-level squiggles.
- Screen capture (`xcap`) works in this shell (probe: 2560x1440) — run `cargo run --example capture_probe`. Input injection (`enigo`) needs macOS Accessibility permission and is unverified here; use the server's view-only switch when testing. The server listener binds `127.0.0.1` only — do not widen it without auth.
- `server_start` is idempotent via compare-exchange because React StrictMode double-invokes effects; two binds on the same port were a real bug, not a UI glitch.
- Chat/file transfer ride the control channel on `rfb_port + 1`; they fail by design against RealVNC/TigerVNC servers. Received files land in `~/Downloads/MunnaVNC/` with directories stripped from client-supplied names — never re-introduce path joining there.
- File sends go dialog → path → Rust read, so bytes never cross JSON IPC. Do not "simplify" this by passing `number[]` payloads.
- `vnc_frame` returns `tauri::ipc::Response` (binary). The JS wrapper handles `ArrayBuffer` and falls back to `number[]`; keep that tolerance.
- RFB message framing is easy to get wrong: after the type byte, `FramebufferUpdateRequest` is 9 bytes, `KeyEvent` 7, `PointerEvent` 5, `SetPixelFormat` 19. One byte off desyncs the stream and shows up as bogus message types.
- ServerInit pixel format is `bpp, depth, big-endian, true-colour, rmax, gmax, bmax, rshift, gshift, bshift` — max values before shifts.
- Password auth: the Connect dialog collects it and `vnc_connect` passes it to the auth callback (memory only, never persisted). Device-level saved credentials are not implemented.
- Encodings advertised: Zrle, Trle, CopyRect, Raw, DesktopSizePseudo. Tight is not advertised, so JPEG-rendering (`VncEvent::JpegImage`) is unimplemented and would draw nothing.
- CI is `.github/workflows/build.yml` (`v*` tags + manual dispatch): macOS arm64/x64, Linux, Windows via `tauri-apps/tauri-action`. Linux must be **ubuntu-24.04**, not 22.04: `libspa` 0.10 fails to compile against jammy's older PipeWire headers. Changing that file needs the `workflow` token scope or the push is rejected.
- `src-tauri/gen/schemas/` is generated for capability autocomplete — never hand-edit.
- macOS host has only Command Line Tools, no full Xcode: builds work, signing/notarizing does not.
- Linux bundles are arm64 unless built with `docker build --platform linux/amd64`.
- `backend/` uses sqlx 0.9: `sqlx::query` only accepts **static** SQL strings (dynamic SQL is a compile error) — write a literal per statement. `db::connect` sets `create_if_missing`, so `DATABASE_URL=sqlite://<path>` creates the file on first run.
- `relay/` and `ticket/` are separate crates with their own `Cargo.lock`, like `backend/`. `ticket/` is a path dependency of both `backend/` and `relay/`: the pairing ticket format is a contract between two services, so there is exactly one copy of it.
- `RELAY_TICKET_KEY` must be the same value in the account backend and the relay — it is the HMAC key the pairing tickets are signed with. Without it the backend refuses to mint tickets and says so; it never mints tickets nobody can verify.
- The relay is deliberately ignorant: no RFB, no accounts, no permissions. It verifies a signed ticket and copies bytes. Anything that needs to know *who* is connecting belongs in the account backend.
- `tokio-tungstenite` 0.30 does **not** implement `AsyncRead`/`AsyncWrite` for `WebSocketStream` — `src-tauri/src/relay.rs` is that adapter. Two things it must keep doing, both found by the end-to-end test rather than by reading:
  - **It has to flush.** Neither the viewer nor the server ever calls `flush` (tokio's `write_all` does not), so the adapter puts the bytes on the wire itself. Without that the RFB handshake deadlocks on both sides.
  - **It has to chunk.** The RFB server sends whole-screen Raw frames, so one write can be tens of megabytes; tungstenite caps a frame at 16 MiB and the relay's own socket has the same cap. The stream is chunked at 64 KiB and the peer reassembles it.
- A relay session is **two channels**: the screen and the control stream (chat and file transfer). The backend mints both from one channel — the control channel id is derived as `<channel>:control`, so it still stores exactly one channel per device. The reason for a second channel rather than multiplexing RFB and control onto one is in `docs/phase-4b-status.md`.
- A relay channel is good for **one session**: the relay drops it once the halves are paired. The machine offers a fresh one for the next viewer, and the backend rotates the channel on every offer so a leaked ticket cannot be replayed.
- The relay URL is configuration like the backend URL: `cloud.json` holds both, `MUNNAVNC_RELAY_URL` overrides the relay at launch, and the Account page sets it. A config file written before the relay existed must still parse — that is why `CloudConfig.relay_url` has its own serde default.
- Backend JSON is snake_case (`owner_email`, `mfa_token`); `cloud_client` structs deserialize that and add `#[serde(rename_all(serialize = "camelCase"))]` so the webview keeps the IPC convention. Don't switch these to plain `rename_all` — it would break deserialization.
- A `view` device grant must keep `Session`'s `viewOnly` prop on: the pointer, wheel, keyboard **and file-send** handlers all return early, and the button is hidden. Chat stays open on purpose — a message is not input to the machine. A view grant is a client-side gate only — the host's VNC server does not know about it, so anyone with host:port can still connect with another client. Do not describe it as a permission the server enforces; carrying the grant into the connection path is relay/E2E work.
- `viewOnly` is derived as `role !== "control" && role !== "owner"` (`isViewOnlyRole` in `src/types.ts`), never `role === "view"`: an unknown role must fail closed.
- `window.confirm` is unreliable in the Tauri webview; destructive actions use an in-app modal (see device removal in `Devices.tsx`).
- `cloud_devices` returns `Option<Vec<CloudDevice>>`: `None` means "not signed in", the same signal `auth_me` uses. Never detect the signed-out state by substring-matching an error message, and never render a failed fetch as an empty registry — keep the last good list and show the error.
- Account token lives in the OS keychain (`keyring`); `cloud.json` stores only the backend URL and the relay URL. `MUNNAVNC_API_URL` overrides the backend at launch and `MUNNAVNC_RELAY_URL` overrides the relay. The keychain account is the normalised backend URL, so switching servers never reuses another server's session. `cloud.rs::TokenCache` is generic over a `TokenStore` trait so the persistence/caching rules are unit-tested against an in-memory store; `keychain_round_trip` is `#[ignore]` because the real keychain can prompt (`cargo test --lib keychain_round_trip -- --ignored`). On Linux the keyring `sync-secret-service` backend is built with vendored libdbus, so CI needs no system packages. Keychain reads may prompt for unsigned dev builds — that is macOS, not a bug. A keychain failure must surface as an error, never as "signed out".

## Dev hooks (headless testing)

`MUNNAVNC_AUTOCONNECT=host:port` opens a viewer session on launch, `MUNNAVNC_AUTOSERVE=<port>` starts the inbound listener, `MUNNAVNC_RELAY_URL` points the app at a relay and `MUNNAVNC_DEBUG_LOG=<path>` redirects `debug_log` output. They are read by the `autoconnect_target` / `autoserve_target` / `debug_log` commands.

## Milestones

M0 shell (devices, settings, probe), M1 viewer (RFB decode + input) and M2 server (capture + injection) are done; M3 is partial (chat, file transfer and recording land, audio deferred), then M4 cloud/teams — accounts, teams, the device registry and the relay client are all in. Keep the README status table in sync when a milestone lands.
