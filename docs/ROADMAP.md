# Roadmap — FreeVNC Server

## v0.3 Practical hardening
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

## v0.4 Auth hardening (current)
- Clipboard sync on X11 (text RFB clipboard with any RFB client); Wayland remains blocked on the bundled w0vncserver 1.16.2 (no clipboard support).
- Config storage via OS keyring (bundled `secret-tool` / Secret Service) where available, removing plaintext master password from config; 0600 config fallback
- Longer master passwords (9–128 chars): TigerVNC patch validates TLSPlain username `master` against a 0600 SHA-512 crypt hash (`master.passwd`) on both bundled engines; 1–8 chars keeps TLSVnc
- TLS certificate SHA-256 fingerprint shown and copyable on the Connection page

## v0.5 Remote access (shipped)

- Self-hosted relay VPS support: the app runs a bundled rathole v0.5.0 client with the user's Noise keypair and token, shows the public endpoint/status in the UI, and prebuilt VNC clients connect to `host:public_port` (verified end-to-end with real rathole halves + vncviewer in the clean Linux suite).
- Automatic reconnect: the rathole client retries with backoff; verified by restarting the server half and reconnecting with a prebuilt viewer.
- TLS end-to-end: the tunnel carries raw TCP; VNC TLS (TLSVnc/TLSPlain) stays with TigerVNC, so the master password and certificate handshake are unchanged.
- App UI shows public address/status; the VPS setup is exported as copy-pasteable `server.toml` + systemd unit (token excluded from the unit).
- Remaining from the original v0.5 idea: stable subdomain/port allocation, performance tuning and direct-vs-relay preference (still future work).

## v0.6 Viewer features / protocol extensions
- File transfer (draft-based drag/drop upload): headless lifecycle, UI card, SHA-256 verified TUS uploads, tunnel file service, and AppImage clean-container verification. Chat, annotation, remote printing, audio, screen recording, multi-monitor selection, Code Connect-style guest codes, and the rest remain future work.
- Multi-monitor selection (X11 geometry + Wayland portal display selection), session features
- Code Connect-style one-time guest codes (requires relay service)

## v1.0 Cross-platform clients
- Android/Windows/macOS client app
- Optional built-in WireGuard mesh/Tailscale-like networking (requires client component)
- Store-ready packaging/signing
