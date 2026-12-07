"""Sensor fan-out hub that broadcasts filtered packets to WebSocket clients."""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any, Callable

from fastapi import WebSocket

from .conductor import ConductingAnalyzer
from .filters import ALGORITHMS, create_filter
from .models import SensorPacket
from .motion_filter import OrientationFilter
from .rust_filter import rust_available
from .shortcut import ShortcutEngine
from .yaw_assist import YawAssist, YawAssistConfig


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
    def __init__(
        self,
        filter_factory: Callable[[], OrientationFilter] | None = None,
        assist_config: YawAssistConfig | None = None,
        shortcut_engine: ShortcutEngine | None = None,
    ) -> None:
        self.channels: set[ClientChannel] = set()
        self.latest: dict[str, dict[str, Any]] = {}
        self.samples: dict[str, deque[SensorPacket]] = defaultdict(lambda: deque(maxlen=250))
        self.algorithm = os.environ.get("SOLVE_TOY_FILTER", "complementary").lower()
        if self.algorithm not in ALGORITHMS:
            self.algorithm = "complementary"
        factory = filter_factory or (lambda: create_filter(algorithm=self.algorithm))
        self.filters: dict[str, OrientationFilter] = defaultdict(factory)
        self.assists: dict[str, YawAssist] = defaultdict(YawAssist)
        self.conductors: dict[str, ConductingAnalyzer] = defaultdict(ConductingAnalyzer)
        self.assist_config = assist_config or YawAssistConfig()
        self.shortcut = shortcut_engine or ShortcutEngine()
        self._command_broadcaster: Callable[[str], list[str]] | None = None
        self.stats: dict[str, BoardStats] = defaultdict(BoardStats)
        self.sources: dict[str, str] = {}
        self.bad_lines = 0

    def set_command_broadcaster(self, broadcaster: Callable[[str], list[str]]) -> None:
        self._command_broadcaster = broadcaster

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

    # -- runtime filter selection ------------------------------------------
    def filter_info(self) -> dict[str, Any]:
        using_rust = (
            self.algorithm == "complementary"
            and rust_available()
            and os.environ.get("SOLVE_TOY_NO_RUST") != "1"
        )
        return {
            "algorithm": self.algorithm,
            "backend": "rust" if using_rust else "python",
            "available": list(ALGORITHMS),
        }

    def set_algorithm(self, algorithm: str) -> dict[str, Any]:
        normalized = algorithm.strip().lower()
        # Validate eagerly before swapping existing board filters.
        create_filter(algorithm=normalized)
        self.algorithm = normalized
        self.filters = defaultdict(lambda: create_filter(algorithm=self.algorithm))
        for board in list(self.assists):
            self.assists[board].reset(count_event=False)
        info = self.filter_info()
        self._broadcast({"type": "filter", "filter": info})
        return info

    # -- data flow ---------------------------------------------------------
    async def publish(self, packet: SensorPacket, source: str) -> None:
        board = packet.board
        self.samples[board].append(packet)
        self.sources[board] = source
        self.stats[board].observe(packet.seq)
        filtered = self.filters[board].process(packet)
        raw_yaw = filtered["orientation"]["yaw"]
        assisted_yaw, yaw_health = self.assists[board].apply(
            raw_yaw,
            filtered["gyro_aligned"],
            filtered["stationary"],
            packet.received_at,
            self.assist_config,
        )
        filtered["orientation"] = {**filtered["orientation"], "yaw": assisted_yaw}
        beat = self.conductors[board].observe(packet, filtered["gyro_aligned"])
        output = {
            **packet.to_dict(),
            "source": source,
            **filtered,
            "yaw_assist": yaw_health,
            "conducting": self.conductors[board].snapshot(),
        }
        self.latest[board] = output
        self._broadcast(output)
        if beat is not None:
            self._broadcast({"type": "conducting_beat", "board": board, **beat.as_dict()})

        events, commands = self.shortcut.observe(
            board, dict(packet.extra), filtered["gyro_aligned"], packet.received_at
        )
        if commands and self._command_broadcaster is not None:
            for cmd in commands:
                self._command_broadcaster(cmd)
        for evt in events:
            self._broadcast(evt)

    def recenter(self, board: str | None = None, trigger: str = "web") -> list[str]:
        """Instantly reset yaw to 0° on one or all known boards without flat calibration."""
        if board:
            targets = [board.strip().upper()]
        else:
            known = set(self.latest) | set(self.filters)
            targets = sorted(known) if known else ["LEFT", "RIGHT"]

        now_ms = round(time.time() * 1000)
        for key in targets:
            self.filters[key].recenter_yaw()
            self.assists[key].reset(now_ms=now_ms, count_event=True)
            latest = self.latest.get(key)
            if latest is not None:
                latest["orientation"] = {**latest["orientation"], "yaw": 0.0}
                latest["yaw_assist"] = self.assists[key].health(0.0, 0.0, now_ms)
            self._broadcast(
                {
                    "type": "recenter",
                    "board": key,
                    "trigger": trigger,
                    "recenter_count": self.assists[key].recenter_count,
                }
            )
        return targets

    def update_assist(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.assist_config.update_from(payload)
        cfg = self.assist_config.as_dict()
        self._broadcast({"type": "assist", "config": cfg})
        return cfg

    def update_shortcut(self, payload: dict[str, Any]) -> dict[str, Any]:
        if "os_keys_enabled" in payload:
            self.shortcut.set_os_keys(payload["os_keys_enabled"])
        state = self.shortcut.status()
        self._broadcast({"type": "shortcut_config", "shortcut": state})
        return state

    async def broadcast_event(self, event: dict[str, Any], source: str) -> None:
        board = str(event.get("board", "")).strip().upper()
        event_type = event.get("type")
        event_name = str(event.get("event", "")).strip().upper()

        # NU-40 BUTTON2 short press (or USB RECENTER) sends a recenter event.
        if event_type == "recenter" or (event_type == "event" and event_name == "RECENTER"):
            trigger = str(event.get("trigger", "board_button"))
            self.recenter(board or None, trigger=trigger)
            return

        # CAL_GYRO is performed by the firmware. Once it succeeds, also reset
        # the server-side orientation reference so the pose resting on the
        # floor becomes roll=0, pitch=0 and yaw=0 on the dashboard.
        if event_type == "calibration" and event.get("status") == "complete" and board:
            try:
                pose_reference = self.filters[board].zero_pose(list(self.samples.get(board, ())))
                self.assists[board].reset(count_event=False)
                event = {**event, "pose_zeroed": True, "pose_reference_deg": pose_reference}
                latest = self.latest.get(board)
                if latest is not None:
                    latest["orientation"] = {"roll": 0.0, "pitch": 0.0, "yaw": 0.0}
                    latest["yaw_assist"] = self.assists[board].health(0.0, 0.0)
            except ValueError:
                event = {**event, "pose_zeroed": False}
        self._broadcast({**event, "source": source})

    def calibrate(self, board: str) -> dict[str, Any]:
        key = board.strip().upper()
        recent = list(self.samples.get(key, ()))
        result = self.filters[key].manual_calibrate(recent)
        self.assists[key].reset(count_event=False)
        return {"ok": True, "board": key, **result}

    def status(self) -> dict[str, Any]:
        now = round(time.time() * 1000)
        boards = {}
        for board, packet in self.latest.items():
            boards[board] = {
                "online": now - packet["received_at"] < 2000,
                "source": packet.get("source", self.sources.get(board, "unknown")),
                "last_received_at": packet["received_at"],
                "calibrated": packet.get("calibrated", False),
                "stationary": packet.get("stationary", False),
                "link": self.stats[board].as_dict(),
                "yaw_assist": packet.get("yaw_assist") or self.assists[board].health(now_ms=now),
            }
        return {
            "boards": boards,
            "bad_lines": self.bad_lines,
            "ws_clients": len(self.channels),
            "ws_dropped": sum(channel.dropped for channel in self.channels),
            "assist_config": self.assist_config.as_dict(),
            "filter": self.filter_info(),
            "shortcut": self.shortcut.status(),
        }
