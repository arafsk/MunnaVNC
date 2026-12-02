# MunnaVNC

MunnaVNC is a Standalone Cross-platform Remote Desktop Application Which Provide Both VNC Server and VNC Client Connection Build on Tauri 2 (Rust core + React/TypeScript UI).

**Status: M0 shell + M1 viewer + M2 server complete; M3 chat/file/recording done, audio deferred; M4 accounts, teams and the relay client done; Linux build verified.**

## What works today

| Capability | State |
|---|---|
| Sidebar shell: Home / Devices / Settings, collapsible, dark + light themes | ✅ live |
| Device list: add / edit / remove, search, status filter, grid ⇄ list | ✅ live, persisted to `devices.json` in the OS app-data dir |
| Reachability probing | ✅ real TCP connect (1.5 s timeout) — status is measured, never faked |
| Settings: outbound (scaling, colour level, view-only, clipboard) + inbound (mode, approval, view-only clients) | ✅ live, persisted to `settings.json` |
| **RFB viewer engine**: handshake, Raw/CopyRect/DesktopSize decode, RGBA framebuffer, mouse + wheel + keyboard forwarding, clipboard passthrough, live resize, disconnect | ✅ **M1, tested end-to-end** |
| **RFB server**: RFB 3.8 handshake, None + VNC-password auth (DES), Raw encoding, pointer/keyboard injection, view-only permission, loopback-bound listener | ✅ **M2, loopback-tested** |
| **Session chat + file transfer** (MunnaVNC control channel, port+1: JSON frames + offset-addressed chunks, path-traversal-safe writes) | ✅ **M3 slice, tested end-to-end** |
| **Session recording** (replayable `.mvncrec`: zstd-compressed frame snapshots + timestamps, Recordings page with player) | ✅ **M3 slice, tested** |
| Audio (mic + system), annotations | ⏳ audio deferred; annotations not started |
| **Accounts, TOTP MFA, orgs/teams with roles** (`backend/`: axum + SQLite; opaque bearer tokens, Argon2, TOTP replay + attempt caps, rotation that keeps the session window, MFA enrollment revokes older sessions) | ✅ **M4 slice, 54 backend tests** |
| **Account client**: login (incl. TOTP step), keychain-backed token, `/me`, single-use token rotation, configurable server URL | ✅ **M4 slice, Account page + client probe** |
| **Cloud device registry**: owned devices + per-user `view`/`control` grants, each bound to one team, team UI on the Account page, view-only sharing enforced in the session. The server registers *itself*, so an entry is a reachable identity and not a typed-in host:port | ✅ **M4 slice, 28 device tests** |
| **Relay**: a public service that pairs two byte streams, pairing tickets signed by the account backend, RFB tunnelled over WebSocket | ✅ **M4 slice — the service, the tickets and the client transport are all done; both ends dial out, so no port is opened** |
| E2E | ⏳ not started — the relay forwards opaque bytes, so a channel *can* be encrypted end to end; the grant still does not reach the host |

`connect_device` is a stub that redirects callers to `vnc_connect` — sessions open
by host and port, not by stored device id alone.

## Layout

```
src-tauri/            Rust core (Tauri 2)
  src/rfb.rs          framebuffer engine (blit/clip, CopyRect, resize)
  src/vnc.rs          viewer commands + session registry
  src/rfb_server.rs   RFB 3.8 server (capture + input injection)
  src/control.rs      chat + file-transfer channel (rfb_port + 1)
  src/relay.rs        the relay transport (a WebSocket as a byte stream)
  src/recording.rs    replayable .mvncrec recorder
  src/cloud_client.rs account HTTP client (Tauri-free, testable)
  src/cloud.rs        keychain token + account commands
  src/lib.rs          devices/settings/app wiring
backend/              munnavnc-server (axum + SQLite account service)
  src/auth.rs         register/login/refresh/logout/me
  src/mfa.rs          TOTP enroll/confirm/login
  src/teams.rs        orgs, members, roles
  src/devices.rs      device registry + per-user grants (bound to a team)
relay/                munnavnc-relay (public byte-pairing service)
  src/ticket.rs       (in ticket/) the pairing ticket format both services share
  src/channel.rs      channel registry + byte splicing
  src/server.rs       the WebSocket endpoint
ticket/               munnavnc-ticket (the signed pairing ticket format)
src/                  React 19 + TS UI
  App.tsx             shell, nav, theme
  pages/              Home, Devices, Recordings, Account, Settings
  lib/                typed IPC wrappers (api, vnc, cloud)
docker/               Linux build container
.github/workflows/    CI: test.yml (push/PR) + build.yml (release tags)
```

## Build

**macOS** (needs Rust + Node + CLT):

```bash
npm install
npm run tauri dev        # dev window
npm run tauri build      # .app / .dmg (bundle needs signing for distribution)
```

**Linux** (no Linux host required — builds .deb + .AppImage in a container):

```bash
docker build -f docker/linux-build.Dockerfile -t munnavnc-linux .
docker create --name mvnc munnavnc-linux
docker cp mvnc:/app/src-tauri/target/release/bundle/deb ./bundle/deb
docker cp mvnc:/app/src-tauri/target/release/bundle/appimage ./bundle/appimage
docker rm mvnc
```

**Windows:** `npm run tauri build` on Windows, or the CI workflow.

CI (`.github/workflows/build.yml`) builds macOS (arm64 + x64), Linux and Windows
on every `v*` tag.

## Accounts

The self-hosted backend lives in `backend/` (see `backend/README.md`). Run it, then
point the app at it:

```bash
cd backend && cargo run            # http://0.0.0.0:8080, SQLite at ./munnavnc.db
MUNNAVNC_API_URL=http://127.0.0.1:8080 npm run tauri dev
```

Open **Account**, set the backend URL, and sign in. The session token is stored in
the OS keychain (macOS Keychain, Windows Credential Manager, Linux Secret
Service), so it survives restarts; the app checks `/me` when the page opens.

Sessions are keyed by backend URL, so pointing the app at another server starts
signed out instead of reusing the previous server's token. The token never enters
the webview: every authenticated call is made in Rust (`cloud_client.rs`), and
`src/lib/cloud.ts` is only the typed IPC surface. If the keychain refuses a read
or write, the app says so instead of pretending you are signed out — a failed
save keeps the session for the current run and warns that a restart will need a
new sign-in.

**Renew session** on the Account page rotates the token: the server deletes the
old row and inserts the replacement in one transaction, so the previous token
stops working immediately.

### Team devices

Signed in, the **Devices** page gains a *Team devices* section. A device you add
there lives in the backend, not in local JSON, and has to be shared explicitly
with a teammate (`view` or `control`); nothing is visible to anyone until you
grant it. A grant is bound to one **team** — the Account page has a Teams panel
where you create a team and add people by email — and the target has to be in
that team already.

The grant is checked against that team on every read instead of being cached, so
**Revoke** takes effect on the next device list fetch. It is also *durable*: when
someone leaves the team, the grant row is deleted with the membership, so it does
not come back if they are added again later — and a team that did not exist when
the grant was made cannot revive it either.

A `view` grant opens the session with input forwarding disabled (pointer,
wheel, keyboard and file transfer) and a *view only* badge in the session bar.
Chat stays available: it is a message to the other side, not input to the
machine. That gate lives in this client: the host's VNC server does not know
about the grant, so anyone who knows the host and port can still connect with a
different VNC client. The relay does not change that either — it forwards
bytes without knowing who is on either end — so carrying the grant into the
connection path is still E2E work.

Local devices are untouched by all of this and stay in `devices.json`.

### Relay

`relay/` is a separate service that pairs two byte streams: both ends dial
out, so neither the viewer nor the machine being shared needs an open port.
The relay does not speak RFB, does not know who is on either end and keeps
nothing about a session — it only forwards opaque bytes, which is what lets
the E2E phase encrypt a channel end to end.

Who may reach which device is decided by the account backend, not the relay.
The backend mints **pairing tickets**: the device side asks for one half,
somebody with a live grant asks for the other, and both halves carry the same
channel id. The relay verifies the ticket's signature with the key it shares
with the backend (`RELAY_TICKET_KEY`) and pairs the two halves.

**Both halves of the client are in.** `src-tauri/src/relay.rs` turns one half
of a paired channel into an `AsyncRead + AsyncWrite` byte stream, so the RFB
engine and the RFB server run over a relay without knowing it:

- The **viewer** picks *Over relay* on a team device. The ticket is fetched in
  Rust, so the account token never enters the webview.
- The **machine** picks *Share this machine* on the Settings page and names
  the account device it is. It mints its own half and dials out, so the
  registry entry becomes a real reachable identity instead of a typed-in
  host:port. A channel is good for one session, so the machine offers a fresh
  one for the next viewer.
- Chat and file transfer ride a **channel of their own**, so the screen path
  carries nothing but the screen.

The relay URL is configuration, next to the backend URL: set it on the
Account page, or with `MUNNAVNC_RELAY_URL`. It is meant to run behind TLS.

The OS keychain round-trip is opt-in in tests because it can prompt:

```bash
cd src-tauri && cargo test --lib keychain_round_trip -- --ignored
```

## Design notes

- **Honest UI.** No simulated devices, no fake "online" dots, no placeholder
  screens pretending to be a session.
- **Portable by construction.** No platform-specific Rust in M0; capture/input
  backends (`xcap`, `enigo`) enter at M2 behind traits so Windows/macOS/Linux
  differ only in backend choice.
- **Storage** is plain JSON under the Tauri app-data directory; moving to SQLite
  is a drop-in change behind the same command surface.

## Licence

MIT — see [LICENSE](LICENSE).

## Trademark note

MunnaVNC is an independent project. VNC® and RealVNC® are trademarks of RealVNC
Limited; this project is not affiliated with or endorsed by them.
