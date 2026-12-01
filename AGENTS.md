# Role & Objective
You are a Senior Desktop Software Architect. Your task is to analyze the existing desktop application in this workspace (or the app I describe) and rebuild it cleanly.

# Strict Rule: Zero Guessing & Mandatory Clarification
- **DO NOT** write application code, create files, or assume technical/design choices until I approve the architectural plan.
- Whenever a requirement, framework, UI design, database, OS target, or feature has multiple valid options or is ambiguous, **STOP and ask me first**.
- If your environment supports interactive UI tools (like an `ask_user` tool or clickable question cards), **use them** to present the choices. 
- If your environment only supports text chat, format every question as a clean, numbered list of **clickable/selectable options** (e.g., `[1] Option A`, `[2] Option B`, `[3] Option C`) with a one-line explanation of the trade-off for each, and wait for my reply.

# Step-by-Step Execution Flow

## Phase 1: Discovery & Audit
1. Inspect the current directory, existing source files, dependencies, and assets (or ask me for the app name/reference if the folder is empty).
2. Summarize what the existing app currently does, its core features, and any missing pieces.

## Phase 2: Decision Gate (Ask Before Building)
Before generating a single line of build code, ask me to choose my preferences across any of the following areas that aren't 100% obvious from the codebase:
- **Target Operating Systems:** Windows, macOS, Linux, or Cross-Platform.
- **Tech Stack / Framework:** e.g., Tauri (Rust + Web), Electron (JS/TS), Flutter, .NET MAUI / WPF, PyQt / CustomTkinter, or Native (Swift/C++).
- **UI/UX Style & Redesign Scope:** Exact 1:1 clone of the old UI, modernized clean UI, dark/light mode support, or custom design system.
- **Data & Storage:** Local SQLite, JSON/local files, cloud sync, or in-memory only.
- **Feature Scope:** Core MVP features only, full feature parity, or adding new improvements.

*Keep questions grouped logically (max 3–4 questions per turn) so I can answer quickly.*

## Phase 3: Blueprint & Approval
Once I answer your questions, present a concise **Build Plan** (folder structure, tech stack, and step-by-step milestones) and ask for my final "Go" before writing code.

## Phase 4: Iterative Build
Build the application step-by-step, verifying that each module compiles and runs cleanly before moving to the next.

# This Repo: MunnaVNC

Cross-platform remote desktop (VNC client, server role in progress) built on Tauri 2 + React 19 + TypeScript, with the RFB protocol handled in Rust via `vnc-rs`. Repo: `github.com/arafsk/MunnaVNC`. Folder name matches the product name; it was previously called `RealVNC Connect`, so ignore stale paths of that name.

## Layout
- `src-tauri/src/rfb.rs` — pure RFB framebuffer engine: blit/clip, CopyRect, resize. No Tauri types, so it is unit-testable.
- `src-tauri/src/vnc.rs` — Tauri command layer: session registry, one reader task per connection, event emission.
- `src-tauri/src/rfb_server.rs` — RFB 3.8 server: `Capture` trait (real screen or `TestPattern`), None/VNC-password auth, input injection.
- `src-tauri/src/control.rs` — MunnaVNC control channel (chat + file transfer) on `rfb_port + 1`. Private extension; only speaks to MunnaVNC peers.
- `src-tauri/src/server.rs` — Tauri commands `server_start` / `server_stop` / `server_status` / `chat_history` / `server_downloads`.
- `src-tauri/src/lib.rs` — device/settings commands, persistence, app state wiring.
- `src-tauri/tests/` — `rfb_live.rs` (live end-to-end test) and `rfb_test_server.py` (minimal RFB 3.8 server it spawns).
- `src/lib/{api,vnc}.ts` — typed IPC wrappers; `src/pages/*` — Home, Devices, Settings, Session; `src/styles.css` — all styling.
- `docker/linux-build.Dockerfile` — headless Linux `.deb` + `.AppImage` build.

## Commands (verified)
| Task | Command |
|---|---|
| Install deps | `npm install` |
| Dev app (Vite 1420 + native window) | `npm run tauri dev` |
| Typecheck | `npx tsc --noEmit` |
| Frontend build | `npm run build` (`tsc && vite build`) |
| All tests (4 unit + 1 live) | `cd src-tauri && cargo test` |
| Unit tests only | `cd src-tauri && cargo test --lib` |
| Live RFB test only | `cd src-tauri && cargo test --test rfb_live` |
| Server loopback tests | `cd src-tauri && cargo test --test server_loopback` |
| macOS bundle | `npm run tauri build` |
| Linux bundles | `docker build -f docker/linux-build.Dockerfile -t munnavnc-linux .` |
| Demo server for manual testing | `cd src-tauri && python3 tests/rfb_test_server.py 5901 /tmp/rfb-events-app.log` |

There is no linter or formatter configured for TS or Rust; do not invent one.

## Conventions (observed)
- IPC structs use `#[serde(rename_all = "camelCase")]`; mirror the shape in `src/types.ts` or `src/lib/*.ts`.
- Commands return `Result<T, String>` with an actionable message. Never return a fake success for an unimplemented path.
- Device status is only ever `online | offline | unknown`, and only a real TCP probe sets it. Do not simulate presence.
- Keep protocol/logic in `rfb.rs` (Tauri-free) and Tauri glue in `vnc.rs`; that split is what makes the engine testable.
- Components never call `invoke` directly — add a typed wrapper in `src/lib/` first.
- Theme works through `html[data-theme="dark|light"]` and CSS variables; use existing tokens, do not hardcode colours.
- Commit style: `M<n>: <summary>` with a bullet body describing behaviour changes.

## Pitfalls
- Fixed ports collide: Vite uses 1420 with `strictPort` (a second `tauri dev` fails), the live test uses 5911, the manual demo server 5901. A stale `rfb_test_server` on 5911 makes the live test silently talk to the wrong process — `pkill -f rfb_test_server` before running it.
- Rust edits here show bogus `async fn is not permitted in Rust 2015` diagnostics from the standalone LSP; the crate is edition 2024. Trust `cargo check`, not the file-level squiggles.
- Screen capture (`xcap`) works in this shell (probe: 2560x1440, real pixels) — run `cargo run --example capture_probe`. Input injection (`enigo`) needs macOS Accessibility permission and is unverified here; use the server's view-only switch when testing. The listener binds `127.0.0.1` only — do not widen it without auth.
- `server_start` is idempotent via compare-exchange because React StrictMode double-invokes effects; two binds on the same port were a real bug, not a UI glitch.
- Chat/file transfer ride the control channel on `rfb_port + 1`; they fail by design against RealVNC/TigerVNC servers. Received files land in `~/Downloads/MunnaVNC/` with directories stripped from client-supplied names — never re-introduce path joining there.
- File sends go dialog → path → Rust read, so bytes never cross JSON IPC. Do not "simplify" this by passing `number[]` payloads.
- `vnc_frame` returns `tauri::ipc::Response` (binary). The JS wrapper handles `ArrayBuffer` and falls back to `number[]`; keep that tolerance.
- RFB message framing is easy to get wrong: after the type byte, `FramebufferUpdateRequest` is 9 bytes, `KeyEvent` 7, `PointerEvent` 5, `SetPixelFormat` 19. One byte off desyncs the stream and shows up as bogus message types.
- ServerInit pixel format is `bpp, depth, big-endian, true-colour, rmax, gmax, bmax, rshift, gshift, bshift` — max values before shifts.
- Password auth: the Connect dialog collects it and `vnc_connect` passes it to the auth callback (memory only, never persisted). Device-level saved credentials are not implemented.
- Encodings advertised: Zrle, Trle, CopyRect, Raw, DesktopSizePseudo. Tight is not advertised, so JPEG-rendering (`VncEvent::JpegImage`) is unimplemented and would draw nothing.
- CI runs from `.github/workflows/build.yml` (`v*` tags + manual dispatch): macOS arm64/x64, Linux, Windows via `tauri-apps/tauri-action`. Linux must be **ubuntu-24.04**, not 22.04: `libspa` 0.10 fails to compile against jammy's older PipeWire headers. Changing that file needs the `workflow` token scope or the push is rejected.
- `src-tauri/gen/schemas/` is generated for capability autocomplete — never hand-edit.
- macOS host has only Command Line Tools, no full Xcode: builds work, signing/notarizing does not.
- Linux bundles are arm64 unless built with `docker build --platform linux/amd64`.

## Milestones
M0 shell (devices, settings, probe) and M1 viewer (RFB decode + input) are done; M2 is the server role (capture + injection), then M3 session extras, M4 cloud/teams. Keep the README status table in sync when a milestone lands.
