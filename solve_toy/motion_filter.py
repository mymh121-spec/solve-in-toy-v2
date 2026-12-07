"""Gyro bias estimation and complementary orientation filter."""

from __future__ import annotations

import math
import statistics
from collections import deque
from typing import Any, Protocol, Sequence

from .models import SensorPacket, Vec3


class OrientationFilter(Protocol):
    """Contract every orientation backend (Python, Rust, ...) must satisfy."""

    def process(self, packet: SensorPacket) -> dict[str, Any]: ...

    def manual_calibrate(self, samples: Sequence[SensorPacket]) -> dict[str, Any]: ...

    def zero_pose(self, samples: Sequence[SensorPacket]) -> dict[str, float]: ...


def _accel_angles(accel: Vec3) -> tuple[float, float]:
    """Return accelerometer roll/pitch in radians."""
    roll = math.atan2(accel["y"], accel["z"])
    pitch = math.atan2(-accel["x"], math.hypot(accel["y"], accel["z"]))
    return roll, pitch


def _blend_angle(current: float, target: float, target_weight: float) -> float:
    """Blend angles while taking the shortest path across +/- pi."""
    delta = (target - current + math.pi) % (2 * math.pi) - math.pi
    return current + delta * target_weight


class PythonMotionFilter:
    """Stationary-aware gyro bias estimator and 6-DoF complementary filter."""

    GRAVITY = 9.80665

    def __init__(self) -> None:
        self.offset = {axis: 0.0 for axis in "xyz"}
        self.noise = {axis: 0.006 for axis in "xyz"}
        self.deadzone = {axis: 0.012 for axis in "xyz"}
        self.calibrated = False
        self.auto_calibrated = False
        self.stationary = False
        self.stationary_count = 0
        self.last_received_at: int | None = None
        self.roll = 0.0
        self.pitch = 0.0
        self.yaw = 0.0
        self.zero_roll = 0.0
        self.zero_pitch = 0.0
        self.initialized = False
        self.packet_window: deque[SensorPacket] = deque(maxlen=120)

    @staticmethod
    def _robust_noise(values: list[float]) -> float:
        center = statistics.median(values)
        mad = statistics.median(abs(value - center) for value in values)
        return max(0.001, mad * 1.4826)

    @staticmethod
    def _stable_window(samples: Sequence[SensorPacket]) -> bool:
        if len(samples) < 40:
            return False
        accel_norms = [math.sqrt(sum(item.accel[axis] ** 2 for axis in "xyz")) for item in samples]
        if abs(statistics.median(accel_norms) - PythonMotionFilter.GRAVITY) > 1.1:
            return False
        if statistics.pstdev(accel_norms) > 0.28:
            return False
        return all(
            statistics.pstdev([item.gyro[axis] for item in samples]) < 0.028
            for axis in "xyz"
        )

    def _apply_calibration(self, samples: Sequence[SensorPacket], automatic: bool) -> None:
        for axis in "xyz":
            values = [item.gyro[axis] for item in samples]
            self.offset[axis] = statistics.median(values)
            self.noise[axis] = self._robust_noise(values)
            self.deadzone[axis] = min(0.05, max(0.008, self.noise[axis] * 3.5))

        rolls, pitches = zip(*(_accel_angles(item.accel) for item in samples))
        self.zero_roll = statistics.median(rolls)
        self.zero_pitch = statistics.median(pitches)
        self._set_pose(self.zero_roll, self.zero_pitch)
        self.initialized = True
        self.calibrated = True
        self.auto_calibrated = automatic
        self.stationary = True
        self.stationary_count = 30

    def manual_calibrate(self, samples: Sequence[SensorPacket]) -> dict[str, Any]:
        window = samples[-120:]
        if len(window) < 40:
            raise ValueError("정렬하려면 해당 센서를 1초 이상 연결해 주세요.")
        if not self._stable_window(window):
            raise ValueError("센서가 움직이고 있습니다. 평평하게 두고 1초 후 다시 정렬해 주세요.")
        self._apply_calibration(window, automatic=False)
        return {
            "samples": len(window),
            "gyro_offset": {axis: round(self.offset[axis], 6) for axis in "xyz"},
            "deadzone": {axis: round(self.deadzone[axis], 6) for axis in "xyz"},
            "accel_reference_deg": {
                "roll": round(math.degrees(self.zero_roll), 3),
                "pitch": round(math.degrees(self.zero_pitch), 3),
            },
        }

    def zero_pose(self, samples: Sequence[SensorPacket]) -> dict[str, float]:
        """Make the board's current stationary pose the displayed level (0 degrees)."""
        window = samples[-120:]
        if not window:
            raise ValueError("기준 자세를 설정할 센서 데이터가 없습니다.")

        # Use the median acceleration vector so one noisy sample cannot tilt the
        # reference. Gyro bias is calibrated on the board; this is the separate
        # pose/reference part of the same web calibration action.
        reference_accel = {
            axis: statistics.median(item.accel[axis] for item in window)
            for axis in "xyz"
        }
        reference_roll, reference_pitch = _accel_angles(reference_accel)
        self._set_pose(reference_roll, reference_pitch)
        self.zero_roll = reference_roll
        self.zero_pitch = reference_pitch
        self.initialized = True
        self.last_received_at = None
        return {
            "roll": round(math.degrees(reference_roll), 3),
            "pitch": round(math.degrees(reference_pitch), 3),
            "yaw": 0.0,
        }

    def _set_pose(self, roll: float, pitch: float) -> None:
        """Reset the tracked pose to the given tilt with zero yaw."""
        self.roll = roll
        self.pitch = pitch
        self.yaw = 0.0

    def _integrate(
        self, accel: Vec3, aligned: dict[str, float], dt: float, accel_is_gravity: bool
    ) -> None:
        """Advance the orientation by one step (complementary filter)."""
        accel_roll, accel_pitch = _accel_angles(accel)
        self.roll += aligned["x"] * dt
        self.pitch += aligned["y"] * dt
        # Accelerometer corrects roll/pitch drift only when its magnitude resembles gravity.
        if accel_is_gravity:
            correction = 0.035 if self.stationary else 0.012
            self.roll = _blend_angle(self.roll, accel_roll, correction)
            self.pitch = _blend_angle(self.pitch, accel_pitch, correction)
        # A 6-DoF IMU has no absolute yaw reference; freeze yaw while stationary.
        if not self.stationary:
            self.yaw += aligned["z"] * dt

    def process(self, packet: SensorPacket) -> dict[str, Any]:
        board_calibrated = packet.calibrated_on_board
        if board_calibrated and not self.calibrated:
            self.offset = {axis: 0.0 for axis in "xyz"}
            self.deadzone = {axis: 0.0 for axis in "xyz"}
            self.calibrated = True
            self.auto_calibrated = False

        self.packet_window.append(packet)

        # On first connection, learn a bias only after a quiet, gravity-consistent window.
        if not board_calibrated and not self.calibrated and len(self.packet_window) >= 100:
            auto_samples = list(self.packet_window)
            if self._stable_window(auto_samples):
                self._apply_calibration(auto_samples, automatic=True)

        now = packet.received_at
        dt = 0.0 if self.last_received_at is None else min(0.05, max(0.001, (now - self.last_received_at) / 1000))
        self.last_received_at = now
        accel = packet.accel
        accel_norm = math.sqrt(sum(accel[axis] ** 2 for axis in "xyz"))
        accel_is_gravity = abs(accel_norm - self.GRAVITY) < 0.75

        corrected = {
            axis: packet.gyro[axis] if board_calibrated else packet.gyro[axis] - self.offset[axis]
            for axis in "xyz"
        }
        gyro_limit = max(0.045, min(0.11, math.sqrt(sum(value ** 2 for value in self.noise.values())) * 4.5))
        quiet_now = (
            packet.board_stationary
            if board_calibrated
            else self.calibrated
            and accel_is_gravity
            and math.sqrt(sum(value ** 2 for value in corrected.values())) < gyro_limit
        )
        # Debounce entry into stillness, but leave it immediately so gestures are not swallowed.
        self.stationary_count = min(60, self.stationary_count + 1) if quiet_now else 0
        self.stationary = quiet_now if board_calibrated else self.stationary_count >= 18

        # Zero-angular-rate update: slowly follow temperature-dependent bias while still.
        if self.stationary and not board_calibrated:
            bias_alpha = 0.004
            for axis in "xyz":
                self.offset[axis] = (1 - bias_alpha) * self.offset[axis] + bias_alpha * packet.gyro[axis]
                corrected[axis] = packet.gyro[axis] - self.offset[axis]

        aligned = (
            dict(corrected)
            if board_calibrated
            else {
                axis: 0.0 if abs(corrected[axis]) <= self.deadzone[axis] else corrected[axis]
                for axis in "xyz"
            }
        )
        if self.stationary:
            aligned = {axis: 0.0 for axis in "xyz"}

        accel_roll, accel_pitch = _accel_angles(accel)
        if not self.initialized:
            self._set_pose(accel_roll, accel_pitch)
            self.zero_roll, self.zero_pitch = accel_roll, accel_pitch
            self.initialized = True
        elif dt:
            self._integrate(accel, aligned, dt, accel_is_gravity)

        return {
            "gyro_aligned": {axis: round(aligned[axis], 5) for axis in "xyz"},
            "orientation": {
                "roll": round(math.degrees(self.roll - self.zero_roll), 3),
                "pitch": round(math.degrees(self.pitch - self.zero_pitch), 3),
                "yaw": round(math.degrees(self.yaw), 3),
            },
            "stationary": self.stationary,
            "calibrated": self.calibrated,
            "calibration": {
                "location": "board" if board_calibrated else "computer",
                "automatic": self.auto_calibrated,
                "gyro_offset": {axis: round(self.offset[axis], 6) for axis in "xyz"},
                "deadzone": {axis: round(self.deadzone[axis], 6) for axis in "xyz"},
            },
        }
