# Wayland Backend Design

Date: 2026-12-18
Status: Approved approach; short design

## Intent

MunnaVNC v0.1 only works on X11. Users on GNOME/KDE Wayland (the default on
Ubuntu 24.04+) and wlroots compositors (Sway, Hyprland, Wayfire) need the
same zero-config server experience: start from the UI, connect a TigerVNC
viewer, authenticate with the master password or Linux `$USER` PAM password,
and receive screen + keyboard/mouse input.

## Approaches considered

1. **TigerVNC `w0vncserver` 1.16.2 (chosen; upgraded from 1.16.0 for its security fix and patched for headless seats)** — same TigerVNC engine, RFB/TLS
   options and auth model as `x0vncserver`. Supports both xdg-desktop-portal
   `RemoteDesktop`/`ScreenCast` (GNOME/KDE) and native wlroots protocols
   (`zwlr_screencopy_manager_v1`, virtual pointer/keyboard). Portable,
   GPL-compatible, testable under headless Sway, and bundleable in the AppImage.
2. **`wayvnc`** — wlroots-only; fails on GNOME/KDE and has a different auth
   model. Rejected because it leaves the default Ubuntu desktop unsupported.
3. **Custom PipeWire/portal RFB server** — large, slow, duplicates TigerVNC
   and violates the performance-first constraint. Rejected.

## Design

- Detect Wayland sessions (`XDG_SESSION_TYPE=wayland` or `WAYLAND_DISPLAY`).
  A Wayland session is supported when `w0vncserver` is available; otherwise
  the UI explains what is missing.
- `ServerEngine` chooses the backend from `SessionInfo.session_type`:
  - `x11` → `x0vncserver -display <DISPLAY> ...`
  - `wayland` → `w0vncserver ...` (no `-display`, no wrapper-only
    `-fg`/`-verbose`)
- Both backends share the same `-rfbport`, `-desktop`, `-X509Key`,
  `-X509Cert`, `-PasswordFile`, and `-SecurityTypes` options. Master mode uses
  `TLSVnc`; Linux `$USER` mode uses `TLSPlain,TLSVnc`, detected PAM service,
  and `-PlainUsers <current user>`.
- On GNOME/KDE the local user gets the desktop's screen-sharing permission
  prompt when the first viewer connects; the UI documents this. On wlroots
  compositors no portal prompt is required.
- Wayland feature moves from Coming Soon to Active in the feature registry;
  the Display page keeps the Wayland backend info card and only multi-monitor
  remains Coming Soon.
- AppImage bundles `w0vncserver`, its non-glibc shared libraries, and its
  wrapper (same no-`dirname`, isolated `LD_LIBRARY_PATH` rules as existing
  tools). Builder image compiles TigerVNC 1.16.2 from source for the target
  architecture.
- `FREEVNC_FORCE_X11=1` continues to force X11 for XWayland testing.
- `diagnostics()` reports `w0vncserver` alongside `x0vncserver`.

## Verification

- Unit tests: Wayland detection supported/unsupported, `w0vncserver` command
  construction (master + system auth), no X11-only flags in Wayland mode,
  missing-binary error.
- Linux integration test: headless Sway (wlroots) + bundled/system
  `w0vncserver` + real TigerVNC Viewer TLSVnc connection; port released on
  stop.
- AppImage rebuilt for aarch64 and x86_64; clean-container smoke test for
  X11 remains green. Wayland AppImage path verified under headless Sway with
  `--appimage-extract-and-run`.

## Non-goals

- Login-screen capture, multi-monitor selection, portal remote-login,
  Wayland on compositors lacking both portal RemoteDesktop and wlroots
  screencopy protocols, or Python-side pixel proxying.
