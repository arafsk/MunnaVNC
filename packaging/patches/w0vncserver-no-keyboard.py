#!/usr/bin/env python3
"""Null-safety patch for TigerVNC 1.16.2 w0vncserver on seats without a keyboard.

Headless or input-less Wayland seats (e.g. Sway with WLR_LIBINPUT_NO_DEVICES=1)
expose no wl_keyboard capability, so Seat::getKeyboard() returns nullptr.
Upstream master guards this; 1.16.2 dereferences it in VirtualKeyboard.
"""

from __future__ import annotations

import sys
from pathlib import Path


def replace_once(text: str, old: str, new: str) -> str:
    if old not in text:
        raise SystemExit(f"patch target not found:\n{old}")
    return text.replace(old, new, 1)


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <tigervnc-source-dir>", file=sys.stderr)
        return 2
    path = (
        Path(sys.argv[1])
        / "unix"
        / "w0vncserver"
        / "wayland"
        / "objects"
        / "VirtualKeyboard.cxx"
    )
    text = path.read_text(encoding="utf-8")
    text = replace_once(
        text,
        "  if (seat->getKeyboard()->hasKeymap())\n",
        "  if (seat->getKeyboard() && seat->getKeyboard()->hasKeymap())\n",
    )
    text = replace_once(
        text,
        "  if (!keyboardFd)\n    return rfb::ledUnknown;\n\n  if (keymapUpdated())",
        "  if (!keyboardFd || !seat->getKeyboard())\n    return rfb::ledUnknown;\n\n  if (keymapUpdated())",
    )
    text = replace_once(
        text,
        "  if (!keyboardFd)\n    return;\n\n  wKeyboard = seat->getKeyboard();",
        "  if (!keyboardFd || !seat->getKeyboard())\n    return;\n\n  wKeyboard = seat->getKeyboard();",
    )
    text = replace_once(
        text,
        "bool VirtualKeyboard::keymapUpdated()\n{\n  return keyboardFd != seat->getKeyboard()->getFd();\n}",
        "bool VirtualKeyboard::keymapUpdated()\n{\n  if (!seat->getKeyboard())\n    return false;\n\n  return keyboardFd != seat->getKeyboard()->getFd();\n}",
    )
    path.write_text(text, encoding="utf-8")
    print(f"Patched {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
