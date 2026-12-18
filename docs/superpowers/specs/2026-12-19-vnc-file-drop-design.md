# VNC File Drop (community draft) for MunnaVNC — design

Date: 2026-12-19
Status: proposed (approach 2 selected in conversation)
Related: community draft "VNC File Drop" (draft 1), canonical text `doc/file-drop.md` on the file-drop branch of the TigerVNC fork; pseudo-encoding private value `0x46445031` ("FDP1"); tus 1.0.0.

## Intent

Let a user drag a file from their local desktop onto the VNC viewer window and have it delivered into the controlled machine's desktop, using the community draft rather than an in-protocol extension. TigerVNC — the engine MunnaVNC bundles — has no file transfer, and the in-band extensions (TightVNC/UltraVNC message types) are incompatible across vendors. The draft keeps RFB unchanged apart from one announcement rectangle and moves file data over a side channel (tus), so the desktop application decides what a drop means.

## Why now / what success looks like

- A remote user can send a file to the controlled machine by dragging it onto the viewer window, without installing anything on the controlled machine beyond MunnaVNC itself.
- The controlled machine's MunnaVNC app receives the file into a configurable folder, verifies its SHA-256, and reports what arrived.
- Success = a real viewer implementing the draft drops a file, the file lands in the inbox with the right name/hash, and the UI shows it; a rejected offer and a duplicate ("known") also behave per the draft.

## Goals

- Implement the draft's server half: announce an HTTPS endpoint via the `DesktopEndpoint` pseudo-encoding when the client declares support, and honour withdrawals/updates.
- Run the draft's endpoint (receiver) inside MunnaVNC: `POST /offers` (accept/reject/known within 10s), tus 1.0.0 uploads with SHA-256 verification and atomic save, Bearer-token auth, SSE `GET /events` (at least the framing; `open` events may be minimal or absent in v0.6).
- Show the endpoint, token, target folder, accept policy, and received files in the UI; make the "needs a draft-compatible viewer" state explicit.
- When the v0.5 tunnel is enabled, make the endpoint reachable through the tunnel (second service/port in `server.toml`), using the existing self-signed TLS certificate.

## Non-goals / anti-goals

- **No file data through RFB.** Only the announcement rectangle (and the side channel) carry file-related data.
- **No support for stock viewers.** Stock TigerVNC/UltraVNC/RealVNC viewers do not implement the draft; they connect and see the desktop normally, drops do nothing. MunnaVNC cannot make a stock viewer drop files; the UI must say the drop requires a draft-compatible viewer (the TigerVNC fork implementing this draft).
- **No remote→local transfer in v0.6.** The draft as written covers local→remote drops and desktop→viewer "open this document" events; downloading files from the controlled machine to the viewer is not part of this slice.
- No changes to the master password, TLS certificate, or VNC auth; the endpoint adds its own bearer token.
- No pixel proxying or RFB streaming of file contents.

## Constraints

- Engine: bundled TigerVNC 1.16.2 (`x0vncserver` for X11, `w0vncserver` for Wayland), built from source in `packaging/build_inside.sh`/Dockerfile with existing Python patch scripts applied to the source tree.
- App: Python 3 + GTK3; the endpoint runs in the app process (no new system daemon, no new runtime dependency beyond the Python stdlib unless justified).
- Self-hosted tunnel: rathole v0.5.0 client/server; the endpoint port must be exportable in the generated `server.toml` and tunneled without exposing extra trust.
- Packaging: patch must be applied at build time like the existing engine patches; clean-container verification required.
- Self-contained repo, no copied fork source code (implement to the published draft/spec text, or vendor with Apache-2.0 compliance if we port fork code — prefer implementing from the spec).

## Approaches considered

1. **Web file exchange** (browser upload/download through a small HTTPS service + UI page). No engine patch; works with any browser. Rejected: it is a web page, not drag-drop into the VNC session; the user asked for the draft approach.
2. **Patch `x0vncserver` for the draft + run the endpoint in-app.** Selected. Keeps RFB clean, native drag-drop, spec-maintained; costs a C patch to the engine and requires a draft-compatible viewer (stock viewers won't drop).
3. **SFTP over SSH** using the Linux account. Simple, but depends on SSH being enabled with credentials; not available on all setups and not a VNC-session drop.

Why 2: it matches what the user asked for, gives real drag-drop into the desktop, and keeps the protocol surface to one announcement rectangle, per the draft's own reasoning.

## Decided how

### 1. Engine patch (C, TigerVNC 1.16.2)

- Add a `FileDropEndpoint` string parameter, value format `[samehost ]URL TOKEN` (empty = withdraw), in the same allow-override category as `desktop` so it can also be set at runtime.
- When a client's `SetEncodings` includes `0x46445031`, send a framebuffer update rectangle with x=y=w=h=0 and that encoding: version 1, flags (bit0 SameHost if the `samehost` prefix was used; bit1 Tunnel not set in v0.6), service name `file-drop`, UTF-8 URL, opaque token (≤1024 bytes). Re-send when the endpoint is set/changed/withdrawn (at minimum on SetEncodings and at startup; runtime changes as far as the parameter mechanism allows).
- Apply the patch so it builds for `x0vncserver`; verify whether the code path is shared with `w0vncserver` and, if so, one patch covers both. If Wayland needs separate work, ship X11 first and record Wayland as a follow-up in the same feature.
- No RFB message handling beyond the announcement; the endpoint is a separate HTTP(S) server.

### 2. Endpoint/receiver (Python, in the app)

- HTTPS server using the app's existing TLS certificate/key (same cert the VNC server uses), bound per configuration (default: the listen interface; with the tunnel, `127.0.0.1` and the tunnel forwards the public port — SameHost makes the client substitute the public host).
- Paths (per draft): `POST /offers` (JSON: x, y, files[{name,size,sha256,type}], links[]), answer within 10s with per-entry `accept` + `upload{url,token}` or `reject{reason}` or `known`; tus 1.0.0 upload endpoints (HEAD for offset, PATCH for bytes; no creation extension); on completion verify SHA-256, save atomically to the target folder, dedupe by hash → `known`; `GET /events` as SSE (v0.6: keep the stream open; `open` events not emitted unless cheap to add later).
- Auth: `Authorization: Bearer <token>` on all requests; token generated per session, stored 0600 in config with the tunnel secrets; reject 401 otherwise. Per-file size cap and a per-session total cap (limits recorded in the design as builder defaults, to be confirmed in the plan).
- Accept policy (my call, easy to change): default auto-accept into the target folder (default `~/Downloads`) with a UI log; optional "ask before saving" dialog for the remote user. The receiver is a generic helper — it does not integrate with every application under the pointer; the policy is the app's decision, recorded as such.
- Downloads from the controlled machine to the viewer: not implemented (non-goal).

### 3. UI

- A "File drop" card/page: endpoint URL (copyable), token (reveal/copy), target folder, accept policy, status (enabled/needs viewer), and a received-files list (name, size, sha256 short, time, source). When the tunnel is on, show the public endpoint URL as well.
- Explicit hint: drops work only with a draft-compatible viewer; stock viewers connect but ignore drops. No dead buttons; any not-yet-implemented part stays honest (e.g. no "download to local" button).

### 4. Tunnel integration

- When the tunnel is enabled, add a second service to the generated `server.toml` (file endpoint port → local endpoint) and the matching entry in the client config; export both in the VPS setup text. The endpoint URL announced to clients uses `SameHost` so the public host is substituted; the TLS cert must be trusted by the client (self-signed: reuse the existing certificate/fingerprint flow, document the trust step).

### 5. Tests

- Unit: payload encoding/decoding (if any Python mirrors the rect format), offer validation, sha256/known logic, policy decisions.
- Integration (real engines): patched `x0vncserver` started with `FileDropEndpoint`; a Python test client implementing the draft's client half (SetEncodings with `0x46445031`, read the announcement rect, `POST /offers`, tus upload) verifies the file lands with the right name/hash; wrong token → 401; duplicate upload → `known`; oversized/oversized-total rejected per caps; endpoint withdrawal stops announcements. If the patch does not apply to `w0vncserver`, Wayland is a documented follow-up, not a silent gap.
- Tunnel E2E: test client connects through the public endpoint and uploads through the tunnel (second service), recovering like the v0.5 tunnel tests.

## Risks / open verification

- **Viewer compatibility is the hard constraint.** The integration test uses a Python draft client; validating with a real fork viewer is manual/optional and should be recorded as such. Stock viewers must be explicitly called out in the UI.
- Patch applicability to `w0vncserver` (shared code vs engine-specific) to be verified at build; fallback X11-first.
- Self-signed TLS on the endpoint: clients must trust the cert; reuse the app's existing certificate/fingerprint UX and document it.
- Resource limits (per-file/session size caps) and disk writes need sensible defaults and UI visibility.
- The draft is a draft (private encoding number); implementation should tolerate unknown services/versions and stay within the documented framing.

## What's left to the builder

- Exact patch site(s) in TigerVNC 1.16.2 for the announcement and whether one patch covers both engines.
- tus server implementation details (offset semantics, 460 on mismatch, resumability) in Python stdlib.
- Default size caps, inbox folder, and ask/auto policy wording.
- (Confirmed 2026-12-19) The tunnel gets a second service when file drop is enabled; the v0.5 single-service default is unchanged.

## Confirmed decisions (2026-12-19)

- Viewer/acceptance: the automated Python draft client is the acceptance test; the UI states stock viewers connect but do not drop; a real fork-viewer check is recorded if one is obtainable.
- Tunnel: the v0.5 tunnel design is amended to allow a second rathole service for the file endpoint when file drop is enabled; it stays single-service by default and existing configs are untouched until enabled; `server.toml` export includes it conditionally.
- Certificate: a separate endpoint certificate with SANs (`localhost`, `127.0.0.1`, and the configured server host when tunneled); the VNC certificate and its fingerprint flow are untouched.

## Appendix A — draft 1 details this design implements (from the published draft text)

Announcement rectangle (encoding `0x46445031`, rect x=y=w=h=0): U8 version=1, U8 flags, U16 reserved=0, U16 service-length + ASCII service name `file-drop`, U16 url-length + UTF-8 endpoint URL (empty URL withdraws), U16 token-length + opaque token (≤1024 bytes). Flags: bit0 SameHost (replace host with the client's RFB host), bit1 Tunnel (server carries endpoint connections through RFB — not used in v0.6). Clients declare support by including the encoding in `SetEncodings`; servers send one rectangle per service and clients ignore unknown services/versions.

Endpoint (HTTPS, all requests `Authorization: Bearer <token>`, JSON/UTF-8, paths relative to an endpoint URL ending in `/`):
- `POST /offers` with `{x, y, files:[{name,size,sha256,type}], links:[{url}]}`; answer within 10s with per-entry `accept` (`upload: {url, token, fallbacks?}`), `reject` (`reason`), or `known`; link entries accept with optional `message` or reject with `reason`. `upload.token` may be empty when the URL carries its own authorization.
- Uploads: tus 1.0.0 core, no creation extension; `HEAD` gives the offset, `PATCH` sends bytes; the receiver checks SHA-256 when the last byte arrives and answers 460/discards on mismatch; fallbacks point to the same upload (same offset) and are relayed only if the receiver generated them.
- `GET /events` as Server-Sent Events; v0.6 emits no `open` events (the stream stays open per the draft's reconnect behavior); `401` means the token is no longer valid.

SameHost replaces the host in the announced URL with the host the client used for the RFB connection; with the tunnel this is what makes `https://localhost:<fileport>/desktop/` reachable at the public host.