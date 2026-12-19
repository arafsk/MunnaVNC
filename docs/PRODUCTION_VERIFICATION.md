# Production verification matrix — FreeVNC Server

Purpose: the checklist/evidence template for PROD-11 (manual matrix) and the PROD-18 release
rehearsal. Automated checks are listed first; manual rows require real desktops/environments.
Record command, environment, result (PASS/FAIL/BLOCKED), evidence path, and date for every
row. A release is not production-ready while any P0 row is FAIL/BLOCKED without a documented
owner, workaround, and risk acceptance.

## Automated checks (repo host / clean container)

| Check | Command | Expected | Evidence |
|---|---|---|---|
| Core unit tests | `python3 -m unittest tests/test_core.py -v` | 62 pass | JUnit/summary log |
| Full Linux suite | `REBUILD=1 ./scripts/test_linux.sh` | `SUITE_EXIT=0`, all core/UI/integration pass | `/tmp/full-suite-*.log` |
| File-drop fuzz/robustness | `python3 -m unittest tests.test_filedrop tests.test_filedrop_fuzz -v` (in the full suite) | 37 pass (25 unit + 12 fuzz); no 5xx/hang, caps/symlinks/permissions/cleanup | `/tmp/full-suite-fuzz12.log` |
| AppImage build | `REBUILD=1 ./packaging/build_appimage.sh` | exit 0, ~52 MB, SHA-256 recorded | build log + `sha256sum` |
| AppImage clean check | `python3 tests/integration_appimage.py` | 5 PASS (licenses, engine, endpoint, draft upload) | check log |
| Security scans | Trivy fs, gitleaks 8.30.1, pip-audit | no HIGH/CRITICAL vulns, no leaks, no known vulns in pinned tool | scan logs |
| Reproducibility | two builds, compare SHA-256 | match, or documented nondeterminism | both hashes/logs |
| Signing dry run | test tag with GPG secrets | `.asc`/`.sha256`, verify passes, release assets | release notes/log |

Known current results: full suite `SUITE_EXIT=0`; clean check 5 PASS; Trivy fs clean;
gitleaks no leaks; pip-audit clean. File-drop/fuzz: 37 tests OK (25 unit + 12 fuzz),
including malformed HTTP, pending max_total, filename/symlink, permissions/cleanup,
HEAD/reload/count, and concurrency cases. Reproducibility: with SOURCE_DATE_EPOCH from the
latest tag (v0.4.0, 1797540285), sorted `base_library.zip` entries, and normalized AppDir
mtimes, two consecutive builds are identical (SHA-256
d72f779a7d4049afa02d26cc21f113861e5800ef7d0766b6c3932e3aecefbdbd); the clean check is
5 PASS. Remaining: aarch64 rebuild verification and release provenance/
attestation (post-commit x86_64 rebuild verified: d72f779a…; PROD-05/07/08).

## Manual environment matrix

| ID | Environment | Why | Pass criteria |
|---|---|---|---|
| M-01 | X11, GNOME or MATE, Debian/Ubuntu | primary supported path | start/stop, viewer connect, clipboard, file drop, tunnel |
| M-02 | X11, KDE (Plasma), Debian | KDE/KWin behavior | same, plus no input/clipboard regressions |
| M-03 | Wayland, GNOME, portal | default Wayland path | portal consent, screen capture, input, clipboard blocked/coming soon, file drop |
| M-04 | Wayland, Sway/Hyprland/wlroots | wlroots path | screencopy/input, file drop, tunnel |
| M-05 | aarch64 host/container | architecture parity | build/run/connect, file drop, tunnel |
| M-06 | non-Debian distro (e.g. Fedora/Arch) | dependency/runtime portability | install/run, engines/PAM/keyring behavior or documented limitation |
| M-07 | non-root AppImage runtime | packaging/runtime assumption | run/start/stop, file drop target, logs, no host tool dependency |
| M-08 | AppImage upgrade/rollback | update path | replace image, restart, config preserved, old version rollback |
| M-09 | keyring/Secret Service available | password storage | master password stored/retrieved, 0600 fallback when unavailable |
| M-10 | real LAN + internet/tunnel | exposure paths | LAN viewer, tunnel viewer, wrong password rejected, firewall/port behavior |
| M-11 | performance/soak (e.g. 30 min, 1-2 viewers) | stability/performance | no leaks/crashes, acceptable latency, logs clean |
| M-12 | long master password (9-128) + PAM/system auth | hash/PAM paths | connect with `master`/user, wrong password rejected, PAM service detection |
| M-13 | non-Debian/clean container without host tools | AppImage self-containment | engine/clipboard/file drop/tunnel work without host Python/GTK/TigerVNC |

## Feature smoke checklist (per environment)

- [ ] Start/stop server from UI and headless CLI; port/releases; logs/audit no secrets.
- [ ] Connect with TigerVNC Viewer: TLSVnc 8-char master password; TLSPlain 9-128 with
  `master` (bundled engines); system/PAM `tester` where supported; wrong password rejected.
- [ ] Clipboard: X11 copy/paste both directions; Wayland blocked/coming soon (no fake behavior).
- [ ] File drop: upload via draft client/TUS, hash/lands, resume/interruption, permissions,
  no temp leftovers, wrong token/cert rejected.
- [ ] Tunnel: enable, connect through rathole, file drop via tunnel endpoint, stop cleans up.
- [ ] Engine: X11 `x0vncserver`, Wayland `w0vncserver`/patched; FileDrop endpoint; blacklist.
- [ ] Packaging: AppImage mounts/runs, bundles engines/licenses, clean-container check.
- [ ] Security: no secrets in logs/exports, 0600 config, audit entries, token/cert handling.

## Evidence and sign-off

- Record exact commands, host/container image/digest, desktop/session, arch, AppImage SHA-256,
  and log/audit excerpts (redact secrets).
- Attach results to the release rehearsal/PROD-11 record; a FAIL/BLOCKED row needs an owner,
  workaround/limitation, and risk acceptance before the release.
- Update `docs/TESTING_REPORT.md` with real output when behavior/tests change.

Known gaps: real GNOME/KDE/portal/keyring, non-Debian, aarch64, AppImage runtime/non-root/
upgrades, soak/performance, and the manual matrix above are unverified.