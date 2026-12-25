"""Sensor fan-out hub that broadcasts filtered packets to WebSocket clients."""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Callable

from fastapi import WebSocket

from .conductor import ConductingAnalyzer
from .filters import ALGORITHMS, create_filter
from .gestures import LiveGesture
from .models import SensorPacket
from .motion_filter import OrientationFilter
from .rust_filter import rust_available
from .shortcut import ShortcutEngine
from .telemetry import FRESH_MS, HandPairs, Timing, calibration_quality
from .yaw_assist import YawAssist, YawAssistConfig


def _dump(message: dict[str, Any]) -> str:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":"))


class ClientChannel:
    """Bounded outbox for one WebSocket client.

    Prefer control events over disposable sensor samples under backpressure.
    """

    def __init__(self, websocket: WebSocket, max_queue: int = 256) -> None:
        self.websocket = websocket
        self.dropped = 0
        self._pending: deque[tuple[bool, str]] = deque(maxlen=max_queue)
        self._ready = asyncio.Event()
        self.dropped_events = 0
        self._task: asyncio.Task[None] | None = None
        self.closed = False

    def start(self) -> None:
        self._task = asyncio.create_task(self._pump())

    def offer(self, message: str, *, sensor: bool | None = None) -> None:
        if self.closed:
            return
        if sensor is None:
            try:
                obj = json.loads(message)
                sensor = isinstance(obj, dict) and obj.get("type") == "sensor"
            except ValueError:
                sensor = False
        if len(self._pending) == self._pending.maxlen:
            self.dropped += 1
            for i, (disposable, _) in enumerate(self._pending):
                if disposable:
                    del self._pending[i]
                    break
            else:
                if sensor:
                    return
                self.dropped_events += 1
                self._pending.popleft()
        self._pending.append((sensor, message))
        self._ready.set()

    async def _pump(self) -> None:
        try:
            while True:
                await self._ready.wait()
                _, message = self._pending.popleft()
                if not self._pending:
                    self._ready.clear()
                await self.websocket.send_text(message)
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
    duplicates: int = 0
    reordered: int = 0
    missing: set[int] = field(default_factory=set)
    seen: deque[int] = field(default_factory=lambda: deque(maxlen=128))

    def observe(self, seq: int, *, reset: bool = False, numbered: bool = True) -> str:
        self.received += 1
        if not numbered:
            self.last_seq = None
            self.missing.clear()
            self.seen.clear()
            return "ok"
        prev = self.last_seq
        wrap = prev is not None and 0xffff_ff80 <= prev <= 0xffff_ffff and seq < 128
        if prev is not None and not reset:
            if seq in self.missing:
                self.lost -= 1
                self.reordered += 1
                self.missing.remove(seq)
                self.seen.append(seq)
                return "late"
            if seq == prev or (seq < prev and seq in self.seen and seq > 1):
                self.duplicates += 1
                return "duplicate"
            reset = seq < prev and not wrap
        if reset or wrap:
            self.missing.clear()
            self.seen.clear()
            if reset:
                self.restarts += 1
        if prev is not None and not reset:
            start = prev + 1 - (2**32 if wrap else 0)
            self.lost += seq - start
            if seq > start or self.missing:
                self.missing = {n for n in self.missing if seq - n <= 128}
                self.missing.update(n % 2**32 for n in range(max(start, seq - 128), seq))
        self.last_seq = seq
        self.seen.append(seq)
        return "restart" if reset else "ok"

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
        self.timing: dict[str, Timing] = defaultdict(Timing)
        self.pairs = HandPairs()
        self.gestures: dict[str, LiveGesture] = defaultdict(LiveGesture)
        self.motion_sink: Callable[[dict], None] | None = None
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
                channel.offer(text, sensor=message.get("type") == "sensor")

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
        self.pairs = HandPairs()
        self.gestures.clear()
        self.filters = defaultdict(lambda: create_filter(algorithm=self.algorithm))
        for conductor in self.conductors.values():
            conductor.reset_phrase()
        for board in list(self.assists):
            self.assists[board].reset(count_event=False)
        info = self.filter_info()
        self._broadcast({"type": "filter", "filter": info})
        return info

    # -- data flow ---------------------------------------------------------
    def reset_stream(self, board: str) -> None:
        self.samples.pop(board, None)
        self.filters.pop(board, None)
        self.assists.pop(board, None)
        self.timing.pop(board, None)
        self.gestures.pop(board, None)
        self.conductors[board].reset_phrase()
        self.shortcut.disconnect(board)
        if board in ("LEFT", "RIGHT"):
            self.pairs = HandPairs()

    async def publish(self, packet: SensorPacket, source: str) -> None:
        board = packet.board
        previous = self.latest.get(board)
        changed = previous is not None and self.sources[board] != source
        stale = previous is not None and not 0 <= packet.received_at - previous["received_at"] <= FRESH_MS
        stats = self.stats[board]
        # Some legacy senders always write seq=0, even as their clock advances.
        fixed_zero = (packet.seq == 0 and previous is not None and previous["seq"] == 0
                      and packet.timestamp_ms > previous["timestamp_ms"])
        timeout = previous is not None and packet.received_at - previous["received_at"] > FRESH_MS
        result = stats.observe(packet.seq, reset=changed or (timeout and packet.seq <= (stats.last_seq or 0)),
                               numbered=packet.numbered and not fixed_zero)
        if result in ("late", "duplicate"):
            return
        clock_changed = previous and (packet.timestamp_ms < previous["timestamp_ms"]
                                      or bool(packet.timestamp_ms) != bool(previous["timestamp_ms"]))
        resumed = bool(changed or stale or result == "restart" or clock_changed)
        if resumed:
            self.reset_stream(board)
        conductor = self.conductors[board]
        self.samples[board].append(packet)
        self.sources[board] = source
        aligned_ms = self.timing[board].observe(packet)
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
        beat = conductor.observe(packet, filtered["gyro_aligned"])
        pair = self.pairs.observe(board, aligned_ms, filtered["gyro_aligned"])
        gesture = self.gestures[board].observe(aligned_ms, packet.accel.as_dict(), filtered["gyro_aligned"])
        output = {
            **packet.to_dict(),
            "source": source,
            "numbered": packet.numbered,
            "aligned_ms": aligned_ms,
            "pair": pair,
            "gesture": gesture,
            **filtered,
            "yaw_assist": yaw_health,
            "conducting": conductor.snapshot(),
        }
        self.latest[board] = output
        self._broadcast(output)
        if self.motion_sink is not None:
            self.motion_sink(output)
        if beat is not None:
            self._broadcast({"type": "conducting_beat", "board": board, **beat.as_dict()})

        if packet.extra.get("firmware_calibration") in ("calibrating", "error"):
            self.shortcut.disconnect(board)
            return
        events, commands = self.shortcut.observe(
            board, dict(packet.extra), filtered["gyro_aligned"], packet.received_at, resumed=resumed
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
        state = self.shortcut.status(round(time.time() * 1000))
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
            self.conductors[board].reset_phrase()
            try:
                if source != self.sources.get(board):
                    raise ValueError("다른 입력 출처입니다.")
                pose_reference = self.filters[board].zero_pose(self.calibration_window(board))
                self.assists[board].reset(count_event=False)
                event = {**event, "pose_zeroed": True, "pose_reference_deg": pose_reference}
                latest = self.latest.get(board)
                if latest is not None:
                    latest["orientation"] = {"roll": 0.0, "pitch": 0.0, "yaw": 0.0}
                    latest["yaw_assist"] = self.assists[board].health(0.0, 0.0)
            except ValueError:
                event = {**event, "pose_zeroed": False}
        self._broadcast({**event, "source": source})

    def calibration_window(self, board: str) -> list[SensorPacket]:
        recent = list(self.samples.get(board, ()))
        quality = calibration_quality(recent, round(time.time() * 1000))
        if not quality["ready"]:
            raise ValueError(" ".join(quality["reasons"]))
        return recent

    def calibrate(self, board: str) -> dict[str, Any]:
        key = board.strip().upper()
        recent = self.calibration_window(key)
        result = self.filters[key].manual_calibrate(recent)
        self.conductors[key].reset_phrase()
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
                "timing": {**self.timing[board].report(), "duplicates": self.stats[board].duplicates,
                           "reordered": self.stats[board].reordered},
                "calibration_quality": calibration_quality(self.samples[board], now),
                "gesture": self.gestures[board].last_label,
                "conducting": self.conductors[board].snapshot(),
                "yaw_assist": packet.get("yaw_assist") or self.assists[board].health(now_ms=now),
            }
        return {
            "boards": boards,
            "pair": self.pairs.latest if self.pairs.latest and
                    0 <= now - self.pairs.latest["aligned_ms"] <= FRESH_MS else None,
            "bad_lines": self.bad_lines,
            "ws_clients": len(self.channels),
            "ws_dropped": sum(channel.dropped for channel in self.channels),
            "ws_dropped_events": sum(channel.dropped_events for channel in self.channels),
            "assist_config": self.assist_config.as_dict(),
            "filter": self.filter_info(),
            "shortcut": self.shortcut.status(now),
        }
