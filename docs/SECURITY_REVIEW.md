# Security Review / Threat Model — FreeVNC Server (current feature set)

Status: design review and threat model (2026-12-19), prepared as part of PROD-04. This is
not a penetration test or a certified audit; findings must be validated by the fuzz/hardening
work (PROD-13) and the manual matrix (PROD-11). Scope: X11/Wayland server, auth/TLS, X11
clipboard, rathole tunnel, draft file-drop endpoint, AppImage packaging/CI/release.

## Assets

- Master password/keyring material, TLS private key/certificate, file-drop token, tunnel
  Noise keypair/token, config/audit logs, received files, server engine binaries, AppImage
  and release artifacts, CI/release secrets, and the availability of the server/tunnel.

## Trust boundaries

User desktop ↔ local LAN ↔ internet/tunnel (rathole VPS) ↔ CI/build ↔ release consumers.
The file-drop endpoint is a side channel: the Python UI must never proxy VNC pixels or file
data through RFB. The engine advertises a draft-1 endpoint rectangle; the app's HTTPS
endpoint receives TUS uploads.

## Threat table

| ID | Asset | Threat | Mitigation now | Residual / verify |
|---|---|---|---|---|
| T-01 | Master password | Brute force / password guessing | TigerVNC blacklist (5/30s), TLSVnc/TLSPlain, optional keyring/0600 | Rate-limit behavior across restarts; PAM/keyring real-desktop test (PROD-11) |
| T-02 | TLS material | Client trusts the wrong cert / hostname/SAN mismatch | Self-signed cert with SANs (localhost, tunnel host), fingerprint shown/copied | Certificate rotation/renewal and SameHost through tunnel (PROD-11) |
| T-03 | File token | Token theft/brute force, leaked logs/exports | Bearer token, 0600 config, no secrets in server.toml/systemd, per-run rotation (verify) | Token rotation/leak audit; tunnel shares tunnel token, file token local (PROD-13) |
| T-04 | Uploaded files | Path traversal, symlink/TOCTOU, overwrite, unsafe names | Safe basenames, collision rename, temp-then-rename, dedupe by SHA-256, size caps | Fuzz malicious names/symlink final names/races; verify permissions and cleanup (PROD-13); temp-dir symlink/TOCTOU follow-up |
| T-05 | Upload integrity | Tampered chunks, bad resume, partial/corrupt files | SHA-256 verification, tus offset/length checks, 460 on mismatch, no file on failure | Resume/interruption/fuzz store tests; no temp leftovers (PROD-13); wire-level fuzz follow-up |
| T-06 | Endpoint availability | Malformed offers/TUS/TLS, huge headers, connection/rate abuse, disk fill | Size/total caps, TLS, stdlib server limits (review) | 30s timeout, offer/PATCH body caps, pending max_total, seeded malformed fuzz; no connection/rate cap (follow-up); fuzz/DoS tests (PROD-13) |
| T-07 | Received files | Sensitive data in wrong permissions/location, leftovers | Configured target folder, 0600/umask review, temp cleanup | Verify file/dir modes and cleanup after failures (PROD-11/13) |
| T-08 | Tunnel | Token/keypair leakage, public exposure, MITM/replay, config/export leaks | rathole Noise, 0600 config, token excluded from unit/exports, public file service only when enabled | Real tunnel E2E (done), key/token handling audit, public exposure review (PROD-11/13) |
| T-09 | Engine/RFB | Patch argument injection, unexpected rectangle/auth, protocol abuse | Parameter parsed by engine, patch pinned to v1.16.2 commit, no Python pixel/file proxy | Fuzz/adversarial client tests; review patch diff (PROD-13) |
| T-10 | Clipboard | Cross-session data exposure, oversized updates | Text-only, engine cap (~256 KiB), X11 only (Wayland blocked) | Non-TigerVNC clients; real desktop test (PROD-11) |
| T-11 | Packaging/CI | Unpinned dependencies, tampered artifacts, secret leakage, unsigned releases | Pinned base/TigerVNC/rathole/appimagetool/PyInstaller, hashes, licenses, CI scans, SBOM | GitHub CI run, SBOM/scan artifacts, signing/runbook, rebuild reproducibility (PROD-03/05/07/08) |
| T-12 | Release/ops | Rollback, unauthorized release, secret in logs, uninstall leftovers | Signing runbook, checksums, audit log, 0600 config | Test-tag dry run, rollback drill, secret/log audit (PROD-07/10/18) |

## Review checklist

- [x] Map features to assets/trust boundaries (this doc).
- [x] Identify existing controls and test coverage (tests/test_filedrop.py, test_tunnel.py,
  integration_filedrop.py, integration_tunnel.py, integration_clipboard.py, clean-container AppImage).
- [x] Confirm endpoint bind address/defaults, token handling, and TLS by inspection; a
  connection/rate cap is not implemented yet (thread-per-connection with a 30s idle timeout
  and body/total caps) (PROD-13 follow-up).
- [x] Fuzz malformed offers/TUS/HTTP, filenames, symlink final names, resume/interruption,
  permissions, and cleanup; the seeded fuzz suite is in the Linux suite. Remaining: TLS/engine
  patch fuzz, temp-dir symlink/TOCTOU, connection/rate limits (PROD-13).
- [ ] Manual real-desktop/keyring/non-Debian/aarch64/AppImage-runtime checks (PROD-11).
- [ ] Supply-chain: rebuild reproducibility, SBOM/scan artifacts, signing test release
  (PROD-05/07/08).
- [ ] Secrets/log/export audit: config, audit log, server.toml, systemd unit, CI logs
  (PROD-13/17).

## Known residual risks / open questions

- TLS minimum version/cipher policy and endpoint connection/rate limits need an explicit
  decision and test; the endpoint now enforces a 30s idle timeout, offer/PATCH body caps,
  max_file/max_total (including pending uploads), and atomic index updates, but still uses
  thread-per-connection with no connection/rate cap. TLS/engine patch fuzzing and temp-dir
  symlink/TOCTOU (if the save folder is attacker-writable) remain open (PROD-13).
- Token rotation timing and whether any token can appear in logs/exports need a concrete
  audit (the design says per-run rotation and no secrets in exports).
- Keyring/Secret Service, GNOME/KDE portal consent, non-Debian, aarch64, AppImage runtime,
  upgrades, and performance/soak are unverified on real environments (PROD-11).
- Release signing/CI runs are pending; unsigned builds are not accepted for production.
- Reproducibility achieved for the same source/tag/toolchain: SOURCE_DATE_EPOCH from
  v0.4.0 (1797540285), sorted `base_library.zip` entries, and normalized AppDir mtimes;
  two builds match (d72f779a…). Remaining: aarch64 rebuild and release
  provenance/attestation (post-commit x86_64 rebuild verified; PROD-05/07/08).

## Follow-ups

PROD-11 manual matrix, PROD-13 fuzz/hardening/secret audit, PROD-05 reproducibility,
PROD-07/08 signing/test release, PROD-10/18 rehearsal/rollback. Each finding gets an ID,
owner, severity, and a test/verification link before closure.