# AGENTS.md — MunnaVNC

## What this is
- Linux **X11 + Wayland** VNC server prototype (v0.4.0): Python 3 + GTK3 UI wrapping the open-source TigerVNC engine. No accounts, no cloud, direct LAN or localhost-only.
- X11 uses TigerVNC `x0vncserver`; Wayland uses TigerVNC 1.16.2 `w0vncserver` (GNOME/KDE via xdg-desktop-portal RemoteDesktop/ScreenCast with local consent prompt on first viewer connection; Sway/Hyprland/wlroots via screencopy + virtual pointer/keyboard). Do not silently capture XWayland.
- Compatibility is TigerVNC Viewer first (VeNCrypt TLSVnc/TLSPlain); do not assume macOS Screen Sharing works with these modes.
- `w0vncserver` does not accept X11-only flags `-display`, `-fg`, `-verbose`.

## Entry points and ownership
- `python3 -m app` or `./run.py` → `app/main.py`; UI in `app/ui/app_window.py` + `app/ui/widgets.py` + `app/ui/style.css`.
- `app/engine.py`: TigerVNC process lifecycle, session detection, `x0vncserver` vs `w0vncserver` command construction, TLS setup, logs.
- `app/auth.py`: master password rules, `vncpasswd -f` wrapper, PAM service detection. `app/config.py`: config + autostart. `app/network.py`: addresses/ports/client count/monitors. `app/features.py`: roadmap registry. `app/audit.py`: 0600 audit log (no secrets). `app/firewall.py`: ufw/firewalld detection + copyable commands.
- Runtime config: `$XDG_CONFIG_HOME/freevnc-server` (default `~/.config/freevnc-server`): `config.json` (0600), `passwd.vnc`, `tls/{key,cert}.pem`, `server.log`, `audit.log` (0600).
- Env overrides: `FREEVNC_CONFIG_DIR`, `FREEVNC_BIN_DIR`, `FREEVNC_BUNDLED=1` (skip system-wrapper flags), `FREEVNC_FORCE_X11=1` (force X11 backend for XWayland testing, overrides both `XDG_SESSION_TYPE=wayland` and `WAYLAND_DISPLAY`).
- `config.json` keys of note: `listen_mode` (`lan` default / `localhost` adds `-interface 127.0.0.1`), `port`, `auth_mode`, `master_password` (null when stored in keyring), `master_auth_scheme` (`vnc` <=8 chars / `hash` 9–128 chars), `master_password_in_keyring`, `desktop_name`, `start_on_launch`.
- `ServerEngine.build_command()` always appends `-BlacklistThreshold 5 -BlacklistTimeout 30` to both engines; do not remove without updating docs/tests.
- Headless CLI: `python3 -m app --headless [--port P] [--listen lan|localhost]` runs without GTK until SIGINT/SIGTERM; `--port`/`--listen` persist and write audit events; never print passwords.

## Commands
- Core unit tests (works on macOS too): `python3 -m unittest tests/test_core.py -v` (also `./scripts/test_core.sh`).
- Full Linux suite (required for UI/engine/auth/packaging changes; uses Docker):
  - `./scripts/test_linux.sh` (`REBUILD=1` to rebuild tester image; image compiles `w0vncserver` once)
  - Runs 54 core tests, 7 GTK UI smoke tests under Xvfb `:99`, headless CLI loopback/audit/SIGTERM smoke, real `vncviewer` TLSVnc master-password connection, long master-password TLSPlain (username `master`) connection, PAM TLSPlain connection as `tester`, wrong-password rejection, and Wayland `w0vncserver` connection under headless Sway (needs `sway`, `dbus-run-session`, `xdg-desktop-portal-wlr` in the Dockerfile). Integration tests run with `FREEVNC_BUNDLED=1` so they use the compiled engines.
- Build AppImage (Docker, runs inside Debian bookworm):
  - Native arch: `./packaging/build_appimage.sh`
  - x86_64: `PLATFORM=linux/amd64 REBUILD=1 ./packaging/build_appimage.sh`
  - Output: `dist/FreeVNC-Server-<arch>.AppImage` + `.sha256` (both gitignored).
- After changing behavior/tests, update `docs/TESTING_REPORT.md`; verify built AppImage in a clean container (not just builder) using `--appimage-extract-and-run` (FUSE may be unavailable). For Wayland, test under headless Sway with `dbus-run-session`.

## Product/UI conventions
- Performance first: VNC screen/input traffic stays in native TigerVNC; the Python UI must never proxy pixels.
- Every planned/unimplemented feature must exist in `app/features.py`; its button must open the shared `show_coming_soon()` dialog in `app/ui/widgets.py` (no dead buttons, no fake behavior). Active features show Active badges.
- `MainWindow.show_all()` is overridden because GTK `show_all()` resets `Gtk.Stack` to the first page; preserve `_initial_page` restoration when editing UI.
- Master password supports 1–8 chars (TigerVNC `TLSVnc`, `passwd.vnc` via `vncpasswd -f`) or 9–128 chars (`TLSPlain` with username `master`, `master.passwd` 0600 SHA-512 crypt hash, requires patched bundled engines; rejected unless `FREEVNC_BUNDLED=1`). Default generated password stays 8 chars for compatibility with unpatched system TigerVNC. Stored in OS keyring via bundled `secret-tool` when a D-Bus session bus is available, else 0600 `config.json`. Linux `$USER` auth uses TigerVNC `TLSPlain` + PAM (`/etc/pam.d/{tigervnc,vnc,login,system-auth}`) and `-PlainUsers <current user>` (plus `master` in hash scheme); disable toggle if no PAM service exists.
- Generated self-signed TLS cert via `openssl req`; never write passwords to logs.

## AppImage/packaging gotchas (hard-earned)
- **All child processes must use `clean_subprocess_env()` from `app/paths.py`.** PyInstaller puts `_internal` in `LD_LIBRARY_PATH`; leaking it into host binaries breaks them on newer distros (`dirname` failed with `LIBSYSTEMD_254 not found`).
- **Never call external `dirname` in `AppRun` or bundled wrappers.** Compute paths with POSIX `${0%/*}` + `cd ... && pwd -P`; wrappers must set `LD_LIBRARY_PATH="$SELF_DIR/../lib/freevnc"` only (do not inherit).
- Debian's `/usr/bin/x0vncserver` is a Perl wrapper requiring `TigerVNC::Common`; the AppImage bundles real `X0tigervnc` as `.real/x0tigervnc` when no compiled engine is present. Both `x0vncserver` and `w0vncserver` are compiled from TigerVNC 1.16.2 in the Dockerfile for the builder's architecture, installed to `/usr/local/bin`, patched with `packaging/patches/w0vncserver-no-keyboard.py` (headless wlroots seats) and `packaging/patches/freevnc-auth-validator.py` (`TLSPlain` master-password hash via `FREEVNC_MASTER_HASH_FILE`). `FREEVNC_BUNDLED=1` makes `engine.build_command()` omit wrapper-only `-fg`/`-verbose` and enables long passwords; dev/system mode still passes the flags and rejects >8-char master passwords. `build_inside.sh` prefers compiled `/usr/local/bin/{x0,w0}vncserver` and bundles `secret-tool` when present.
- Bundled `openssl` needs `OPENSSL_CONF="$SELF_DIR/../share/freevnc/openssl.cnf"` (wrapper sets it; build copies `/etc/ssl/openssl.cnf`). Build also copies missing transitive non-glibc libs into PyInstaller `_internal`; engine binaries (`x0vncserver`, `w0vncserver`, `vncpasswd`, `openssl`) copy their `ldd` non-glibc closure into `usr/lib/freevnc`. If adding bundled tools, gather their `ldd` deps and wrappers.
- Wayland portal mode requires a D-Bus session (`DBUS_SESSION_BUS_ADDRESS`); w0vncserver calls `PortalDesktop::available()` which introspects `org.freedesktop.portal.Desktop` and falls back to wlroots protocols when RemoteDesktop/ScreenCast are absent. Minimal test containers need `xdg-desktop-portal` + `xdg-desktop-portal-wlr` and a session bus via `dbus-run-session`.
- Clean-container verification: install only Xvfb/xauth/ImageMagick/xdotool + `tigervnc-viewer` as the client; app must not depend on host Python/GTK/TigerVNC server. Use `xdotool mousemove 1120 36 click 1` to click topbar Start Server in 1180×800 Xvfb screenshots.
- AppImage runtime forks the app and does not forward SIGTERM; `run_headless()` treats reparenting (`os.getppid()` change) as a stop request so `kill <AppImage pid>` still stops the server and releases the port.
- `packaging/build_inside.sh` intentionally does not delete existing `dist/*.AppImage`; it removes only `build/` and `packaging/AppDir/`.

## Legal
- Independent clean-room prototype: never copy RealVNC code, assets, signing keys, cloud endpoints, or licensing logic. Bundling TigerVNC binaries in the AppImage requires GPL compliance (see `docs/RESOURCES.md`, `docs/SECURITY.md`). Do not commit `dist/` binaries or `analysis/` reference data to the repo.
