"""Sensor fan-out hub that broadcasts filtered packets to WebSocket clients."""

from __future__ import annotations

import json
import time
from collections import defaultdict, deque
from typing import Any, Callable

from fastapi import WebSocket

from .filters import create_filter
from .models import SensorPacket
from .motion_filter import OrientationFilter


class SensorHub:
    def __init__(self, filter_factory: Callable[[], OrientationFilter] = create_filter) -> None:
        self.clients: set[WebSocket] = set()
        self.latest: dict[str, dict[str, Any]] = {}
        self.samples: dict[str, deque[SensorPacket]] = defaultdict(lambda: deque(maxlen=250))
        self.filters: dict[str, OrientationFilter] = defaultdict(filter_factory)
        self.sources: dict[str, str] = {}
        self.bad_lines = 0

    async def publish(self, packet: SensorPacket, source: str) -> None:
        board = packet.board
        self.samples[board].append(packet)
        self.sources[board] = source
        filtered = self.filters[board].process(packet)
        output = {
            **packet.to_dict(),
            "source": source,
            **filtered,
        }
        self.latest[board] = output
        stale: list[WebSocket] = []
        message = json.dumps(output, ensure_ascii=False, separators=(",", ":"))
        for client in tuple(self.clients):
            try:
                await client.send_text(message)
            except Exception:
                stale.append(client)
        for client in stale:
            self.clients.discard(client)

    async def broadcast_event(self, event: dict[str, Any], source: str) -> None:
        # CAL_GYRO is performed by the firmware. Once it succeeds, also reset
        # the server-side orientation reference so the pose resting on the
        # floor becomes roll=0, pitch=0 and yaw=0 on the dashboard.
        board = str(event.get("board", "")).strip().upper()
        if event.get("type") == "calibration" and event.get("status") == "complete" and board:
            try:
                pose_reference = self.filters[board].zero_pose(list(self.samples.get(board, ())))
                event = {**event, "pose_zeroed": True, "pose_reference_deg": pose_reference}
                latest = self.latest.get(board)
                if latest is not None:
                    latest["orientation"] = {"roll": 0.0, "pitch": 0.0, "yaw": 0.0}
            except ValueError:
                event = {**event, "pose_zeroed": False}
        message = json.dumps({**event, "source": source}, ensure_ascii=False, separators=(",", ":"))
        stale: list[WebSocket] = []
        for client in tuple(self.clients):
            try:
                await client.send_text(message)
            except Exception:
                stale.append(client)
        for client in stale:
            self.clients.discard(client)

    def calibrate(self, board: str) -> dict[str, Any]:
        key = board.strip().upper()
        recent = list(self.samples.get(key, ()))
        result = self.filters[key].manual_calibrate(recent)
        return {"ok": True, "board": key, **result}

    def status(self) -> dict[str, Any]:
        now = time.time() * 1000
        boards = {}
        for board, packet in self.latest.items():
            boards[board] = {
                "online": now - packet["received_at"] < 2000,
                "source": packet.get("source", self.sources.get(board, "unknown")),
                "last_received_at": packet["received_at"],
                "calibrated": packet.get("calibrated", False),
                "stationary": packet.get("stationary", False),
            }
        return {"boards": boards, "bad_lines": self.bad_lines}
