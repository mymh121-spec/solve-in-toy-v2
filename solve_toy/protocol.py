"""Sensor packet validation and parsing."""

from __future__ import annotations

import json
import math
import time
from typing import Any

from .models import SensorPacket, Vec3

G_TO_MS2 = 9.80665


def _axis(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("invalid axis")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError("axis out of range") from exc
    # Leave headroom for squared magnitudes in both orientation backends.
    if not math.isfinite(number) or abs(number) > 1e100:
        raise ValueError("axis out of range")
    return number


def _number(value: Any) -> float:
    return round(_axis(value), 4)


def _counter(value: Any) -> int:
    """Preserve legacy integer strings without truncating fractions or overflowing i64."""
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("invalid sensor counter")
    return value


def _flag(value: Any) -> bool:
    if type(value) not in (bool, int) or value not in (0, 1):
        raise ValueError("expected boolean or 0/1")
    return bool(value)


def _vec(x: Any, y: Any, z: Any) -> Vec3:
    return Vec3(_number(x), _number(y), _number(z))


def _resolve_board(value: dict[str, Any]) -> str:
    raw_board = value.get("board", value.get("board_id", ""))
    if type(raw_board) not in (str, int):
        raise ValueError("invalid board")
    board = str(raw_board).strip().upper()
    if not board:
        # andrew.ino identifies the side via hand/device_id instead of board.
        hand = str(value.get("hand", "")).strip().upper()
        device_id = str(value.get("device_id", "")).strip().lower()
        if hand in {"L", "LEFT"} or device_id.endswith("-left"):
            board = "LEFT"
        elif hand in {"R", "RIGHT"} or device_id.endswith("-right"):
            board = "RIGHT"
    if not board or len(board) > 24:
        raise ValueError("invalid board")
    return board


def _from_firmware(value: dict[str, Any], board: str, imu: dict[str, Any]) -> SensorPacket:
    """andrew.ino format: g and deg/s units, converted to m/s^2 and rad/s."""
    calibration = str(value.get("calibration", "")).strip().lower()
    return SensorPacket(
        board=board,
        seq=_counter(value.get("seq", 0)),
        numbered="seq" in value,
        timestamp_ms=_counter(value.get("ts_ms", value.get("timestamp_ms", 0))),
        received_at=round(time.time() * 1000),
        accel=_vec(
            _axis(imu["ax_g"]) * G_TO_MS2,
            _axis(imu["ay_g"]) * G_TO_MS2,
            _axis(imu["az_g"]) * G_TO_MS2,
        ),
        gyro=_vec(
            math.radians(_axis(imu["gx_dps"])),
            math.radians(_axis(imu["gy_dps"])),
            math.radians(_axis(imu["gz_dps"])),
        ),
        board_calibration_capable=True,
        calibrated_on_board=calibration == "ready",
        board_stationary=_flag(value.get("stationary", False)),
        extra={
            "mode_id": str(value.get("mode_id", "raw")),
            "zero_valid": _flag(value.get("zero_valid", False)),
            "updown_count": _counter(value.get("updown_count", 0)),
            "easter": _flag(value.get("easter", False)),
            "firmware_calibration": calibration or "unknown",
            "device_id": str(value.get("device_id", "")).strip().lower(),
        },
    )


def _from_legacy(value: dict[str, Any], board: str) -> SensorPacket:
    """Original dashboard format: board plus m/s^2 and rad/s values."""
    accel = value.get("accel", {})
    gyro = value.get("gyro", {})
    if not isinstance(accel, dict) or not isinstance(gyro, dict):
        raise ValueError("accel and gyro must be objects")
    extra: dict[str, Any] = {}
    raw_gyro = value.get("gyro_raw")
    if isinstance(raw_gyro, dict) and all(axis in raw_gyro for axis in "xyz"):
        extra["gyro_raw"] = {axis: _number(raw_gyro[axis]) for axis in "xyz"}
    if "mode_id" in value:
        extra["mode_id"] = str(value["mode_id"])
    if "zero_valid" in value:
        extra["zero_valid"] = _flag(value["zero_valid"])
    if "updown_count" in value:
        extra["updown_count"] = _counter(value["updown_count"])
    if "easter" in value:
        extra["easter"] = _flag(value["easter"])
    return SensorPacket(
        board=board,
        seq=_counter(value.get("seq", 0)),
        numbered="seq" in value,
        timestamp_ms=_counter(value.get("timestamp_ms", 0)),
        received_at=round(time.time() * 1000),
        accel=_vec(accel["x"], accel["y"], accel["z"]),
        gyro=_vec(gyro["x"], gyro["y"], gyro["z"]),
        board_calibration_capable="calibrated_on_board" in value,
        calibrated_on_board=_flag(value.get("calibrated_on_board", False)),
        board_stationary=_flag(value.get("stationary", False)),
        extra=extra,
    )


def normalize_packet(value: Any) -> SensorPacket:
    """Validate and normalize one sensor packet from either wire format."""
    if not isinstance(value, dict):
        raise ValueError("packet must be an object")
    board = _resolve_board(value)
    imu = value.get("imu")
    if value.get("type") == "imu" and isinstance(imu, dict):
        return _from_firmware(value, board, imu)
    return _from_legacy(value, board)


def parse_sensor_line(line: str) -> SensorPacket:
    """Parse NDJSON or the legacy BOARD,ax,ay,az,gx,gy,gz CSV format."""
    text = line.strip()
    if not text:
        raise ValueError("empty line")
    if text.startswith("{"):
        return normalize_packet(json.loads(text))

    parts = [part.strip() for part in text.split(",")]
    if len(parts) != 7:
        raise ValueError("not a sensor packet")
    return normalize_packet(
        {
            "board": parts[0],
            "accel": dict(zip("xyz", parts[1:4])),
            "gyro": dict(zip("xyz", parts[4:7])),
        }
    )
