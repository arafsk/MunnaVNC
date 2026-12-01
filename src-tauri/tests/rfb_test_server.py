#!/usr/bin/env python3
"""Minimal RFB 3.8 server used to verify MunnaVNC's viewer engine.

Serves a 120x80 framebuffer of colour bars, writes the client's input events to
a log file, and animates a small square so a live UI shows movement.

Usage: rfb_test_server.py <port> <event-log-path>
"""
import socket
import struct
import sys
import threading
import time

WIDTH, HEIGHT = 120, 80
BARS = [
    (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0),
    (255, 0, 255), (0, 255, 255), (255, 255, 255), (64, 64, 64),
]


def framebuffer(tick: int) -> bytes:
    buf = bytearray(WIDTH * HEIGHT * 4)
    bar_w = WIDTH // len(BARS)
    for y in range(HEIGHT):
        for x in range(WIDTH):
            r, g, b = BARS[min(x // bar_w, len(BARS) - 1)]
            if 55 <= y < 65:          # dark band to prove row addressing
                r, g, b = 16, 16, 16
            i = (y * WIDTH + x) * 4
            buf[i:i + 4] = bytes((r, g, b, 255))
    # animated square, proves incremental updates reach the client
    sx = 4 + (tick * 4) % (WIDTH - 12)
    for y in range(4, 12):
        for x in range(sx, sx + 8):
            i = (y * WIDTH + x) * 4
            buf[i:i + 4] = bytes((255, 165, 0, 255))
    return bytes(buf)


class Server:
    def __init__(self, port: int, log_path: str):
        self.port = port
        self.log = open(log_path, "w", buffering=1)
        self.tick = 0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", port))
        self.sock.listen(1)

    def logline(self, text):
        self.log.write(f"{time.time():.3f} {text}\n")

    def handle(self, conn):
        conn.settimeout(30)
        self.logline("CONNECTED")
        conn.sendall(b"RFB 003.008\n")
        client_version = conn.recv(12)
        self.logline(f"VERSION {client_version.decode(errors='replace').strip()}")

        # Security: offer type 1 (None)
        conn.sendall(bytes([1, 1]))
        choice = conn.recv(1)
        self.logline(f"SECURITY_CHOICE {choice[0] if choice else -1}")
        conn.sendall(struct.pack(">I", 0))  # SecurityResult: OK

        conn.recv(1)  # ClientInit (shared flag)

        name = b"MunnaVNC test server"
        # ServerInit pixel format (RFC 6143 §7.3.2): bpp, depth, big-endian,
        # true-colour, then the three max values, then the three shifts, then pad.
        fmt = struct.pack(
            ">BBBBHHHBBBxxx",
            32,          # bits per pixel
            24,          # depth
            0,           # little endian
            1,           # true colour
            255, 255, 255,  # red/green/blue max
            0, 8, 16,    # red/green/blue shift
        )
        conn.sendall(struct.pack(">HH", WIDTH, HEIGHT) + fmt + struct.pack(">I", len(name)) + name)
        self.logline(f"SERVERINIT {WIDTH}x{HEIGHT}")

        while True:
            header = self._recv_exact(conn, 1)
            msg = header[0]
            if msg == 0:      # SetPixelFormat: type + 3 pad + 16-byte format = 20
                self._recv_exact(conn, 19)
                self.logline("SET_PIXEL_FORMAT")
            elif msg == 2:    # SetEncodings: type + 1 pad + count(2) + count*4
                n = struct.unpack(">H", self._recv_exact(conn, 3)[1:])[0]
                enc = struct.unpack(f">{n}i", self._recv_exact(conn, n * 4)) if n else ()
                self.logline(f"SET_ENCODINGS {enc}")
            elif msg == 3:    # FramebufferUpdateRequest: after type, inc + x,y,w,h = 9
                inc, _x, _y, _w, _h = struct.unpack(">BHHHH", self._recv_exact(conn, 9))
                self.tick += 1
                self.send_update(conn)
                self.logline(f"FB_REQUEST incremental={inc} tick={self.tick}")
            elif msg == 4:    # KeyEvent: after type, down + 2 pad + key(4) = 7
                down, key = struct.unpack(">BxxI", self._recv_exact(conn, 7))
                self.logline(f"KEY down={down} keycode={key}")
            elif msg == 5:    # PointerEvent: after type, mask + x(2) + y(2) = 5
                buttons, x, y = struct.unpack(">BHH", self._recv_exact(conn, 5))
                self.logline(f"POINTER buttons={buttons} x={x} y={y}")
            elif msg == 6:    # ClientCutText: type + 3 pad + length(4) = 8
                length = struct.unpack(">I", self._recv_exact(conn, 7)[3:])[0]
                text = self._recv_exact(conn, length) if length else b""
                self.logline(f"CLIPBOARD {text.decode(errors='replace')}")
            else:
                self.logline(f"UNKNOWN_MSG {msg}")
                break

        self.logline("DISCONNECTED")
        conn.close()

    def _recv_exact(self, conn, n: int) -> bytes:
        data = b""
        while len(data) < n:
            chunk = conn.recv(n - len(data))
            if not chunk:
                raise ConnectionError("client closed connection")
            data += chunk
        return data

    def send_update(self, conn):
        fb = framebuffer(self.tick)
        header = struct.pack(">BBH", 0, 0, 1)
        rect = struct.pack(">HHHHi", 0, 0, WIDTH, HEIGHT, 0)  # Raw encoding
        conn.sendall(header + rect + fb)

    def _safe_handle(self, conn):
        try:
            self.handle(conn)
        except Exception as exc:  # probe connections close early; that is fine
            self.logline(f"CLOSED {exc}")

    def serve_forever(self):
        while True:
            conn, _ = self.sock.accept()
            threading.Thread(target=self._safe_handle, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 5901
    log_path = sys.argv[2] if len(sys.argv) > 2 else "/tmp/rfb-events.log"
    Server(port, log_path).serve_forever()
