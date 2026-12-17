"""Reusable GTK3 widgets and dialogs."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402


def make_label(
    text: str = "",
    css: str | None = None,
    *,
    wrap: bool = False,
    selectable: bool = False,
    halign: Gtk.Align | None = None,
    valign: Gtk.Align | None = None,
) -> Gtk.Label:
    label = Gtk.Label(label=text)
    if css:
        for cls in css.split():
            label.get_style_context().add_class(cls)
    if wrap:
        label.set_line_wrap(True)
        label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_max_width_chars(80)
    if selectable:
        label.set_selectable(True)
    if halign is not None:
        label.set_halign(halign)
    if valign is not None:
        label.set_valign(valign)
    label.set_xalign(0.0)
    return label


def make_badge(text: str, tone: str = "info") -> Gtk.Label:
    label = Gtk.Label(label=text)
    label.get_style_context().add_class("badge")
    label.get_style_context().add_class(f"badge-{tone}")
    label.set_valign(Gtk.Align.CENTER)
    return label


def set_badge(label: Gtk.Label, text: str, tone: str) -> None:
    for tone_name in ("success", "warning", "info", "muted", "danger"):
        label.get_style_context().remove_class(f"badge-{tone_name}")
    label.get_style_context().add_class(f"badge-{tone}")
    label.set_text(text)


def make_button(
    text: str,
    kind: str = "primary",
    on_click=None,
    *,
    tooltip: str | None = None,
) -> Gtk.Button:
    button = Gtk.Button(label=text)
    button.get_style_context().add_class(f"btn-{kind}")
    if on_click is not None:
        button.connect("clicked", lambda *_: on_click())
    if tooltip:
        button.set_tooltip_text(tooltip)
    return button


def make_card(
    title: str | None = None,
    subtitle: str | None = None,
    children: list[Gtk.Widget] | None = None,
    *,
    css: str = "card",
    expand: bool = False,
) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    box.get_style_context().add_class(css)
    if expand:
        box.set_hexpand(True)
    if title:
        box.pack_start(make_label(title, "card-title"), False, False, 0)
    if subtitle:
        box.pack_start(make_label(subtitle, "card-subtitle", wrap=True), False, False, 0)
    for child in children or []:
        box.pack_start(child, False, False, 0)
    return box


def make_row(spacing: int = 10, *, homogeneous: bool = False) -> Gtk.Box:
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=spacing)
    row.set_homogeneous(homogeneous)
    return row


def make_divider() -> Gtk.Separator:
    sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
    return sep


def make_stat(label: str, value_label: Gtk.Label) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    box.set_hexpand(True)
    value_label.get_style_context().add_class("stat-value")
    box.pack_start(value_label, False, False, 0)
    box.pack_start(make_label(label, "stat-label"), False, False, 0)
    return box


def copy_to_clipboard(text: str) -> None:
    clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    clipboard.set_text(text, -1)
    clipboard.store()


def _style_dialog(dialog: Gtk.Dialog, width: int = 470, height: int = 250) -> Gtk.Box:
    dialog.set_default_size(width, height)
    dialog.set_resizable(False)
    content = dialog.get_content_area()
    content.get_style_context().add_class("dialog-body")
    content.set_spacing(12)
    content.set_border_width(18)
    return content


def show_coming_soon(
    parent,
    title: str,
    detail: str | None = None,
    *,
    auto_close_ms: int | None = None,
) -> None:
    dialog = Gtk.Dialog(title=title, transient_for=parent, modal=True)
    content = _style_dialog(dialog, 480, 260)
    header = make_row(12)
    icon = make_label("✦", "feature-icon")
    header.pack_start(icon, False, False, 0)
    title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    title_box.pack_start(make_label(title, "dialog-title"), False, False, 0)
    title_box.pack_start(make_badge("Coming Soon", "warning"), False, False, 0)
    header.pack_start(title_box, False, False, 0)
    content.pack_start(header, False, False, 0)
    message = (
        detail
        or "This feature is planned for a future FreeVNC build. The interface is ready; "
        "backend support will be added later."
    )
    content.pack_start(
        make_label(
            message
            + "\n\nThis button is wired to the shared Coming Soon dialog so the product surface "
            "is complete without pretending the backend exists yet.",
            "dialog-text",
            wrap=True,
        ),
        False,
        False,
        0,
    )
    note = make_label(
        "Status: Coming Soon\nFreeVNC Server prototype — no account required.",
        "dialog-note",
        wrap=True,
    )
    content.pack_start(note, False, False, 0)
    dialog.add_button("Close", Gtk.ResponseType.CLOSE)
    dialog.show_all()
    if auto_close_ms is not None:
        GLib.timeout_add(auto_close_ms, lambda: (dialog.response(Gtk.ResponseType.CLOSE), False)[1])
    dialog.run()
    dialog.destroy()


def show_message_dialog(
    parent,
    title: str,
    message: str,
    *,
    kind: str = "info",
    auto_close_ms: int | None = None,
) -> None:
    dialog = Gtk.Dialog(title=title, transient_for=parent, modal=True)
    content = _style_dialog(dialog, 470, 220)
    header = make_row(10)
    icon_text = {"info": "ℹ", "error": "⚠", "success": "✓"}.get(kind, "ℹ")
    header.pack_start(make_label(icon_text, "feature-icon"), False, False, 0)
    header.pack_start(make_label(title, "dialog-title", wrap=True), False, False, 0)
    content.pack_start(header, False, False, 0)
    content.pack_start(make_label(message, "dialog-text", wrap=True, selectable=True), False, False, 0)
    dialog.add_button("Close", Gtk.ResponseType.CLOSE)
    dialog.show_all()
    if auto_close_ms is not None:
        GLib.timeout_add(auto_close_ms, lambda: (dialog.response(Gtk.ResponseType.CLOSE), False)[1])
    dialog.run()
    dialog.destroy()


def show_error_dialog(parent, title: str, message: str) -> None:
    show_message_dialog(parent, title, message, kind="error")
