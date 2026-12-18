# VNC File Drop (draft) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add draft-based drag-and-drop file delivery into the controlled machine: the patched `x0vncserver` announces a draft file-drop endpoint, the app runs the endpoint/receiver, and a draft-compatible viewer can upload files that land in a configured folder with verified hashes.

**Architecture:** A C patch to TigerVNC 1.16.2 adds the `FileDropEndpoint` parameter and the `0x46445031` announcement rectangle when a client declares it; a Python HTTPS endpoint inside the app implements the draft's `/offers`, tus 1.0.0 uploads, SHA-256 verification, dedupe and policy, using a separate certificate with SANs; the UI exposes endpoint/token/folder/policy/received files; the tunnel gains an optional second rathole service so the endpoint works through the public URL with SameHost substitution.

**Tech Stack:** C (TigerVNC 1.16.2 source patch), Python 3 stdlib (`ssl`, `http.server`, `json`, `hashlib`), GTK3 UI, rathole v0.5.0 tunnel config, pytest/unittest via the existing suite, Docker AppImage build.

**Spec:** `docs/superpowers/specs/2026-12-19-vnc-file-drop-design.md` (including Appendix A with the draft 1 framing).

## Global Constraints

- Python 3 + GTK3; the Python UI must never proxy VNC pixels or file data through RFB — files go over the endpoint side channel only.
- Implement to the published draft text; do not vendor fork source. If fork code is ever used, comply with its Apache-2.0 terms and record it.
- Engines: bundled TigerVNC 1.16.2 built in Docker (`packaging/Dockerfile`), patched at build time like the existing patches; AppImage must ship the patched engines. Verify with `REBUILD=1 ./scripts/test_linux.sh` and a clean-container AppImage run; never commit `dist/` or `analysis/`.
- Master password, TLS certificate for VNC, and auth behavior stay unchanged; the endpoint adds its own bearer token and a separate certificate.
- Secrets are 0600 in the runtime config dir; endpoint tokens rotate per run; `server.toml` exports must not contain secrets (existing pattern).
- Update `docs/TESTING_REPORT.md` after behavior/test changes; record real suite output, not expectations.

## Review Focus

1. A viewer that does not declare `0x46445031` gets no announcement and drops do nothing — the UI must not imply drops work. Pinned by: task 4 test "client without encoding receives no rectangle" + task 5 UI test for the compatibility notice.
2. Endpoint TLS host/cert mismatch (SANs, SameHost through the tunnel) breaks uploads — pinned by: task 1 SAN test + task 6 tunnel E2E upload through the public URL.
3. tus resume/mismatch must not leave partial or corrupt files — pinned by: task 2 tests "hash mismatch answers 460 and saves nothing" and "resume after offset completes".
4. Path traversal, collision overwrites, and unwritable targets — pinned by: task 2 tests "reject `../` names", "rename on collision", "reject unwritable target".
5. Tunnel regression: v0.5 single-service behavior unchanged when file drop is off — pinned by: task 6 test "filedrop off keeps one service" + the existing tunnel integration in the full suite.

---

### Task 1: Config and endpoint certificate

**Files:**
- Modify: `app/config.py` (`filedrop_config()`, `save_filedrop()`, `clear_filedrop()`, defaults in `DEFAULTS`)
- Create: `app/filedrop/__init__.py`, `app/filedrop/cert.py`
- Test: `tests/test_filedrop.py`

**Interfaces:**
- Consumes: existing `ConfigStore`/0600 config pattern used by `tunnel_config()`.
- Produces: `filedrop_config() -> dict` with keys `enabled`, `port` (default 5902), `target_dir` (default `~/Downloads`), `policy` (`auto`|`ask`), `token`, `cert_path`, `key_path`; `save_filedrop(cfg)`; `clear_filedrop()`; `make_endpoint_cert(cert_path, key_path, sans: list[str])` generating a self-signed cert with SANs for `localhost`, `127.0.0.1`, and the configured server host when tunneled.

- [ ] **Step 1: Write the failing test** — `test_filedrop_config_roundtrip` (defaults, save/load, `clear_filedrop` drops keys) and `test_endpoint_cert_has_sans` (cert SANs include localhost/127.0.0.1/custom, key mode 0600, VNC cert untouched).
- [ ] **Step 2: Run** `python3 -m unittest tests.test_filedrop -v` — expect FAIL (missing module/functions).
- [ ] **Step 3: Implement** config helpers and cert generation (openssl or `cryptography` if already available; otherwise shell out to `openssl req` with SAN config, matching the existing VNC cert flow).
- [ ] **Step 4: Run** `python3 -m unittest tests.test_filedrop -v` — expect PASS.
- [ ] **Step 5: Commit** `git add -- app/config.py app/filedrop tests/test_filedrop.py && git commit -m "filedrop: config and endpoint certificate"`.

### Task 2: Endpoint server (offers, tus, policy)

**Files:**
- Create: `app/filedrop/tus.py`, `app/filedrop/endpoint.py`
- Test: `tests/test_filedrop.py` (extend)

**Interfaces:**
- Consumes: task 1 config/cert.
- Produces: `class FileDropEndpoint` with `start()`, `stop()`, `last_error`, `received` list; `handle_offer(payload) -> dict` (per-entry accept/reject/known); tus `HEAD`/`PATCH` handlers; helpers `sanitize_name(name)`, `save_upload(...)`, `check_sha(...)`.

- [ ] **Step 1: Write the failing tests** — offer accept returns an upload URL; reject returns a reason; known-by-sha256 returns `known`; wrong bearer token → 401; tus HEAD offset 0 then PATCH bytes completes and saves; tampered final chunk → 460 and no file; resume after simulated interruption (HEAD returns offset, PATCH continues) completes; path traversal name rejected; collision renamed; unwritable target rejected; size caps enforced.
- [ ] **Step 2: Run** the new tests — expect FAIL.
- [ ] **Step 3: Implement** the HTTPS server (stdlib `ThreadingHTTPServer` + SSL), `/offers`, tus upload store with offset/length/hash checks, atomic temp-then-rename save, dedupe by sha256, policy hook (`auto` saves, `ask` returns a pending decision the UI resolves — for task 2, `ask` can return `reject` with "pending UI" until wired; task 5 wires it).
- [ ] **Step 4: Run** `python3 -m unittest tests.test_filedrop -v` — expect PASS.
- [ ] **Step 5: Commit** `git add -- app/filedrop tests/test_filedrop.py && git commit -m "filedrop: endpoint with offers and tus uploads"`.

### Task 3: Draft client test harness

**Files:**
- Create: `tests/draft_client.py` (test-only helper)
- Test: `tests/test_filedrop.py` (extend) or `tests/test_draft_client.py`

**Interfaces:**
- Produces: `class DraftClient` with `connect(host, port)`, `declare_encoding(0x46445031)`, `read_endpoint()` → `(url, token, flags)`, `send_offers(files, links)` → parsed response, `upload_tus(path, url, token)`; `build_rect(url, token, flags)` golden-bytes helper.

- [ ] **Step 1: Write the failing tests** — `build_rect` produces the exact byte layout from Appendix A; `DraftClient.read_endpoint` parses it; against task 2's endpoint (in-process, self-signed cert loaded), `send_offers` + `upload_tus` lands a file with the right name/hash.
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement** the minimal RFB client (initial handshake, SetEncodings, FramebufferUpdate parsing for the 0-rect encoding, HTTP JSON, tus 1.0.0 PATCH/HEAD) in the test helper.
- [ ] **Step 4: Run** — expect PASS.
- [ ] **Step 5: Commit** `git add -- tests/draft_client.py tests/test_filedrop.py && git commit -m "tests: draft file-drop client harness"`.

### Task 4: Engine patch and announcement

**Files:**
- Create: `packaging/patches/filedrop-announcement.py` (source patch, applied like the existing patches)
- Modify: `packaging/Dockerfile` (apply the patch to the TigerVNC source tree), `packaging/build_inside.sh` if the build order requires it
- Modify: `app/engine.py` (`build_command` adds `-FileDropEndpoint` when filedrop is enabled; format `samehost https://127.0.0.1:<port>/desktop/ <token>`)
- Test: `tests/integration_filedrop.py` (announcement + upload through the patched engine)

**Interfaces:**
- Consumes: task 2 endpoint (runs in-process in the test), task 3 client, task 1 config.
- Produces: patched `x0vncserver` (and `w0vncserver` if the code path is shared) that announces the endpoint when the client declares the encoding; engine command includes the parameter; integration test proves end-to-end.

- [ ] **Step 1: Locate and verify** — in the TigerVNC 1.16.2 source used by the Docker build, find where `SetEncodings` is handled and where a zero-rectangle framebuffer update is sent; confirm whether the path is shared with `w0vncserver`. Record the exact file/function in the commit message or a note.
- [ ] **Step 2: Write the failing integration test** — start the patched engine with `FileDropEndpoint` (endpoint on 127.0.0.1:<port>), connect the draft client, declare the encoding, assert a rect arrives with URL/token/flags, then `send_offers` + `upload_tus` and assert the file lands; also assert a client that does not declare the encoding receives no rect, and an empty parameter withdraws.
- [ ] **Step 3: Run** the integration test — expect FAIL (no announcement / unpatched engine).
- [ ] **Step 4: Implement** the patch script (parse `FileDropEndpoint` `[samehost ]URL TOKEN`, send/update/withdraw the rectangle), apply it in the Docker build, and pass the parameter from `engine.build_command`; rebuild the image (`REBUILD=1`).
- [ ] **Step 5: Run** the integration test — expect PASS; if `w0vncserver` needs separate work, record Wayland as a follow-up rather than blocking X11.
- [ ] **Step 6: Commit** `git add -- packaging/patches/filedrop-announcement.py packaging/Dockerfile app/engine.py tests/integration_filedrop.py && git commit -m "filedrop: engine announcement patch"`.

### Task 5: UI and headless wiring

**Files:**
- Modify: `app/ui/app_window.py` (file drop card/status: endpoint URL, token, target folder, policy, received list, compatibility notice, start/stop), `app/main.py` (`_start_headless_filedrop` + stop in `run_headless` finally), `app/features.py` if the entry point needs registering
- Modify: `tests/test_ui_smoke.py` (fake endpoint, `_collect_texts`, new tests), `tests/test_core.py` (headless endpoint lifecycle)
- Test: existing UI/core suites

**Interfaces:**
- Consumes: tasks 1–2 (`FileDropEndpoint`, config), task 4 engine parameter.
- Produces: UI card mirroring the tunnel card's behavior (start/stop/status/error/export-not-needed), auto-start with the VNC engine, stop on engine/window close, headless endpoint lifecycle, received-file list, explicit "requires a draft-compatible viewer" notice.

- [ ] **Step 1: Write the failing tests** — UI tests: card shows endpoint/token/folder, start/stop call the endpoint controller, received files appear, compatibility notice present, no dead buttons; headless test: starting the engine with filedrop enabled starts/stops the endpoint, and disabled does not.
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement** the card/controller, headless hook, and wire lifecycle with the engine (mirroring `TunnelProcess`/`_start_headless_tunnel`).
- [ ] **Step 4: Run** `python3 -m unittest tests.test_ui_smoke tests.test_core -v` and the container UI suite (18+ tests) — expect PASS.
- [ ] **Step 5: Commit** `git add -- app/ui/app_window.py app/main.py app/features.py tests/test_ui_smoke.py tests/test_core.py && git commit -m "filedrop: UI and headless lifecycle"`.

### Task 6: Tunnel second service

**Files:**
- Modify: `app/tunnel.py` (`TunnelConfig` optional `file_port`, `build_server_config`/`build_client_config` add a second service only when filedrop is enabled), `app/config.py` (persist), `app/ui/app_window.py` (export text includes the second service conditionally), `tests/test_tunnel.py`, `tests/integration_tunnel.py` (upload through the public URL), `tests/integration_linux.sh` (wire if separate)
- Test: `tests/test_tunnel.py`, `tests/integration_tunnel.py`

**Interfaces:**
- Consumes: tasks 1–5 (endpoint port/public port, token, cert).
- Produces: `server.toml` with a second service only when filedrop is enabled; matching client config entry; export text with both; single-service behavior unchanged when filedrop is off; tunnel E2E upload through the public URL with SameHost substitution.

- [ ] **Step 1: Write the failing tests** — filedrop off → one service in both configs (existing behavior); filedrop on → two services, public default 5902 configurable, token still excluded from the unit; tunnel E2E: draft client uploads through the public endpoint and the file lands.
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement** the second service in the tunnel configs/export and the E2E test; migrate nothing (existing configs simply have filedrop off).
- [ ] **Step 4: Run** `python3 -m unittest tests.test_tunnel -v` and the tunnel integration — expect PASS; then the full suite.
- [ ] **Step 5: Commit** `git add -- app/tunnel.py app/config.py app/ui/app_window.py tests/test_tunnel.py tests/integration_tunnel.py && git commit -m "filedrop: tunnel second service"`.

### Task 7: Packaging, docs, full suite

**Files:**
- Modify: `docs/TESTING_REPORT.md`, `docs/UI_SPEC.md`, `docs/ROADMAP.md`, `docs/SECURITY.md` (endpoint cert/token notes), `.superpowers/sdd/.../progress.md` (ledger)
- Verify: `REBUILD=1 ./scripts/test_linux.sh`, clean-container AppImage run with the draft client upload, AppImage contains patched engines + endpoint cert generation

- [ ] **Step 1: Write the failing verification** — a clean-container check that runs the AppImage's patched `x0vncserver` with `FileDropEndpoint` and the draft client uploads a file; before the patch is bundled it fails.
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement** any packaging gap found (engine patch applied in the image, AppImage bundles patched engines, endpoint cert generated at runtime), then rerun.
- [ ] **Step 4: Run** `REBUILD=1 ./scripts/test_linux.sh` — expect exit 0 with all tunnel/filedrop PASS lines; update `docs/TESTING_REPORT.md` with the real output and note the draft-client acceptance limit (stock viewers do not drop).
- [ ] **Step 5: Update** UI_SPEC/ROADMAP/SECURITY and the ledger; commit `git add -- docs packaging/... && git commit -m "filedrop: packaging verification and docs"`.

---

Plan self-check: every spec section maps to a task (announcement → T4; endpoint/tus/policy → T2; client harness → T3; UI/headless → T5; tunnel → T6; packaging/docs → T7); types/flags (`build_command` parameter format, `FileDropEndpoint.start/stop`, `DraftClient` methods) are consistent across tasks; each task ends with a passing test and a commit; the five Review Focus items each have a owning test.