# Requirements — FreeVNC Server v0.4 Prototype

## Functional requirements

| ID | Requirement | Status |
|---|---|---|
| FR-1 | Start/stop bundled TigerVNC server from the UI (`x0vncserver` on X11, `w0vncserver` on Wayland). | Implemented |
| FR-2 | Auto-detect X11 `DISPLAY` or Wayland session; use the matching TigerVNC backend and explain missing dependencies clearly. | Implemented |
| FR-3 | Auto-select a free RFB port starting at 5900 if configured port is busy. | Implemented |
| FR-4 | Generate self-signed TLS key/certificate on first run. | Implemented |
| FR-5 | Auto-generate an 8-character master password on first run (compatible with unpatched system engines); allow 1–128 char passwords; show/copy/reveal/change in UI. | Implemented |
| FR-6 | Launch TigerVNC with `TLSVnc` + `PasswordFile` for 1–8 char master passwords, or `TLSPlain` username `master` + patched hash validator for 9–128 char passwords (bundled engines). | Implemented |
| FR-7 | Offer Linux `$USER` password authentication via toggle using `TLSPlain` + PAM service detection. | Implemented |
| FR-8 | Display local IPv4 address(es), port, and copyable connection string. | Implemented |
| FR-9 | Show server status, clients connected count, log viewer, and error dialog on failure. | Implemented |
| FR-10 | Auto-start toggle creates/removes an XDG autostart desktop entry. | Implemented |
| FR-11 | Every planned feature button exists and opens a consistent Coming Soon dialog. | Implemented |
| FR-12 | Package as a single AppImage with bundled engine binaries (`x0vncserver`, `w0vncserver`, `vncpasswd`, `openssl`) and Python/GTK runtime. | Packaging script implemented; built artifacts tested in Linux containers |
| FR-13 | Wayland sessions use TigerVNC `w0vncserver`: GNOME/KDE via xdg-desktop-portal RemoteDesktop/ScreenCast (with local consent prompt), wlroots compositors via screencopy + virtual input. | Implemented |
| FR-14 | Network page access-scope switch: LAN (all interfaces) or localhost-only (`-interface 127.0.0.1`); address/copy UI reflects the mode. | Implemented |
| FR-15 | Firewall diagnostics detect ufw/firewalld and present a copyable allow-port command; localhost mode notes no LAN rule is needed. | Implemented |
| FR-16 | Both TigerVNC engines receive explicit brute-force limits (`-BlacklistThreshold 5`, `-BlacklistTimeout 30`). | Implemented |
| FR-17 | Append security-relevant events to a 0600 `audit.log` (never passwords) and display it on the Logs page. | Implemented |
| FR-18 | Headless/service CLI: `--headless`, `--port`, `--listen`; clean SIGINT/SIGTERM shutdown. | Implemented |
| FR-19 | Store the master password in the OS keyring (Secret Service) when available, falling back to 0600 `config.json`; show storage status in UI. | Implemented |
| FR-20 | Display and copy the TLS certificate SHA-256 fingerprint on the Connection page. | Implemented |

## Non-functional requirements

- **Performance:** UI never proxies VNC traffic; engine is native TigerVNC. Direct connection by default.
- **Simplicity:** no account, no cloud config required, no manual port forwarding for LAN use.
- **Compatibility:** TigerVNC Viewer first. Standard RFB/VeNCrypt `TLSVnc`/`TLSPlain`.
- **Security:** TLS on all connections; password files mode 0600; config dir mode 0700; audit log mode 0600; no plaintext passwords in logs/audit; failed auth handled by TigerVNC/PAM with per-host blacklist; optional localhost-only bind.
- **Portability:** AppImage targets mainstream glibc distros (Ubuntu/Debian/Fedora/Arch family). Alpine/musl is out of scope.
- **X11 and Wayland:** session detection chooses `x0vncserver` or `w0vncserver`; both use the same TLS/password/PAM model. Pixels and input remain inside native TigerVNC.

## UX requirements

- Dark, readable dashboard with sidebar navigation.
- Active vs Coming Soon features visually distinct (badges).
- No dead clicks: future actions open Coming Soon modal.
- No raw config editing needed for first use.
- Clear explanation of the two master-password schemes (1–8 chars TLSVnc; 9–128 chars TLSPlain username `master`, bundled AppImage) and system-password toggle requirements.

## Out of scope / known constraints

- Wayland requires TigerVNC `w0vncserver` (bundled in the AppImage) and a compositor that either implements the portal RemoteDesktop/ScreenCast interfaces or wlroots screencopy/virtual-input protocols. GNOME/KDE prompt the local user on first viewer connection. Login-screen capture is not supported.
- Login-screen capture is not supported (server runs as the logged-in X11 user).
- 1–8 char master passwords use TigerVNC VNC auth (8-byte limit). 9–128 char passwords require the patched bundled engines; system TigerVNC installs reject them. macOS Screen Sharing uses classic VncAuth and remains unsupported.
- Host firewall may still block port 5900; UI explains and alerts if bind fails.
- AppImage cannot magically install PAM service files; app detects existing `tigervnc`/`vnc`/`login`/`system-auth` PAM services.
