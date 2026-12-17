#!/usr/bin/env python3
"""Generate resources/icon.png (256x256) with pure stdlib."""

import struct
import zlib
from pathlib import Path

W = H = 256


def blend(dst, src, alpha):
    return tuple(int(dst[i] * (1 - alpha) + src[i] * alpha) for i in range(3))


def rounded_mask(x, y, w, h, r):
    # returns True if inside rounded rect [left,top,w,h]
    if x < 0 or y < 0 or x >= w or y >= h:
        return False
    if r <= 0:
        return True
    dx = 0
    dy = 0
    if x < r:
        dx = r - x
    elif x >= w - r:
        dx = x - (w - r - 1)
    if y < r:
        dy = r - y
    elif y >= h - r:
        dy = y - (h - r - 1)
    return dx * dx + dy * dy <= r * r


def in_rect(x, y, l, t, w, h):
    return l <= x < l + w and t <= y < t + h


def in_stroke_rect(x, y, l, t, w, h, s):
    return in_rect(x, y, l, t, w, h) and not in_rect(x, y, l + s, t + s, w - 2 * s, h - 2 * s)


pixels = bytearray()
for y in range(H):
    row = bytearray([0])
    for x in range(W):
        # transparent background
        r = g = b = 0
        a = 0
        # rounded square badge
        if rounded_mask(x, y, W, H, 54):
            # diagonal gradient blue -> green
            t = (x + y) / (W + H - 2)
            c1 = (47, 125, 246)
            c2 = (24, 163, 91)
            col = tuple(int(c1[i] * (1 - t) + c2[i] * t) for i in range(3))
            r, g, b = col
            a = 255
            # monitor outline
            if in_stroke_rect(x, y, 54, 66, 148, 96, 12):
                r = g = b = 250
            # monitor stand
            if in_rect(x, y, 116, 162, 24, 22) and rounded_mask(x - 116, y - 162, 24, 22, 6):
                r = g = b = 240
            if rounded_mask(x - 72, y - 184, 112, 18, 9):
                r = g = b = 240
            # signal arcs/dot (right bottom)
            cx, cy = 204, 76
            d2 = (x - cx) ** 2 + (y - cy) ** 2
            if d2 < 14 * 14:
                r = g = b = 255
            # subtle highlight top-left
            if y < 30 and x < 200:
                a = 255
        if a == 0:
            row.extend((0, 0, 0, 0))
        else:
            row.extend((r, g, b, a))
    pixels.extend(row)

raw = bytes(pixels)
compressed = zlib.compress(raw, 9)


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


png = b"\x89PNG\r\n\x1a\n"
png += chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 6, 0, 0, 0))
png += chunk(b"IDAT", compressed)
png += chunk(b"IEND", b"")
out = Path(__file__).with_name("icon.png")
out.write_bytes(png)
print(f"wrote {out} ({len(png)} bytes)")
