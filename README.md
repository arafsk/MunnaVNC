# MunnaVNC

A lightweight, free-to-use Linux X11 VNC server with a clean desktop UI, built on the open-source TigerVNC engine. No accounts, no cloud dependency, direct LAN connections, and clear "Coming Soon" placeholders for features planned for later builds.

> Status: **v0.1.0 prototype**. The core server, authentication modes, UI, tests, and AppImage packaging are implemented. Viewer-side/future features are present in the UI and open a consistent "Coming Soon" dialog.

## What works now

- **Start / stop VNC server** from the app (wraps TigerVNC `x0vncserver`).
- **Zero-config startup**: detects the X11 display, picks a free port, generates TLS certificate, and shows the connection address.
- **Master-password authentication**: TigerVNC TLSVnc (VeNCrypt) with a VNC password file; password can be viewed/changed in the app.
- **Linux `$USER` password authentication**: toggle on to offer TigerVNC TLSPlain backed by PAM. TigerVNC Viewer prompts for the Linux username and password.
- **Direct/LAN connection** with address copy.
- **Logs**, **auto-start** toggle, **connection details**, and **feature roadmap** UI.
- **Professional UI structure** with sidebar navigation, cards, status indicators, dialogs, and consistent "Coming Soon" handling.

## Coming soon (visible in UI, buttons wired to Coming Soon dialog)

- Automatic tunnel / relay and Tailscale-style mesh
- Code Connect one-time codes
- Wayland backend
- File transfer
- Multi-monitor selection / geometry
- Chat, annotation, audio, printing, screen recording, clipboard sync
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

## Requirements (development)

- Linux (for runtime/testing) or Docker/OrbStack on macOS
- Python 3 + PyGObject + GTK3
- `tigervnc-scraping-server` (`x0vncserver`, `vncpasswd`)
- `openssl`

## Run inside Linux (development)

```bash
# On a Linux X11 session with dependencies installed:
python3 -m app

# Or use the helper script:
./scripts/run_dev.sh
```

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
- The VNC engine bundled in the AppImage is TigerVNC (`x0vncserver`, `vncpasswd`), distributed under the GPL. If you distribute a build containing TigerVNC binaries, you must comply with its license (ship license notices and source offer as required). See `docs/RESOURCES.md`.
- "RealVNC", "TigerVNC", and "TightVNC" are their respective owners' marks.
