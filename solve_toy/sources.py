"""Pluggable sensor sources feeding the SensorHub."""

from __future__ import annotations

import asyncio
import math
import time
from typing import Protocol

from .hub import SensorHub
from .protocol import normalize_packet


class SensorSource(Protocol):
    """Anything that can start/stop pushing packets into a hub."""

    def start(self) -> None: ...

    async def stop(self) -> None: ...


class DemoSource:
    """Synthetic two-board motion used for `--demo` runs."""

    BOARDS = (("LEFT", 0.0), ("RIGHT", 1.3))

    def __init__(self, hub: SensorHub, interval: float = 0.02) -> None:
        self._hub = hub
        self._interval = interval
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run(self) -> None:
        seq = 0
        while True:
            now = time.monotonic()
            for board, phase in self.BOARDS:
                packet = normalize_packet(
                    {
                        "board": board,
                        "seq": seq,
                        "timestamp_ms": int(now * 1000),
                        "accel": {
                            "x": math.sin(now + phase) * 2,
                            "y": math.cos(now * 0.7 + phase) * 2,
                            "z": 9.81 + math.sin(now * 0.5 + phase) * 0.25,
                        },
                        "gyro": {
                            "x": math.sin(now * 1.4 + phase),
                            "y": math.cos(now * 1.1 + phase) * 0.7,
                            "z": math.sin(now * 0.8 + phase) * 0.5,
                        },
                    }
                )
                await self._hub.publish(packet, "demo")
            seq += 1
            await asyncio.sleep(self._interval)
