# Practical Hardening Design (v0.3)

Date: 2026-12-18
Status: Approved approach; short design

## Intent

Make MunnaVNC safer to expose on a LAN and usable as a headless/service process
without changing the zero-config X11/Wayland flow or adding a cloud/account
dependency.

## Scope (chosen: practical hardening pass)

1. **Listen scope control** — config `listen_mode` = `"lan"` (default) or
   `"localhost"`. Localhost mode adds `-interface 127.0.0.1` to both
   `x0vncserver` and `w0vncserver`; UI Network page gets a switch, restarts
   the server if running, and address/port/copy strings show `127.0.0.1`.
   Free-port selection checks the relevant bind host.
2. **Firewall diagnostics** — new `app/firewall.py` detects common host
   firewalls (`ufw`, `firewalld`) with best-effort status and produces a
   copyable allow-port command. No root/polkit auto-open in this pass; UI
   shows status + Copy Firewall Command on the Network page. Localhost mode
   notes no LAN firewall rule is needed.
3. **Brute-force limits** — always pass `-BlacklistThreshold 5` and
   `-BlacklistTimeout 30` to both engines; UI Authentication page documents
   the per-host lockout.
4. **Audit log** — new `app/audit.py` writes timestamped security-relevant
   events (server start/stop, errors, auth mode changes, password changes,
   port/listen changes, settings reset, CLI overrides) to
   `<config-dir>/audit.log` mode 0600. Never log passwords. Logs page shows
   recent audit entries with Refresh/Clear/Copy.
5. **Headless/service CLI** — `--headless` runs the engine without GTK until
   SIGINT/SIGTERM; `--port <port>` and `--listen lan|localhost` apply and
   persist configuration overrides (with audit event). Existing `--no-ui`
   session check and `--page` remain.

## Approaches considered

- **Practical hardening pass (chosen)** — covers exposure, brute-force,
  diagnostics, audit, and service operation; testable without new system
  privileges or external services.
- **Auth hardening (keyring + longer password)** — deferred: TigerVNC VNC auth
  is 8-char by design and longer password support needs a different
  auth/VeNCrypt-Plain proxy. Keyring storage is useful but smaller than this
  pass; do as a separate follow-up.
- **Polkit auto-open firewall** — deferred: requires a privileged helper /
  distro-specific policy and is risky; copyable commands are explicit and
  safe.

## Verification

- Unit tests: listen command flags for X11/Wayland, localhost port checks,
  firewall detection mocking ufw/firewalld/none, blacklist flags, audit log
  append/permissions/tail/clear, CLI parse/apply overrides, headless run with
  fake engine.
- Linux suite: all existing X11/Wayland/UI/PAM tests plus headless CLI smoke
  test under Xvfb and audit log existence/0600.
- AppImage rebuild + clean-container smoke for both architectures; update
  `docs/TESTING_REPORT.md`, README, docs and AGENTS.md.
