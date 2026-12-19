# Security Notes — FreeVNC Server v0.4 Prototype

## Implemented safeguards

- TLS encryption for all VNC connections (`TLSVnc`, and `TLSPlain` when system auth or a long master password is enabled) using a locally generated RSA 2048 self-signed certificate; its SHA-256 fingerprint is shown and copyable on the Connection page.
- Master password: 1–8 chars uses TigerVNC password file `passwd.vnc` (0600) from `vncpasswd -f`; 9–128 chars uses `TLSPlain` with username `master` validated against a `$6$` SHA-512 crypt hash in `master.passwd` (0600, created with mode 0600 before writing) by patched bundled TigerVNC 1.16.2 engines (`FREEVNC_MASTER_HASH_FILE`). Password is stored in the OS keyring (Secret Service via bundled `secret-tool`) when a D-Bus session bus is available, else in `config.json` (0600). Config dir mode 0700.
- System authentication path uses PAM (`-PAMService` auto-detected from `/etc/pam.d/tigervnc`, `vnc`, `login`, `system-auth`) and restricts authorized users with `-PlainUsers <current user>` (plus `master` for the long master-password fallback in hash scheme).
- No plaintext passwords written to server logs or the audit log.
- LAN vs localhost-only listen scope (`-interface 127.0.0.1`); UI address/copy strings follow the selected mode.
- Per-host brute-force throttling on both engines: `-BlacklistThreshold 5 -BlacklistTimeout 30` (5 failed logins → 30-second blacklist).
- Audit log (`audit.log`, mode 0600) records server start/stop/failures, auth mode changes, master-password changes (event only, never the value), port/listen changes, CLI overrides, settings reset, and audit clears.
- Firewall diagnostics detect ufw/firewalld and present explicit copyable allow-port commands; FreeVNC never invokes sudo/polkit or modifies firewall rules itself.
- No cloud endpoints, accounts, telemetry, or third-party services contacted by the app.
- Server error messages shown in UI; logs local only.

## File-drop endpoint security

- Separate HTTPS endpoint with its own self-signed certificate (SANs for localhost and the tunnel host); it never reuses the VNC certificate or its fingerprint flow. Clients must trust/compare the endpoint certificate out of band.
- Bearer token required on every request (`Authorization: Bearer <token>`); the token is stored 0600 in the runtime config and is never written to logs, `server.toml`, or systemd units. When the tunnel exposes the service, the file service shares the tunnel token; the tunnel config exports contain no additional secret.
- The endpoint binds loopback by default; LAN exposure happens only when the user enables it, and remote exposure goes through the tunnel public port. Treat the token as a bearer secret: anyone with it can upload into the configured folder.
- Uploads are bounded by per-file and total size limits, verified against the client SHA-256 before commit, deduplicated by digest, written to temporary files with safe basenames (no path traversal), and the received list reflects completed uploads only.
- The Python UI never proxies VNC pixels or file data through RFB; the engine announces the draft-1 endpoint and the app's endpoint is the side channel. The VNC master password, TLS certificate, and auth behavior are unchanged by this feature.

## Known limitations (be explicit with users)

1. **Long master passwords need the bundled AppImage engines.** 1–8 characters uses classic VNC auth (`TLSVnc`, 8-byte limit). 9–128 characters uses `TLSPlain` with username `master` and requires the patched TigerVNC engines shipped in the AppImage (`FREEVNC_BUNDLED=1`); dev/system installs with unpatched TigerVNC reject >8-char master passwords at save/start. A custom auth proxy could remove the engine patch.
2. **Keyring is opportunistic.** When `secret-tool` and a D-Bus session bus are present the password is stored via Secret Service; otherwise it stays in 0600 `config.json` for reveal/copy. If the keyring entry is lost/locked, the saved hash/VNC file still authenticates clients but the app cannot display the password until it is changed. Lookups are cached per config instance.
3. **Self-signed TLS certificate** is generated per install. TigerVNC TLSVnc/TLSPlain encrypts the session, but clients do not verify a CA; users must compare the displayed SHA-256 fingerprint on first connect. X509 client auth/pinning is not implemented.
4. **PAM service availability varies by distro.** AppImage does not install `/etc/pam.d/...` entries; it detects an existing service. On systems without a suitable PAM service, the Linux `$USER` password toggle is disabled with an explanation.
5. **Linux `$USER` auth uses TLSPlain username/password.** Clients must support VeNCrypt TLSPlain (TigerVNC Viewer does). macOS Screen Sharing uses classic VNC auth and is not targeted by this prototype.
6. **LAN exposure.** Default LAN mode binds all interfaces, exposing RFB/TLS on the LAN. Use strong credentials, trusted networks, and firewall rules; enable localhost-only mode on the Network page or run headless with `--listen localhost` when LAN access is not needed. No internet relay/tunnel yet.
7. **Wayland consent and capture.** Wayland uses TigerVNC `w0vncserver`. On GNOME/KDE the local desktop shows its own screen-sharing permission prompt when the first viewer connects; the local user must approve it. wlroots compositors (Sway/Hyprland/Wayfire) use native screencopy and virtual-input protocols. Compositors lacking both portal RemoteDesktop and wlroots protocols are unsupported, and login-screen capture is not implemented. TLSVnc/TLSPlain encryption remains enforced by TigerVNC.
8. **Login screen not captured.** Server runs as logged-in user and captures that X11/Wayland session only.
9. **Brute-force protection is per-host blacklist only.** TigerVNC enforces 5 failures → 30-second blacklist; there is no global account lockout or persistent ban list yet. Audit log is local and not tamper-proof for a user who can write the config dir.
10. **Firewall auto-open is intentionally not implemented.** Diagnostics only suggest commands; privileged sudo/polkit firewall changes remain manual.
11. **File transfer/chat/etc. not implemented.** No protocol extensions beyond standard RFB/TigerVNC features.

## Clean-room and licensing

- Built independently around open-source TigerVNC; no RealVNC binaries, assets, endpoints, or code used.
- If redistributing AppImage with bundled TigerVNC binaries, comply with GPL (provide license text + corresponding source offer). See `docs/RESOURCES.md`.

## Reporting

This is a prototype; do not expose to untrusted internet without a tunnel/VPN and additional hardening. Before production use: verify the TLS certificate fingerprint flow, test keyring integration on real GNOME/KDE desktops, and perform a thorough security review.
