"""Adapter exposing the Rust filter through the OrientationFilter contract."""

from __future__ import annotations

import math
from typing import Any, Sequence

from .models import SensorPacket

try:  # optional compiled extension (see rust/solve_toy_core)
    from solve_toy_core import RustMotionFilter as _RustCore
except ImportError:  # pragma: no cover - depends on the build
    _RustCore = None


def rust_available() -> bool:
    return _RustCore is not None


def _r(values: Sequence[float], digits: int) -> dict[str, float]:
    return {axis: round(value, digits) for axis, value in zip("xyz", values)}


class RustMotionFilter:
    """Same behaviour as PythonMotionFilter, numeric core written in Rust."""

    def __init__(self) -> None:
        if _RustCore is None:
            raise RuntimeError("solve_toy_core Rust extension is not installed")
        self._core = _RustCore()

    def process(self, packet: SensorPacket) -> dict[str, Any]:
        (aligned, roll, pitch, yaw, stationary, calibrated, auto, offset, deadzone) = self._core.process(
            packet.accel.x,
            packet.accel.y,
            packet.accel.z,
            packet.gyro.x,
            packet.gyro.y,
            packet.gyro.z,
            packet.timestamp_ms,
            packet.received_at,
            packet.calibrated_on_board,
            packet.board_stationary,
        )
        return {
            "gyro_aligned": _r(aligned, 5),
            "orientation": {
                "roll": round(math.degrees(roll), 3),
                "pitch": round(math.degrees(pitch), 3),
                "yaw": round(math.degrees(yaw), 3),
            },
            "stationary": stationary,
            "calibrated": calibrated,
            "calibration": {
                "location": "board" if packet.calibrated_on_board else "computer",
                "automatic": auto,
                "gyro_offset": _r(offset, 6),
                "deadzone": _r(deadzone, 6),
            },
        }

    def manual_calibrate(self, samples: Sequence[SensorPacket]) -> dict[str, Any]:
        rows = [(*s.accel.as_tuple(), *s.gyro.as_tuple()) for s in samples[-120:]]
        count, offset, deadzone, zero_roll, zero_pitch = self._core.manual_calibrate(rows)
        return {
            "samples": count,
            "gyro_offset": _r(offset, 6),
            "deadzone": _r(deadzone, 6),
            "accel_reference_deg": {
                "roll": round(math.degrees(zero_roll), 3),
                "pitch": round(math.degrees(zero_pitch), 3),
            },
        }

    def zero_pose(self, samples: Sequence[SensorPacket]) -> dict[str, float]:
        roll, pitch = self._core.zero_pose([s.accel.as_tuple() for s in samples[-120:]])
        return {
            "roll": round(math.degrees(roll), 3),
            "pitch": round(math.degrees(pitch), 3),
            "yaw": 0.0,
        }

    def recenter_yaw(self) -> float:
        return float(self._core.recenter_yaw())
