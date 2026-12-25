"""Immutable value objects shared by every layer."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True, slots=True)
class Vec3:
    """A 3-axis sample (accel in m/s^2 or gyro in rad/s)."""

    x: float
    y: float
    z: float

    def __getitem__(self, axis: str) -> float:
        if axis not in ("x", "y", "z"):
            raise KeyError(axis)
        return getattr(self, axis)

    def as_dict(self) -> dict[str, float]:
        return {"x": self.x, "y": self.y, "z": self.z}

    def as_tuple(self) -> tuple[float, float, float]:
        return (self.x, self.y, self.z)


@dataclass(frozen=True, slots=True)
class SensorPacket:
    """One normalized IMU reading from a board."""

    board: str
    seq: int
    timestamp_ms: int
    received_at: int
    accel: Vec3
    gyro: Vec3
    board_calibration_capable: bool = False
    calibrated_on_board: bool = False
    board_stationary: bool = False
    extra: Mapping[str, Any] = field(default_factory=dict)
    numbered: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "sensor",
            "board": self.board,
            "seq": self.seq,
            "timestamp_ms": self.timestamp_ms,
            "received_at": self.received_at,
            "accel": self.accel.as_dict(),
            "gyro": self.gyro.as_dict(),
            "board_calibration_capable": self.board_calibration_capable,
            "calibrated_on_board": self.calibrated_on_board,
            "board_stationary": self.board_stationary,
            **self.extra,
        }
