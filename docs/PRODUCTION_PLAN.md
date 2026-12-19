# Production Plan — FreeVNC Server

Status: draft v1 (2026-12-19). Scope: make the current feature set a supported, tested,
signed, distributable production release; feature-complete 1.0 is tracked separately in
M5.

Definition of production (current feature set): Linux X11/Wayland VNC server with master
password/TLS, PAM `$USER` auth, X11 clipboard, self-hosted rathole tunnel, and draft-based
one-way file drop, shipped as signed AppImages for x86_64 and aarch64, with CI, clean-container
E2E, license/SBOM/compliance, documentation, support processes, a rehearsed release/rollback,
and known limitations stated explicitly.

Current state (main @ fuzz/hardening commits, ahead of origin, clean): 62 core / 22 tunnel /
25 UI tests plus all integrations pass; 25 file-drop unit and 9 seeded fuzz tests pass
locally, and the Linux suite now includes them. x86_64 AppImage builds and passes the
clean-container file-drop check (4 PASS); tunnel and file-drop E2E pass; X11 clipboard
round-trip passes. Gaps: no CI/release pipeline or signing/update info; only x86_64 in
`dist/`; TigerVNC GPL license/source offer is not in `packaging/licenses/`; Dockerfile
base/TigerVNC/rathole/appimagetool are not pinned; no SBOM/scans; several manual verification
gaps (GNOME/KDE, keyring, non-Debian, aarch64, AppImage runtime, upgrades,
performance/security audit with wire-level fuzzing and connection/rate limits still open);
Wayland clipboard, viewer-driven drops, and roadmap features remain.

## Milestones

| ID | Milestone | Scope | Rough effort | Status |
|---|---|---|---|---|
| M0 | Production plan & scope | This document; support matrix; decisions | 0.5 d | Done (draft; decisions pending) |
| M1 | Compliance, supply chain, reproducible builds | Licenses/source offer, pinning, SBOM, scans, security review | 3–5 d | In progress |
| M2 | CI/CD, signing, publishing | PR tests, build matrix, clean E2E, sign/publish, rollback | 3–5 d | In progress (workflows added; signing secrets/ops pending) |
| M3 | Verification closure | Manual matrix, performance, fuzz/security audit, fixes | 12–20 d | In progress (file-drop fuzz/robustness suite added; manual matrix/performance pending) |
| M4 | Docs, support, UX, release rehearsal | Docs, in-app/accessibility/i18n, support ops, rehearsal | 4–7 d | Planned |
| M5 | Feature-complete 1.0 | Wayland clipboard, viewer file drop, 12 roadmap tracks, v1.0 clients | Months (separate) | Planned |

M1–M4 are the current-feature production path. M5 is a separate product/roadmap track and is
not required for a production release of the current feature set.

## M1 — Compliance, supply chain, reproducible builds (P0)

- **PROD-01 — TigerVNC license/source offer + third-party notice** (P0, 1 d, done).
  Added `packaging/licenses/TIGERVNC-LICENCE.txt` (GPL-2.0 from the v1.16.2 tag),
  `TIGERVNC-SOURCE-OFFER.txt` (commit `b555312d70d7ff017f866649a7e7167af4eb8fca`, patches,
  build flags, source offer), and `THIRD_PARTY_NOTICE.txt`; `packaging/build_inside.sh`
  copies all four license/notice files and fails if missing. The clean-container AppImage
  check now extracts the AppImage on the host and asserts the texts (5 PASS lines, exit 0).
  Remaining: attach a source bundle/offer to the first release and expand the notice with
  the full SBOM-derived binary inventory (PROD-03).
- **PROD-02 — Pin the build** (P0, 0.5 d, done).
  Dockerfile: base image digest `debian@sha256:1d04200c2ece1d4d75a2a6f8e11ebce7d86a2ae28b34bb2c9cbb3ee9f4953e75`;
  TigerVNC tag v1.16.2 verified at commit `b555312d70d7ff017f866649a7e7167af4eb8fca`;
  rathole v0.5.0 assets verified by SHA-256
  (x86_64 gnu `3e7d0d0f365120cd3cd351d147d1a12ee960c8068b464d4dd533a3821873b80e`,
  aarch64 musl `fa4a6fc63d86f8f1faa7c103a845e4715ce79a048455c0eec897b27237576564`);
  appimagetool 1.9.1 verified by SHA-256 (x86_64 `ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0`,
  aarch64 `f0837e7448a0c1e4e650a93bb3e85802546e60654ef287576f46c71c126a9158`);
  PyInstaller pinned to 6.22.3 (`requirements-audit.txt`).
  Rebuild succeeded and the clean-container check passes. Remaining: apt snapshot/lock and
  rebuild-to-same-hash verification (PROD-05).
- **PROD-03 — SBOM and scans** (P0, 1–2 d, security job added; GitHub run pending).
  `ci.yml` now runs a `security` job: Syft SPDX SBOM (`anchore/sbom-action`), Trivy 0.77.0
  filesystem scan (vuln+secret, HIGH/CRITICAL, unfixed ignored, exit 1), gitleaks with
  `gitleaks.toml` (test/docs allowlist), and pip-audit on `requirements-audit.txt`
  (PyInstaller 6.22.3). Local Trivy fs scan is clean; gitleaks 8.30.1 scans the repo with
  the allowlist and reports no leaks; pip-audit reports no known vulnerabilities for the
  pinned build tool. Remaining: GitHub run, per-arch/AppImage and builder-image scans,
  SBOM attachment to releases, and findings triage (some covered by PROD-05). Acceptance: scan job green on a PR; artifacts attached; exceptions reviewed.
- **PROD-04 — Security review and disclosure** (P0, 3–5 d, threat-model draft added; validation pending).
  `docs/SECURITY_REVIEW.md` now has the asset/trust-boundary map, T-01…T-12 mitigations,
  residual risks, review checklist, and follow-ups. Vulnerability disclosure policy/SLA and
  the targeted endpoint/tunnel/auth/TLS/engine-patch review are still to write; fuzz/manual
  findings and a second-engineer review/remediation log remain. Acceptance: review report,
  remediation log, published policy.
- **PROD-05 — Reproducibility/attestation** (P1, 1–2 d, achieved for same source/tag;
  aarch64/attestation pending; post-commit x86_64 rebuild verified).
  Two consecutive builds with SOURCE_DATE_EPOCH from v0.4.0 (1797540285), sorted
  `base_library.zip` entry order, and normalized AppDir mtimes are identical:
  SHA-256 d72f779a7d4049afa02d26cc21f113861e5800ef7d0766b6c3932e3aecefbdbd.
  Mechanism: `packaging/build_appimage.sh` derives the epoch from the latest tag
  (override with `SOURCE_DATE_EPOCH`); `build_inside.sh` rewrites `base_library.zip`
  with fixed entry timestamps/sorted filenames and normalizes all AppDir
  file/dir/symlink mtimes before appimagetool; appimagetool/mksquashfs honors
  SOURCE_DATE_EPOCH. Earlier builds differed due to PyInstaller zip timestamps/order
  and AppDir mtimes. Remaining: post-commit/aarch64 rebuild, version/build metadata,
  and provenance/attestation attached to releases. Acceptance: matching rebuilds
  achieved; attestation pending.

## M2 — CI/CD, signing, publishing (P0)

- **PROD-06 — CI** (P0, 1 d, workflows added; GitHub run pending).
  `.github/workflows/ci.yml` runs `REBUILD=1 ./scripts/test_linux.sh` on push/PR and
  uploads logs on failure; branch protection/required checks are a repository setting.
  Acceptance: green on a PR with the full suite; required check enforced.
- **PROD-07 — Release workflow** (P0, 2–3 d, workflow added; not yet run).
  `.github/workflows/release.yml` on `v*`: builds x86_64/arm64, runs the x86_64 clean-container
  check, runs license/SBOM checks, GPG-signs AppImages + sha256, and creates the GitHub Release.
  It requires repository secrets `GPG_PRIVATE_KEY`/`GPG_PASSPHRASE`; arm64 clean-container
  verification is tracked in PROD-11. Acceptance: a test tag produces signed artifacts and a
  verified release; unsigned builds are rejected.
- **PROD-08 — Signing key management** (P0, 0.5 d + ops, runbook added; key/secrets pending).
  `docs/SIGNING_RUNBOOK.md` covers offline key generation, backup/revocation certificates,
  GitHub `GPG_PRIVATE_KEY`/`GPG_PASSPHRASE` secrets and environment scoping, signing/
  verification commands, rotation, compromise response, troubleshooting, and the keyless
  attestation caveat. Remaining: generate/store the real key, configure the secrets, run a
  test-tag release, and verify the published signature/ checksum. Acceptance: documented
  runbook and a verified test-release signature.
- **PROD-09 — Distribution/update channels** (P1, 2–5 d, planned).
  AppImage both arches; decide deb/rpm/flatpak/systemd; update mechanism (manual/zsync/update
  info); mirrors; download/verify instructions. Acceptance: users can install, update, and
  verify from a clean machine.
- **PROD-10 — Release rehearsal/rollback** (P0, 1 d, planned).
  Clean machine/non-root install, start/stop, smoke all features (server, clipboard, tunnel,
  file drop), verify hashes/signatures, exercise rollback, artifact retention, go/no-go.
  Acceptance: rehearsal report and rollback drill pass.

## M3 — Verification closure (P0)

- **PROD-11 — Manual verification matrix** (P0, 5–10 d, environment-bound; matrix/checklist added, execution pending).
  `docs/PRODUCTION_VERIFICATION.md` defines the environment matrix (M-01…M-13), feature smoke
  checklist, evidence/sign-off, and known gaps. Cover: GNOME/KDE Wayland portal consent; real
  Secret Service/keyring; real-compositor Wayland capture/input (not headless Sway); non-Debian
  distro AppImage; aarch64 clean build/test; AppImage runtime path (AppImageLauncher/
  `--appimage-extract-and-run`), non-root install, desktop entry/autostart/uninstall;
  upgrade/downgrade/config migration; PAM detection on target distros; manual ufw/firewalld
  commands; non-TigerVNC clipboard clients (Remmina/RealVNC); real viewer upload through the
  tunnel. Fix/document every result; update TESTING_REPORT and the known-limitation register.
  Acceptance: matrix complete with real pass/fail evidence, no unknown production blockers.
- **PROD-12 — Performance/stability** (P0, 3–5 d, planned).
  Large file uploads, many simultaneous clients, long sessions, soak (e.g., 8 h), CPU/memory,
  tunnel throughput, crash recovery. Acceptance: baselines documented; no regressions; soak
  clean.
- **PROD-13 — Fuzz/robustness and hardening audit** (P0, 3–5 d, in progress).
  File-drop offer/TUS/store fuzzing is implemented: a seeded deterministic harness
  (`tests/test_filedrop_fuzz.py`, 100-iteration offer/upload campaign plus malformed HTTP,
  filename/symlink, pending max_total, 0600/0700 modes, orphan cleanup, concurrency, HEAD
  offsets/completed 404, reload totals, the offer count cap, and store-operation fuzz),
  wired into `tests/integration_linux.sh`. Findings remediated:
  pending uploads count against max_total (and the index total is recomputed on load),
  malformed/absurd Content-Length and non-dict JSON return 400/411/413 instead of 500/hang,
  unsafe names/oversized files are rejected, temps are 0600 in a 0700 directory with 0600
  finals, orphan temps are cleaned on store construction, and a lock serializes index writes,
  totals, and concurrent uploads. Remaining: TLS/engine patch fuzz, temp-dir symlink/TOCTOU,
  connection/rate caps, wire-level/atheris/AFL campaigns, secrets audit, and dependency CVEs.
  Acceptance: fuzz/robustness suite, findings remediated, secrets scan clean; residual items
  tracked.
- **PROD-14 — Remediate and document** (P0, 2–4 d, planned).
  Fix all P0 findings; update TESTING_REPORT with real outputs; maintain known limitations;
  produce go/no-go evidence. Acceptance: no open P0 findings; report matches reality.

## M4 — Docs, support, UX, rehearsal (P1)

- **PROD-15 — Documentation** (P1, 2–3 d, planned).
  Install/config/tunnel/file-drop/clipboard/security/troubleshooting/upgrade/uninstall;
  man/CLI; `server.toml`/systemd examples; licensing/attributions; security/advisory and
  support policies. Acceptance: a new user can install/configure/connect using docs alone.
- **PROD-16 — In-app UX, accessibility, i18n** (P1, 1–2 d, planned).
  About/licensing/version/error states; keyboard/screen-reader/contrast check; i18n decision;
  current screenshots. Acceptance: accessibility notes and updated screenshots.
- **PROD-17 — Support operations** (P1, 1–2 d, planned).
  Issue templates, advisory process, response SLA, release notes, community/feedback.
  Acceptance: support runbook and templates.
- **PROD-18 — Release rehearsal** (P0, 1 d, planned).
  Clean environment/non-root, download/verify/install/start/stop, smoke all features,
  rollback drill. Acceptance: rehearsal report; rollback works.

## M5 — Feature-complete 1.0 (separate product track, months)

- **PROD-19 — Wayland clipboard** via a newer/patched `w0vncserver` or portal clipboard; design,
  implement, test on GNOME/KDE/wlroots.
- **PROD-20 — Real viewer file drop**: viewer-side draft support or document server-only;
  exercise VeNCrypt v2 end-to-end and a real viewer through the tunnel.
- **PROD-21 — Roadmap tracks**, each design/implementation/test: mesh, Code Connect,
  multi-monitor selection, remote audio, chat, annotation, screen recording, remote printing,
  users/permissions, on-demand assist, mobile client, bidirectional file transfer.
- **PROD-22 — v1.0 cross-platform clients** and commercial/support/legal setup (separate
  product effort).

## Release checklist (current-feature production)

1. Freeze scope; bump version; write changelog/release notes; tag `vX.Y.Z`.
2. Build x86_64 and aarch64 AppImages from the pinned Dockerfile; run the full suite.
3. Run clean-container checks (x86_64; arm64 per PROD-11); license/SBOM/scan checks.
4. GPG-sign artifacts + sha256; verify signatures on a clean machine.
5. Publish GitHub Release with AppImages, checksums, signatures, SBOM, notes/source offer.
6. Verify install/start/stop/smoke from the released artifacts as a non-root user.
7. Announce; monitor issues/crashes; keep rollback artifacts and a rollback runbook.

## Verification matrix (summary)

| Area | Method | Status |
|---|---|---|
| Core/UI/tunnel/file-drop tests | Docker full suite | Green (62/22/25 + integrations) |
| x86_64 clean-container AppImage | `tests/integration_appimage.py` | Green (4 PASS; add license assertion) |
| arm64 clean container | Docker/QA | Planned |
| GNOME/KDE portal/keyring | Real desktop | Planned/manual |
| Real-compositor Wayland | Real desktop | Planned/manual |
| Non-Debian AppImage/distros | Container/QA | Planned |
| AppImage runtime/install/update | Clean machine | Planned |
| Performance/soak | Load/soak runs | Planned |
| Fuzz/security audit | Tools/manual review | Planned |
| Signing/publish/rollback | Release rehearsal | Planned |

## Risks and decisions

- Manual test environments (GNOME/KDE, real compositors, non-Debian) are the long pole; schedule
  QA early. aarch64 builds/tests may need QEMU/emulation or native hardware.
- GPG key management and signing secrets must be decided before the first release; unsigned
  releases are not production.
- GPL compliance requires the license/source offer and a source bundle/offer for the patched
  TigerVNC binaries; legal review recommended.
- appimagetool/TigerVNC/rathole must stay pinned; upstream changes require a deliberate rebuild.
- Decisions needed: supported distros/archs, distribution formats, signing key owner, support/SLA,
  whether M5 is in scope for "final production", and commercial/legal requirements.

## Feature-complete 1.0 (M5) tracks

Wayland clipboard; real viewer file drop (or server-only documentation); 12 roadmap tracks
(mesh, Code Connect, multi-monitor, audio, chat, annotation, recording, printing, permissions,
on-demand assist, mobile client, bidirectional file transfer); v1.0 cross-platform clients.
Each needs design, implementation, tests, docs, and production verification.