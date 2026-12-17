# Roadmap — FreeVNC Server

## v0.3 Practical hardening (current)
- LAN vs localhost-only listen control (`-interface 127.0.0.1`), address/copy UI updates
- Firewall diagnostics (ufw/firewalld detection + copyable allow-port commands; no sudo/polkit auto-open)
- TigerVNC brute-force blacklist limits (5 failures / 30s per host) on X11 + Wayland engines
- 0600 audit log of server/auth/settings changes, shown on Logs page
- Headless/service CLI: `--headless`, `--port`, `--listen`

## v0.2 Wayland release
- Wayland backend via TigerVNC 1.16.2 `w0vncserver` (bundled in AppImage)
- GNOME/KDE xdg-desktop-portal RemoteDesktop/ScreenCast support with local consent prompt
- Native wlroots support (Sway/Hyprland/Wayfire) via screencopy + virtual input
- Same TLSVnc / TLSPlain PAM auth, port, password, logs, and UI as X11
- Headless Sway integration test + AppImage clean-container verification

## v0.1 Prototype
- Linux X11 server AppImage
- TigerVNC `x0vncserver` engine
- Master password (TLSVnc) + optional Linux `$USER` PAM password (TLSPlain)
- Zero-config direct LAN connection UI
- All feature buttons/pages present with Coming Soon dialogs
- Tests + AppImage packaging

## v0.4 Auth hardening
- Config storage via OS keyring (libsecret) where available, removing plaintext master password from config
- Stronger auth: longer password support via a VeNCrypt Plain/custom auth flow (beyond TigerVNC VNC auth's 8-char limit)
- Optional TLS certificate fingerprint display/pinning flow

## v0.5 Remote access (no client software)
- Self-hosted relay VPS support: server maintains outbound tunnel, exposes public TCP endpoint
- Stable subdomain/port allocation, automatic reconnect, TLS end-to-end
- App UI shows public address/status; prebuilt VNC clients connect normally
- Performance tuning and direct-vs-relay preference

## v0.6 Viewer features / protocol extensions
- File transfer, chat, annotation, remote printing, audio, screen recording
- Multi-monitor selection (X11 geometry + Wayland portal display selection), clipboard sync, session features
- Code Connect-style one-time guest codes (requires relay service)

## v1.0 Cross-platform clients
- Android/Windows/macOS client app
- Optional built-in WireGuard mesh/Tailscale-like networking (requires client component)
- Store-ready packaging/signing
