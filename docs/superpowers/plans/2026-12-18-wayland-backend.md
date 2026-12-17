# Wayland Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Make MunnaVNC start a working Wayland VNC server using TigerVNC `w0vncserver` 1.16 on GNOME/KDE portal and wlroots sessions, with the same UI, TLS, and auth modes as X11.

**Architecture:** `SessionInfo` stays the backend selector; `ServerEngine.build_command()` picks `x0vncserver` for X11 and `w0vncserver` for Wayland with shared TLS/password/auth flags. The AppImage builder compiles and bundles `w0vncserver` and its library closure. UI/feature registry/docs move Wayland from Coming Soon to Active.

**Tech Stack:** Python 3, GTK3, TigerVNC 1.16.2 (`x0vncserver` + `w0vncserver`, patched for headless seats), CMake build in Debian bookworm Docker, PyInstaller + appimagetool.

**Spec:** `docs/superpowers/specs/2026-12-18-wayland-backend-design.md`

## Global Constraints

- Never proxy VNC pixels through Python; TigerVNC handles capture/input/RFB.
- All child processes use `clean_subprocess_env()` from `app/paths.py`.
- AppRun/wrappers must not call external `dirname`; wrappers set `LD_LIBRARY_PATH="$SELF_DIR/../lib/freevnc"` only.
- Keep X11 `x0vncserver` behavior unchanged, including `-fg -verbose` in dev/system mode and omission when `FREEVNC_BUNDLED=1`.
- Wayland shares master TLSVnc and system TLSPlain/PAM auth; never log passwords.
- Do not commit `dist/` or `analysis/`.

## Review Focus

- Wayland env without `w0vncserver` installed must show a clear unsupported message, not crash.
- Wayland server command must never contain X11-only `-display`/`-fg`/`-verbose` flags.
- Portal prompt on first viewer connect must not be bypassed; UI should explain local approval.
- w0vncserver binary and all non-glibc libs must be present and runnable in a clean container.
- `FREEVNC_FORCE_X11=1` must still select x0vncserver even when `WAYLAND_DISPLAY` is set.

## Tasks

### Task 1: Engine Wayland backend + session detection

**Files:** Modify `app/engine.py`; test `tests/test_core.py`.

- [x] Update `detect_session()` Wayland branch: `supported=bool(find_binary("w0vncserver"))`; message names missing `w0vncserver` when absent, otherwise explains portal/wlroots and GNOME/KDE first-connection prompt.
- [x] Update `ServerEngine.build_command(session)`: if `session.session_type == "wayland"`, find `w0vncserver` and build command without `-display`, `-fg`, `-verbose`; reuse TLS/password/desktop/port/auth code. Missing binary raises `EngineError` mentioning `w0vncserver`.
- [x] Update `start()` log/error text to use backend name; include `w0vncserver` in `diagnostics()`; `kill_orphans()` cleans both engine names.
- [x] Add/update unit tests: Wayland supported with fake w0vncserver, unsupported without it, Wayland command flags (no `-display`/`-fg`/`-verbose`, correct auth flags), X11 unchanged, `FREEVNC_FORCE_X11` override.
- [x] Run `python3 -m unittest tests/test_core.py -v` and pass.

### Task 2: UI + feature registry

**Files:** Modify `app/features.py`, `app/ui/app_window.py`, `tests/test_ui_smoke.py`.

- [x] Set `wayland` feature status to `active` with updated description.
- [x] Display page: render Wayland backend as an Active info card (no Coming Soon button); only `multi_monitor` uses `_build_coming_soon_card`. Show `WAYLAND_DISPLAY` in display value line when Wayland.
- [x] `refresh_monitors()`: on Wayland don't claim xrandr failure; show compositor/portal-managed message.
- [x] Diagnostics label includes `w0vncserver`.
- [x] FakeEngine diagnostics test fixture includes `w0vncserver`.
- [x] Run core tests + UI smoke under Linux (part of Task 4).

### Task 3: Bundled w0vncserver build + AppImage

**Files:** Modify `packaging/Dockerfile`, `packaging/build_inside.sh`, `packaging/AppRun` if needed.

- [x] Dockerfile: install build deps, clone TigerVNC v1.16.2, apply `packaging/patches/w0vncserver-no-keyboard.py`, CMake build only `w0vncserver` (Release, viewer/H264/NLS/systemd/SELinux/pwquality/nettle off, Wayland/GnuTLS on), install binary to `/usr/local/bin/w0vncserver`.
- [x] build_inside.sh: add `w0vncserver` from `/usr/local/bin/w0vncserver` or `/opt/munna/w0vncserver` to bundled tools (`x0vncserver`, `w0vncserver`, `vncpasswd`, `openssl`) with `.real` target and wrapper; ensure ldd closure includes its non-glibc libs, plus bundled PipeWire SPA/module dirs if needed with wrapper env (`PIPEWIRE_MODULE_DIR`, `SPA_PLUGIN_DIR`).
- [x] Rebuild tester image; run full Linux suite.

### Task 4: Linux Wayland integration test

**Files:** Create `tests/integration_wayland.py`; modify `tests/integration_linux.sh`, `packaging/Dockerfile` to install `sway`, `dbus-run-session`/`dbus-user-session` tools if needed.

- [x] Start headless Sway (`WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1`) inside `dbus-run-session` with `WAYLAND_DISPLAY`; run `ServerEngine` in Wayland mode on test port; real `vncviewer -SecurityTypes TLSVnc` connects; stop releases port.
- [x] Add test to `tests/integration_linux.sh`.

### Task 5: Docs, clean-container AppImage verification, commits

**Files:** Update `README.md`, `docs/*.md`, `AGENTS.md`, `docs/TESTING_REPORT.md`.

- [x] Rebuild aarch64 and x86_64 AppImages; clean Debian container verify X11 end-to-end still passes and bundle contains `w0vncserver`; headless Sway clean-container Wayland end-to-end with `--appimage-extract-and-run`.
- [x] Update docs/features/roadmap/AGENTS.md/TESTING_REPORT.md with verified results and new caveats.
- [x] Run full tests, commit, push to `git@github.com:arafsk/MunnaVNC.git`; optionally upload new AppImages as `v0.2.0` release.
