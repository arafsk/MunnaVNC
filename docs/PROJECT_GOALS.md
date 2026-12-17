# Project Goals — FreeVNC Server

## Product goal

Give Linux users a free, account-free remote desktop server that feels instant and native: run one AppImage on an X11 desktop, share the displayed address + password, and connect with a standard VNC client such as TigerVNC Viewer.

## Core principles

1. **Performance first**
   - Use the native C++ TigerVNC engine (`x0vncserver` on X11, `w0vncserver` on Wayland) for screen capture, input injection, and RFB protocol handling.
   - Keep the UI lightweight (Python + GTK3) and completely outside the frame/input data path.
   - Prefer direct LAN connections; do not add proxies or web layers in the hot path.
2. **Zero-configuration usage**
   - One executable/AppImage launch should start a usable server without editing config files, forwarding ports, or creating accounts.
   - Auto-detect the X11 display or Wayland session, TLS files, password file, free port, and LAN address.
   - Auto-generate first-run master password and show connection details.
3. **Authentication flexibility**
   - Default: app master password using TigerVNC TLSVnc (VeNCrypt TLS + VNC auth).
   - Optional toggle: allow the server machine's `$USER` Linux password via TigerVNC TLSPlain + PAM (`-PAMService`, `-PlainUsers`).
   - No account sign-in and no dependency on a cloud service for local use.
4. **Clear product surface**
   - Every planned feature has a visible place in the UI.
   - Unimplemented features open a consistent **Coming Soon** dialog instead of dead buttons or fake behavior.
   - Working features are clearly distinguished from preview/roadmap features.
5. **Clean-room implementation**
   - Do not reuse RealVNC binaries, assets, signing keys, cloud endpoints, or license-gated code.
   - Build on open-source TigerVNC and document license obligations.

## Non-goals for v0.2

- Login-screen capture and portal remote-login.
- Internet relay/tunnel or mesh VPN.
- Viewer-side features (file transfer, chat, annotation, audio, printing, screen recording).
- Multi-user account/team management and cloud licensing.
- Windows/Android/macOS client app.

## Hardening principles (v0.3)

- Conservative defaults with explicit LAN vs localhost-only exposure control.
- No privileged firewall changes; show clear, copyable commands instead.
- Visible security trail via a 0600 audit log; no secrets recorded.
- Rate-limit failed logins and support headless/service operation with clean signal shutdown.

## Definition of success for the prototype

- User can launch the app on a Linux X11 or Wayland desktop and connect from TigerVNC Viewer over LAN with the configured master password.
- System-password toggle is wired to TigerVNC's TLSPlain/PAM path and testable in a Linux environment.
- All pages/buttons render; all unimplemented features show "Coming Soon".
- Unit tests, UI smoke tests, an X11 connection integration test, and an AppImage build artifact exist.
