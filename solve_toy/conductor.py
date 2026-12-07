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

    def as_dict(self) -> dict[str, Any]:
        return {
            "beat_in_bar": self.beat_in_bar,
            "bpm": round(self.bpm, 1),
            "dynamics": self.dynamics,
            "gain": round(self.gain, 3),
            "cue": self.cue,
            "timestamp_ms": self.timestamp_ms,
        }


class ConductingAnalyzer:
    """Extracts real-time tempo (BPM), dynamics, and orchestra section cues from 6-DoF motion."""

    DOWNSTROKE_ARM_RAD_S = 1.15
    LINEAR_ICTUS_MS2 = 2.4

    def __init__(self, beats_per_bar: int = 4, initial_bpm: float = 100.0) -> None:
        self.beats_per_bar = beats_per_bar
        self.bpm = initial_bpm
        self.dynamics = "mf"
        self.gain = 0.72
        self.cue = "tutti"
        self.beat_in_bar = 0
        self.total_beats = 0

        self._intervals_ms: deque[int] = deque(maxlen=5)
        self._last_beat_ms: int | None = None
        self._armed_downstroke = False
        self._stroke_peak_energy = 0.0
        self._stroke_peak_gz = 0.0
        self._prev_pitch_rate = 0.0

    def observe(
        self,
        packet: SensorPacket,
        gyro_aligned: dict[str, float] | None = None,
    ) -> BeatEvent | None:
        """Feed one IMU packet; returns a BeatEvent when an ictus turnaround is detected."""
        now_ms = packet.timestamp_ms if packet.timestamp_ms > 0 else packet.received_at
        gx = gyro_aligned["x"] if gyro_aligned else packet.gyro.x
        gy = gyro_aligned["y"] if gyro_aligned else packet.gyro.y
        gz = gyro_aligned["z"] if gyro_aligned else packet.gyro.z

        accel_norm = math.sqrt(packet.accel.x ** 2 + packet.accel.y ** 2 + packet.accel.z ** 2)
        linear_g = abs(accel_norm - GRAVITY) / GRAVITY
        gyro_speed = math.sqrt(gx * gx + gy * gy + gz * gz)
        energy = gyro_speed + linear_g * 2.2

        # Arm on downward baton motion (positive gy = nose pitching down)
        if not self._armed_downstroke and gy >= self.DOWNSTROKE_ARM_RAD_S:
            self._armed_downstroke = True
            self._stroke_peak_energy = energy
            self._stroke_peak_gz = gz

        # Track peak energy & horizontal cue sweep during the active downstroke
        if self._armed_downstroke:
            if energy > self._stroke_peak_energy:
                self._stroke_peak_energy = energy
            if abs(gz) > abs(self._stroke_peak_gz):
                self._stroke_peak_gz = gz

        # Ictus fires once the armed downstroke reaches its bottom turnaround (gy <= 0.05)
        # or on a sharp upward linear rebound impulse.
        rebound = self._armed_downstroke and (
            gy <= 0.05
            or (abs(accel_norm - GRAVITY) >= self.LINEAR_ICTUS_MS2 and gy <= 0.35)
        )
        self._prev_pitch_rate = gy

        if not rebound:
            return None

        if self._last_beat_ms is not None and (now_ms - self._last_beat_ms) < MIN_BEAT_INTERVAL_MS:
            return None

        if self._last_beat_ms is not None:
            dt_ms = now_ms - self._last_beat_ms
            if dt_ms <= MAX_BEAT_INTERVAL_MS:
                self._intervals_ms.append(dt_ms)
                median_ms = statistics.median(self._intervals_ms)
                target_bpm = max(40.0, min(210.0, 60000.0 / median_ms))
                self.bpm = round(self.bpm * 0.35 + target_bpm * 0.65, 1)
            else:
                # Conducting paused for > 1.65s: start a fresh phrase cleanly on beat 1.
                self._intervals_ms.clear()
                self.beat_in_bar = 0

        self._last_beat_ms = now_ms
        self._armed_downstroke = False

        self.dynamics, self.gain = dynamics_from_energy(self._stroke_peak_energy)
        if self._stroke_peak_gz >= 1.6:
            self.cue = "strings"
        elif self._stroke_peak_gz <= -1.6:
            self.cue = "brass"
        else:
            self.cue = "tutti"

        self.beat_in_bar = (self.beat_in_bar % self.beats_per_bar) + 1
        self.total_beats += 1

        event = BeatEvent(
            beat_in_bar=self.beat_in_bar,
            bpm=self.bpm,
            dynamics=self.dynamics,
            gain=self.gain,
            cue=self.cue,
            timestamp_ms=now_ms,
        )
        self._stroke_peak_energy = 0.0
        self._stroke_peak_gz = 0.0
        return event

    def snapshot(self) -> dict[str, Any]:
        return {
            "bpm": round(self.bpm, 1),
            "dynamics": self.dynamics,
            "gain": round(self.gain, 3),
            "cue": self.cue,
            "beat_in_bar": self.beat_in_bar,
            "total_beats": self.total_beats,
        }
