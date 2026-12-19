# Testing Report — FreeVNC Server v0.4.0 Prototype

Environment: macOS arm64 host + Docker (OrbStack) Linux arm64 and x86_64 Debian bookworm containers.

## Automated test results (v0.4.0)

### 1. Core unit tests (`tests/test_core.py`)
- **54 tests, all PASS** (macOS arm64 host and Linux arm64 container).
- Existing coverage: password validation/generation, `vncpasswd -f` wrapper, PAM service detection, config persistence/permissions (0600, `listen_mode` default), autostart toggle, feature registry, network helpers/`find_free_port(host=...)`, session detection (X11/Wayland supported/backend missing/none/`FREEVNC_FORCE_X11` override), `x0vncserver` vs `w0vncserver` command construction, localhost `-interface 127.0.0.1` and blacklist flags, firewall detection (ufw/firewalld/none/localhost), audit log 0600/permissions, CLI parsing/overrides, headless start/SIGTERM/parent-exit handling.
- New auth-hardening coverage:
  - `validate_master_password` accepts 1–128 chars and rejects 129, newline, NUL; `generate_password` still defaults to 8 chars and validates custom lengths.
  - `write_master_hash` writes a 0600 `$6$` SHA-512 hash via `openssl passwd -6 -stdin`; `master_hash_file_valid` requires a complete `$6$salt$86-char-hash` format.
  - Scheme selection/migration: ≤8 chars keeps/returns `TLSVnc` + `passwd.vnc`; 9–128 chars with `FREEVNC_BUNDLED=1` selects `TLSPlain` + 0600 `master.passwd` and removes `passwd.vnc` (and vice versa); missing hash file is regenerated on ensure.
  - Long passwords are rejected with a clear error when not bundled; engine command construction also rejects them.
  - Keyring wrapper with mocked `app.keyring`: store sets `master_password_in_keyring` and removes plaintext from `config.json`; lookup is cached per `ConfigStore` instance; reset clears the keyring entry; store failure falls back to 0600 config.
  - Hash-scheme engine commands: master mode uses `-SecurityTypes TLSPlain -PlainUsers master`, no `-PasswordFile`, and child env `FREEVNC_MASTER_HASH_FILE`; system mode uses `-PlainUsers tester,master` with `-PAMService`.
  - `certificate_fingerprint` parses PEM certs, returns uppercase colon-separated SHA-256, and returns empty for invalid/missing files.

### 2. GTK UI smoke tests (`tests/test_ui_smoke.py`)
- **7 tests, all PASS** under Xvfb `:99` in Linux arm64 container.
- Visits all 9 pages, verifies stack switches, Start/Stop button calls engine, Coming Soon dialog opens/closes, authentication toggle switches config (`master` ↔ `system`), master password save updates password file, and Access scope switch persists `lan` ↔ `localhost` with audit event.
- New UI test: master password entry accepts `MAX_MASTER_PASSWORD_LEN` (128); with `FREEVNC_BUNDLED=1`, saving a long password switches UI to TLSPlain / username `master`, shows the certificate SHA-256 fingerprint on Connection page, masks the password on Dashboard and reveals it via toggle.

### 3. Real TigerVNC master-password integration (`tests/integration_engine.py`)
- **PASS** under Xvfb `:99` using compiled bundled engines (`FREEVNC_BUNDLED=1`).
- Short scheme: engine starts `x0vncserver` with generated TLS cert + `passwd.vnc` on port 5911; real `vncviewer` 1.12 negotiates `Connected to host` → `VeNCrypt(19)` → `TLSVnc (258)` → pixel format/continuous updates; engine stop releases port.
- Long scheme: engine starts with `-SecurityTypes TLSPlain -PlainUsers master` and `FREEVNC_MASTER_HASH_FILE` pointing at the 0600 SHA-512 hash on port 5916; real `vncviewer` with `VNC_USERNAME=master` and the long password negotiates `TLSPlain (259)` → pixel format; wrong password rejected; server stop releases port.

### 4. Real TigerVNC Linux `$USER` PAM integration (`tests/integration_system_auth.py`)
- **PASS** as unprivileged user `tester` (password `testpass123`) under Xvfb.
- Engine builds and starts `x0vncserver ... -SecurityTypes TLSPlain,TLSVnc -PAMService tigervnc -PlainUsers tester`.
- Real `vncviewer` with `VNC_USERNAME=tester VNC_PASSWORD=testpass123` negotiates `TLSPlain (259)` and proceeds to pixel format/desktop window.
- Wrong password test: `Authentication failure: ... invalid password or username` — **PASS rejected**.

### 5. Real Wayland integration (`tests/integration_wayland.py`)
- **PASS** in Linux container as non-root user `tester` under headless Sway (`WLR_BACKENDS=headless WLR_RENDERER=pixman`, `dbus-run-session`) with `XDG_SESSION_TYPE=wayland` and `WAYLAND_DISPLAY=wayland-1`.
- Engine command verified as compiled `w0vncserver` with no `-display`/`-fg`/`-verbose`; shared TLS/password/port/auth flags used.
- Real `vncviewer` connected with `VeNCrypt` → `TLSVnc`, used pixel format/continuous updates; server sent framebuffer updates (`EncodeManager: Framebuffer updates: 2`), proving Wayland capture → RFB works; engine stop released port 5913.
- Container had `xdg-desktop-portal` + `xdg-desktop-portal-wlr` on the session bus, verifying portal-introspection fallback to native wlroots capture.

### 6. Headless CLI smoke (`tests/integration_linux.sh`)
- **PASS** `python3 -m app --headless --port 5914 --listen localhost` binds loopback only, writes 0600 `audit.log` (no secrets), and shuts down cleanly on SIGTERM.

### 7. AppImage builds (v0.4.0)
- `dist/FreeVNC-Server-aarch64.AppImage` (~50 MB, SHA-256 `cc0e15973e7549bc1549c70953d93f0e323a445867c06b71684b30b9c36e8f3b`).
- `dist/FreeVNC-Server-x86_64.AppImage` (~51 MB, SHA-256 `326aaee9babb466a50c45825698fc2d793304356803e273591ae24bf01795715`).
- Both bundles include compiled patched TigerVNC 1.16.2 `x0vncserver` + `w0vncserver` (headless-keyboard guard + TLSPlain master-hash validator), `vncpasswd`, `openssl` (+ `openssl.cnf`), and `secret-tool` with their non-glibc shared-library closure. AppRun sets `FREEVNC_BUNDLED=1`.

### 8. Clean-container end-to-end tests (v0.4.0, both architectures)
Fresh `debian:bookworm` containers with no Python/GTK/TigerVNC server installed (only Xvfb, xauth, ImageMagick, xdotool, TigerVNC viewer; plus headless Sway/portal packages for Wayland). Both aarch64 (native) and x86_64 (`--platform linux/amd64`) passed:
- `--version` → `FreeVNC Server 0.4.0`.
- **X11 short password:** UI **Start Server** via xdotool → bundled `x0vncserver` on port 5900 with `-SecurityTypes TLSVnc -PasswordFile .../passwd.vnc`; 0600 `config.json`/`passwd.vnc`, no `master.passwd`; real `vncviewer` with `-passwd passwd.vnc -SecurityTypes TLSVnc` negotiated `VeNCrypt` → `TLSVnc (258)` → pixel format.
- **X11 long password:** pre-seeded config with 9–128 scheme + 0600 `master.passwd` (`$6$testsalt$…`); UI **Start Server** → bundled `x0vncserver` on port 5901 with `-SecurityTypes TLSPlain -PlainUsers master` and no `-PasswordFile`; real `vncviewer` with `VNC_USERNAME=master` + long password negotiated `TLSPlain (259)` → pixel format; wrong password produced `Authentication failure: Authentication failed` (**rejected**).
- **Wayland long password:** non-root `tester` under Xvfb UI (`GDK_BACKEND=x11`) with headless Sway + D-Bus session (`XDG_SESSION_TYPE=wayland`, `WAYLAND_DISPLAY=wayland-1`); UI **Start Server** → bundled `w0vncserver` on port 5902 with `-SecurityTypes TLSPlain -PlainUsers master`; real `vncviewer` with `VNC_USERNAME=master` + long password negotiated `TLSPlain (259)` → pixel format. This confirms the hash validator patch works in both compiled engines, not only X11.
- **Headless AppImage (aarch64 clean container):** `--headless --port 5915 --listen localhost` with long-password config + Xvfb printed `listening on 127.0.0.1:5915`, bundled `x0vncserver` received `-interface 127.0.0.1 -SecurityTypes TLSPlain -PlainUsers master`, wrote 0600 audit `server_started`, stopped via AppImage parent SIGTERM reparenting detection, and released the port.
- **Keyring:** clean containers had no Secret Service daemon, so the app used the documented 0600 `config.json` fallback (`master_password_in_keyring: false`); `secret-tool` is bundled in both AppImages. Secret Service store/lookup/reset/caching is verified via mocked unit tests.

### 9. Screenshots captured from the aarch64 AppImage in the clean container
- `docs/screenshots/dashboard.png`, `dashboard_running.png`, `connection.png` (shows certificate SHA-256 fingerprint + Copy Fingerprint), `authentication.png` (1–128 char copy + keyring/fallback note).
- Existing screenshots retained: `network.png`, `display.png`, `sessions.png`, `logs.png`, `settings.png`, `about.png`, `coming_soon.png`.

### 10. X11 clipboard round-trip (clipboard pass)

- Command: `REBUILD=1 ./scripts/test_linux.sh` in the Docker tester image (compiled TigerVNC 1.16.2 engines, viewer 1.12.0, Xvfb `:99` plus a second Xvfb for the viewer, `openbox`, `xclip`).
- Result: 54 core tests OK; 12 UI smoke tests OK, including `test_clipboard_card_and_copy_test`, `test_clipboard_card_wayland_unavailable`, `test_clipboard_card_no_x11_session`, `test_clipboard_card_wayland_unsupported`, and `test_dashboard_clipboard_badge_states`; the new `tests/integration_clipboard.py` passed both directions:
  - `PASS clipboard sync ready`
  - `PASS local clipboard -> remote desktop`
  - `PASS remote desktop -> local clipboard`
  - `PASS server stop releases port`
- The test starts private Xvfb displays (`:90`-`:99` desktop, `:100`-`:110` viewer) instead of inheriting the harness display, sets `DISPLAY`/`XDG_SESSION_TYPE=x11` for the engine, and uses a sentinel round-trip to prove clipboard sync before the real assertions. It compares exact text (no newline normalization), round-trips multi-line Unicode, and checks the port with a connect probe (so TIME_WAIT is not a false positive). It inherits `FREEVNC_BUNDLED` from the harness rather than forcing it, because the bundled engine rejects `-fg` while the system wrapper requires it.
- The viewer display runs `openbox` so the viewer window has focus (clipboard sync needs that focus headless). The test cleans up the viewer/engine/both Xvfb displays/WM and prints viewer and engine log tails on failure; a forced `xclip` failure exits 1 with no display/port leaks.
- All existing integrations still pass: TLSVnc, long-password TLSPlain, PAM system auth plus wrong-password rejection, Wayland `w0vncserver`, and the headless CLI.
- Test fixture note: without a window manager/focus on the viewer X display, the viewer does not reliably forward clipboard changes; `openbox` is required by the test.
- Clean-container AppImage check: built `dist/FreeVNC-Server-x86_64.AppImage` (SHA-256 `709ec79a09cd311598b61249fd897c90423e3a667e6973a9a024e274930ee1dc`) and ran it headless in a fresh Debian bookworm container with only Xvfb/openbox/xclip/vncviewer. The bundled `x0vncserver` passed both directions (`PASS local clipboard -> remote desktop`, `PASS remote desktop -> local clipboard`), verifying the packaged engine rather than only the source tree.

## Historical verification (v0.1–v0.3)

- v0.3.0 tested 45 core + 6 UI smoke tests, headless CLI, firewall diagnostics (mocked), localhost/blacklist flags in real TigerVNC logs, AppImage clean containers for both arches, PAM end-to-end, and headless AppImage reparenting behavior.
- v0.2.0 added Wayland `w0vncserver` integration under headless Sway and clean-container Wayland verification.
- v0.1.0 validated initial X11 prototype, TLSVnc master password, and AppImage packaging.

## Bugs found and fixed during testing

1. **Blocking success dialog** in UI smoke test (`save_master_password` opened modal dialog) → changed success feedback to non-blocking toast.
2. **GTK stack reset on `show_all()`** caused Dashboard content on every page → overrode `MainWindow.show_all()` to restore requested initial page.
3. **PyInstaller missing transitive GTK/Wayland libs** in clean container → dependency-closure pass copying missing non-glibc libs into `_internal`.
4. **Bundled OpenSSL missing config** → bundled `openssl.cnf` and wrapper sets `OPENSSL_CONF`.
5. **Debian `x0vncserver` is a Perl wrapper** requiring missing `TigerVNC::Common` → compile real `x0vncserver` from TigerVNC 1.16.2 for the AppImage.
6. **Emoji icons rendered as missing-glyph boxes** → replaced with safe symbols.
7. **`LD_LIBRARY_PATH` leaked PyInstaller libs to child processes** → `clean_subprocess_env()` for all child subprocesses; wrappers never inherit it; removed external `dirname` from AppRun/wrappers.
8. **`FREEVNC_FORCE_X11=1` did not override `XDG_SESSION_TYPE=wayland`** → force_x11 now overrides both Wayland signals.
9. **TigerVNC 1.16.0 `w0vncserver` segfaulted on headless seats with no keyboard** → upgraded to 1.16.2 and added `packaging/patches/w0vncserver-no-keyboard.py`.
10. **Sway refuses to run as root** → Linux/clean Wayland tests run headless Sway as non-root `tester`.
11. **v0.4 compiler portability:** Python 3.13+ lacks `crypt`; SHA-512 hash generation uses `openssl passwd -6 -stdin`, and the TigerVNC validator patch uses `crypt_r` from `libcrypt` (`libcrypt-dev` added to builder). Patch verified against fresh TigerVNC v1.16.2 and compiles in both arches.
12. **v0.5 tunnel integration harness:** rathole opens the service port only after the client attaches, and vncviewer prints "Connected to host" on TCP connect before auth — the integration test starts the client before waiting for the public port and asserts on three output modes (connected / auth_failed / unreachable).
13. **Clean Wayland test harness:** GTK chooses the Wayland backend when `WAYLAND_DISPLAY` is set, so the Xvfb click harness uses `GDK_BACKEND=x11` while the app still detects the Wayland session for `w0vncserver`; the root-owned AppImage extract dir from the X11 run is cleared before running as `tester`.

### 11. Remote access tunnel (v0.5)

- Command: `REBUILD=1 ./scripts/test_linux.sh` in the Docker tester image (rathole v0.5.0 installed in the image; compiled TigerVNC 1.16.2 engines, viewer 1.12.0, Xvfb `:99`).
- Result: 54 core tests OK; 18 UI smoke tests OK, including the 10 `TestTunnelUi` cases (start/stop/status, error shows last error, export dialog contains server private key + systemd unit, unit has no token, auto_start false does not start, dashboard "Open Remote access" navigation); headless CLI smoke OK; host `python3 -m unittest tests.test_core tests.test_tunnel` → 73 tests OK (skipped=1).
- `tests/integration_tunnel.py` (real rathole server+client + x0vncserver + vncviewer over TLSVnc through the tunnel) passed all checks:
  - PASS x0vncserver listening on 5912
  - PASS rathole client started through tunnel
  - PASS prebuilt vncviewer connects through tunnel (TLSVnc)
  - PASS wrong master password rejected through tunnel
  - PASS tunnel fails while rathole server is down
  - PASS tunnel client auto-reconnected after server restart
  - PASS tunnel stays up with engine down and recovers after restart
  - PASS tunnel/VM processes stopped and ports released
- AppImage (Task 8): `./packaging/build_appimage.sh` → `dist/FreeVNC-Server-x86_64.AppImage` (52 MB) + `.sha256` (verified OK). Clean-container check in `ubuntu:24.04` with only Xvfb/xauth/xdotool and runtime libs (no host Python/GTK/TigerVNC): the AppImage (`--appimage-extract-and-run`, no FUSE) launches and its `freevnc-server` window maps under Xvfb. The extracted AppDir contains `usr/bin/rathole` reporting Build Version 0.5.0 with base64/noise/server/client/tls features, and `usr/share/freevnc/licenses/RATHOLE-APACHE-2.0.txt`.

### 12. File drop engine announcement (v0.6 Task 4)

- Command: `REBUILD=1 ./scripts/test_linux.sh` in the Docker tester image (rebuilt with `packaging/patches/filedrop-announcement.py`; compiled TigerVNC 1.16.2 engines).
- Result: 57 core tests OK (including 3 new `FileDropEngineCommandTests` cases: parameter present when enabled, absent when disabled, absent when the token is empty), 18 UI smoke OK, headless CLI OK, engine/tunnel/clipboard/system-auth/Wayland integrations OK, `==> All Linux tests passed` (SUITE_EXIT=0).
- `tests/integration_filedrop.py` (patched x0vncserver + draft client, `-SecurityTypes None` so the minimal client can reach SetEncodings) passed:
  - PASS engine listening with FileDropEndpoint
  - PASS draft client receives DesktopEndpoint announcement (URL/token/SameHost flag)
  - PASS draft client uploads through patched engine (SHA-256 file lands in inbox)
  - PASS client without the encoding gets no announcement
- Patch behaviour: both engines expose a `FileDropEndpoint` parameter (`[samehost ]URL TOKEN`, empty withdraws); when a client declares `0x46445031` in SetEncodings the server sends a zero-sized framebuffer rectangle with the draft-1 payload. The value is captured once, so endpoint changes take effect on restart/reconnect.
- Wiring: `app/engine.py` `build_command()` appends `-FileDropEndpoint "samehost https://127.0.0.1:<port>/ <token>"` when file drop is enabled and no tunnel exposes the file service; with an enabled tunnel and `file_port`, it announces `https://<server_host>:<file_port>/ <token>` (no SameHost). The tunnel configs gain a second `file-drop` service (server bind 0.0.0.0:<file_port, default 5902>; client local 127.0.0.1:<filedrop port>) only when file drop is enabled; without a filedrop config the configs stay single-service. The tunnel card has a file-drop public port field, the export includes the second service, and headless tunnel start writes the configs with the filedrop config.

### 13. File drop UI and headless lifecycle (v0.6 Task 5)

- Command: `REBUILD=1 ./scripts/test_linux.sh` in the Docker tester image.
- Result: 60 core tests OK (including 3 new headless cases: start/stop the real endpoint, disabled returns None, `run_headless` stops the endpoint on exit), 25 UI smoke tests OK (including 7 new `TestFileDropUi` cases: card content/endpoint/token/folder/compatibility notice, start/stop status, received list, start error, `start_server` auto-start/stop, disabled skip, toggle persistence), and all integrations OK, `==> All Linux tests passed` (SUITE_EXIT=0).
- `tests/integration_filedrop.py` now also runs the real app headless with file drop enabled and uploads through it:
  - PASS headless app runs the file-drop endpoint and accepts an upload
  - PASS headless app stops the file-drop endpoint on exit
- UI: the Connection page has a File drop card (enable switch, endpoint URL + bearer token, port, policy Auto/Ask, save folder, Save/Start/Stop/Refresh received, received-file list, and an explicit notice that stock viewers connect but do not support file drop). Start/stop/auto-start-with-engine and stop-on-engine-stop/window-close are wired; `ask` policy shows an Approve/Reject dialog from the UI thread (the upload handler blocks until answered); headless mode starts/stops the endpoint and creates the save folder.
- Test doubles: `FakeFileDrop` in `tests/test_ui_smoke.py` mirrors `FileDropController`; `_collect_texts` now includes Gtk.Label text.

### 14. Tunnel file-drop service (v0.6 Task 6)

- Command: `REBUILD=1 ./scripts/test_linux.sh` in the Docker tester image.
- Result: 62 core tests OK (including 2 new engine command cases: tunneled file drop announces `https://relay.example.com:5992/ fd-token-123` with no `samehost`; local file drop still uses `samehost https://127.0.0.1:5902/ ...`), 22 tunnel tests OK (including 6 new config cases: client/server get `file-drop` services with the right local/public addresses, file port defaults to 5902, disabled file drop omits the service, written configs include it, and no filedrop arg still yields one service), 25 UI smoke OK, and all integrations OK, `==> All Linux tests passed` (SUITE_EXIT=0).
- `tests/integration_tunnel.py` now runs a two-service tunnel (VNC on 5991 → 5912, file drop on 5992 → 127.0.0.1:<fd_port>) with a real local FileDropEndpoint and verifies:
  - PASS local file-drop endpoint listening on 5902
  - PASS file drop uploads through the tunnel public URL (draft client offers/uploads to `https://127.0.0.1:5992/`, file lands in the inbox)
  - the existing vncviewer TLSVnc/wrong-password/auto-reconnect checks still pass with the extra service.
- Implementation: `TunnelConfig.file_port` (0 → 5902 default) persisted in `config.json`; `build_client_config/build_server_config/write_tunnel_configs` take an optional filedrop dict and add the second service only when it is enabled and has a token; `engine.build_command` announces the public file URL (no SameHost) when the tunnel is enabled and `file_port` is set; the tunnel card exposes the public port and syncs saved values; the VPS export includes the second service; headless tunnel start writes configs with the filedrop config. The file service shares the tunnel token (the file token stays local), and the systemd unit still contains no token.

### 15. Packaging, docs, full suite (v0.6 Task 7)

- Commands: `REBUILD=1 ./scripts/test_linux.sh` and `python3 tests/integration_appimage.py` (clean container).
- Result: full suite exit 0 with `==> All Linux tests passed` — 62 core tests OK, 22 tunnel tests OK, 25 UI smoke OK, all integrations OK (SUITE_EXIT=0). The clean-container AppImage check passes:
  - PASS AppImage starts the patched engine and file-drop endpoint in a clean container
  - PASS AppImage bundles the patched engine and passes -FileDropEndpoint
  - PASS AppImage file-drop endpoint listening inside the clean container
  - PASS draft client uploads through the AppImage endpoint and the file lands
- Packaging gaps found and fixed: the headless app did not ensure the endpoint certificate, so the clean-container headless run failed with `[Errno 2] No such file or directory` and exited; `_start_headless_filedrop` now creates the save folder and calls `config.ensure_filedrop_cert()`. `app/filedrop/cert.py` locates openssl through `find_binary()` (FREEVNC_BIN_DIR first, then PATH) so the AppImage's bundled `usr/bin/openssl` is used. The AppImage was rebuilt with `REBUILD=1 ./packaging/build_appimage.sh` (patched engines + bundled openssl/rathole/engines).
- Test approach: the clean check extracts the AppImage and runs the bundled `usr/bin/freevnc-server/freevnc-server` directly with FREEVNC_BIN_DIR/FREEVNC_BUNDLED/LD_LIBRARY_PATH set (the AppImage runtime forks the app and the headless reparenting stop logic exits it), asserts the engine process cmdline contains `-FileDropEndpoint`, waits for the endpoint inside the container, and uploads with an in-container python3 draft client (`tests/appimage_upload_check.py`) to 127.0.0.1:5902 (the endpoint binds loopback), then checks the host-mounted inbox. The clean image includes python3 only for the test client; the app itself stays dependency-free.
- Scope/limits: the real engine advertises VeNCrypt version 2 and the draft client's version-2 list flow is not exercised end-to-end, so the clean check verifies the packaged patched-engine parameter and the endpoint upload; the VNC upload with the patched engine is covered by `tests/integration_filedrop.py` (`-SecurityTypes None`) and `tests/integration_tunnel.py` (vncviewer TLSVnc). Stock viewers do not implement the draft encoding, so viewer-driven drops remain out of scope by design.
- Docs/ledger: `docs/TESTING_REPORT.md` §15, new `File drop` section in `docs/UI_SPEC.md`, file transfer marked implemented in `docs/ROADMAP.md` v0.6, new `File-drop endpoint security` section in `docs/SECURITY.md`, and `.superpowers/sdd/2026-12-19-vnc-file-drop/progress.md` ledger with the Task 6/7 rulings.

### 16. Build reproducibility and packaging verification (post-v0.6)

- Commands: two consecutive `./packaging/build_appimage.sh` builds (cached builder image),
  plus `python3 tests/integration_appimage.py`.
- Result: both builds SHA-256
  d72f779a7d4049afa02d26cc21f113861e5800ef7d0766b6c3932e3aecefbdbd (REPRO=YES);
  clean check 5 PASS (exit 0).
- Mechanism: SOURCE_DATE_EPOCH from the latest tag v0.4.0 (1797540285) via
  `packaging/build_appimage.sh`/`build_inside.sh`; `base_library.zip` entries rewritten
  with fixed timestamps and sorted filenames (PyInstaller zip order/timestamps were a
  source of variation); all AppDir file/dir/symlink mtimes normalized with `touch` before
  appimagetool 1.9.1; appimagetool/mksquashfs honors SOURCE_DATE_EPOCH. PyInstaller
  6.22.3, appimagetool 1.9.1, and the Debian bookworm base are pinned.
- Earlier builds differed (158d0a5f… vs 91bf90ae… vs 658aee6f…) because of
  `base_library.zip` entry order/timestamps and AppDir mtimes; fixed as above.
- Remaining: aarch64 rebuild verification, version/build metadata, and
  provenance/attestation attached to releases (post-commit x86_64 rebuild verified:
  d72f779a…; PROD-05/07/08).

### 17. File-drop fuzzing and hardening (post-v0.6)

- Commands: `python3 -m unittest tests.test_filedrop tests.test_filedrop_fuzz -v`
  (wired into `tests/integration_linux.sh` after the UI smoke); full suite
  `REBUILD=1 ./scripts/test_linux.sh`.
- Result: 25 file-drop unit tests OK + 12 fuzz tests OK (37 total; the fuzz campaign is
  ~6s). The final full-suite run reports `Ran 37 tests ... OK` in that block and
  `SUITE_EXIT=0` / `==> All Linux tests passed` (`/tmp/full-suite-fuzz12.log`); earlier
  runs had 34 (25+9) and 33 (25+8) before the HEAD/reload/count cases were added and
  also exited 0.
- Harness: seeded `0xF00D`; 100-iteration offer/upload campaign with mutations
  (names/sizes/hashes/JSON types/links), malformed HTTP (invalid/absurd Content-Length,
  non-dict JSON, methods/traversal IDs), filename/path hardening, pending max_total,
  0600/0700 modes, orphan temp cleanup, symlink final names, HEAD offsets/completed 404,
  reload total recompute, the 1000-offer count cap, concurrent HTTP/store uploads, and
  store-operation fuzz. `FILEDROP_FUZZ_ITERATIONS` scales the campaign.
- Findings fixed in `app/filedrop/tus.py` / `endpoint.py`:
  - pending uploads count against max_total; the index total is recomputed on load;
  - invalid/absurd Content-Length and non-dict JSON return 400/411/413 instead of
    500/hang; offers cap body size/file count;
  - unsafe names/oversized files are rejected; temps are 0600 in a 0700 directory with
    0600 finals, orphan temps are cleaned on store construction, and a lock serializes
    index writes/totals/concurrent uploads;
  - symlink final names are collision-renamed (or replaced when dangling) without
    following, leaving the target untouched.
- Residual: no TLS/engine patch fuzz or wire-level atheris/AFL campaign; no
  connection/rate cap (thread-per-connection, 30s idle timeout, body/total caps);
  temp-dir symlink/TOCTOU if the save folder is attacker-writable. Tracked in
  PROD-13/SECURITY_REVIEW.

## 18. Production status 2026-12-19 — aarch64 build blocker/test tag/CI unverified

- aarch64 AppImage build: **PASSED** — `BUILD_EXIT=0`; `dist/FreeVNC-Server-aarch64.AppImage`
  52,992,520 bytes; SHA-256 `771a4c6ad3143c76ff1e203e953ecaa0b97fd3ebf408b1b298820a0b09964d12`;
  AppImage ELF ARM aarch64 static-pie (Machine AArch64). The build uses appimagetool 1.9.1
  built from source/CMake (dynamic binary; `build/src/appimagetool`) plus
  `squashfs-tools`/dev packages in the Dockerfile. Local ephemeral signing test PASS for
  aarch64/x86_64 (Good signature/checksum; test-only key). The clean-container check was
  parameterized (`APPIMAGE`/`CLEAN_IMAGE`/`CLEAN_PLATFORM`) and fixed for buildx/binfmt and
  an absolute AppImage path; the fixed local run and CI publish verification remain pending
  (CI v0.4.0-test.2 publish was skipped; CI result for the fixed workflow is unverified).
  aarch64 clean-container check PASS 5/5 (`CLEAN_EXIT=0`, arm64 file-drop endpoint included) with
  p7zip `7z x` extraction. Remaining: final candidate tag, CI publish verification under keyless
  attestation, full suite/manual/docs/release.
- `v0.4.0-test.1` was pushed and triggered the release workflow; the aarch64 build fails, and
  the CI run result is unverified here (no GitHub auth; API 403 rate limit). The publish job
  needs `GPG_PRIVATE_KEY`/`GPG_PASSPHRASE`; a local ephemeral signing-test key/script is
  prepared (test-only, not the release key).
- Full plan v2, decisions, N1–N7 next actions, and updated verification matrix/release
  checklist/risks are in `docs/PRODUCTION_PLAN.md`.

## Not yet verified in this prototype

- aarch64 clean-container/CI run and publish verification; real GPG key/secrets; final candidate
  tag; manual matrix/performance/fuzz remediation; N2/N3/N4/N5/N6/N7. The clean-container check uses unsquashfs extraction for aarch64 (avoids AppImage runtime exec under qemu); its local fixed-test
  run and the CI publish result under keyless attestation are pending. Final x86_64 build
  `BUILD_EXIT=0` (54,422,008 B; sha `a3cc6b82…`); x86_64 clean-container 5/5 PASS; full suite
  `SUITE_EXIT=0`; gitleaks clean.

- Live OS keyring integration on a real GNOME/KDE desktop with an unlocked Secret Service daemon (bundled `secret-tool`, store/lookup/reset/cache paths are unit-tested with mocks and gracefully fall back to 0600 config in headless containers).
- Live GNOME/KDE Wayland portal consent flow (container has no GNOME/KDE session; wlroots path verified under headless Sway). Manual verification on a GNOME/KDE Wayland desktop is recommended.
- Clipboard sync on Wayland (bundled `w0vncserver` 1.16.2 has no clipboard support; X11 round-trip verified with TigerVNC Viewer).
- Clipboard with non-TigerVNC clients (RFB clipboard support is standard, but only TigerVNC Viewer was exercised end-to-end; Remmina/RealVNC/etc. should be spot-checked manually).
- Live ufw/firewalld command execution (detection is unit-tested with mocks; the app only displays/copies commands and never runs sudo).
- Wayland keyboard/pointer input injection under headless Sway (headless seat lacks a complete XKB keymap; capture/TLS/RFB path verified).
- AppImage on non-Debian distros (Fedora/Arch/etc.).
- PAM service availability across non-Debian distros (app detects `tigervnc`/`vnc`/`login`/`system-auth`).
- Mesh network; file-transfer UI wiring is verified (endpoint, draft client, UI/headless lifecycle, and an upload through the tunnel public port), but a real viewer uploading through the tunnel (the announcement path is unit-tested, not viewer-driven) and stock-viewer drag-and-drop remain unverified (stock viewers do not drop by design); chat, annotation, audio, printing, recording, Code Connect, etc. (UI buttons open Coming Soon).
- macOS Screen Sharing compatibility (targets TigerVNC Viewer first).
