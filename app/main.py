"""Application entry point."""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time
from pathlib import Path

from . import APP_NAME, __version__, audit, tunnel as tunnel_mod
from .filedrop import endpoint as filedrop_mod
from .auth import AuthError
from .config import ConfigStore
from .engine import EngineError, ServerEngine, detect_session
from .network import primary_address


def _valid_port(value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("port must be an integer") from exc
    if not 1024 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1024 and 65535")
    return port


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="freevnc-server", description=f"{APP_NAME} {__version__}")
    parser.add_argument("--version", action="store_true", help="Print version and exit")
    parser.add_argument("--page", default="dashboard", help="Initial page to open")
    parser.add_argument("--no-ui", action="store_true", help="Run engine-only smoke check and exit")
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run the VNC server without the GTK UI until SIGINT/SIGTERM",
    )
    parser.add_argument(
        "--port",
        type=_valid_port,
        default=None,
        help="Override and save the configured VNC port",
    )
    parser.add_argument(
        "--listen",
        choices=("lan", "localhost"),
        default=None,
        help="Override and save the listen scope (lan or localhost)",
    )
    return parser.parse_args(argv)


def apply_cli_overrides(config: ConfigStore, args: argparse.Namespace) -> list[str]:
    """Persist --port/--listen overrides and record audit events; return changed keys."""
    changed: list[str] = []
    if args.port is not None and int(config.get("port", 5900)) != int(args.port):
        old = config.get("port")
        config.set("port", int(args.port))
        audit.record(config.dir, "cli_port_override", f"{old} -> {args.port}")
        changed.append("port")
    if args.listen is not None and str(config.get("listen_mode", "lan")) != str(args.listen):
        old = config.get("listen_mode", "lan")
        config.set("listen_mode", str(args.listen))
        audit.record(config.dir, "cli_listen_override", f"{old} -> {args.listen}")
        changed.append("listen_mode")
    return changed


def _start_headless_tunnel(config: ConfigStore) -> tunnel_mod.TunnelProcess | None:
    """Start the rathole client when the tunnel is enabled; return its process (or None)."""
    cfg = config.tunnel_config()
    if not cfg.enabled:
        return None
    proc = tunnel_mod.TunnelProcess(config.dir)
    try:
        client_path, _ = tunnel_mod.write_tunnel_configs(
            cfg, config.dir / "tunnel", config.filedrop_config()
        )
        proc.start(cfg, client_path)
    except (RuntimeError, OSError) as exc:
        print(f"Tunnel error: {exc}", file=sys.stderr, flush=True)
        return None
    print(
        f"Tunnel: connected to {cfg.server_host}:{cfg.public_port} "
        f"(backend={cfg.transport})",
        flush=True,
    )
    return proc


def _start_headless_filedrop(config: ConfigStore) -> filedrop_mod.FileDropController | None:
    """Start the file-drop endpoint when enabled; return its controller (or None)."""
    cfg = config.filedrop_config()
    if not cfg["enabled"]:
        return None
    target = Path(cfg["target_dir"]).expanduser()
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(
            f"File drop error: cannot create target directory {target}: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return None
    try:
        config.ensure_filedrop_cert()
    except OSError as exc:
        print(
            f"File drop error: cannot create endpoint certificate: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return None
    controller = filedrop_mod.FileDropController()
    if not controller.start(cfg):
        print(f"File drop error: {controller.last_error}", file=sys.stderr, flush=True)
        return None
    print(
        f"File drop: listening on https://127.0.0.1:{cfg['port']}/ "
        f"(target: {cfg['target_dir']}, policy={cfg['policy']})",
        flush=True,
    )
    return controller


def run_headless(config: ConfigStore, engine: ServerEngine | None = None) -> int:
    """Run the VNC engine without GTK until SIGINT/SIGTERM (or process exit)."""
    engine = engine or ServerEngine(config)
    session = detect_session()
    if not session.supported:
        print(f"Cannot start VNC server: {session.message}", file=sys.stderr)
        return 1
    try:
        port = engine.start()
    except EngineError as exc:
        print(f"Cannot start VNC server: {exc}", file=sys.stderr)
        return 1

    listen_mode = str(config.get("listen_mode", "lan") or "lan")
    host = "127.0.0.1" if listen_mode == "localhost" else primary_address()
    print(
        f"{APP_NAME} {__version__} headless: listening on {host}:{port} "
        f"(backend={session.session_type}, auth={config.get('auth_mode', 'master')}, "
        f"listen={listen_mode})",
        flush=True,
    )
    print(f"Config directory: {config.dir}", flush=True)

    tunnel_proc = _start_headless_tunnel(config)
    filedrop_proc = _start_headless_filedrop(config)

    stop = False

    def _handle_signal(_signum, _frame):
        nonlocal stop
        stop = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle_signal)
        except (ValueError, OSError):
            pass

    # The AppImage runtime forks the app and does not forward SIGTERM to it.
    # Treat reparenting (parent runtime died) as a stop request so AppImage
    # headless/service runs still shut down and release the port cleanly.
    initial_parent = os.getppid()
    code = 0
    try:
        while not stop and engine.is_running():
            if initial_parent != 1 and os.getppid() != initial_parent:
                stop = True
                break
            time.sleep(0.5)
        if not stop:
            print("VNC server exited unexpectedly.", file=sys.stderr)
            code = 1
    finally:
        engine.stop()
        if tunnel_proc is not None:
            tunnel_proc.stop()
        if filedrop_proc is not None:
            filedrop_proc.stop()
    return code


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.version:
        print(f"{APP_NAME} {__version__}")
        return 0

    config = ConfigStore()
    try:
        config.ensure_master_password()
    except AuthError as exc:
        # UI still opens; error is surfaced when the server is started.
        print(f"Warning: {exc}", file=sys.stderr)
    apply_cli_overrides(config, args)

    if args.headless:
        return run_headless(config)

    engine = ServerEngine(config)

    if args.no_ui:
        session = detect_session()
        print(f"session={session.session_type} display={session.display or '-'} supported={session.supported}")
        return 0 if session.supported else 1

    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GLib, Gtk
    except Exception as exc:  # pragma: no cover
        print(f"GTK3/PyGObject is required to run the UI: {exc}", file=sys.stderr)
        return 1

    from .ui.app_window import MainWindow
    from .paths import resource_path

    # Set default window icon if bundled.
    icon_path = resource_path("resources", "icon.png")
    if icon_path.is_file():
        try:
            Gtk.Window.set_default_icon_from_file(str(icon_path))
        except Exception:
            pass

    window = MainWindow(config, engine, start_page=args.page)
    window.show_all()
    window.refresh()

    if config.get("first_run"):
        config.mark_seen()
        GLib.timeout_add(350, lambda: (window.show_toast("First run ready — master password generated"), False)[1])

    def _quit(*_args):
        try:
            window.destroy()
        except Exception:
            pass
        Gtk.main_quit()
        return False

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, _quit)
        except Exception:
            pass

    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
