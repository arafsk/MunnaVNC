# Practical Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Add LAN/localhost bind control, firewall diagnostics, brute-force blacklist limits, audit log, and headless CLI flags to MunnaVNC.

**Architecture:** `ConfigStore` gains `listen_mode`; `ServerEngine.build_command()` emits `-interface 127.0.0.1` in localhost mode and blacklist flags for both backends. New `app/firewall.py` and `app/audit.py` are pure, unit-testable helpers. `MainWindow` adds Network listen switch + firewall card and Logs audit viewer. `app/main.py` gains `--headless`, `--port`, `--listen`.

**Tech Stack:** Python 3, GTK3, TigerVNC `x0vncserver`/`w0vncserver`, Docker tests.

**Spec:** `docs/superpowers/specs/2026-12-18-hardening-design.md`

## Global Constraints

- All subprocesses use `clean_subprocess_env()`; no passwords in logs/audit.
- Default behavior remains zero-config LAN access on port 5900.
- No privileged/polkit auto-open; firewall commands are copyable only.
- Keep all existing X11/Wayland/PAM/TLS tests green.
- Do not commit `dist/` or `analysis/`.

## Review Focus

- Localhost mode must actually bind `127.0.0.1` on both engines and not break address display.
- Audit log must be 0600 and never contain password values.
- Firewall detection must not hang or require root; missing tools return "none/unknown" cleanly.
- Headless mode must stop the server cleanly on SIGINT/SIGTERM and return nonzero on start failure.
- PAM auth mode + blacklist flags must remain valid on both engines.

## Tasks

### Task 1: Config + audit module

**Files:** Modify `app/config.py`; create `app/audit.py`; tests `tests/test_core.py`.

- [x] Add `listen_mode: "lan"` to `DEFAULTS` and `self.audit_file = self.dir / "audit.log"`.
- [x] Create `app/audit.py` with `audit_file(directory)`, `record(directory, event, detail="")`, `tail(directory, limit=200)`, `clear(directory)`; append timestamped lines, chmod 0600, no secrets.
- [x] Unit tests for audit append/tail/clear/permissions and ConfigStore listen_mode default.

### Task 2: Engine hardening flags + listen mode

**Files:** Modify `app/engine.py`; tests `tests/test_core.py`, `tests/integration_engine.py` if needed.

- [x] `ServerEngine.build_command()`: add `-interface 127.0.0.1` when `listen_mode == "localhost"`; always append `-BlacklistThreshold 5 -BlacklistTimeout 30` for both backends.
- [x] `ServerEngine.start()`: port availability/free-port checks use `host="127.0.0.1"` in localhost mode; audit records server start/stop/error (no secrets).
- [x] `network.find_free_port` accepts `host`.
- [x] Unit tests: X11/Wayland commands in lan/localhost modes include/exclude flags; blacklist flags present; port helper host parameter.

### Task 3: Firewall module

**Files:** Create `app/firewall.py`; tests `tests/test_core.py`.

- [x] `FirewallInfo` dataclass and `detect_firewall(port, listen_mode="lan")` using `shutil.which` + subprocess with `clean_subprocess_env()` and short timeout.
- [x] Detect active/inactive/unknown ufw and firewalld, return copyable allow command (`sudo ufw allow <port>/tcp` or `sudo firewall-cmd --permanent --add-port=<port>/tcp && sudo firewall-cmd --reload`), otherwise guidance for localhost/no active firewall/nftables.
- [x] Unit tests with mocked tools/subprocess for ufw active, ufw permission error, firewalld running, none installed, localhost mode.

### Task 4: UI hardening controls + audit viewer

**Files:** Modify `app/ui/app_window.py`; tests `tests/test_ui_smoke.py`.

- [x] Network page: Access scope card with `listen_switch`; toggling updates config, audit logs, restarts engine if running, updates address display (`127.0.0.1` in localhost mode) and firewall info.
- [x] Network page: Firewall card with status label, Check Firewall button, Copy Firewall Command button.
- [x] Logs page: Audit log card with TextView/label, Refresh/Clear/Copy buttons; refresh with logs page.
- [x] Authentication page note about 5-failure/30s blacklist.
- [x] `refresh()` addresses respect listen_mode; logs path shows audit path; diagnostics maybe includes listen_mode.
- [x] UI smoke tests still pass; add test for listen toggle config update (mock engine/config) if straightforward.

### Task 5: Headless/service CLI

**Files:** Modify `app/main.py`; tests `tests/test_core.py`; maybe `tests/integration_linux.sh`.

- [x] Add `--headless`, `--port` (1024–65535), `--listen {lan,localhost}`.
- [x] Apply CLI overrides to config (persist + audit), run `ServerEngine` without GTK, print listening summary (no password), handle SIGINT/SIGTERM to stop engine.
- [x] Unit tests: `parse_args`; applying overrides/audit; headless returns 1 on unsupported session/start failure using fake engine.
- [x] Linux integration: run `python3 -m app --headless --port 5914` under Xvfb, verify listener + audit log, stop with SIGTERM.

### Task 6: Docs, version, tests, AppImages, release

**Files:** Update `README.md`, `docs/*.md`, `AGENTS.md`, `__version__ = "0.3.0"`, `docs/TESTING_REPORT.md`.

- [x] Update feature registry? Firewall/listen/headless/audit are hardening active features; `features.py` add active entries or update descriptions; keep Coming Soon future items consistent.
- [x] Run core tests, full Linux suite, AppImage clean-container tests; rebuild aarch64/x86_64 AppImages; update TESTING_REPORT; commit/push; optionally upload v0.3.0 release.
