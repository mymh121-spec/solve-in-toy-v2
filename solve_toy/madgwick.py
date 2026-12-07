"""Madgwick gradient-descent orientation filter (6-DoF IMU variant)."""

from __future__ import annotations

import math

from .models import Vec3
from .motion_filter import PythonMotionFilter


def _euler_to_quat(roll: float, pitch: float, yaw: float) -> tuple[float, float, float, float]:
    cr, sr = math.cos(roll / 2), math.sin(roll / 2)
    cp, sp = math.cos(pitch / 2), math.sin(pitch / 2)
    cy, sy = math.cos(yaw / 2), math.sin(yaw / 2)
    return (
        cr * cp * cy + sr * sp * sy,
        sr * cp * cy - cr * sp * sy,
        cr * sp * cy + sr * cp * sy,
        cr * cp * sy - sr * sp * cy,
    )


def _quat_to_euler(q: tuple[float, float, float, float]) -> tuple[float, float, float]:
    w, x, y, z = q
    roll = math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y))
    pitch = math.asin(max(-1.0, min(1.0, 2 * (w * y - z * x))))
    yaw = math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
    return roll, pitch, yaw


class MadgwickMotionFilter(PythonMotionFilter):
    """Reuses bias/stationary/calibration logic, swaps the orientation update.

    beta trades gyro trust for accelerometer correction; it is raised while the
    board is stationary so tilt converges quickly after a movement.
    """

    LINEAR_BELOW = 0.1

    def __init__(self, beta_moving: float = 0.06, beta_still: float = 0.4) -> None:
        super().__init__()
        self.beta_moving = beta_moving
        self.beta_still = beta_still
        self._q = (1.0, 0.0, 0.0, 0.0)
        self._last_wrapped_yaw = 0.0

    def _set_pose(self, roll: float, pitch: float) -> None:
        super()._set_pose(roll, pitch)
        self._q = _euler_to_quat(roll, pitch, 0.0)
        self._last_wrapped_yaw = 0.0

    def recenter_yaw(self) -> float:
        super().recenter_yaw()
        self._q = _euler_to_quat(self.roll, self.pitch, 0.0)
        self._last_wrapped_yaw = 0.0
        return 0.0

    def _integrate(
        self, accel: Vec3, aligned: dict[str, float], dt: float, accel_is_gravity: bool
    ) -> None:
        q0, q1, q2, q3 = self._q
        gx, gy, gz = aligned["x"], aligned["y"], aligned["z"]

        dq0 = 0.5 * (-q1 * gx - q2 * gy - q3 * gz)
        dq1 = 0.5 * (q0 * gx + q2 * gz - q3 * gy)
        dq2 = 0.5 * (q0 * gy - q1 * gz + q3 * gx)
        dq3 = 0.5 * (q0 * gz + q1 * gy - q2 * gx)

        norm = math.sqrt(accel.x**2 + accel.y**2 + accel.z**2)
        if accel_is_gravity and norm > 0:
            ax, ay, az = accel.x / norm, accel.y / norm, accel.z / norm
            s0 = 4 * q0 * q2 * q2 + 2 * q2 * ax + 4 * q0 * q1 * q1 - 2 * q1 * ay
            s1 = (
                4 * q1 * q3 * q3 - 2 * q3 * ax + 4 * q0 * q0 * q1 - 2 * q0 * ay
                - 4 * q1 + 8 * q1**3 + 8 * q1 * q2 * q2 + 4 * q1 * az
            )
            s2 = (
                4 * q0 * q0 * q2 + 2 * q0 * ax + 4 * q2 * q3 * q3 - 2 * q3 * ay
                - 4 * q2 + 8 * q2 * q1 * q1 + 8 * q2**3 + 4 * q2 * az
            )
            s3 = 4 * q1 * q1 * q3 - 2 * q1 * ax + 4 * q2 * q2 * q3 - 2 * q2 * ay
            s_norm = math.sqrt(s0 * s0 + s1 * s1 + s2 * s2 + s3 * s3)
            if s_norm > 0:
                beta = self.beta_still if self.stationary else self.beta_moving
                # Normalized step like the reference algorithm, but linear near
                # zero error so the estimate settles instead of chattering.
                scale = beta / max(s_norm, self.LINEAR_BELOW)
                dq0 -= scale * s0
                dq1 -= scale * s1
                dq2 -= scale * s2
                dq3 -= scale * s3

        q0, q1, q2, q3 = q0 + dq0 * dt, q1 + dq1 * dt, q2 + dq2 * dt, q3 + dq3 * dt
        q_norm = math.sqrt(q0 * q0 + q1 * q1 + q2 * q2 + q3 * q3)
        q = (q0 / q_norm, q1 / q_norm, q2 / q_norm, q3 / q_norm)

        roll, pitch, wrapped_yaw = _quat_to_euler(q)
        if self.stationary:
            # No absolute yaw reference on a 6-DoF IMU: hold yaw while still.
            q = _euler_to_quat(roll, pitch, self._last_wrapped_yaw)
            wrapped_yaw = self._last_wrapped_yaw
        else:
            delta = (wrapped_yaw - self._last_wrapped_yaw + math.pi) % (2 * math.pi) - math.pi
            self.yaw += delta
        self._last_wrapped_yaw = wrapped_yaw
        self._q = q
        self.roll, self.pitch = roll, pitch
