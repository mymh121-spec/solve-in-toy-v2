"""Opt-in, local-only output for native games and visualizers."""

from __future__ import annotations

import json
import socket


class MotionOutput:
    def __init__(self, port: int):
        if not 1024 <= port <= 65535:
            raise ValueError("UDP 포트는 1024~65535 범위여야 합니다.")
        self.address = ("127.0.0.1", port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self.sent = self.dropped = 0

    def __call__(self, packet):
        fields = (
            "board",
            "seq",
            "aligned_ms",
            "orientation",
            "gyro_aligned",
            "stationary",
            "pair",
            "gesture",
            "conducting",
        )
        sample = {key: packet.get(key) for key in fields}
        try:
            self.sock.sendto(
                json.dumps(
                    {"schema": "nu-pose/1", **sample}, separators=(",", ":"), allow_nan=False
                ).encode(),
                self.address,
            )
            self.sent += 1
        except (OSError, ValueError):
            self.dropped += 1

    def close(self):
        self.sock.close()
