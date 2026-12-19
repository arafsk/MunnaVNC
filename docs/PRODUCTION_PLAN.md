# Production Plan — FreeVNC Server

Status: full plan v2 (2026-12-19). Scope: make the current feature set a supported, tested,
signed, distributable production release; feature-complete 1.0 is tracked separately in M5.

Definition of production (current feature set): Linux X11/Wayland VNC server with master
password/TLS, PAM `$USER` auth, X11 clipboard, self-hosted rathole tunnel, and draft-based
one-way file drop, shipped as signed AppImages for x86_64 and aarch64, with CI, clean-container
E2E, license/SBOM/compliance, documentation, support processes, a rehearsed release/rollback,
and known limitations stated explicitly. Supported platforms are Linux x86_64/aarch64 glibc
distros (Ubuntu/Debian/Fedora/Arch family) via AppImage; Alpine/musl, login-screen capture,
and macOS Screen Sharing are out of scope. Distribution format for the first release: AppImages
both arches; deb/rpm/flatpak and auto-update are later P1 work.

Current state (2026-12-19):
- Automated/evidence: full Linux suite green (62 core / 22 tunnel / 25 UI + integrations,
  `SUITE_EXIT=0`); 37 file-drop/fuzz tests (25 unit + 12 fuzz); final x86_64 build
  `BUILD_EXIT=0` (54,422,008 B; sha `a3cc6b82881a8f92aeaecab5eb7c19ca9aa91ca110ece1c418a6353497f76029`),
  clean-container 5/5 PASS, x86_64 clean-container permission fix, and gitleaks clean; CI
  v0.4.0-test.2 failed on x86_64 build (`vncpasswd` not found) with publish skipped; the final
  workflow now forces `REBUILD=1` for both arches. aarch64 build `BUILD_EXIT=0`
  (52,992,520 B; sha `771a4c6a…`); fixed aarch64 clean-container run in progress (buildx/binfmt,
  absolute AppImage path, in-container license check). SBOM/security job, threat model, and
  CI/release workflows are added,
  but their GitHub runs are pending.
- Packaging/build: x86_64 AppImage is in `dist/`. The aarch64 build now succeeds:
  `BUILD_EXIT=0`, `dist/FreeVNC-Server-aarch64.AppImage` 52,992,520 bytes, SHA-256
  `771a4c6ad3143c76ff1e203e953ecaa0b97fd3ebf408b1b298820a0b09964d12`, AppImage ELF ARM
  aarch64 static-pie (Machine AArch64). The `build_inside.sh` fix (dpkg arch + appimagetool
  1.9.1 source/CMake build + `build/src/appimagetool` path) and the Dockerfile additions
  (`libgpgme-dev libgcrypt-dev libcurl4-openssl-dev squashfs-tools`) are in place. Local
  ephemeral signing test PASS for aarch64/x86_64 (Good signature/checksum; test-only key).
  Remaining: aarch64 clean-container/CI check (fixed test/absolute path in progress; local/CI evidence pending), final candidate tag, CI publish verification (needs repo GPG secrets or a keyless decision), real key/secrets, full suite/manual/docs/release.
- Release/test: `v0.4.0-test.1` was pushed and triggered the release workflow, but the aarch64
  build fails; the CI run result is unverified from this environment (`gh` not authenticated,
  no browser login, unauthenticated API rate-limited 403). The publish job needs
  `GPG_PRIVATE_KEY`/`GPG_PASSPHRASE`. A local ephemeral signing-test key/script is prepared
  (test-only, not the release key); the real key/secrets are pending.
- Manual/verification: matrix/checklist exist; GNOME/KDE/portal/keyring, non-Debian, aarch64,
  AppImage runtime/non-root/upgrades, soak/performance, TLS/engine patch fuzz, connection/rate
  caps, temp-dir TOCTOU, wire-level campaigns, secrets audit, and dependency CVEs remain open.
  M5 is a separate product track.
- Next: N1–N7 below.

## Decisions (recommended; owner approval where marked)

| Topic | Recommended | Status |
|---|---|---|
| Supported platforms | Linux x86_64/aarch64 glibc distros via AppImage; Alpine/musl, login-screen capture, macOS Screen Sharing out | Recommended |
| Distribution formats | AppImages both arches first; deb/rpm/flatpak/auto-update later P1 | Recommended |
| Signing | Dedicated offline ed25519 release key; GPG secrets in a protected GitHub environment; keyless attestation supplement only; key owner project owner; rotation/revocation per runbook | Key/secrets pending; owner action |
| Support/SLA | Best-effort/community for current-feature release; security-only; no commercial support unless decided; response TBD | Recommended |
| M5 | Feature-complete 1.0 separate; not required for current-feature production | Decided (separate track) |
| Version/SemVer | v0.4.0 current; v0.4.0-test.N test tags; production vX.Y.Z; changelog | Recommended |
| Rollback/EOL | Keep prior artifacts; rollback by replacing AppImage/config migration; support window TBD | Recommended |
| Distribution/update | AppImage manual/zsync; mirrors/download/verify instructions; no auto-updater for first release | Recommended |

## Next actions (ordered; P0 first)

| # | Action | Priority | Owner | Estimate | Dependencies | Acceptance / evidence |
|---|---|---|---|---|---|---|
| N1 (done) | aarch64 appimagetool execution fixed: appimagetool 1.9.1 source/CMake dynamic build (`build/src/appimagetool`), `squashfs-tools`/dev packages in the Dockerfile; rebuild; verify artifact/arch/sha | P0 | Engineer | 0.5–1 d | Dockerfile/build_inside apt packages; appimagetool 1.9.1 source pin | `BUILD_EXIT=0`; `dist/FreeVNC-Server-aarch64.AppImage` 52,992,520 bytes + `.sha256` `771a4c6a…`; `file`/`readelf` AArch64; local signing test PASS; clean-container/CI check pending in N2/PROD-11 |
| N2 | Commit/push N1; create `v0.4.0-test.2`; run release workflow; verify run conclusion/published assets/signatures from a clean machine | P0 | Engineer/release | 0.5 d | N1; repo GPG secrets or keyless decision | Workflow conclusion success; `.asc`/`.sha256`/release assets; `gpg --verify` + `sha256sum -c`; if auth/secrets unavailable, report unverified, not success |
| N3 | Configure real GPG key/secrets (offline/secure host; protected GitHub environment) or decide keyless attestation; run test-tag publish; verify signature/checksum | P0 | Owner/release | 0.5 d + ops | N2; signing runbook | Repo secrets/environment; test-tag release; verified signature; no unsigned release |
| N4 | Run full suite/clean checks/scans on the final commit; update testing report/ledger | P0 | Engineer | 1 d | N1/N2 | `SUITE_EXIT=0`; clean checks; scans; report matches reality |
| N5 | Manual matrix/performance/fuzz/remediation (PROD-11/12/13/14) | P0/P1 | QA/engineer | 12–20 d | Real desktops/QA access (owner/blocked); build fix | Matrix/evidence/remediation/known limitations; no open P0 findings |
| N6 | Docs/support/UX/rehearsal/rollback (PROD-15–18) | P1/P0 | Engineer/support | 4–7 d | Final build/release | Docs/support runbook/templates; rehearsal/rollback pass |
| N7 | Release: version/changelog/tag, build/check both arches, sign/publish, verify clean machine, announce/monitor | P0 | Owner/release | 1 d | N1–N6 | Signed release verified; rollback artifacts; known limitations |

## Milestones

| ID | Milestone | Scope | Rough effort | Status |
|---|---|---|---|---|
| M0 | Production plan & scope | This full plan v2; support matrix; decisions; next actions | 0.5 d | Done (full plan; decisions recorded; owner approval where marked) |
| M1 | Compliance, supply chain, reproducible builds | Licenses/source offer, pinning, SBOM, scans, security review, aarch64 build/attestation | 3–5 d | In progress (aarch64 build passed; clean-container/CI/publish pending) |
| M2 | CI/CD, signing, publishing | PR tests, build matrix, clean E2E, sign/publish, rollback | 3–5 d | In progress (workflows added; v0.4.0-test.1 build blocker resolved; v0.4.0-test.2/CI publish unverified; key/secrets pending) |
| M3 | Verification closure | Manual matrix, performance, fuzz/security audit, fixes | 12–20 d | In progress (fuzz/robustness added; manual matrix/performance/remediation pending) |
| M4 | Docs, support, UX, release rehearsal | Docs, in-app/accessibility/i18n, support ops, rehearsal | 4–7 d | Planned |
| M5 | Feature-complete 1.0 | Wayland clipboard, viewer file drop, 12 roadmap tracks, v1.0 clients | Months (separate product track) | Planned (separate; not required for current-feature production) |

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
  x86_64 rebuild/repro verified (`d72f779a…`); aarch64 build now passes (`BUILD_EXIT=0`; artifact 52,992,520 bytes; sha `771a4c6a…`; AppImage AArch64); local signing test PASS. Remaining: aarch64 clean-container/CI check, apt snapshot/lock, rebuild-to-same-hash, attestation (PROD-05).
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
  and AppDir mtimes. x86_64 matching rebuilds achieved (`d72f779a…`); aarch64 build passes (`BUILD_EXIT=0`; artifact/sha/AppImage AArch64); local signing test PASS. Remaining: aarch64 clean-container/CI check, version/build metadata, provenance/attestation attached to releases. Acceptance: x86_64 matching rebuilds achieved; aarch64 build passed; clean-container/CI/attestation pending.

## M2 — CI/CD, signing, publishing (P0)

- **PROD-06 — CI** (P0, 1 d, workflows added; GitHub run pending).
  `.github/workflows/ci.yml` runs `REBUILD=1 ./scripts/test_linux.sh` on push/PR and
  uploads logs on failure; branch protection/required checks are a repository setting.
  Acceptance: green on a PR with the full suite; required check enforced.
- **PROD-07 — Release workflow** (P0, 2–3 d, workflow added; not yet run).
  `.github/workflows/release.yml` on `v*`: builds x86_64/arm64, runs the x86_64 clean-container check, runs license/SBOM checks, GPG-signs AppImages + sha256, and creates the GitHub Release. It requires repository secrets `GPG_PRIVATE_KEY`/`GPG_PASSPHRASE`; arm64 clean-container verification is tracked in PROD-11. `v0.4.0-test.1` was pushed and triggered the workflow, but the aarch64 build fails (`BUILD_EXIT=126`); the CI run result is unverified here (no GitHub auth; API 403 rate limit), and the publish job needs the repo secrets. Acceptance: `v0.4.0-test.2` produces signed artifacts and a verified release; unsigned builds are rejected. If auth/secrets are unavailable, report the run/publish unverified rather than inferred success.
- **PROD-08 — Signing key management** (P0, 0.5 d + ops, runbook added; key/secrets pending).
  `docs/SIGNING_RUNBOOK.md` covers offline key generation, backup/revocation certificates,
  GitHub `GPG_PRIVATE_KEY`/`GPG_PASSPHRASE` secrets and environment scoping, signing/
  verification commands, rotation, compromise response, troubleshooting, and the keyless
  attestation caveat. A local ephemeral test key/script is prepared (`/tmp/freevnc-test-release`, test-only, public key + clean-keyring verification); it is not the release key. Remaining: generate/store the real key, configure the GitHub secrets/environment, run a test-tag release, and verify the published signature/checksum. Acceptance: documented runbook and a verified test-release signature; key/secrets owner action.
- **PROD-09 — Distribution/update channels** (P1, 2–5 d, planned).
  AppImage both arches; decide deb/rpm/flatpak/systemd; update mechanism (manual/zsync/update
  info); mirrors; download/verify instructions. Acceptance: users can install, update, and
  verify from a clean machine.
- **PROD-10 — Release rehearsal/rollback** (P0, 1 d, planned).
  Clean machine/non-root install, start/stop, smoke all features (server, clipboard, tunnel,
  file drop), verify hashes/signatures, exercise rollback, artifact retention, go/no-go.
  Acceptance: rehearsal report and rollback drill pass.

## M3 — Verification closure (P0)

- **PROD-11 — Manual verification matrix** (P0, 5–10 d, environment-bound; matrix/checklist added, aarch64 build passed; clean-container check parameterized and added to the release workflow; local/CI execution pending).
  `docs/PRODUCTION_VERIFICATION.md` defines the environment matrix (M-01…M-13), feature smoke checklist, evidence/sign-off, and known gaps. aarch64 build now passes (`BUILD_EXIT=0`; artifact/sha/AppImage AArch64); the aarch64 clean-container check is parameterized (`APPIMAGE`/`CLEAN_IMAGE`/`CLEAN_PLATFORM`) and runs in the release workflow, with the local/CI clean-container run and CI publish verification pending (N2/PROD-11). Remaining coverage: GNOME/KDE Wayland portal consent; real Secret Service/keyring; real-compositor Wayland capture/input (not headless Sway); non-Debian distro AppImage; AppImage runtime path (AppImageLauncher/`--appimage-extract-and-run`), non-root install, desktop entry/autostart/uninstall; upgrade/downgrade/config migration; PAM detection on target distros; manual ufw/firewalld commands; non-TigerVNC clipboard clients (Remmina/RealVNC); real viewer upload through the tunnel. Fix/document every result; update TESTING_REPORT and the known-limitation register. Acceptance: matrix complete with real pass/fail evidence, no unknown production blockers.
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
  totals, and concurrent uploads. The seeded file-drop fuzz campaign and 37-test suite pass. Remaining: TLS/engine patch fuzz, temp-dir symlink/TOCTOU, connection/rate caps, wire-level/atheris/AFL campaigns, secrets audit, and dependency CVEs. Acceptance: fuzz/robustness suite, findings remediated, secrets scan clean; residual items tracked; aarch64 build passed (`BUILD_EXIT=0`; artifact/sha/AppImage AArch64) with clean-container/CI/attestation pending.
- **PROD-14 — Remediate and document** (P0, 2–4 d, planned).
  Fix all P0 findings (including N1 aarch64 build [done] and N2/N3 publish verification); update TESTING_REPORT with real outputs; maintain known limitations; produce go/no-go evidence. Acceptance: no open P0 findings; report matches reality; unverified items are labeled unverified, not inferred success.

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

1. Freeze scope; bump version; write changelog/release notes; tag `vX.Y.Z` (test tags `v0.4.0-test.N`).
2. N1 aarch64 build fix verified (`BUILD_EXIT=0`; artifact/sha/AppImage AArch64; local signing test PASS); build x86_64 and aarch64 AppImages from the pinned Dockerfile; run the full suite (PASS), the fixed aarch64 clean-container check, and `v0.4.0-test.2`/CI publish verification.
3. Run clean-container checks (x86_64; arm64 per PROD-11/N1); license/SBOM/scan checks.
4. GPG-sign artifacts + sha256; verify signatures on a clean machine. Local ephemeral-key signing is a test, not the published release.
5. Publish GitHub Release with AppImages, checksums, signatures, SBOM, notes/source offer; verify the workflow conclusion and published assets/signatures from a clean machine. If GitHub auth/secrets are unavailable, report unverified, not success.
6. Verify install/start/stop/smoke from the released artifacts as a non-root user.
7. Announce; monitor issues/crashes; keep rollback artifacts and a rollback runbook.

## Verification matrix (summary)

| Area | Method | Status |
|---|---|---|
| Core/UI/tunnel/file-drop tests | Docker full suite | Green (62/22/25 + integrations; 37 fuzz) |
| x86_64 build/clean-container/AppImage | `tests/integration_appimage.py` | Final build `BUILD_EXIT=0` (54,422,008 B; sha `a3cc6b82…`); clean-container 5/5 PASS after the inbox-permission fix; full suite `SUITE_EXIT=0`; gitleaks clean. CI v0.4.0-test.2 failed on the x86_64 build (`vncpasswd` not found) with publish skipped; final workflow forces `REBUILD=1`; CI re-run/publish pending |
| arm64 build/clean-container/CI | Docker/CI | Build passed: `BUILD_EXIT=0`; AppImage AArch64, sha `771a4c6a…`; local signing test PASS. Clean-container check parameterized (`APPIMAGE`/`CLEAN_PLATFORM`) and added to the release workflow; local fixed-test run in progress (buildx/binfmt + absolute AppImage path; final aarch64 clean-container evidence pending), CI/publish pending (N2/PROD-11) |
| GNOME/KDE portal/keyring | Real desktop | Planned/manual (unverified) |
| Real-compositor Wayland | Real desktop | Planned/manual (unverified) |
| Non-Debian AppImage/distros | Container/QA | Planned (unverified) |
| AppImage runtime/install/update | Clean machine | Planned (unverified) |
| Performance/soak | Load/soak runs | Planned (unverified) |
| Fuzz/security audit | Tools/manual review | File-drop fuzz 37 green; TLS/engine patch/wire-level/connection-rate/TOCTOU/secrets/dependency CVEs open |
| Signing/publish/rollback | Release rehearsal | Local ephemeral test prepared (test-only); CI publish unverified (auth/rate limit/secrets); rollback planned |

## Risks and decisions

- Manual test environments (GNOME/KDE, real compositors, non-Debian) are the long pole; schedule
  QA early. aarch64 builds/tests may need QEMU/emulation or native hardware.
- GPG key management and signing secrets must be decided before the first release; unsigned
  releases are not production.
- GPL compliance requires the license/source offer and a source bundle/offer for the patched
  TigerVNC binaries; legal review recommended.
- appimagetool/TigerVNC/rathole must stay pinned; upstream changes require a deliberate rebuild.
- Resolved: aarch64 appimagetool static-pie/qemu execution via source/CMake build + `squashfs-tools` (N1; artifact/sha/signing test PASS); aarch64 clean-container check parameterized/fixed (buildx/binfmt, absolute AppImage path) and added to the release workflow (local/CI run pending). Remaining risks: missing repo GPG secrets/keyless decision (N2/N3); manual real-desktop/QA access (N5); GPL source offer/source bundle; pinned builds/reproducibility.
- Decisions: see the Decisions table above; owner approval required for signing key/secrets, support/SLA, distribution formats, and any commercial/legal terms. M5 is a separate track and is not required for the current-feature production release.

## Feature-complete 1.0 (M5) tracks

Wayland clipboard; real viewer file drop (or server-only documentation); 12 roadmap tracks
(mesh, Code Connect, multi-monitor, audio, chat, annotation, recording, printing, permissions,
on-demand assist, mobile client, bidirectional file transfer); v1.0 cross-platform clients.
Each needs design, implementation, tests, docs, and production verification.