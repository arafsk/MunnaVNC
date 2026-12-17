# Requirements — FreeVNC Server v0.1 Prototype

## Functional requirements

| ID | Requirement | Status |
|---|---|---|
| FR-1 | Start/stop bundled TigerVNC `x0vncserver` from the UI. | Implemented |
| FR-2 | Auto-detect X11 `DISPLAY`; refuse/flag Wayland sessions clearly. | Implemented |
| FR-3 | Auto-select a free RFB port starting at 5900 if configured port is busy. | Implemented |
| FR-4 | Generate self-signed TLS key/certificate on first run. | Implemented |
| FR-5 | Auto-generate an 8-character master password on first run; show/copy/reveal in UI; allow change. | Implemented |
| FR-6 | Launch TigerVNC with `TLSVnc` + `PasswordFile` for master-password auth. | Implemented |
| FR-7 | Offer Linux `$USER` password authentication via toggle using `TLSPlain` + PAM service detection. | Implemented |
| FR-8 | Display local IPv4 address(es), port, and copyable connection string. | Implemented |
| FR-9 | Show server status, clients connected count, log viewer, and error dialog on failure. | Implemented |
| FR-10 | Auto-start toggle creates/removes an XDG autostart desktop entry. | Implemented |
| FR-11 | Every planned feature button exists and opens a consistent Coming Soon dialog. | Implemented |
| FR-12 | Package as a single AppImage with bundled engine binaries and Python/GTK runtime. | Packaging script implemented; built artifact tested in Linux container |

## Non-functional requirements

- **Performance:** UI never proxies VNC traffic; engine is native TigerVNC. Direct connection by default.
- **Simplicity:** no account, no cloud config required, no manual port forwarding for LAN use.
- **Compatibility:** TigerVNC Viewer first. Standard RFB/VeNCrypt `TLSVnc`/`TLSPlain`.
- **Security:** TLS on all connections; password files mode 0600; config dir mode 0700; no plaintext passwords in logs; failed auth handled by TigerVNC/PAM.
- **Portability:** AppImage targets mainstream glibc distros (Ubuntu/Debian/Fedora/Arch family). Alpine/musl is out of scope.
- **X11-only in v0.1:** architecture keeps display detection, capture, and transport behind separable modules for Wayland and relay backends later.

## UX requirements

- Dark, readable dashboard with sidebar navigation.
- Active vs Coming Soon features visually distinct (badges).
- No dead clicks: future actions open Coming Soon modal.
- No raw config editing needed for first use.
- Clear explanation of master-password limitation (VNC auth uses up to 8 characters) and system-password toggle requirements.

## Out of scope / known constraints

- Wayland sessions are detected and marked unsupported in v0.1 (Coming Soon in UI).
- Login-screen capture is not supported (server runs as the logged-in X11 user).
- Master password uses TigerVNC VNC auth password format (max 8 bytes) because standard prebuilt VNC clients negotiate VncAuth; a future auth proxy/VeNCrypt Plain extension can remove this limit.
- Host firewall may still block port 5900; UI explains and alerts if bind fails.
- AppImage cannot magically install PAM service files; app detects existing `tigervnc`/`vnc`/`login`/`system-auth` PAM services.
