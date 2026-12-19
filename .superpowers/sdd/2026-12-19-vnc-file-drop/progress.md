# SDD ledger — plan: /home/sk/projects/MunnaVNC/docs/superpowers/plans/2026-12-19-vnc-file-drop-plan.md

Branch: main (plan docs on master; implementation commits on main per the plan's commit steps).

Pre-flight interface rows:
- Task 2 (endpoint/TUS/policy) -> Task 3 (DraftClient harness: offers/upload, SameHost, TLS/VeNCrypt) -> Task 4 (engine patch: FileDropEndpoint parameter + announcement).
- Task 4 -> Task 5 (UI card/headless lifecycle; FakeFileDrop; headless E2E) and Task 6 (tunnel second service; engine public URL announcement).
- Task 6 -> Task 7 (packaging: AppImage rebuild, clean-container check, headless cert fix, docs, full suite, ledger).
- No conflicts found; the approved design is binding where the plan is silent.

Task 1: complete (endpoint, TUS, policy, cert/SANs, SHA-256, limits; tests/test_filedrop.py).
Task 2: complete (draft client harness + fake server; tests/test_draft_client.py; TLSVnc/VeNCrypt support).
Task 3: complete (engine patch packaging: packaging/patches/filedrop-announcement.py, build pipeline; both engines accept -FileDropEndpoint).
Task 4: complete (UI card + headless lifecycle; tests/test_ui_smoke.py TestFileDropUi, integration_filedrop headless; commit f7e5eda).
Task 5: complete (tunnel second file-drop service; public URL announcement; tests/test_tunnel.py 6 cases, integration_tunnel two-service E2E; commit 73adbc1).
Task 6: complete (packaging/docs/full suite): AppImage rebuilt with the patched engines, clean-container check passes (engine cmdline has -FileDropEndpoint, endpoint starts, draft upload lands), headless AppImage cert fix, full suite green, docs/UI_SPEC/ROADMAP/SECURITY updated, ledger updated.

Rulings Task 6 (packaging/docs):
- Ruling: the headless app must ensure the endpoint certificate before starting the controller; otherwise the clean-container AppImage headless run failed with `[Errno 2] No such file or directory` (cert missing) and the app exited. `_start_headless_filedrop` now creates the target dir and calls `config.ensure_filedrop_cert()`.
- Ruling: `app/filedrop/cert.py` locates openssl via `find_binary()` (FREEVNC_BIN_DIR first, then PATH) so the AppImage's bundled `usr/bin/openssl` is used; the AppRun already exports FREEVNC_BIN_DIR.
- Ruling: the clean-container AppImage check extracts the AppImage and runs the bundled `usr/bin/freevnc-server/freevnc-server` directly with FREEVNC_BIN_DIR/FREEVNC_BUNDLED/LD_LIBRARY_PATH set, instead of `--appimage-extract-and-run --headless`; the AppImage runtime forks the app and the headless reparenting stop logic exits it, and the extracted binary avoids that. The clean image has python3 only for the test client (the app itself stays dependency-free).
- Ruling: the clean check asserts the engine process cmdline contains `-FileDropEndpoint` (not just a log line) and uploads through the endpoint via an in-container python3 client (`tests/appimage_upload_check.py`), because the endpoint binds loopback inside the container; the host-side published port is not used for the upload.
- Ruling (draft-client limitation): the real TigerVNC engine advertises VeNCrypt version 2 and its version-2 list layout is not exercised by the draft client end-to-end; the AppImage clean check therefore verifies the packaged patched engine parameter plus the endpoint upload, while the VNC upload with the patched engine is covered by `tests/integration_filedrop.py` (`-SecurityTypes None`) and `tests/integration_tunnel.py` (vncviewer TLSVnc). Stock viewers do not implement the draft encoding, so a viewer-driven upload is out of scope by design.
- Ruling: the AppImage test keeps the config `target_dir=/config/inbox` (the container path) and asserts the host-side mount receives the file; the test builds the clean image with python3 when missing and removes the container/ports on failure.

Task 7 (this task): complete after the full suite and commit; see docs/TESTING_REPORT.md §15 for the real output.