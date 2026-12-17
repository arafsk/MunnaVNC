# Resources, Dependencies, and Licenses

## Runtime dependencies bundled or required

| Component | Purpose | License / note |
|---|---|---|
| TigerVNC `x0vncserver` (Debian package `tigervnc-scraping-server`) | Native X11 screen capture, input injection, RFB/VeNCrypt server | Open source (GPL-family; check `/usr/share/doc/tigervnc-scraping-server/copyright` in build OS). Bundling in AppImage requires GPL compliance: include license text and offer corresponding source. |
| TigerVNC `w0vncserver` (built from TigerVNC 1.16.2 source) | Wayland screen capture/input via xdg-desktop-portal RemoteDesktop/ScreenCast or wlroots protocols, plus RFB/VeNCrypt | Same TigerVNC GPL license; builder compiles it in Debian bookworm for the target arch and applies `packaging/patches/w0vncserver-no-keyboard.py` (null-keyboard guard on headless seats). |
| TigerVNC `vncpasswd` | Creates TigerVNC password file from stdin (`vncpasswd -f`) | Same TigerVNC project/license. |
| OpenSSL (`openssl`) | Generate local self-signed TLS key/certificate | Apache-style OpenSSL license; bundled binary/libs in AppImage or detected on host. |
| Optional host firewall tools (`ufw`, `firewall-cmd`, `nft`, `iptables`) | Read-only status detection/guidance; never invoked with sudo or modified | Host system tools; not bundled. |
| `secret-tool` (`libsecret-tools`) | Optional OS keyring (Secret Service) storage for the master password; bundled when available | LGPL-2.1+ (libsecret); not required when no D-Bus session/keyring is present. |
| Python 3 | App runtime | PSF License. |
| PyGObject + GTK 3 | Linux desktop UI | LGPL / GPL-compatible terms; check distribution notices. |
| PyInstaller | Bundle Python/GTK app into onedir executable | GPL with bootloader exception. |
| appimagetool | Build single-file AppImage | MIT/AppImage ecosystem; downloaded at build time. |

## Build/test environment

- Docker / OrbStack available on this machine.
- Debian `bookworm` container used for Linux tests and AppImage build.
- Packages installed in test container:
  `tigervnc-scraping-server tigervnc-viewer xvfb xauth x11-utils python3-gi gir1.2-gtk-3.0 python3-pip openssl imagemagick xdotool libcrypt-dev libsecret-tools sway dbus xdg-desktop-portal xdg-desktop-portal-wlr` (plus `pyinstaller` via pip for packaging).

## TigerVNC options used

- `w0vncserver` (TigerVNC 1.16.2, built in Dockerfile) shares `-rfbport`, `-desktop`, `-X509Key`, `-X509Cert`, `-PasswordFile`, `-SecurityTypes`, `-PAMService`, `-PlainUsers`; it has no `-display`/`-fg`/`-verbose`. It auto-selects portal RemoteDesktop/ScreenCast when available, else wlroots protocols.
- `x0vncserver` usage observed in Debian bookworm (TigerVNC 1.12.0):
  - `-display :N`
  - `-rfbport <port>`
  - `-desktop <name>`
  - `-X509Key <key.pem>` / `-X509Cert <cert.pem>`
  - `-PasswordFile <file>` / `-rfbauth <file>`
  - `-SecurityTypes None,VncAuth,Plain,TLSNone,TLSVnc,TLSPlain,X509None,X509Vnc,X509Plain`
  - `-PAMService <service>`
  - `-PlainUsers <comma list>`
  - `-fg`, `-verbose`, `-localhost yes|no`

## Useful references

- TigerVNC documentation/man pages (`man x0vncserver`, `man vncviewer`) available on Linux after install.
- RFB protocol: RFC 6143 (VNC protocol specification).
- AppImage documentation: `https://docs.appimage.org/`

## Local project resources

- `resources/icon.svg`, `resources/icon.png` — app icon
- `app/ui/style.css` — GTK theme
- `packaging/freevnc-server.desktop` — desktop entry
- `packaging/AppRun` — AppImage launcher
