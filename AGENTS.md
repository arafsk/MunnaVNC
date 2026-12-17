# AGENTS.md — MunnaVNC

## What this is
- Linux **X11-only** VNC server prototype (v0.1.0): Python 3 + GTK3 UI wrapping the open-source TigerVNC engine. No accounts, no cloud, direct LAN only.
- `x0vncserver` compatibility is TigerVNC Viewer first (VeNCrypt TLSVnc/TLSPlain); do not assume macOS Screen Sharing works with these modes.
- Wayland is intentionally detected and refused in v0.1 (UI shows Coming Soon); keep backend seams rather than silently capturing XWayland.

## Entry points and ownership
- `python3 -m app` or `./run.py` → `app/main.py`; UI in `app/ui/app_window.py` + `app/ui/widgets.py` + `app/ui/style.css`.
- `app/engine.py`: TigerVNC process lifecycle, session detection, TLS setup, command construction, logs.
- `app/auth.py`: master password rules, `vncpasswd -f` wrapper, PAM service detection. `app/config.py`: config + autostart. `app/network.py`: addresses/ports/client count/monitors. `app/features.py`: roadmap registry.
- Runtime config: `$XDG_CONFIG_HOME/freevnc-server` (default `~/.config/freevnc-server`): `config.json` (0600), `passwd.vnc`, `tls/{key,cert}.pem`, `server.log`.
- Env overrides: `FREEVNC_CONFIG_DIR`, `FREEVNC_BIN_DIR`, `FREEVNC_BUNDLED=1` (skip system-wrapper flags), `FREEVNC_FORCE_X11=1` (XWayland testing).

## Commands
- Core unit tests (works on macOS too): `python3 -m unittest tests/test_core.py -v` (also `./scripts/test_core.sh`).
- Full Linux suite (required for UI/engine/auth/packaging changes; uses Docker):
  - `./scripts/test_linux.sh` (`REBUILD=1` to rebuild tester image)
  - Runs 24 core tests, 5 GTK UI smoke tests under Xvfb `:99`, real `vncviewer` TLSVnc master-password connection, PAM TLSPlain connection as `tester`, wrong-password rejection.
- Build AppImage (Docker, runs inside Debian bookworm):
  - Native arch: `./packaging/build_appimage.sh`
  - x86_64: `PLATFORM=linux/amd64 REBUILD=1 ./packaging/build_appimage.sh`
  - Output: `dist/FreeVNC-Server-<arch>.AppImage` + `.sha256` (both gitignored).
- After changing behavior/tests, update `docs/TESTING_REPORT.md`; verify built AppImage in a clean container (not just builder) using `--appimage-extract-and-run` (FUSE may be unavailable).

## Product/UI conventions
- Performance first: VNC screen/input traffic stays in native TigerVNC; the Python UI must never proxy pixels.
- Every planned/unimplemented feature must exist in `app/features.py`; its button must open the shared `show_coming_soon()` dialog in `app/ui/widgets.py` (no dead buttons, no fake behavior). Active features show Active badges.
- `MainWindow.show_all()` is overridden because GTK `show_all()` resets `Gtk.Stack` to the first page; preserve `_initial_page` restoration when editing UI.
- Master password is limited to 8 chars (TigerVNC VNC auth limit) and enforced in UI/auth; stored in 0600 config + TigerVNC `passwd.vnc`. Linux `$USER` auth uses TigerVNC `TLSPlain` + PAM (`/etc/pam.d/{tigervnc,vnc,login,system-auth}`) and `-PlainUsers <current user>`; disable toggle if no PAM service exists.
- Generated self-signed TLS cert via `openssl req`; never write passwords to logs.

## AppImage/packaging gotchas (hard-earned)
- **All child processes must use `clean_subprocess_env()` from `app/paths.py`.** PyInstaller puts `_internal` in `LD_LIBRARY_PATH`; leaking it into host binaries breaks them on newer distros (`dirname` failed with `LIBSYSTEMD_254 not found`).
- **Never call external `dirname` in `AppRun` or bundled wrappers.** Compute paths with POSIX `${0%/*}` + `cd ... && pwd -P`; wrappers must set `LD_LIBRARY_PATH="$SELF_DIR/../lib/freevnc"` only (do not inherit).
- Debian's `/usr/bin/x0vncserver` is a Perl wrapper requiring `TigerVNC::Common`; the AppImage bundles real `X0tigervnc` as `.real/x0tigervnc`. `FREEVNC_BUNDLED=1` makes `engine.build_command()` omit wrapper-only `-fg`/`-verbose`; dev/system mode still passes them.
- Bundled `openssl` needs `OPENSSL_CONF="$SELF_DIR/../share/freevnc/openssl.cnf"` (wrapper sets it; build copies `/etc/ssl/openssl.cnf`). Build also copies missing transitive non-glibc libs into PyInstaller `_internal`; if adding bundled tools, gather their `ldd` deps and wrappers.
- Clean-container verification: install only Xvfb/xauth/ImageMagick/xdotool + `tigervnc-viewer` as the client; app must not depend on host Python/GTK/TigerVNC server. Use `xdotool mousemove 1120 36 click 1` to click topbar Start Server in 1180×800 Xvfb screenshots.
- `packaging/build_inside.sh` intentionally does not delete existing `dist/*.AppImage`; it removes only `build/` and `packaging/AppDir/`.

## Legal
- Independent clean-room prototype: never copy RealVNC code, assets, signing keys, cloud endpoints, or licensing logic. Bundling TigerVNC binaries in the AppImage requires GPL compliance (see `docs/RESOURCES.md`, `docs/SECURITY.md`). Do not commit `dist/` binaries or `analysis/` reference data to the repo.
