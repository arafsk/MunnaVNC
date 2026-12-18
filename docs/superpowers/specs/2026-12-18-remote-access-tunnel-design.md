# Remote access via self-hosted rathole tunnel — design

**Date:** 2026-12-18
**Status:** proposed (awaiting approval)
**Scope:** v0.5 remote access milestone; X11 and Wayland both (tunnel is display-agnostic)

## Intent

Let a prebuilt VNC client anywhere on the Internet reach the MunnaVNC
desktop by relaying through the user's own VPS — no accounts, no cloud
service, no client-side setup. The server keeps an outbound connection to a
relay on the VPS, so no inbound port forwarding is needed on the home
network.

## Why

Today the server only works on the LAN (or localhost). The roadmap's v0.5
milestone calls for self-hosted relay support: the server maintains an
outbound tunnel, the VPS exposes a public TCP endpoint, and normal VNC
clients connect to `vps:public-port`. The feature registry already reserves
this as `auto_tunnel` ("Automatic tunnel", category `remote`), currently a
Coming Soon card.

Chosen approach (approved by the user): bundle **rathole** (Apache-2.0,
https://github.com/rathole-org/rathole) as the tunnel engine.

Why rathole fits:

- Client dials out to the server half — NAT traversal with no inbound holes.
- Mandatory per-service token; built-in reconnect (`retry_interval`).
- Optional Noise protocol encrypts the tunnel with generated keys — no
  certificate management.
- TCP_NODELAY on by default — good for interactive VNC.
- Single static Rust binary, ~500 KiB minimized, Apache-2.0 (GPL-compatible;
  license text + source link must ship in the AppImage).

TigerVNC already provides end-to-end TLS (TLSVnc/TLSPlain), so the tunnel
never terminates or decrypts the VNC session; it only carries TCP. Noise
encryption of the tunnel itself is defense-in-depth for the VNC bytes that
TigerVNC encrypts anyway, and hides the tunnel's control channel.

## Goals

- The app runs a rathole **client** as a managed child process (like the
  VNC engine: start/stop, status, logs, crash restart).
- The app **generates everything the VPS needs** and makes it copyable:
  a `server.toml` for the VPS half, plus a systemd unit to run it. The user
  runs the rathole server themselves — no third party in the loop.
- UI shows the public endpoint (`vps-host:public-port`) with copy buttons,
  live tunnel status (connecting / connected / last error), and a direct-vs
  -relay preference for the user.
- Works with any prebuilt RFB client: they just type `vps:public-port`.
- Auto-generated token and Noise keypair; secrets stored like the master
  password (OS keyring when available, else 0600 config), never logged.

## Non-goals

- No subdomain/DNS allocation (needs domain control the app doesn't have);
  the public port is user-chosen and fixed. Revisit with a future relay
  control protocol if ever needed.
- No relay accounts, multi-tenant relay, or hosted service.
- No UDP/multi-service forwarding; exactly one service: the VNC port.
- No engine/auth/TLS changes. The VNC session's security is unchanged.
- No mobile client; that is v1.0.
- No guest codes (roadmap: requires relay service).

## Anti-goals

- The Python app must never proxy VNC pixels or terminate VNC TLS — the
  tunnel is a separate native binary moving raw TCP (performance rule).
- Never store or print the rathole token/private key in logs or audit log.

## Architecture

```
[VNC client] --TLS/TLSPlain--> [VPS rathole server :public-port]
                                   |  (Noise-encrypted control+data channel,
                                   |   client dials out, auto-reconnect)
                                   v
                              [rathole client child process]
                                   |  127.0.0.1:<vnc port>
                                   v
                              [x0vncserver / w0vncserver]
```

### Components

1. **`app/tunnel.py`** (new): tunnel lifecycle + config generation.
   - `TunnelConfig` dataclass: enabled, server_host, server_port (rathole
     control port, default 2333), public_port (default 5901), token
     (generated, 32 bytes urlsafe), transport (`noise` default | `tcp`),
     the *server's* Noise keypair (generated once: public key pinned
     locally in the client config as `remote_public_key`; private key goes
     to the VPS inside the exported `server.toml` as
     `local_private_key`), auto_start with server.
   - `build_client_config()` / `build_server_config()`: emit the two TOML
     halves. Service name `freevnc`. `local_addr = 127.0.0.1:<vnc port>`,
     `remote_addr`/`bind_addr` from settings. The client config pins only
     the server's public key; the private key exists only in the exported
     server.toml and the local secret store (so it can be re-exported).
   - `build_systemd_unit()`: systemd service text for the VPS.
   - `TunnelProcess`: manage the rathole child (start/stop/status/last
     error, log tail), modeled on `ServerEngine` process handling, with
     `clean_subprocess_env()` from `app/paths.py` (AppImage LD_LIBRARY_PATH
     rule) and graceful SIGTERM.
2. **Config**: new keys in `config.json` under a `tunnel` object; secrets
   (token, private key) go through the existing keyring-or-0600 pattern.
   Audit events for tunnel start/stop/config changes (no secret values).
3. **UI**: a "Remote access" section on the Connection page (not a new
   top-level page): enable toggle, VPS host/control port, public port,
   transport choice, status line with the public endpoint + copy buttons,
   "Export VPS setup" (server.toml + systemd unit in a dialog with copy
   buttons), and Start/Stop Tunnel independent of the server.
   Direct-vs-relay: the Connection page's address display prefers LAN
   address when both server and tunnel are up; the user copies whichever
   they want (both shown).
4. **Feature registry**: `auto_tunnel` becomes `active`; card on Session
   Features shows live tunnel status instead of Coming Soon.
5. **Packaging**: download the official rathole release binary for the
   target arch into the AppImage (`usr/bin/rathole`, with `ldd`-closure
   check per AGENTS.md rules) plus Apache-2.0 license text and source
   offer in `usr/share/freevnc/licenses/`. The tester Docker image gets
   the same binary (used for *both* server and client halves in tests).

### Key exchange / first-run flow

1. User enters VPS host + ports, clicks Generate. App creates the token and
   the server's Noise keypair: the public key is stored locally (pinned by
   the client config), the private key is stored in the local secret store.
2. User clicks Export VPS setup and copies `server.toml` (which contains the
   private key — paste it to the VPS over SSH, never over plain channels) +
   systemd unit, starts it (`systemctl start rathole`).
3. User clicks Start Tunnel. Rathole client dials out; the Noise NK
   handshake authenticates the server because the client has pinned the
   server's public key; the token check passes; status goes Connected.

### Status detection

- Child process liveness + log line parsing ("Connection established" /
   error strings) for the status badge; heartbeat/reconnect is rathole's
   job (`retry_interval`), ours is display and crash-restart.
- Public endpoint reachability is not probed from the app (the VPS is
   remote; a probe proves little). Status reflects the control-channel
   connection state reported by rathole's log.

## Approaches considered

1. **Bundle rathole** (chosen, approved by user): least code we must own,
   proven reconnect/encryption/performance, Apache-2.0, single binary.
   Trade-off: third-party binary in the AppImage (license compliance work).
2. **Plain SSH reverse tunnel**: zero new components, but reconnect
   robustness is hacky (autossh), needs `GatewayPorts` on the VPS sshd, and
   no clean port/token/config story. Rejected for fragility.
3. **Own relay daemon**: full control, most code and security surface.
   Rejected as over-engineering for one TCP forward.

## Open decisions (made by this design, not the user — correct if wrong)

- Transport defaults to Noise; `tcp` (token-only, tunnel unencrypted but
  VNC TLS still end-to-end) remains selectable for troubleshooting.
- Public port defaults to 5901 and is user-editable; the rathole control
  port defaults to 2333.
- Tunnel starts automatically with the server when enabled and
  `auto_start` is set (default on); it also runs when the server is off
  (connections just fail at the VNC layer) — simpler than coupled
  lifecycles.
- VPS hostname is stored/displayed verbatim (IP or domain); no DNS work.
- Headless CLI: `--headless` also starts the tunnel when enabled; no new
  flags in this pass.
- AGENTS.md is not modified in this pass (protected file); the bundling
  and license-compliance notes for rathole go in the plan and README.

## Test plan

1. Core (works on any host): TOML generation correctness for both halves
   (token present, private key never in server config, public key pinned),
   systemd unit text, config round-trip, keyring/0600 secret handling,
   audit events without secret values.
2. UI smoke under Xvfb: Remote access section builds, toggle/ports/Export
   dialog render, status badge states (disabled / connecting / connected /
   error), endpoint copy buttons, feature card Active.
3. Integration (Docker, both rathole halves real):
   - Start rathole server on loopback `:2333`, app + engine + tunnel
     client locally, vncviewer connects to `127.0.0.1:<public-port>`
     through the tunnel with the normal TLSVnc password, then release
     everything (ports/processes).
   - Reconnect: kill the server half, assert client status shows error;
     restart server half, assert it reconnects without app intervention.
   - Auth still enforced end-to-end: wrong password through the tunnel is
     rejected.
4. Full Linux suite `REBUILD=1 ./scripts/test_linux.sh` must stay green;
   update `docs/TESTING_REPORT.md`.
5. AppImage clean-container check after packaging changes (per AGENTS.md).

## Risks

- GitHub release download in Docker builds (flaky mirrors): pin a version
  and keep a documented manual override via build arg.
- Rathole log format changes across versions: pin the release version and
  treat unknown log output as "unknown state" rather than guessing.
- GPL/AppImage compliance: ship rathole's Apache-2.0 text + source link.
