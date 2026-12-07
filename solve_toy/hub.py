"""Sensor fan-out hub that broadcasts filtered packets to WebSocket clients."""

from __future__ import annotations

import asyncio
import json
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any, Callable

from fastapi import WebSocket

from .filters import create_filter
from .models import SensorPacket
from .motion_filter import OrientationFilter


def _dump(message: dict[str, Any]) -> str:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":"))


class ClientChannel:
    """Bounded outbox for one WebSocket client.

    A slow client only drops its own oldest messages; it can never delay the
    sensor pipeline or the other clients.
    """

    def __init__(self, websocket: WebSocket, max_queue: int = 256) -> None:
        self.websocket = websocket
        self.dropped = 0
        self._queue: asyncio.Queue[str] = asyncio.Queue(maxsize=max_queue)
        self._task: asyncio.Task[None] | None = None
        self.closed = False

    def start(self) -> None:
        self._task = asyncio.create_task(self._pump())

    def offer(self, message: str) -> None:
        if self.closed:
            return
        if self._queue.full():
            self._queue.get_nowait()
            self.dropped += 1
        self._queue.put_nowait(message)

    async def _pump(self) -> None:
        try:
            while True:
                await self.websocket.send_text(await self._queue.get())
        except Exception:
            self.closed = True

    async def close(self) -> None:
        self.closed = True
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass


@dataclass
class BoardStats:
    """Link-quality counters derived from the firmware sequence number."""

    last_seq: int | None = None
    received: int = 0
    lost: int = 0
    restarts: int = 0

    def observe(self, seq: int) -> None:
        self.received += 1
        if self.last_seq is not None:
            if seq > self.last_seq + 1:
                self.lost += seq - self.last_seq - 1
            elif seq < self.last_seq:
                # Counter went backwards: the board rebooted or reconnected.
                self.restarts += 1
        self.last_seq = seq

    def as_dict(self) -> dict[str, int]:
        return {"received": self.received, "lost": self.lost, "restarts": self.restarts}


class SensorHub:
    def __init__(self, filter_factory: Callable[[], OrientationFilter] = create_filter) -> None:
        self.channels: set[ClientChannel] = set()
        self.latest: dict[str, dict[str, Any]] = {}
        self.samples: dict[str, deque[SensorPacket]] = defaultdict(lambda: deque(maxlen=250))
        self.filters: dict[str, OrientationFilter] = defaultdict(filter_factory)
        self.stats: dict[str, BoardStats] = defaultdict(BoardStats)
        self.sources: dict[str, str] = {}
        self.bad_lines = 0

    # -- clients -----------------------------------------------------------
    def connect(self, websocket: WebSocket) -> ClientChannel:
        channel = ClientChannel(websocket)
        channel.start()
        self.channels.add(channel)
        return channel

    async def disconnect(self, channel: ClientChannel) -> None:
        self.channels.discard(channel)
        await channel.close()

    def _broadcast(self, message: dict[str, Any]) -> None:
        text = _dump(message)
        for channel in tuple(self.channels):
            if channel.closed:
                self.channels.discard(channel)
            else:
                channel.offer(text)

    # -- data flow ---------------------------------------------------------
    async def publish(self, packet: SensorPacket, source: str) -> None:
        board = packet.board
        self.samples[board].append(packet)
        self.sources[board] = source
        self.stats[board].observe(packet.seq)
        filtered = self.filters[board].process(packet)
        output = {
            **packet.to_dict(),
            "source": source,
            **filtered,
        }
        self.latest[board] = output
        self._broadcast(output)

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
        self._broadcast({**event, "source": source})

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
                "link": self.stats[board].as_dict(),
            }
        return {
            "boards": boards,
            "bad_lines": self.bad_lines,
            "ws_clients": len(self.channels),
            "ws_dropped": sum(channel.dropped for channel in self.channels),
        }
