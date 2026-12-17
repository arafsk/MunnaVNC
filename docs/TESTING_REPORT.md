# Testing Report — FreeVNC Server v0.1.0 Prototype

Environment: macOS arm64 host + Docker (OrbStack) Linux arm64 Debian bookworm containers.

## Automated test results

### 1. Core unit tests (`tests/test_core.py`)
- 24 tests, all **PASS** (macOS and Linux).
- Covers password validation/generation, `vncpasswd -f` wrapper, PAM service detection, config persistence/permissions (0600), autostart toggle, feature registry, network helpers, session detection (X11/Wayland/none), command construction for TLSVnc and TLSPlain/PAM, log handling.

### 2. GTK UI smoke tests (`tests/test_ui_smoke.py`)
- 5 tests, all **PASS** under Xvfb in Linux container.
- Visits all 9 pages, verifies stack switches, Start/Stop button calls engine, Coming Soon dialog opens/closes, authentication toggle switches config (`master` ↔ `system`), master password save regenerates VNC password file.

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

### 5. AppImage build & clean-system end-to-end test
- Artifact: `dist/FreeVNC-Server-aarch64.AppImage` (~49 MB, SHA-256 recorded in `.sha256`).
- Tested in a fresh `debian:bookworm` container with no Python/GTK/TigerVNC installed (only Xvfb + X11 utilities + ImageMagick + xdotool + TigerVNC viewer as the client).
- `--version` → `FreeVNC Server 0.1.0`.
- Launched UI under Xvfb, clicked **Start Server** via xdotool:
  - listening on `0.0.0.0:5900` and `[::]:5900`;
  - local TLS cert generated (bundled `openssl` + bundled `openssl.cnf`);
  - bundled `X0tigervnc` started with wrapper;
  - log: `Server started on port 5900 (master auth)`.
- Connected with real `vncviewer` using generated `passwd.vnc`:
  - `Connected to host 127.0.0.1 port 5900`
  - `Choosing security type VeNCrypt(19)`
  - `Choosing security type TLSVnc (258)`
### 6. AppImage system-password PAM end-to-end test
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

### 7. Screenshots captured from the AppImage in the clean container
  - `docs/screenshots/dashboard.png`
  - `docs/screenshots/dashboard_running.png`
  - `docs/screenshots/connection.png`
  - `docs/screenshots/authentication.png`
  - `docs/screenshots/network.png`
  - `docs/screenshots/display.png`
  - `docs/screenshots/sessions.png`
  - `docs/screenshots/logs.png`
  - `docs/screenshots/settings.png`
  - `docs/screenshots/about.png`
  - `docs/screenshots/coming_soon.png`

- Screenshots captured from the AppImage in the clean container:

### 8. x86_64 AppImage build and verification
- Built `dist/FreeVNC-Server-x86_64.AppImage` (~50 MB) using an amd64 Debian bookworm builder container (`PLATFORM=linux/amd64 REBUILD=1 ./packaging/build_appimage.sh`).
- Clean x86_64 `debian:bookworm` container end-to-end test:
  - `--version` → `FreeVNC Server 0.1.0`
  - UI **Start Server** click → bundled OpenSSL generated TLS cert, bundled `X0tigervnc` listened on `0.0.0.0:5900`
  - real `vncviewer` connected: `Connected to host 127.0.0.1 port 5900`, `Choosing security type VeNCrypt(19)`, `Choosing security type TLSVnc (258)`.
- Full test suite ran inside x86_64 builder container:
  - 24 core unit tests pass, 5 UI smoke tests pass
  - Real TigerVNC master-password TLSVnc connection pass
  - Real TigerVNC Linux `$USER` PAM TLSPlain connection + wrong-password rejection pass.

## Bugs found and fixed during testing

1. **Blocking success dialog** in UI smoke test (`save_master_password` opened modal dialog) → changed success feedback to non-blocking toast.
2. **GTK stack reset on `show_all()`** caused every page to show Dashboard content → overrode `MainWindow.show_all()` to restore requested initial page.
3. **PyInstaller missing transitive GTK/Wayland libs** in clean container → added dependency-closure pass copying missing non-glibc libs into `_internal`.
4. **Bundled OpenSSL missing config** (`/usr/lib/ssl/openssl.cnf`) in clean container → bundled `openssl.cnf` and wrapper sets `OPENSSL_CONF`.
5. **Debian `x0vncserver` is a Perl wrapper** requiring missing `TigerVNC::Common` module → bundle real `X0tigervnc` binary with a shell wrapper stripping wrapper-only `-fg`/`-verbose` flags.
6. **Emoji icons rendered as missing-glyph boxes** on minimal Linux → replaced with safe symbols.
7. **PyInstaller `LD_LIBRARY_PATH` leaked bundled `_internal` libs to child processes** on newer distros (e.g. host `dirname` failed with `LIBSYSTEMD_254 not found` using bundled older libsystemd; wrapper SELF_DIR resolved wrong) → added `clean_subprocess_env()` for all child subprocesses, removed external `dirname` from AppRun/wrappers (POSIX parameter expansion), and isolated wrapper `LD_LIBRARY_PATH` to the bundled VNC/OpenSSL libs only. Also bundled `X0tigervnc` directly and added `FREEVNC_BUNDLED` so wrapper-only `-fg`/`-verbose` flags are omitted.

## Not yet verified in this prototype

- AppImage on non-Debian distros (Fedora/Arch/etc.) and x86_64 architecture build.
- Wayland sessions (intentionally unsupported v0.1; UI shows Coming Soon).
- PAM service availability across non-Debian distros (app detects `tigervnc`/`vnc`/`login`/`system-auth`).
- Internet relay/tunnel/mesh, file transfer, chat, annotation, audio, printing, recording, Code Connect, etc. (UI buttons open Coming Soon).
- macOS Screen Sharing compatibility (targets TigerVNC Viewer first).
