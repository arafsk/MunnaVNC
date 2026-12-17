# Testing Guide — FreeVNC Server

## Test layers

1. **Unit tests (`tests/test_core.py`)**
   - config defaults/save/load, master password validation/generation (1–128), SHA-512 hash file creation/0600/validation, scheme selection/migration, keyring store/lookup cache/fallback, autostart file creation (temp HOME),
   - auth helpers (PAM service detection mocked, vncpasswd wrapping via fake binary),
   - network helpers (free port selection, /proc parser, connection string),
   - engine session detection and command construction (mock/monkeypatched),
   - listen scope/blacklist flags, TLSVnc/TLSPlain/hash-scheme command construction + `FREEVNC_MASTER_HASH_FILE`, certificate fingerprint, firewall detection, audit log 0600/permissions,
   - CLI parsing/overrides and headless start/stop mocking.
   - Run anywhere with Python 3:  
     `python3 -m unittest discover -s tests -p 'test_core.py' -v`

2. **UI smoke test (`tests/test_ui_smoke.py`)** — inside Linux with Xvfb
   - launches `MainWindow` under Xvfb,
   - visits every page in the sidebar,
   - calls `show_coming_soon` for a future feature,
   - verifies Start/Stop controls call engine (with fake engine),
   - asserts no exceptions and window/build success.
   - Run in container via `scripts/test_linux.sh`.

3. **Linux integration test (`tests/integration_linux.sh`)** — Docker container
   - installs `tigervnc-scraping-server`, `tigervnc-viewer`, `xvfb`, `xauth`, `python3-gi`, GTK3, `openssl`;
   - starts `Xvfb :99`;
   - runs `ServerEngine` against the real TigerVNC `x0vncserver`;
   - connects from real `vncviewer` using the generated password file and `TLSVnc`, then with a long master password via `TLSPlain` (username `master`, compiled patched engine);
   - checks viewer log for successful RFB/VeNCrypt connection and server listening port;
   - checks master-password auth with `vncviewer`; validates engine stop cleans up process.
   - runs `python3 -m app --headless --port 5914 --listen localhost`, verifies loopback listener, audit log mode 0600/start/stop events, and clean SIGTERM shutdown.

   **Wayland integration (`tests/integration_wayland.py`)**
   - starts headless Sway (`WLR_BACKENDS=headless WLR_RENDERER=pixman`) inside `dbus-run-session`;
   - runs `ServerEngine` in Wayland mode so it launches `w0vncserver`;
   - connects with real `vncviewer` using TLSVnc and checks VeNCrypt handshake;
   - verifies engine stop releases the port. (GNOME/KDE portal mode uses the same TigerVNC binary; live GNOME/KDE portal consent is not available in the headless container.)

4. **System-password (TLSPlain/PAM) test**
   - In container, creates user `tester` with password, runs engine in system-auth mode with `-PAMService tigervnc` (installed by Debian package) + `-PlainUsers tester`;
   - verifies connection using a small Python RFB client implementing VeNCrypt TLSPlain auth over TLS, or TigerVNC viewer prompt automation;
   - verifies wrong password is rejected and right password accepted.

5. **AppImage smoke test**
   - builds AppImage in Docker via `packaging/build_appimage.sh`;
   - runs `FreeVNC-Server-<arch>.AppImage --appimage-extract-and-run --version` in a clean container;
   - launches UI under Xvfb and captures screenshot(s) for visual inspection.

## Manual test plan

- Launch app in an X11 session: verify first-run password generated, address shown.
- Launch app in a Wayland session (GNOME/KDE): verify Display page shows Wayland supported, start server, connect viewer, approve local screen-sharing prompt, and control desktop. On Sway/Hyprland no portal prompt should appear.
- Start server: verify listening socket `ss -ltnp | grep 5900`.
- Connect from TigerVNC Viewer on another machine: enter `<ip>:5900`, accept self-signed TLS, enter master password → see desktop and control mouse/keyboard.
- Toggle Linux `$USER` auth: restart, connect with TigerVNC Viewer, choose VeNCrypt TLSPlain, enter username + Linux password.
- Stop server: verify process gone and port closed.
- Click every Coming Soon button across Network, Display, Session Features, About: verify one consistent modal appears.
- Toggle Auto-start: verify `~/.config/autostart/freevnc-server.desktop` created/removed.
- Toggle Network > Access scope to localhost-only: verify address becomes `127.0.0.1`, LAN client is refused, and audit log records the change.
- Click Check Firewall / Copy Firewall Command: verify ufw/firewalld guidance and copyable command.
- Attempt 5 wrong passwords from a client host: verify temporary blacklist/timeout behavior.
- Check Logs page server log + audit log update and errors surface in UI.
- Run `python3 -m app --headless --port 5915 --listen localhost`; verify startup summary has no password, then Ctrl+C/SIGTERM stops server cleanly.

## Current automated results

See [TESTING_REPORT.md](TESTING_REPORT.md) for the recorded results from the prototype build (unit, UI smoke, real TigerVNC master/password PAM connections, and clean-container AppImage end-to-end test).
