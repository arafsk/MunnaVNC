# UI Specification — FreeVNC Server Prototype

## Layout

- Window size: 1180×780 minimum 980×680.
- Dark theme (`#0f141b` background, `#151c26` cards, `#4f8cff` accent, `#22c55e` success, `#f59e0b` warning).
- Left sidebar: brand mark + "FreeVNC Server" + version; navigation items:
  - Dashboard
  - Connection
  - Authentication
  - Network
  - Display
  - Session Features
  - Logs
  - Settings
  - About
- Top bar: page title, server status pill, Start / Stop Server primary button.
- Main area: scrollable page with cards, stats, switches, buttons, badges.

## Pages and interactions

### Dashboard
- Banner if the current session is unsupported (e.g. Wayland without `w0vncserver`) or no display is found.
- Hero card: server status, start/stop button, LAN address with Copy, master password with Show/Hide + Copy.
- Stats: Server state, Clients connected, Display, Port.
- Quick actions: Change master password (dialog), Manage authentication (navigate), Copy connection string, Tunnel & Mesh (Coming Soon).
- Capability list with status badges:
  - Active: Direct LAN server, TLS encryption, Master password + keyring, Long password TLSPlain, certificate fingerprint, System `$USER` password via PAM (when service available), Logs, Auto-start.
  - Active: X11 and Wayland backends (TigerVNC `x0vncserver` / `w0vncserver`).
  - Active: Clipboard sync on X11 (text RFB clipboard with any client; Wayland unavailable with the bundled 1.16.2 w0vncserver).
  - Active: Remote access tunnel (self-hosted relay via bundled rathole v0.5.0; public endpoint + status in the UI, VPS `server.toml`/unit export).
  - Coming soon: Mesh network, Code Connect, File transfer, Multi-monitor selection, Audio, Chat, Annotation, Screen recording, Printing, Mobile/Windows client.

### Connection
- LAN addresses list with copy button per address; primary address highlighted.
- Port spin button + Apply & Restart.
- Connection string display (`host:port`).
- Connection security card: auth detail per scheme (TLSVnc vs TLSPlain username `master`), keyring/locked storage status, certificate SHA-256 fingerprint + Copy Fingerprint button.
- Client instructions for TigerVNC Viewer (TLSVnc for 8-char, TLSPlain username `master` for long passwords, Linux user via TLSPlain/PAM).
- Firewall note.

### Authentication
- Master password card: show current, reveal/hide, entry + Save (1–128 chars). 1–8 chars uses TigerVNC TLSVnc; 9–128 uses TLSPlain with username `master` (bundled AppImage). Explains OS keyring vs 0600 config storage.
- Linux `$USER` password toggle (`Gtk.Switch`): when on, server uses TLSPlain + PAM service detected (shows service name and username); when off, master password only (TLSVnc).
- Changing auth mode restarts server if running.
- Note about TigerVNC preferences and no-account design, including the 5-failure/30-second per-host blacklist.

### Network
- Direct/LAN card: Active badge, address, copy button, explanation (no port forwarding on LAN).
- Access scope card: switch for LAN vs localhost-only (127.0.0.1); toggling saves config, audits, restarts server if running, and updates address/copy strings.
- Firewall card: ufw/firewalld status/guidance, Check Firewall and Copy Firewall Command buttons; no sudo/polkit auto-open.
- Automatic Tunnel card: Coming Soon button.
- Mesh Network card: Coming Soon button.
- Code Connect card: Coming Soon button.
- Note explaining why prebuilt VNC clients require direct LAN or relay endpoint later.

### Display
- Session detection card: X11/Wayland/none, DISPLAY or WAYLAND_DISPLAY value, supported/unsupported status and portal prompt hint.
- Monitors card: `xrandr --listmonitors` output on X11; compositor/portal-managed notice on Wayland.
- Multi-monitor selection / geometry: Coming Soon button.
- Wayland backend: Active card explaining GNOME/KDE portal consent and wlroots native capture.

### Session Features
- Grid/list of feature cards:
  - File Transfer (Coming Soon)
  - Multi-monitor selection (Coming Soon)
  - Code Connect one-time codes (Coming Soon)
  - Audio streaming (Coming Soon)
  - Chat (Coming Soon)
  - Annotation (Coming Soon)
  - Screen recording (Coming Soon)
  - Remote printing (Coming Soon)
  - Clipboard sync (Active on X11 — live status card + Copy test text; Unavailable (Wayland) on Wayland, including a missing w0vncserver; Unavailable (no X11) when no X11 session is available)
  - On-Demand Assist (Coming Soon)
- Each card has description and a button that opens the Coming Soon dialog, except the active Clipboard sync card, which shows status and a local test action.
- Clipboard sync is text-only (no images/files), caps updates at about 256 KiB, and requires the client to have clipboard sync enabled. The bundled `w0vncserver` 1.16.2 has no clipboard support, so the card shows `Unavailable (Wayland)` and no test button on Wayland (or when `w0vncserver` is missing/unsupported), and `Unavailable (no X11)` when no X11 session is available; the latter two include the detection message and explain the missing engine rather than blaming clipboard.

### Logs
- Server log card: monospace text view with recent log lines; Refresh, Clear Log, Copy Log; path shown.
- Audit log card: 0600 security-event trail; Refresh Audit, Clear Audit, Copy Audit; path shown.

### Settings
- Diagnostics includes listen mode and audit/log/tool paths.
- Auto-start switch (creates/removes XDG autostart entry).
- Start server when app opens switch (stored config).
- Reset server settings button (confirm dialog; restores defaults and regenerates password).
- Config folder path display.

### About
- App name/version, engine info (TigerVNC `x0vncserver` + `w0vncserver`), prototype status.
- License notices button (shows TigerVNC GPL notice text).
- Check for updates: Coming Soon.

## File drop (draft-based upload)

- The Connection page has a File drop card: enable switch, endpoint URL + bearer token, port, policy Auto/Ask, save folder, Save/Start/Stop/Refresh received, and the received-file list. A notice states that stock viewers connect but do not support file drop.
- Auto-start with the engine (and stop with it / on window close) is wired; the `ask` policy shows an Approve/Reject dialog from the UI thread (the upload handler blocks until answered); headless mode starts/stops the endpoint and creates the save folder.
- The UI never proxies VNC pixels or file data: the engine advertises the draft-1 `DesktopEndpoint` encoding and the app's HTTPS endpoint receives TUS uploads with SHA-256 verification. The endpoint has its own self-signed certificate (SANs for localhost/tunnel host), a bearer token, size/total limits, safe filenames and duplicate-by-digest handling.
- The tunnel exposes the file service on a separate public port (default 5902) with the tunnel token; the tunnel configs gain a second `file-drop` service only when file drop is enabled and a token exists.
- Test doubles: `FakeFileDrop` in `tests/test_ui_smoke.py` mirrors `FileDropController`; `_collect_texts` includes Gtk.Label text.

## Coming Soon dialog

- Title: feature name
- Body: "This feature is planned for a future FreeVNC build. The UI is ready; backend support will be added later."
- Shows current status badge `Coming Soon`.
- Close button.
- Implemented once in `app/ui/widgets.py:show_coming_soon()` and reused by all placeholder buttons.
