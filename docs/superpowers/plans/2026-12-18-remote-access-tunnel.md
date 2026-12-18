# Remote access tunnel (rathole) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship v0.5 remote access: MunnaVNC runs a bundled rathole client child process, generates the token and the server half's Noise keypair, exports copy-pasteable `server.toml` + systemd unit for the user's own VPS, and shows the public endpoint and tunnel status in the App UI so any prebuilt VNC client can connect over the Internet.

**Architecture:** A new `app/tunnel.py` owns config generation and a `TunnelProcess` child manager (modeled on `ServerEngine`). The VNC engine, auth, and TLS are untouched. The tunnel is a separate native binary carrying raw TCP; it never terminates VNC TLS or touches pixels in Python. UI changes are additive sections on the existing Connection/Network pages plus dashboard/feature-registry updates.

**Tech Stack:** Python 3 stdlib (TOML via `tomllib` for reads only — we *generate* TOML as text), rathole v0.5.0 (Apache-2.0, static musl binaries), GTK3/PyGObject, PyInstaller AppImage.

**Spec:** `docs/superpowers/specs/2026-12-18-remote-access-tunnel-design.md` (approved)

**Global Constraints** (verbatim from spec/AGENTS.md):

- Tunnel forwards exactly one service: the VNC port; `local_addr = 127.0.0.1:<port>` regardless of `listen_mode`.
- `ServerEngine.build_command()` always appends `-BlacklistThreshold 5 -BlacklistTimeout 30`; do not touch.
- All child processes use `clean_subprocess_env()` (never leak PyInstaller `_internal` into `LD_LIBRARY_PATH`).
- The Python UI never proxies VNC pixels or terminates VNC TLS.
- Never log/store the rathole token or Noise private key in the audit log; secrets follow the keyring-or-0600 pattern.
- `app/features.py`: every active feature must have working behavior; no dead buttons, no fake behavior — the `auto_tunnel` Coming Soon card must not be reachable anywhere once implemented.
- AGENTS.md is not modified in this pass (protected).
- Bundled rathole: Apache-2.0; ship license text + source offer in the AppImage (`usr/share/freevnc/licenses/`).

**Review Focus** (input classes/failure modes the spec implies but no task's tests may exercise; each line pins to its task):

1. Traffic after the VPS rathole server restarts: the client must auto-reconnect without app intervention — pinned by the integration reconnect test (Task 8).
2. Tunnel up but VNC server stopped: forwarding must fail at the VNC layer with a clear client error, and tunnel status must stay connected (not falsely "broken") — pinned by UI status test (Task 6) + core unit (Task 2).
3. Wrong master password through the tunnel: auth must still be enforced end-to-end — pinned by integration wrong-password test (Task 8).
4. Config with a public port colliding with the engine port in a loopback test: tests must pick distinct ports; the app itself must not confuse public port with engine port — pinned by config-generation test (Task 1).
5. Private key leaking into client config / logs: client TOML must contain only the public key; audit must omit secrets — pinned by TOML-generation and audit tests (Tasks 1, 3).

---

### Task 1: Tunnel config generation (`app/tunnel.py`)

**Files:**
- Create: `app/tunnel.py`
- Test: `tests/test_tunnel.py`

**Interfaces:**
- Consumes: none.
- Produces: `TunnelConfig` dataclass with fields `enabled: bool`, `server_host: str`, `server_port: int` (control, default 2333), `public_port: int` (default 5901), `transport: str` (`"noise"`|`"tcp"`), `token: str`, `server_public_key: str | None` (hex or base64, chosen by rathole key format), `server_private_key: str | None`, `vnc_port: int`; `generate_token() -> str`, `generate_noise_keypair() -> tuple[str, str]`, `build_client_config(cfg: TunnelConfig) -> str`, `build_server_config(cfg: TunnelConfig) -> str`, `build_systemd_unit(cfg: TunnelConfig) -> str`.

- [ ] **Step 1: Write the failing test** in `tests/test_tunnel.py` (unittest style, runnable on any host — no GTK/rathole needed):
  - `test_client_config_has_no_private_key`: build a config, assert `build_client_config()` contains `remote_public_key` when transport is noise, contains **no** `local_private_key`, and contains the token.
  - `test_server_config_contains_private_key`: assert `build_server_config()` contains `local_private_key`, the token, and `local_addr`/`remote_addr` settings, and does **not** contain the client's pinned key.
  - `test_service_name_and_addresses`: assert service name `freevnc`, `local_addr = 127.0.0.1:<vnc port>`, remote public port from `public_port`.
  - `test_systemd_unit`: assert unit contains `ExecStart` with `rathole server` and the config path, `Restart=always`, and no token (token lives in the config file, not the unit).
  - `test_tcp_transport_omits_noise_keys`: with `transport="tcp"`, neither config contains `*_private_key`.
- [ ] **Step 2: Run test to verify it fails**: `python3 -m unittest tests.test_tunnel -v` → FAIL with `ModuleNotFoundError: app.tunnel`.
- [ ] **Step 3: Implement** the functions in `app/tunnel.py`. Generate Noise keys as 32 random bytes **base64-encoded** (rathole expects `key_encoded_in_base64`; pattern `Noise_NK_25519_ChaChaPoly_BLAKE2s` default), token as `secrets.token_urlsafe(32)`. TOML emitted by hand (no new dependency) with the exact keys the README shows: `[client.transport.noise] pattern/local_private_key/remote_public_key`, `[server.transport.noise] pattern/local_private_key`, services with `type = "tcp"`, `local_addr`/`remote_addr` per side, and a mandatory `token`. Verify the key encodings with a quick smoke run of the real rathole binary (start server+client in scratch, confirm the tunnel forwards) before relying on them in tests.
- [ ] **Step 4: Run test to verify it passes**: `python3 -m unittest tests.test_tunnel -v` → PASS.
- [ ] **Step 5: Commit** `add tunnel config generation with TOML tests`.

### Task 2: TunnelProcess lifecycle

**Files:**
- Modify: `app/tunnel.py`
- Test: `tests/test_tunnel.py` (append)

**Interfaces:**
- Produces: `TunnelProcess` with `start(cfg, client_config_path) -> int` (returns pid), `stop() -> None`, `is_running() -> bool`, `pid() -> int | None`, `status() -> str` (`"stopped" | "starting" | "running" | "error"`), `last_error: str | None`, `tail_log(lines: int) -> str`, plus `rathole_binary() -> str | None` using `find_binary("rathole")`. The caller supplies the client TOML path written by `write_tunnel_configs` (Task 1) — the process manager does not write config files.
- Consumes: `TunnelConfig` from Task 1; `clean_subprocess_env`, `find_binary` from `app/paths.py`.

- [ ] **Step 1: Write the failing test**: a fake `rathole` shim (shell script in tmpdir that logs its argv/env and sleeps) installed via `FREEVNC_BIN_DIR`/monkeypatched `find_binary`; assert `start()` launches it with the generated client config, `is_running()` true, `stop()` terminates the group and `is_running()` false, and `tail_log()` returns the shim's output; assert the child env does **not** contain `_internal` (call `clean_subprocess_env` and check).
- [ ] **Step 2: Run test to verify it fails** → FAIL (`TunnelProcess` missing).
- [ ] **Step 3: Implement** `TunnelProcess`: Popen with `start_new_session=True`, stdout/stderr appended to `config/tunnel.log`, `env=clean_subprocess_env()`, SIGTERM to the process group then SIGKILL fallback (copy the pattern from `ServerEngine.stop`), status transitions, `last_error` on non-zero exit during startup (short sleep like `ServerEngine`).
- [ ] **Step 4: Run test to verify it passes** → PASS.
- [ ] **Step 5: Commit** `add TunnelProcess child lifecycle with tests`.

### Task 3: Config persistence + secrets handling

**Files:**
- Modify: `app/config.py`
- Test: `tests/test_tunnel.py` (append)

**Interfaces:**
- Consumes: `ConfigStore` (existing `data`/`set`/`get`/`save`), `keyring` helpers.
- Produces: `ConfigStore.tunnel_config() -> TunnelConfig` (reads/defaults `data["tunnel"]` dict, deriving `vnc_port` from `port`), `ConfigStore.save_tunnel_config(cfg: TunnelConfig) -> None` (writes non-secret fields into `data["tunnel"]`; stores `token` and `server_private_key` under `data["tunnel_secrets"]` 0600 config, or keyring entries when `DBUS_SESSION_BUS_ADDRESS` is available — follow the `master_password_in_keyring` pattern), `ConfigStore.clear_tunnel_secrets() -> None`.

- [ ] **Step 1: Write the failing test**: round-trip a config through a temp `ConfigStore` (`FREEVNC_CONFIG_DIR` override); assert token/private key survive a reload; assert `audit.record(dir, "tunnel_config_saved")`-style events exist with no secret substrings in the audit tail; assert secret store handles keyring-unavailable (no D-Bus) by falling back to 0600 config.
- [ ] **Step 2: Run test to verify it fails** → FAIL.
- [ ] **Step 3: Implement** the three methods in `app/config.py`, mirroring `get_master_password`/`_store_master_secret` structure. `reset()` must also clear tunnel config + secrets (add to the reset loop/list).
- [ ] **Step 4: Run test to verify it passes** → PASS.
- [ ] **Step 5: Commit** `persist tunnel config and secrets with tests`.

### Task 4: UI wiring in `MainWindow` (Connection page + Network page + dashboard)

**Files:**
- Modify: `app/ui/app_window.py`, `app/features.py`
- Test: `tests/test_ui_smoke.py` (append cases)

**Interfaces:**
- Consumes: `TunnelConfig`, `TunnelProcess`, `ConfigStore.tunnel_config/save_tunnel_config` from Tasks 1–3; existing `make_card`, `make_row`, `make_label`, `make_button`, `make_badge`, `show_message_dialog`, `show_error_dialog`, `copy_to_clipboard`.
- Produces: `MainWindow` tunnel state: `self.tunnel: TunnelProcess | None`, `self._tunnel_cfg: TunnelConfig`; handlers `toggle_tunnel`, `apply_tunnel_settings`, `export_vps_setup`, `refresh_tunnel_status()`; dynamic keys `tun_status_badge`, `tun_endpoint_label`, `tun_status_label`, plus Network-page `tun_card` widget refs.

- [ ] **Step 1: Write the failing UI smoke tests** (follow existing `tests/test_ui_smoke.py` patterns — inspect that file first for how pages/buttons are queried):
  - Remote access section renders on Connection page with Enabled toggle, VPS host/control-port/public-port entries, transport choice, and a disabled/greyed Start Tunnel until fields are filled.
  - Export VPS setup opens a dialog containing `server.toml` text (with `local_private_key`) and the systemd unit; copying works via the existing clipboard path.
  - With a fake `TunnelProcess` state "error", the tunnel status badge shows error + last error; "running" shows public endpoint `host:public_port`.
  - Network page no longer contains a Coming Soon card for `auto_tunnel`; the `auto_tunnel` feature in the Session Features/Capabilities card shows Active.
  - Dashboard "Tunnel & Mesh" button becomes "Open Remote access" and no longer opens the Coming Soon dialog for `auto_tunnel`.
- [ ] **Step 2: Run test to verify it fails** → FAIL.
- [ ] **Step 3: Implement** the UI in `app_window.py`: add a "Remote access" card at the end of `_build_connection_page`; add a live tunnel card in `_build_network_page` replacing the `auto_tunnel` entry in the `("auto_tunnel", "mesh_network", "code_connect")` loop (handle `auto_tunnel` separately); update the network "why" banner text; dashboard: replace the "Tunnel & Mesh" coming-soon button with "Open Remote access" → `show_page("connection")`; update `features.py`: `auto_tunnel` → status `"active"` with a description mentioning the rathole relay; `refresh()` updates tunnel widgets when the Connection/Network pages are current (guard with `self._dynamic.get(...)` and `self._updating`). `TunnelProcess` must be started/stopped via handlers, not during `refresh()`.
- [ ] **Step 4: Run test to verify it passes** → PASS.
- [ ] **Step 5: Commit** `add tunnel UI section and flip auto_tunnel feature active`.

### Task 5: App lifecycle + headless CLI

**Files:**
- Modify: `app/ui/app_window.py` (`_startup_start`, `_on_destroy`, `start_server`, `stop_server`), `app/main.py` (headless)
- Test: `tests/test_core.py` (append small lifecycle tests using fake binary shims if feasible; otherwise covered by integration Task 8)

**Interfaces:**
- Consumes: `TunnelProcess`, `ConfigStore.tunnel_config` from Tasks 1–3.
- Behavior: when tunnel config is enabled: `_startup_start` starts server then tunnel if `auto_start` (default true); `stop_server` stops the VNC engine but leaves the tunnel running (design decision) — UI shows both states; `_on_destroy` stops tunnel if it was started by the app; `FREEVNC_AUTOSTART=1` path starts both. Headless `--headless` starts the tunnel when enabled at startup and stops it on SIGTERM (reuse the existing SIGTERM handling in `app/main.py`).

- [ ] **Step 1: Write the failing test**: `ConfigStore` with tunnel enabled + a fake rathole shim on PATH → calling the app's start sequence starts the shim process and `is_running()`; destroying stops it.
- [ ] **Step 2: Run test to verify it fails** → FAIL.
- [ ] **Step 3: Implement** lifecycle hooks and headless wiring (minimal: tunnel start/stop in the headless run loop; new flags not needed — tunnel config comes from `config.json`).
- [ ] **Step 4: Run test to verify it passes** → PASS.
- [ ] **Step 5: Commit** `wire tunnel into app startup/shutdown and headless mode`.

### Task 6: Packaging — bundle rathole in the AppImage + licenses

**Files:**
- Modify: `packaging/build_inside.sh`, `packaging/build_appimage.sh` (only if needed), `app/ui/app_window.py` (licenses dialog text)
- Test: none direct (verified via clean-container AppImage run)

**Interfaces:**
- Produces: `rathole` on `PATH`/bundled dir in the AppImage for x86_64 and aarch64; license file `usr/share/freevnc/licenses/RATHOLE-APACHE-2.0.txt` plus source link; Licenses dialog mentions rathole v0.5.0 Apache-2.0.

- [ ] **Step 1: Add a build step** in `build_inside.sh`: download the rathole v0.5.0 release zip for the target platform — `rathole-x86_64-unknown-linux-gnu.zip` on x86_64 (glibc-linked; the AppImage already uses host glibc) or `rathole-aarch64-unknown-linux-musl.zip` on aarch64 (static) — unzip, verify it runs (`rathole --version`), install as `usr/bin/rathole` with mode 0755, copy the Apache-2.0 text into `usr/share/freevnc/licenses/`. Pin the version; add a build-arg override (`RATHOLE_VERSION`).
- [ ] **Step 2: Verify in a clean container** per AGENTS.md: build the AppImage, extract-and-run in a container without host Python/GTK/TigerVNC, and confirm `rathole --version` resolves from the bundle (`FREEVNC_BIN_DIR`/PATH behavior) — with a quick smoke that the binary starts (`ratholo client --help` equivalent; use `--help`).
- [ ] **Step 3: Update the Licenses dialog** to list rathole v0.5.0 (Apache-2.0, source: https://github.com/rathole-org/rathole).
- [ ] **Step 4: Commit** `bundle rathole v0.5.0 in AppImage with license`.

### Task 7: Integration test — real rathole halves + vncviewer

**Files:**
- Modify: `scripts/test_linux.sh` (Dockerfile additions if needed: install `unzip`, download rathole v0.5.0 musl binary), add `tests/integration_tunnel.py`
- Test: `tests/integration_tunnel.py` (run inside the Linux test image)

**Interfaces:**
- Uses: real `rathole` (server + client), real `x0vncserver`/`vncviewer`, real master password.

- [ ] **Step 1: Write the integration test** (bash/python driver inside the image):
  1. Generate a master password (≤8 chars) via the app's normal flow (or write `passwd.vnc` via the existing helper).
  2. Start a rathole **server** on `127.0.0.1:2333` with a generated `server.toml` (bind `:public_port` 127.0.0.1:<P> where P != 5900; Noise enabled with the same keypair the client pins).
  3. Start x0vncserver on the test X display with TLSVnc on port 5900.
  4. Start the rathole **client** with the generated `client.toml` (`local_addr=127.0.0.1:5900`, remote `127.0.0.1:P`).
  5. Connect with `vncviewer` to `127.0.0.1:P` using the master password (TLSVnc); assert the connection succeeds (vncviewer exit/log "connected").
  6. Kill the rathole server; wait; assert the client log shows a retry/error and the app-level tunnel status would be degraded; restart the server; assert the client reconnects (new session accepted) without touching the client process.
  7. Wrong-password attempt: connect with a wrong password and assert rejection.
  8. Cleanup: stop all processes, assert no listeners remain on the test ports (mirrors the existing `PASS server stop releases port` check).
- [ ] **Step 2: Run the integration test** in the Linux image → verify it FAILs before the app changes are exercised (it exercises rathole directly, so it should pass standalone; it validates the harness).
- [ ] **Step 3: Implement** the test and wire it into `scripts/test_linux.sh` (skip only if rathole binary unavailable — then report SKIP, not silent pass).
- [ ] **Step 4: Run test to verify it passes** → PASS.
- [ ] **Step 5: Commit** `add tunnel integration test with real rathole halves`.

### Task 8: Full suite + AppImage verification + docs

**Files:**
- Modify: `docs/TESTING_REPORT.md`, `docs/UI_SPEC.md`, `docs/ROADMAP.md` (mark v0.5 shipped), README if it lists features
- Run: `REBUILD=1 ./scripts/test_linux.sh` (all 54 core + 7 UI smoke + clipboard + integration + tunnel integration), clean-container AppImage verification

- [ ] **Step 1: Run the full Linux suite** with the new tests; fix regressions. `docs/TESTING_REPORT.md` must be updated with the tunnel results (as the clipboard work did).
- [ ] **Step 2: Build + verify AppImage in a clean container** (`--appimage-extract-and-run`), including the tunnel UI smoke in Xvfb and `rathole --version` from the bundle.
- [ ] **Step 3: Update docs**: TESTING_REPORT.md (tunnel + integration results), UI_SPEC.md (Remote access section), ROADMAP.md (v0.5 shipped with the rathole approach).
- [ ] **Step 4: Commit** `update docs and run full suite` (or split: tests first, docs second).
