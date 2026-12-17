# Testing Report — FreeVNC Server v0.3.0 Prototype

Environment: macOS arm64 host + Docker (OrbStack) Linux arm64 and x86_64 Debian bookworm containers.

## Automated test results

### 1. Core unit tests (`tests/test_core.py`)
- 45 tests, all **PASS** (macOS and Linux).
- Covers password validation/generation, `vncpasswd -f` wrapper, PAM service detection, config persistence/permissions (0600, `listen_mode` default), autostart toggle, feature registry, network helpers/`find_free_port(host=...)`, session detection (X11/Wayland supported/backend missing/none/`FREEVNC_FORCE_X11` override), `x0vncserver` vs `w0vncserver` command construction for TLSVnc and TLSPlain/PAM, localhost `-interface 127.0.0.1` and blacklist flags, firewall detection (ufw/firewalld/none/localhost), audit log 0600/permissions, CLI parsing/overrides, headless start/SIGTERM/parent-exit handling.

### 2. GTK UI smoke tests (`tests/test_ui_smoke.py`)
- 6 tests, all **PASS** under Xvfb in Linux container.
- Visits all 9 pages, verifies stack switches, Start/Stop button calls engine, Coming Soon dialog opens/closes, authentication toggle switches config (`master` ↔ `system`), master password save regenerates VNC password file, and Access scope switch persists `lan` ↔ `localhost` with audit event.

### 3. Real TigerVNC master-password integration (`tests/integration_engine.py`)
- **PASS** under Xvfb :99.
- Engine starts `x0vncserver` with generated TLS cert + `passwd.vnc` on port 5911.
- Real `vncviewer` 1.12 connects and negotiates:
  - `Connected to host 127.0.0.1 port 5911`
  - `Choosing security type VeNCrypt(19)`
  - `Choosing security type TLSVnc (258)`
  - pixel format / continuous updates
- Engine stop releases port 5911.

### 4. Real TigerVNC Linux `$USER` PAM integration (`tests/integration_system_auth.py`)
- **PASS** as unprivileged user `tester` (password `testpass123`) under Xvfb.
- Engine builds and starts:
  ```
  x0vncserver ... -SecurityTypes TLSPlain,TLSVnc -PAMService tigervnc -PlainUsers tester
  ```
- Real `vncviewer` with `VNC_USERNAME=tester VNC_PASSWORD=testpass123`:
  - `Connected to host 127.0.0.1 port 5912`
  - `Choosing security type VeNCrypt(19)`
  - `Choosing security type TLSPlain (259)`
  - proceeds to pixel format / desktop window (auth accepted).
- Wrong password test:
  - `Authentication failure: Authentication failure: invalid password or username`
  - **PASS rejected**.

### 5. Real Wayland integration (`tests/integration_wayland.py`)
- **PASS** in the Linux container as non-root user `tester` under headless Sway (`WLR_BACKENDS=headless WLR_RENDERER=pixman`, `dbus-run-session`) with `XDG_SESSION_TYPE=wayland` and `WAYLAND_DISPLAY=wayland-1`.
- Engine command verified as `w0vncserver` with no `-display`/`-fg`/`-verbose`; shared TLS/password/port/auth flags used.
- Real `vncviewer` connected with `VeNCrypt` → `TLSVnc`, then progressed through:
  - `Using pixel format depth 24 (32bpp) little-endian rgb888`
  - `Enabling continuous updates`
- Server sent framebuffer updates (`EncodeManager: Framebuffer updates: 2`, 16 solid rects / 1.024 Mpixels), proving Wayland capture → RFB works.
- Engine stop released port 5913.
- Container also had `xdg-desktop-portal` + `xdg-desktop-portal-wlr` on the session bus, so `w0vncserver` verified its portal-introspection fallback path and selected native wlroots capture (`PortalProxy: Interface 'org.freedesktop.portal.RemoteDesktop' not found`).

### 6. AppImage build & clean-system end-to-end test
- Artifact: `dist/FreeVNC-Server-aarch64.AppImage` (~49 MB, SHA-256 `fe278ac90e190905acb178f6bb00095d02d7283fa2912bc7aff42138d95afd7d`).
- Tested in a fresh `debian:bookworm` container with no Python/GTK/TigerVNC installed (only Xvfb + X11 utilities + ImageMagick + xdotool + TigerVNC viewer as the client).
- `--version` → `FreeVNC Server 0.3.0`.
- Launched UI under Xvfb, clicked **Start Server** via xdotool:
  - listening on `0.0.0.0:5900` and `[::]:5900`;
  - local TLS cert generated (bundled `openssl` + bundled `openssl.cnf`);
  - bundled `X0tigervnc` started with wrapper;
  - log: `Server started on port 5900 (master auth)`.
- Connected with real `vncviewer` using generated `passwd.vnc`:
  - `Connected to host 127.0.0.1 port 5900`
  - `Choosing security type VeNCrypt(19)`
  - `Choosing security type TLSVnc (258)`
  - `Using pixel format depth 24 (32bpp) little-endian rgb888`
### 7. AppImage system-password PAM end-to-end test
- Ran final AppImage as non-root user `tester` (password `testpass123`) in clean Debian container under Xvfb.
- Clicked Authentication → toggled Linux `$USER` password → clicked Start Server.
- Config: `"auth_mode": "system"`.
- Engine command: bundled `x0vncserver ... -SecurityTypes TLSPlain,TLSVnc -PAMService login -PlainUsers tester` (PAM service auto-detected as `login` because Debian clean container lacks `/etc/pam.d/tigervnc`).
- Listening on `0.0.0.0:5900`.
- Real `vncviewer` with `VNC_USERNAME=tester VNC_PASSWORD=testpass123 -SecurityTypes TLSPlain`:
  - `Connected to host 127.0.0.1 port 5900`
  - `Choosing security type VeNCrypt(19)`
  - `Choosing security type TLSPlain (259)`
  - `Using pixel format depth 24 (32bpp) little-endian rgb888` (auth accepted).
- Wrong password with same viewer:
  - `Authentication failure: Authentication failure: invalid password` (**PASS rejected**).

### 8. AppImage Wayland end-to-end test (clean container, headless Sway)
- Fresh `debian:bookworm` container with only Xvfb/xauth/xdotool/ImageMagick + TigerVNC viewer + headless Sway/portal packages (no Python/GTK/TigerVNC server on host).
- Ran final aarch64 AppImage as non-root `tester` under Xvfb with `XDG_SESSION_TYPE=wayland`, `WAYLAND_DISPLAY=wayland-1`, and a D-Bus session; clicked **Start Server**.
- App log: `Starting TigerVNC engine (wayland): .../usr/bin/w0vncserver -rfbport 5900 ... -SecurityTypes TLSVnc` (bundled wrapper + libs).
- Listening on `0.0.0.0:5900` / `[::]:5900`; `vncviewer` connected and negotiated `VeNCrypt` → `TLSVnc` → `Using pixel format depth 24 (32bpp)`.

### 9. Screenshots captured from the AppImage in the clean container
- `docs/screenshots/dashboard.png`
- `docs/screenshots/dashboard_running.png`
- `docs/screenshots/connection.png`
- `docs/screenshots/authentication.png`
- `docs/screenshots/network.png`
- `docs/screenshots/display.png` (Wayland backend Active card)
- `docs/screenshots/sessions.png`
- `docs/screenshots/logs.png`
- `docs/screenshots/settings.png`
- `docs/screenshots/about.png`
- `docs/screenshots/coming_soon.png`

### 10. x86_64 AppImage build and verification
- Built `dist/FreeVNC-Server-x86_64.AppImage` (~51 MB) using an amd64 Debian bookworm builder container (`PLATFORM=linux/amd64 ./packaging/build_appimage.sh`). SHA-256: `146c2c93c112d4800d714025b6baf72e2593a7d73d6263adbddc382cbfce1960`.
- Full Linux test suite ran inside x86_64 builder container: 45 core unit tests pass, 6 UI smoke tests pass, headless CLI loopback/audit/SIGTERM smoke pass, real TigerVNC master-password TLSVnc connection pass, Linux `$USER` PAM TLSPlain connection + wrong-password rejection pass, and real Wayland `w0vncserver` headless-Sway TLSVnc connection pass.
- Clean x86_64 `debian:bookworm` container end-to-end tests:
  - `--version` → `FreeVNC Server 0.3.0`
  - UI **Start Server** click → bundled OpenSSL generated TLS cert, bundled `X0tigervnc` listened on `0.0.0.0:5900`; real `vncviewer` connected with `VeNCrypt` → `TLSVnc` → `Using pixel format depth 24 (32bpp)`.
  - Wayland: UI under Xvfb with `XDG_SESSION_TYPE=wayland` + headless Sway + D-Bus session; **Start Server** launched bundled `w0vncserver` on port 5900; real `vncviewer` connected with `VeNCrypt` → `TLSVnc` → `Using pixel format depth 24 (32bpp)`.
  - Headless: `--headless --port 5915 --listen localhost` printed loopback summary, wrote 0600 audit log, stopped on AppImage parent SIGTERM via reparenting detection, and released the port.
- aarch64 AppImage SHA-256: `fe278ac90e190905acb178f6bb00095d02d7283fa2912bc7aff42138d95afd7d`.

### 11. v0.3 hardening verification
- **Unit tests:** 45 pass on macOS and Linux (firewall detection mocked for ufw active/permission-denied, firewalld running, no tools, localhost no-rule; audit append/0600/tail/clear; CLI overrides + headless failure/signal/reparenting tests).
- **Linux suite:** 45 core + 6 UI smoke tests pass; headless CLI smoke (`python3 -m app --headless --port 5914 --listen localhost`) binds `127.0.0.1:5914` only, writes 0600 `audit.log` with `cli_port_override`/`cli_listen_override`/`server_started`/`server_stopped` (no secrets), and cleanly shuts down on SIGTERM.
- **Config flags verified in real TigerVNC logs:** X11 and Wayland engines received `-BlacklistThreshold 5 -BlacklistTimeout 30`; localhost mode added `-interface 127.0.0.1` and listened only on loopback.
- **AppImage headless:** `--headless --port 5915 --listen localhost` worked via AppImage (`--appimage-extract-and-run`); audit log 0600, loopback-only listener; killing the AppImage parent PID triggers reparenting detection, stops the engine, writes `server_stopped`, and releases the port (AppImage runtime does not forward SIGTERM to its child).
- **Firewall diagnostics:** unit-tested with mocked host tools; real container had no ufw/firewalld and correctly showed the generic no-firewall guidance.
- **Note:** live ufw/firewalld command execution was not tested in the container (commands are copy-only and never run by the app).

## Bugs found and fixed during testing

1. **Blocking success dialog** in UI smoke test (`save_master_password` opened modal dialog) → changed success feedback to non-blocking toast.
2. **GTK stack reset on `show_all()`** caused every page to show Dashboard content → overrode `MainWindow.show_all()` to restore requested initial page.
3. **PyInstaller missing transitive GTK/Wayland libs** in clean container → added dependency-closure pass copying missing non-glibc libs into `_internal`.
4. **Bundled OpenSSL missing config** (`/usr/lib/ssl/openssl.cnf`) in clean container → bundled `openssl.cnf` and wrapper sets `OPENSSL_CONF`.
5. **Debian `x0vncserver` is a Perl wrapper** requiring missing `TigerVNC::Common` module → bundle real `X0tigervnc` binary with a shell wrapper stripping wrapper-only `-fg`/`-verbose` flags.
6. **Emoji icons rendered as missing-glyph boxes** on minimal Linux → replaced with safe symbols.
7. **PyInstaller `LD_LIBRARY_PATH` leaked bundled `_internal` libs to child processes** on newer distros (e.g. host `dirname` failed with `LIBSYSTEMD_254 not found` using bundled older libsystemd; wrapper SELF_DIR resolved wrong) → added `clean_subprocess_env()` for all child subprocesses, removed external `dirname` from AppRun/wrappers (POSIX parameter expansion), and isolated wrapper `LD_LIBRARY_PATH` to the bundled VNC/OpenSSL libs only. Also bundled `X0tigervnc` directly and added `FREEVNC_BUNDLED` so wrapper-only `-fg`/`-verbose` flags are omitted.
8. **`FREEVNC_FORCE_X11=1` did not override `XDG_SESSION_TYPE=wayland`** (only `WAYLAND_DISPLAY`) → `detect_session()` now treats `force_x11` as overriding both Wayland signals.
9. **TigerVNC 1.16.0 `w0vncserver` segfaulted on Wayland seats with no keyboard capability** (e.g. headless Sway with `WLR_LIBINPUT_NO_DEVICES=1`): `VirtualKeyboard` dereferenced `Seat::getKeyboard()` which was null → upgraded the build to TigerVNC **1.16.2** (includes the 1.16.x security fix) and added `packaging/patches/w0vncserver-no-keyboard.py` (mirrors upstream master null guards). Headless Sway wayland integration now passes.
10. **Sway refuses to run as root** → the Linux test suite runs headless Sway and the Wayland integration test as the non-root `tester` user, and starts `dbus-run-session` after `WAYLAND_DISPLAY` is exported so D-Bus-activated portal services inherit the Wayland display.

## Not yet verified in this prototype

- Live GNOME/KDE Wayland portal consent flow (container has no GNOME/KDE session; w0vncserver uses upstream xdg-desktop-portal RemoteDesktop/ScreenCast code, and the wlroots path is verified under headless Sway). Manual verification on a GNOME/KDE Wayland desktop is recommended.
- Live ufw/firewalld command execution (detection is unit-tested with mocks; the app only displays/copies commands and never runs sudo).
- Wayland keyboard/pointer input injection under headless Sway (headless seat lacks a complete XKB keymap; capture/TLS/RFB path verified).
- AppImage on non-Debian distros (Fedora/Arch/etc.).
- PAM service availability across non-Debian distros (app detects `tigervnc`/`vnc`/`login`/`system-auth`).
- Internet relay/tunnel/mesh, file transfer, chat, annotation, audio, printing, recording, Code Connect, etc. (UI buttons open Coming Soon).
- macOS Screen Sharing compatibility (targets TigerVNC Viewer first).
