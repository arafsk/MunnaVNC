# Roadmap — FreeVNC Server

## v0.1 Prototype (current)
- Linux X11 server AppImage
- TigerVNC `x0vncserver` engine
- Master password (TLSVnc) + optional Linux `$USER` PAM password (TLSPlain)
- Zero-config direct LAN connection UI
- All feature buttons/pages present with Coming Soon dialogs
- Tests + AppImage packaging

## v0.2 X11 hardening
- Better firewall detection/help, optional polkit helper for opening firewall port
- Stronger auth: replace 8-char master password with VeNCrypt Plain custom auth proxy / long password support
- Config storage via OS keyring (libsecret) where available
- Rate limiting/audit log, connection history
- Better multi-monitor capture geometry (working backend)
- CLI flags for headless/service operation

## v0.3 Remote access (no client software)
- Self-hosted relay VPS support: server maintains outbound tunnel, exposes public TCP endpoint
- Stable subdomain/port allocation, automatic reconnect, TLS end-to-end
- App UI shows public address/status; prebuilt VNC clients connect normally
- Performance tuning and direct-vs-relay preference

## v0.4 Wayland backend
- wlroots/wayvnc integration; GNOME/KDE portal-based backends where possible
- Clear per-desktop support detection and consent flow

## v0.5 Viewer features / protocol extensions
- File transfer, chat, annotation, remote printing, audio, screen recording
- Multi-monitor selection, clipboard sync, session features
- Code Connect-style one-time guest codes (requires relay service)

## v1.0 Cross-platform clients
- Android/Windows/macOS client app
- Optional built-in WireGuard mesh/Tailscale-like networking (requires client component)
- Store-ready packaging/signing
