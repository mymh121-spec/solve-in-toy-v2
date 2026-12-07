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

    def recenter_yaw(self) -> float: ...


def _accel_angles(accel: Vec3 | dict[str, float]) -> tuple[float, float]:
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
        self.last_timestamp_ms: int | None = None
        self.roll = 0.0
        self.pitch = 0.0
        self.yaw = 0.0
        self.zero_roll = 0.0
        self.zero_pitch = 0.0
        self.initialized = False
        self._prev_aligned = {axis: 0.0 for axis in "xyz"}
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
        # Require gravity direction stability so smooth constant-rate rotation is not mistaken for rest.
        if any(statistics.pstdev([item.accel[axis] for item in samples]) > 0.28 for axis in "xyz"):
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
        self.last_timestamp_ms = None
        return {
            "roll": round(math.degrees(reference_roll), 3),
            "pitch": round(math.degrees(reference_pitch), 3),
            "yaw": 0.0,
        }

    def recenter_yaw(self) -> float:
        """Reset only yaw to 0° while keeping live roll/pitch tilt intact."""
        self.yaw = 0.0
        return 0.0

    def _set_pose(self, roll: float, pitch: float) -> None:
        """Reset the tracked pose to the given tilt with zero yaw."""
        self.roll = roll
        self.pitch = pitch
        self.yaw = 0.0
        self._prev_aligned = {axis: 0.0 for axis in "xyz"}

    def _compute_dt(self, timestamp_ms: int, received_at: int) -> float:
        """Prefer the board hardware clock to avoid USB serial buffering jitter."""
        prev_rx = self.last_received_at
        self.last_received_at = received_at
        rx_dt = 0.0 if prev_rx is None else min(0.05, max(0.001, (received_at - prev_rx) / 1000.0))

        if timestamp_ms > 0:
            prev_ts = self.last_timestamp_ms
            self.last_timestamp_ms = timestamp_ms
            if prev_ts is None:
                return rx_dt
            delta_ms = timestamp_ms - prev_ts
            if 0 < delta_ms <= 500:
                return min(0.05, max(0.0005, delta_ms / 1000.0))
            if delta_ms < 0:
                return 0.0
        return rx_dt

    def _integrate(
        self, accel: Vec3, rate: dict[str, float], dt: float, accel_is_gravity: bool
    ) -> None:
        """Advance orientation by one step using 3D ZYX Euler kinematics."""
        accel_roll, accel_pitch = _accel_angles(accel)
        sr, cr = math.sin(self.roll), math.cos(self.roll)
        sp = math.sin(self.pitch)
        cp_raw = math.cos(self.pitch)
        cp = math.copysign(max(0.15, abs(cp_raw)), cp_raw)

        roll_rate = rate["x"] + (rate["y"] * sr + rate["z"] * cr) * (sp / cp)
        pitch_rate = rate["y"] * cr - rate["z"] * sr
        yaw_rate = (rate["y"] * sr + rate["z"] * cr) / cp

        self.roll += roll_rate * dt
        self.pitch += pitch_rate * dt
        if accel_is_gravity:
            correction = 0.035 if self.stationary else 0.012
            self.roll = _blend_angle(self.roll, accel_roll, correction)
            self.pitch = _blend_angle(self.pitch, accel_pitch, correction)
        # A 6-DoF IMU has no absolute yaw reference; freeze yaw while stationary.
        if not self.stationary:
            self.yaw += yaw_rate * dt

    def process(self, packet: SensorPacket) -> dict[str, Any]:
        board_calibrated = packet.calibrated_on_board
        if board_calibrated and not self.calibrated:
            self.offset = {axis: 0.0 for axis in "xyz"}
            self.deadzone = {axis: 0.008 for axis in "xyz"}
            self.calibrated = True
            self.auto_calibrated = False

        self.packet_window.append(packet)

        # On first connection, learn a bias only after a quiet, gravity-consistent window.
        if not board_calibrated and not self.calibrated and len(self.packet_window) >= 100:
            auto_samples = list(self.packet_window)
            if self._stable_window(auto_samples):
                self._apply_calibration(auto_samples, automatic=True)

        dt = self._compute_dt(packet.timestamp_ms, packet.received_at)
        accel = packet.accel
        accel_norm = math.sqrt(sum(accel[axis] ** 2 for axis in "xyz"))
        accel_is_gravity = abs(accel_norm - self.GRAVITY) < 0.75

        corrected = {
            axis: packet.gyro[axis] - self.offset[axis]
            for axis in "xyz"
        }
        gyro_limit = max(
            0.045, min(0.11, math.sqrt(sum(value ** 2 for value in self.noise.values())) * 4.5)
        )
        computed_quiet = (
            self.calibrated
            and accel_is_gravity
            and math.sqrt(sum(value ** 2 for value in corrected.values())) < gyro_limit
        )
        quiet_now = packet.board_stationary or computed_quiet
        # Debounce entry into stillness, but leave it immediately so gestures are not swallowed.
        self.stationary_count = min(60, self.stationary_count + 1) if quiet_now else 0
        self.stationary = True if packet.board_stationary else self.stationary_count >= 18

        # Zero-angular-rate update: track residual temperature drift whenever still.
        if self.stationary:
            bias_alpha = 0.004
            for axis in "xyz":
                self.offset[axis] = (1 - bias_alpha) * self.offset[axis] + bias_alpha * packet.gyro[axis]
                corrected[axis] = packet.gyro[axis] - self.offset[axis]

        aligned = {
            axis: 0.0 if abs(corrected[axis]) <= self.deadzone[axis] else corrected[axis]
            for axis in "xyz"
        }
        if self.stationary:
            aligned = {axis: 0.0 for axis in "xyz"}

        accel_roll, accel_pitch = _accel_angles(accel)
        if not self.initialized:
            self._set_pose(accel_roll, accel_pitch)
            self._prev_aligned = dict(aligned)
            self.zero_roll, self.zero_pitch = accel_roll, accel_pitch
            self.initialized = True
        elif dt:
            rate = {
                axis: 0.5 * (self._prev_aligned[axis] + aligned[axis])
                for axis in "xyz"
            }
            self._prev_aligned = dict(aligned)
            self._integrate(accel, rate, dt, accel_is_gravity)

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
