"""Application entry point."""

from __future__ import annotations

import argparse
import signal
import sys

from . import APP_NAME, __version__
from .auth import AuthError
from .config import ConfigStore
from .engine import ServerEngine


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="freevnc-server", description=f"{APP_NAME} {__version__}")
    parser.add_argument("--version", action="store_true", help="Print version and exit")
    parser.add_argument("--page", default="dashboard", help="Initial page to open")
    parser.add_argument("--no-ui", action="store_true", help="Run engine-only smoke check and exit")
    return parser.parse_args(argv)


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

    engine = ServerEngine(config)

    if args.no_ui:
        session = __import__("app.engine", fromlist=["detect_session"]).detect_session()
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
