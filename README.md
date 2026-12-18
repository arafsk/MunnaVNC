# MunnaVNC

A lightweight, free-to-use Linux X11 and Wayland VNC server with a clean desktop UI, built on the open-source TigerVNC engine. No accounts, no cloud dependency, direct LAN connections, and clear "Coming Soon" placeholders for features planned for later builds.

> Status: **v0.4.0 prototype**. The X11 and Wayland server backends, authentication modes, practical hardening controls, UI, tests, and AppImage packaging are implemented. Viewer-side/future features are present in the UI and open a consistent "Coming Soon" dialog.

## What works now

- **Start / stop VNC server** from the app (wraps TigerVNC `x0vncserver` on X11 and `w0vncserver` on Wayland).
- **X11 + Wayland support**: auto-detects the graphical session. Wayland uses TigerVNC's Wayland backend — GNOME/KDE via xdg-desktop-portal (approve the desktop screen-sharing prompt when the first viewer connects), and Sway/Hyprland/wlroots natively via screencopy + virtual input.
- **Practical hardening**: LAN vs localhost-only access switch on the Network page, firewall detection with copyable `ufw`/`firewalld` allow-port commands, TigerVNC brute-force blacklist limits (5 failures / 30s per host), and a 0600 audit log shown on the Logs page. No privileged sudo/polkit firewall changes are run automatically.
- **Headless/service CLI**: `python3 -m app --headless [--port 5900] [--listen lan|localhost]` runs the engine without GTK and stops cleanly on SIGINT/SIGTERM.
- **Zero-config startup**: detects the display/session, picks a free port, generates TLS certificate, and shows the connection address.
- **Master-password authentication**: 1–8 characters use TigerVNC TLSVnc (VeNCrypt, no username); 9–128 characters use TLSPlain with username `master` and a SHA-512 hash (bundled patched engines). The password is stored in the OS keyring (Secret Service) when available, otherwise in 0600 `config.json`; the Connection page shows the TLS certificate SHA-256 fingerprint.
- **Clipboard sync (X11)**: text clipboard between the local desktop and any RFB client (TigerVNC Viewer, Remmina, RealVNC), handled by TigerVNC; no extra setup. Text only, about 256 KiB per update. Wayland needs a newer w0vncserver (the bundled 1.16.2 has no clipboard support).
- **Linux `$USER` password authentication**: toggle on to offer TigerVNC TLSPlain backed by PAM. TigerVNC Viewer prompts for the Linux username and password.
- **Direct/LAN connection** with address copy.
- **Logs + audit log**, **auto-start** toggle, **connection details**, and **feature roadmap** UI.
- **Professional UI structure** with sidebar navigation, cards, status indicators, dialogs, and consistent "Coming Soon" handling.

## Clipboard

On X11, TigerVNC's `x0vncserver` syncs the X clipboard with connected VNC clients automatically. Copy text in the MunnaVNC UI or the local desktop and paste it into your VNC client; copy text in the session and paste it back. Works with any RFB client that has clipboard sync enabled. Clipboard is text-only (no images/files) and the engine caps updates at about 256 KiB. The Session Features page shows live status and a **Copy test text** button. Wayland is not available with the bundled TigerVNC 1.16.2 `w0vncserver`; it requires an engine build with `w0vncserver` clipboard support.

## Coming soon (visible in UI, buttons wired to Coming Soon dialog)

- Automatic tunnel / relay and Tailscale-style mesh
- Code Connect one-time codes
- File transfer
- Multi-monitor selection / geometry
- Chat, annotation, audio, printing, screen recording
- Users & permissions, On-Demand Assist, custom client apps

## Screenshots

Captured from the built AppImage in a clean Debian container:

- `docs/screenshots/dashboard_running.png`
- `docs/screenshots/authentication.png`
- `docs/screenshots/connection.png`
- `docs/screenshots/network.png`
- `docs/screenshots/sessions.png`
- `docs/screenshots/coming_soon.png`

See `docs/TESTING_REPORT.md` for full automated and clean-container test results.

## Downloads

Prebuilt AppImages for x86_64 and aarch64 are attached to GitHub Releases:
`https://github.com/arafsk/MunnaVNC/releases`

The AppImage directory (`dist/`) is gitignored and not committed.

## Requirements (development)

- Linux (for runtime/testing) or Docker/OrbStack on macOS
- Python 3 + PyGObject + GTK3
- `tigervnc-scraping-server` (`x0vncserver`, `vncpasswd`)
- TigerVNC 1.16.2+ `w0vncserver` for Wayland sessions (bundled in the AppImage)
- `openssl`

## Run inside Linux (development)

```bash
# On a Linux X11 or Wayland session with dependencies installed:
python3 -m app

# Or use the helper script:
./scripts/run_dev.sh

# Headless/service mode (no GTK UI; Ctrl+C or SIGTERM stops cleanly):
python3 -m app --headless --port 5900 --listen localhost
```

`--port` and `--listen` persist to the config and are recorded in `audit.log`.
`--listen localhost` binds TigerVNC to `127.0.0.1` only; `lan` allows LAN clients.

## Tests

```bash
# Pure unit tests (no GTK display required):
python3 -m unittest discover -s tests -p 'test_core.py' -v

# Full Linux test suite + integration test in Docker:
./scripts/test_linux.sh
```

## Build AppImage

```bash
# Native host architecture (arm64 on Apple Silicon):
./packaging/build_appimage.sh

# Cross-build x86_64 AppImage (requires Docker x86_64 emulation/support):
PLATFORM=linux/amd64 REBUILD=1 ./packaging/build_appimage.sh

# Force rebuild of builder image:
REBUILD=1 ./packaging/build_appimage.sh
```

The script builds inside a Debian container (using Docker) and writes:

- `dist/FreeVNC-Server-x86_64.AppImage` (x86_64 Linux)
- `dist/FreeVNC-Server-aarch64.AppImage` (arm64 Linux)
- matching `.sha256` files

## Project layout

```
app/            Application package (UI, engine, auth, config, network, features)
docs/           Goals, requirements, architecture, UI spec, security, testing, roadmap, resources
packaging/      Dockerfile, AppImage builder, desktop entry, AppRun
resources/      Icons and static assets
scripts/        Development, test, and build helper scripts
tests/          Unit tests + Linux integration/UI smoke tests
```

## Legal and licensing

- FreeVNC Server is an independent clean-room prototype. It does **not** include or modify any RealVNC code, assets, keys, or services.
- The VNC engine bundled in the AppImage is TigerVNC 1.16.2 (`x0vncserver`, `w0vncserver`, `vncpasswd`), distributed under the GPL. If you distribute a build containing TigerVNC binaries, you must comply with its license (ship license notices and source offer as required). See `docs/RESOURCES.md`.
- "RealVNC", "TigerVNC", and "TightVNC" are their respective owners' marks.
