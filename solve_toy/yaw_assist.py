"""UX-level 6-axis yaw drift mitigation: instant recenter, soft center, edge clamp, and drift health."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any


@dataclass
class YawAssistConfig:
    """Runtime-tunable UX assist options shared across boards."""

    # Gently pull yaw toward 0° only during low-energy handheld sway (never while rigid on a desk).
    soft_center: bool = True
    soft_center_deg_per_s: float = 3.5
    # Optional console-style "mousepad edge": turning past +/- limit shifts the reference frame.
    edge_clamp: bool = False
    edge_clamp_deg: float = 75.0

    def update_from(self, payload: dict[str, Any]) -> None:
        if "soft_center" in payload:
            if not isinstance(payload["soft_center"], bool):
                raise ValueError("soft_center는 불리언이어야 합니다.")
            self.soft_center = payload["soft_center"]
        if "soft_center_deg_per_s" in payload:
            rate = float(payload["soft_center_deg_per_s"])
            if not math.isfinite(rate) or not (0.0 <= rate <= 30.0):
                raise ValueError("soft_center_deg_per_s는 0~30 범위여야 합니다.")
            self.soft_center_deg_per_s = round(rate, 2)
        if "edge_clamp" in payload:
            if not isinstance(payload["edge_clamp"], bool):
                raise ValueError("edge_clamp는 불리언이어야 합니다.")
            self.edge_clamp = payload["edge_clamp"]
        if "edge_clamp_deg" in payload:
            limit = float(payload["edge_clamp_deg"])
            if not math.isfinite(limit) or not (20.0 <= limit <= 180.0):
                raise ValueError("edge_clamp_deg는 20~180 범위여야 합니다.")
            self.edge_clamp_deg = round(limit, 1)

    def as_dict(self) -> dict[str, Any]:
        return {
            "soft_center": self.soft_center,
            "soft_center_deg_per_s": self.soft_center_deg_per_s,
            "edge_clamp": self.edge_clamp,
            "edge_clamp_deg": self.edge_clamp_deg,
        }


class YawAssist:
    """Per-board UX post-processor that hides 6-DoF yaw drift without faking a magnetometer."""

    IDLE_SWAY_MAX_RAD_S = 0.32  # ~18 deg/s: subtle handheld sway, well below intentional swings

    def __init__(self) -> None:
        now_ms = round(time.time() * 1000)
        self.offset_deg = 0.0
        self.last_raw_yaw_deg: float | None = None
        self.last_at_ms: int | None = None
        self.recentered_at_ms: int = now_ms
        self.travel_deg = 0.0
        self.recenter_count = 0

    def reset(self, now_ms: int | None = None, count_event: bool = True) -> None:
        self.offset_deg = 0.0
        self.last_raw_yaw_deg = 0.0
        self.travel_deg = 0.0
        self.recentered_at_ms = round(time.time() * 1000) if now_ms is None else now_ms
        if count_event:
            self.recenter_count += 1

    def apply(
        self,
        raw_yaw_deg: float,
        gyro_aligned: dict[str, float],
        stationary: bool,
        received_at_ms: int,
        config: YawAssistConfig,
    ) -> tuple[float, dict[str, Any]]:
        dt = (
            0.0
            if self.last_at_ms is None
            else min(0.1, max(0.0, (received_at_ms - self.last_at_ms) / 1000.0))
        )
        self.last_at_ms = received_at_ms

        if self.last_raw_yaw_deg is not None:
            delta_yaw = abs(raw_yaw_deg - self.last_raw_yaw_deg)
            if not stationary:
                self.travel_deg += delta_yaw
        self.last_raw_yaw_deg = raw_yaw_deg

        yaw_deg = raw_yaw_deg - self.offset_deg

        # 1. Screen-edge mousepad push: over-rotation shifts the reference so returning forward hits 0°.
        if config.edge_clamp:
            limit = config.edge_clamp_deg
            if yaw_deg > limit:
                self.offset_deg += yaw_deg - limit
                yaw_deg = limit
            elif yaw_deg < -limit:
                self.offset_deg += yaw_deg + limit
                yaw_deg = -limit

        # 2. Opportunistic soft center: during gentle handheld sway (never while rigid on a desk),
        #    nudge yaw smoothly toward 0° so slow cumulative drift disappears invisibly.
        gyro_speed = math.sqrt(sum(gyro_aligned[axis] ** 2 for axis in "xyz"))
        if (
            config.soft_center
            and not stationary
            and dt > 0.0
            and 0.0 < gyro_speed < self.IDLE_SWAY_MAX_RAD_S
            and abs(yaw_deg) > 0.05
        ):
            weight = 1.0 - (gyro_speed / self.IDLE_SWAY_MAX_RAD_S)
            max_step = config.soft_center_deg_per_s * weight * dt
            correction = math.copysign(min(abs(yaw_deg), max_step), yaw_deg)
            self.offset_deg += correction
            yaw_deg -= correction
            self.travel_deg = max(0.0, self.travel_deg - abs(correction) * 4.0)

        return round(yaw_deg, 3), self.health(raw_yaw_deg, yaw_deg, received_at_ms)

    def health(
        self, raw_yaw_deg: float = 0.0, assisted_yaw_deg: float = 0.0, now_ms: int | None = None
    ) -> dict[str, Any]:
        ref_ms = round(time.time() * 1000) if now_ms is None else now_ms
        age_s = max(0.0, (ref_ms - self.recentered_at_ms) / 1000.0)
        # Drift risk grows primarily with active turning (scale/axis coupling error) and active time.
        turn_wear = self.travel_deg / 2400.0
        time_wear = age_s / 300.0
        confidence = round(max(0.0, min(1.0, 1.0 - max(turn_wear, time_wear * 0.6 + turn_wear * 0.5))), 3)
        if confidence >= 0.6:
            level = "good"
        elif confidence >= 0.25:
            level = "fair"
        else:
            level = "recenter"
        return {
            "yaw_raw_deg": round(raw_yaw_deg, 3),
            "yaw_offset_deg": round(self.offset_deg, 3),
            "yaw_deg": round(assisted_yaw_deg, 3),
            "age_s": round(age_s, 1),
            "travel_deg": round(self.travel_deg, 1),
            "confidence": confidence,
            "level": level,
            "recenter_count": self.recenter_count,
        }
