# Clipboard sync on X11 — design

**Date:** 2026-12-18
**Status:** approved (2026-12-18)
**Scope:** X11 only for this pass

## Intent

Make the clipboard behavior that already works on X11 visible, accurate, and
verifiable in MunnaVNC, instead of advertising it as Coming Soon. No engine or
protocol changes in this pass.

## Why

`x0vncserver` 1.16.2 syncs the X clipboard with RFB clients by default
(`-SendCutText`, `-AcceptCutText`, `-SetPrimary`, `-SendPrimary` are on; the
incoming limit is 256 KiB). Any client implementing the RFB clipboard
messages can paste into the remote desktop and copy back — TigerVNC Viewer,
Remmina, RealVNC, and similar. Copying text in the MunnaVNC UI uses the same X
clipboard, so it reaches the session too.

The current product surface is wrong about this: `clipboard_sync` is marked
`coming_soon` with "fine-grained direction and policy controls", README lists
clipboard sync under Coming Soon, and `docs/UI_SPEC.md` says the engine handles
clipboard basics while the UI controls remain Coming Soon.

Wayland is explicitly out of scope: the AppImage builds TigerVNC v1.16.2, and
`w0vncserver` 1.16.2 has no clipboard support at all. Clipboard support exists
only in newer `w0vncserver` builds (post-1.16.2, no later release tag), using
the Wayland data-control/portal clipboard. Enabling it would be an engine
upgrade and AppImage rebuild, not a UI change.

Verified 2026-12-18: `grep -ri clipboard` over the `unix/w0vncserver` tree of
the bundled source (git tag `v1.16.2`, commit b555312) finds zero matches —
no clipboard code ships in 1.16.2. Upstream issue #1994 ("w0vncserver: No
clipboard support") is resolved by PR #2049, which adds
`wayland/WaylandDesktop` clipboard handling after the 1.16.2 tag.

## Goals

- Show a real Clipboard card on Session Features: Active on X11, with the
  mechanism, limits, and a "Copy test text" action that puts a unique string on
  the local clipboard so the user can paste it into a VNC client.
- Show the same state accurately on the Dashboard capabilities list
  (`Active (X11)`), and `Unavailable (Wayland)` when the app is on Wayland.
- Update the feature registry, README, UI spec, roadmap, and agent notes.
- Add an integration test that proves both directions with the real
  `x0vncserver` + `vncviewer` under Xvfb, using `xclip` on a separate viewer
  display.

## Non-goals

- No clipboard toggles, direction policies, or maximum-size controls. The
  engine defaults are already on; adding flags would require verifying each
  option against the bundled 1.16.2 binary and restarting the server to apply
  them.
- No Wayland clipboard support. That needs a newer `w0vncserver` and rebuilt
  AppImages; separate work.
- No image or file clipboard. RFB clipboard is text-only; images/files do not
  sync through the standard messages.
- No changes to engine command construction, authentication, TLS, or packaging.

## Approaches considered

1. **Promote + status/test card + docs + integration test** (chosen). The
   feature works today; the gap is product accuracy and proof. Low risk, no
   runtime behavior change, no new dependencies beyond a test tool.
2. **Add user controls** (send/accept/PRIMARY toggles, max size) wired to
   engine flags and applied on restart. Deferred: defaults are already on, the
   flags need runtime verification on the bundled binary, and restarting the
   server for a preference is poor UX for a behavior that is already on.
3. **Upgrade the bundled TigerVNC engine for Wayland** (clipboard support in
   newer `w0vncserver`, rebuild both AppImages, full re-test). Deferred:
   unreleased engine code, packaging/GPL/version churn, and a much larger
   blast radius. Do only if Wayland clipboard becomes a hard requirement.

## Behavior

### Session Features page

Replace the Coming Soon card for `clipboard_sync` with a live card:

- Title/badge: `Clipboard sync` + `Active (X11)` on X11, or
  `Unavailable (Wayland)` on Wayland.
- Explanation: text clipboard between the local desktop and the remote
  desktop, handled by TigerVNC's RFB support; works with any VNC client that
  has clipboard sync enabled (TigerVNC Viewer, Remmina, RealVNC).
- X11: engine line (`x0vncserver`), a short test recipe, and a `Copy test
  text` button. The button copies a unique string (includes the process ID) to
  the local clipboard and shows a toast: "Test text copied to the local
  clipboard. Paste it into your VNC client." It does not claim to know whether
  the paste succeeded.
- Wayland: no test button; explain that the bundled `w0vncserver` 1.16.2 has
  no clipboard support and that an engine upgrade is required.
- No X11 session (or unsupported Wayland build): `Unavailable (no X11)` with
  the detection message and no test button. A Wayland session without
  `w0vncserver` shows `Unavailable (Wayland)` and says the engine is missing,
  rather than blaming the clipboard protocol.
- Limits line: text only (no images/files), about 256 KiB per update, client
  clipboard sync must be enabled. Some clients have their own clipboard
  settings.

### Dashboard

The capabilities list keeps its status badge logic. For `clipboard_sync`
specifically: `Active (X11)` on X11, `Unavailable (Wayland)` on Wayland (also
when `w0vncserver` is missing/unsupported), and `Unavailable (no X11)` when no
X11 session is available, with no Coming Soon button. Other features keep
their current behavior.

### Feature registry

`clipboard_sync` becomes `active`, title `Clipboard sync`, with a description
that states the X11 behavior and the Wayland 1.16.2 limitation. The registry
is the single source used by the Dashboard and docs.

### Docs

- README: add clipboard sync to "What works now" (X11), remove it from
  "Coming soon", and add a short Clipboard section with the test recipe and
  limits/Wayland note.
- `docs/UI_SPEC.md`: Session Features clipboard entry becomes Active on X11
  with the card behavior; update the dashboard capability list and the stale
  "clipboard basics / controls remain Coming Soon" line.
- `docs/ROADMAP.md`: move clipboard sync out of the v0.6 viewer-features list;
  note X11 clipboard as shipped and Wayland as blocked on the newer engine.
- `AGENTS.md` was intentionally not modified (protected agent-instruction
  file); the X11/Wayland facts and limits are recorded here and in the README.
- `docs/TESTING_REPORT.md`: add the new integration result after it runs.

## Files

- Modify: `app/features.py`, `app/ui/app_window.py`
- Modify: `tests/test_core.py` (registry assertion), `tests/test_ui_smoke.py`
  (card rendering + copy-test button)
- Create: `tests/integration_clipboard.py`
- Modify: `tests/integration_linux.sh` (run the new test), `packaging/Dockerfile`
  (add `xclip` and `openbox` to the tester image)
- Modify: `README.md`, `docs/UI_SPEC.md`, `docs/ROADMAP.md`
- Note: `AGENTS.md` was not changed in this pass (protected agent-instruction file); the X11/Wayland clipboard facts are recorded here and in the README.
- Modify after the test runs: `docs/TESTING_REPORT.md`

## Test plan

1. Core: feature registry marks `clipboard_sync` active with the X11/Wayland
   description; existing engine command tests still pass unchanged.
2. UI smoke: Session Features builds the clipboard card (not Coming Soon),
   shows `Active (X11)`, and `Copy test text` puts the expected test string on
   the X clipboard. Run under Xvfb.
3. Integration (`tests/integration_clipboard.py`):
   - Start Xvfb `:99` (desktop, already provided by the harness) and a second
     Xvfb `:100` for the viewer so the local and remote clipboards are
     different X servers.
   - Start the app's `ServerEngine` on `:99` with an 8-char test password.
   - Connect real `vncviewer` with `-SecurityTypes TLSVnc -passwd ...
     -SendClipboard -AcceptClipboard`.
   - Set a unique string on `:100` with `xclip`; poll `:99` until it appears
     (local → remote).
   - Set a unique string on `:99` with `xclip`; poll `:100` until it appears
     (remote → local).
   - Both directions must match exactly; clean up viewer/engine/Xvfb.
4. Full Linux suite: `./scripts/test_linux.sh` (rebuild the tester image if
   `packaging/Dockerfile` changed). Core, UI smoke, engine/PAM/Wayland
   integration, and headless CLI must still pass.

## Open decisions (made by this design, not the user)

- Test string includes the process ID so repeated clicks are distinguishable.
- The card shows backend/engine names but not engine versions, to avoid
  claiming a version the running binary may not have.
- No toggles in this pass; if the user later wants per-direction policy, that
  is a separate change with flag verification and restart behavior.