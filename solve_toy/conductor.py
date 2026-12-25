"""6-axis IMU conducting analyzer (yaw-drift-invariant BPM, dynamics, and section cues).

Conducting relies purely on:
1. Ictus (beat turnaround) timing from linear acceleration & pitch-rate reversals -> BPM
2. Peak angular/linear stroke energy -> Dynamics (pp, p, mp, mf, f, ff)
3. Momentary horizontal angular velocity (gz) -> Section cue (strings / tutti / brass)

Absolute yaw angle is never used, so 6-DoF yaw drift has zero effect on musical control.
"""

from __future__ import annotations

import math
import statistics
from collections import deque
from dataclasses import dataclass
from typing import Any

from .models import SensorPacket

GRAVITY = 9.80665
MIN_BEAT_INTERVAL_MS = 260   # ~230 BPM ceiling
MAX_BEAT_INTERVAL_MS = 1650  # ~36 BPM floor
MAX_SAMPLE_GAP_MS = 250     # Never infer a turnaround across a missing quarter second.
MAX_DOWNSTROKE_MS = 1000    # A half-cycle at 40 BPM takes 750 ms.


def dynamics_from_energy(peak_energy: float) -> tuple[str, float]:
    """Map stroke energy (rad/s + linear g blend) to musical dynamics and normalized gain."""
    if peak_energy < 0.85:
        return "pp", 0.24
    if peak_energy < 1.65:
        return "p", 0.38
    if peak_energy < 2.65:
        return "mp", 0.54
    if peak_energy < 3.85:
        return "mf", 0.72
    if peak_energy < 5.20:
        return "f", 0.88
    return "ff", 1.0


@dataclass
class BeatEvent:
    beat_in_bar: int
    bpm: float
    dynamics: str
    gain: float
    cue: str
    timestamp_ms: int
    interval_ms: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "beat_in_bar": self.beat_in_bar,
            "bpm": round(self.bpm, 1),
            "dynamics": self.dynamics,
            "gain": round(self.gain, 3),
            "cue": self.cue,
            "timestamp_ms": self.timestamp_ms,
            "interval_ms": self.interval_ms,
        }


class ConductingAnalyzer:
    """Extracts real-time tempo (BPM), dynamics, and orchestra section cues from 6-DoF motion."""

    DOWNSTROKE_ARM_RAD_S = 1.15
    LINEAR_ICTUS_MS2 = 2.4

    def __init__(self, beats_per_bar: int = 4, initial_bpm: float = 100.0) -> None:
        self.beats_per_bar = beats_per_bar
        self.initial_bpm = initial_bpm
        self.total_beats = 0
        self.rejected_beats = 0
        self.expired_strokes = 0
        self._intervals_ms: deque[int] = deque(maxlen=5)
        self.reset_phrase()

    def reset_phrase(self) -> None:
        """Forget motion and timing across stream changes, keeping session counters."""
        self.bpm = self.initial_bpm
        self.dynamics = "mf"
        self.gain = 0.72
        self.cue = "tutti"
        self.beat_in_bar = 0
        self._intervals_ms.clear()
        self._last_beat_ms: int | None = None
        self._last_sample_ms: int | None = None
        self._hardware_time = False
        self._armed_at: int | None = None
        self._wait_for_release = False
        self._stroke_peak_energy = 0.0
        self._stroke_peak_gz = 0.0

    def observe(
        self,
        packet: SensorPacket,
        gyro_aligned: dict[str, float] | None = None,
    ) -> BeatEvent | None:
        """Feed one IMU packet; returns a BeatEvent when an ictus turnaround is detected."""
        if (
            str(packet.extra.get("mode_id", "")).strip().lower() == "shortcut"
            or packet.extra.get("firmware_calibration") in ("calibrating", "error")
        ):
            if self._last_sample_ms is not None:
                self.reset_phrase()
            return None

        hardware_time = packet.timestamp_ms > 0
        now_ms = packet.timestamp_ms if hardware_time else packet.received_at
        if self._last_sample_ms is not None:
            gap = now_ms - self._last_sample_ms
            if self._hardware_time != hardware_time or gap < 0:
                self.reset_phrase()
            elif self._armed_at is not None and gap > MAX_SAMPLE_GAP_MS:
                self._armed_at = None
                self.expired_strokes += 1
        self._last_sample_ms = now_ms
        self._hardware_time = hardware_time

        gx = gyro_aligned["x"] if gyro_aligned else packet.gyro.x
        gy = gyro_aligned["y"] if gyro_aligned else packet.gyro.y
        gz = gyro_aligned["z"] if gyro_aligned else packet.gyro.z

        if self._armed_at is not None and now_ms - self._armed_at > MAX_DOWNSTROKE_MS:
            self._armed_at = None
            self.expired_strokes += 1
            self._wait_for_release = True
        if self._wait_for_release:
            self._wait_for_release = gy > 0.05
            return None
        if self._armed_at is None and gy < self.DOWNSTROKE_ARM_RAD_S:
            return None

        accel_norm = math.hypot(packet.accel.x, packet.accel.y, packet.accel.z)
        linear_g = abs(accel_norm - GRAVITY) / GRAVITY
        gyro_speed = math.hypot(gx, gy, gz)
        energy = gyro_speed + linear_g * 2.2

        # Arm on downward baton motion (positive gy = nose pitching down)
        if self._armed_at is None:
            self._armed_at = now_ms
            self._stroke_peak_energy = energy
            self._stroke_peak_gz = gz
        else:
            if energy > self._stroke_peak_energy:
                self._stroke_peak_energy = energy
            if abs(gz) > abs(self._stroke_peak_gz):
                self._stroke_peak_gz = gz

        # Ictus fires once the armed downstroke reaches its bottom turnaround (gy <= 0.05)
        # or on a sharp upward linear rebound impulse.
        rebound = (
            gy <= 0.05
            or (abs(accel_norm - GRAVITY) >= self.LINEAR_ICTUS_MS2 and gy <= 0.35)
        )
        if not rebound:
            return None

        # Consume every turnaround, even a rejected one. A later idle sample
        # must never complete the same stroke after the refractory period.
        self._armed_at = None
        interval_ms = None
        if self._last_beat_ms is not None:
            dt_ms = now_ms - self._last_beat_ms
            if dt_ms < MIN_BEAT_INTERVAL_MS:
                self.rejected_beats += 1
                return None
            if dt_ms <= MAX_BEAT_INTERVAL_MS:
                interval_ms = dt_ms
                self._intervals_ms.append(dt_ms)
                median_ms = statistics.median(self._intervals_ms)
                target_bpm = max(40.0, min(210.0, 60000.0 / median_ms))
                self.bpm = round(self.bpm * 0.35 + target_bpm * 0.65, 1)
            else:
                # Conducting paused for > 1.65s: start a fresh phrase cleanly on beat 1.
                self._intervals_ms.clear()
                self.beat_in_bar = 0
                self.bpm = self.initial_bpm

        self._last_beat_ms = now_ms

        self.dynamics, self.gain = dynamics_from_energy(self._stroke_peak_energy)
        if self._stroke_peak_gz >= 1.6:
            self.cue = "strings"
        elif self._stroke_peak_gz <= -1.6:
            self.cue = "brass"
        else:
            self.cue = "tutti"

        self.beat_in_bar = (self.beat_in_bar % self.beats_per_bar) + 1
        self.total_beats += 1

        return BeatEvent(
            beat_in_bar=self.beat_in_bar,
            bpm=self.bpm,
            dynamics=self.dynamics,
            gain=self.gain,
            cue=self.cue,
            timestamp_ms=now_ms,
            interval_ms=interval_ms,
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "bpm": round(self.bpm, 1),
            "dynamics": self.dynamics,
            "gain": round(self.gain, 3),
            "cue": self.cue,
            "beat_in_bar": self.beat_in_bar,
            "total_beats": self.total_beats,
            "interval_ms": self._intervals_ms[-1] if self._intervals_ms else None,
            "rejected_beats": self.rejected_beats,
            "expired_strokes": self.expired_strokes,
        }
