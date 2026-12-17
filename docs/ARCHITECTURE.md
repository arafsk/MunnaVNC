# Architecture — FreeVNC Server

## High-level diagram

```
┌──────────────────────────────────────────────────────────────┐
│ FreeVNC Server (AppImage / Python + GTK3)                    │
│                                                              │
│  UI layer (app/ui)                                           │
│   Dashboard | Connection | Authentication | Network | ...    │
│        │                                                     │
│        ▼                                                     │
│  ConfigStore (app/config.py)  ── config.json (0600)          │
│        │                                                     │
│        ▼                                                     │
│  ServerEngine (app/engine.py)                                │
│   - session detection (X11/Wayland)                         │
│   - TLS cert generation (openssl)                            │
│   - password file creation (vncpasswd)                       │
│   - process supervision                                      │
│   - command construction / logs / client count               │
│        │                                                     │
│        ▼                                                     │
│  TigerVNC native C++ RFB server                              │
│   - x0vncserver on X11                                       │
│   - w0vncserver on Wayland (portal or wlroots)               │
│   - VeNCrypt TLSVnc / TLSPlain (PAM)                         │
└───────────────────────────────┬──────────────────────────────┘
                                │ RFB over TLS (TCP 5900+)
                                ▼
                   Prebuilt VNC client (TigerVNC Viewer, ...)
```

## Modules

| Module | Responsibility |
|---|---|
| `app/paths.py` | Config dir resolution, bundled binary lookup (`FREEVNC_BIN_DIR`, PyInstaller `_MEIPASS`, PATH). |
| `app/config.py` | JSON config with defaults (including `listen_mode`); master password generation/update; autostart desktop file. |
| `app/audit.py` | 0600 timestamped audit log of server/auth/settings events (no secrets). |
| `app/firewall.py` | Best-effort ufw/firewalld detection and copyable allow-port commands. |
| `app/auth.py` | Password validation, `vncpasswd -f` wrapper, PAM service detection, username lookup. |
| `app/network.py` | Local IPv4 address discovery, free port selection, `/proc/net/tcp` client count, `xrandr` monitor listing. |
| `app/engine.py` | Session detection, backend selection (`x0vncserver`/`w0vncserver`), TLS setup, command building, start/stop/reload, logs, errors. |
| `app/features.py` | Feature registry/metadata used by UI and docs. |
| `app/ui/` | GTK3 window, pages, widgets, CSS theme, Coming Soon dialog. |
| `packaging/` | Dockerfile, PyInstaller + AppImage build script, AppRun, desktop entry. |

## Server start sequence

1. Load `config.json`; on first run generate an 8-char master password, write `passwd.vnc` via bundled `vncpasswd -f` (mode 0600), and store the password in the OS keyring when Secret Service is available (else in 0600 `config.json`).
2. Detect session:
   - `XDG_SESSION_TYPE=wayland` or `WAYLAND_DISPLAY` set → Wayland backend (`w0vncserver`) if available. GNOME/KDE use the portal RemoteDesktop/ScreenCast flow (local screen-sharing prompt on first viewer connection); wlroots compositors use native screencopy + virtual input. `FREEVNC_FORCE_X11=1` forces X11 for XWayland testing.
   - `DISPLAY` set (or `/tmp/.X11-unix/X*` present on X11) → X11 backend (`x0vncserver`).
   - Missing `w0vncserver` on Wayland gives a clear unsupported message.
3. Ensure TLS key/cert in `$XDG_CONFIG_HOME/freevnc-server/tls/` using `openssl req -x509 -newkey rsa:2048 ...`.
4. Choose port: configured port if bindable, else next free in 5900–5999; persist.
5. Build command (shared TLS/password/auth flags):

   X11 master mode:
   ```
   x0vncserver -display :0 -rfbport 5900 -desktop "<host> (FreeVNC)" \
     -X509Key key.pem -X509Cert cert.pem \
     -SecurityTypes TLSVnc -PasswordFile passwd.vnc -fg -verbose
   ```

   Wayland master mode (`w0vncserver` omits `-display`, `-fg`, `-verbose`):
   ```
   w0vncserver -rfbport 5900 -desktop "<host> (FreeVNC)" \
     -X509Key key.pem -X509Cert cert.pem \
     -SecurityTypes TLSVnc -PasswordFile passwd.vnc
   ```

   Long master password (9–128 chars, bundled patched engines, `FREEVNC_BUNDLED=1`):
   ```
   x0vncserver ... -SecurityTypes TLSPlain -PlainUsers master
   # child env: FREEVNC_MASTER_HASH_FILE=<config>/master.passwd
   ```
   (That patch validates username `master` against the `$6$` SHA-512 hash in
   `master.passwd`; system installs without the patch reject >8-char master
   passwords.)

   System-password toggle enabled (short scheme; long scheme uses `TLSPlain`
   with `-PlainUsers <current user>,master` and no `-PasswordFile`):
   ```
   x0vncserver ... -SecurityTypes TLSPlain,TLSVnc \
     -PAMService <detected: tigervnc|vnc|login|system-auth> \
     -PlainUsers <current user> -PasswordFile passwd.vnc -fg -verbose
   ```
   In localhost mode both engines add `-interface 127.0.0.1`; both always receive
   `-BlacklistThreshold 5 -BlacklistTimeout 30`.
6. Spawn with new session (`start_new_session=True`), stdout/stderr appended to `server.log`; wait briefly and surface errors if process exits. Start/stop/errors are appended to `audit.log` (0600).
7. UI polls status/client count/log every second. Stop sends SIGTERM to process group, then SIGKILL after timeout.
8. `--headless` runs the same engine without GTK, prints the listening summary (no password), and stops cleanly on SIGINT/SIGTERM; `--port`/`--listen` persist overrides and audit them.

## Authentication design

- **Master password:** 1–8 chars uses TigerVNC `TLSVnc` (VeNCrypt TLS + VNC challenge-response) with `passwd.vnc`; 9–128 chars uses `TLSPlain` with username `master` validated against a `$6$` SHA-512 hash in 0600 `master.passwd` by patched bundled TigerVNC engines. The password is stored in the OS keyring when Secret Service is available, else in 0600 `config.json` for reveal/copy/change. Default generated password stays 8 chars so unpatched system engines still work; >8 chars requires `FREEVNC_BUNDLED=1`.
- **Linux `$USER` password:** TigerVNC `TLSPlain` verifies username/password through PAM; server restricts authorized usernames with `-PlainUsers`. When toggle is enabled, server advertises both TLSPlain and TLSVnc; TigerVNC Viewer prefers TLSPlain and prompts for username + Linux password.
- **TLS:** self-signed certificate generated locally with RSA 2048; TigerVNC TLSVnc/TLSPlain encrypts session. Prebuilt TigerVNC Viewer accepts the self-signed cert in TLSPlain/TLSVnc mode (no client cert needed).

## Future extension seams

- **Wayland:** implemented with TigerVNC `w0vncserver` selected by `engine.detect_session()`/`build_command()`; GNOME/KDE portal consent is handled inside TigerVNC, wlroots capture/input uses native Wayland protocols. Login-screen capture and multi-monitor selection remain future work.
- **Tunnel/relay:** add outbound tunnel supervisor to `engine`/new `transport.py`; server connects to relay and exposes public TCP endpoint; prebuilt VNC clients unchanged.
- **Mesh (Tailscale-like):** requires own client or WireGuard peer; implement later in client + server pairing with coordination/relay server.
- **File transfer / chat / annotation / audio / printing:** these are RFB extensions or viewer-side features; add protocol extensions/product UI later. Buttons currently open Coming Soon.
- **Auth hardening:** implemented via the patched TLSPlain `master` validator and optional keyring storage; an auth proxy could replace the engine patch if upstream TigerVNC adds a custom credential hook.

## Zero-config / packaging

- AppImage contains PyInstaller onedir (Python + GTK runtime) plus bundled `x0vncserver`, `w0vncserver` (TigerVNC 1.16.2), `vncpasswd`, `openssl` and needed libraries in `usr/bin`/`usr/lib/freevnc`.
- `AppRun` sets `LD_LIBRARY_PATH` and `FREEVNC_BIN_DIR`, then launches the bundled executable.
- Config lives in `~/.config/freevnc-server/` (overridable by `FREEVNC_CONFIG_DIR`): `config.json` (0600), `passwd.vnc` or `master.passwd` (0600), `audit.log` (0600), `server.log`, `tls/`.
