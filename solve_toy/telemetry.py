"""Short-window link, calibration and hand-pair diagnostics. All times are ms."""

from __future__ import annotations

import math
from collections import deque
from statistics import median, pstdev

from .models import SensorPacket

FRESH_MS = 500
PAIR_SKEW_MS = 40


def calibration_quality(samples, now):
    window = list(samples)[-120:]
    age = now - window[-1].received_at if window else None
    reasons = []
    if age is None or not 0 <= age <= FRESH_MS:
        reasons.append("최근 500ms 안에 받은 데이터가 없습니다.")
    if len(window) < 40:
        reasons.append("정지 표본이 40개 미만입니다.")
    if not window:
        return dict(ready=False, score=0, reasons=reasons, age_ms=age, samples=0)
    accel = [math.hypot(*p.accel.as_tuple()) for p in window]
    vibration = max(pstdev(accel), *(pstdev(p.accel[a] for p in window) for a in "xyz"))
    gyro_noise = max(pstdev(p.gyro[a] for p in window) for a in "xyz")
    spin = math.hypot(*(median(p.gyro[a] for p in window) for a in "xyz"))
    gravity_error = abs(median(accel) - 9.80665)
    if gravity_error > 1.1:
        reasons.append("가속도 크기가 중력 범위를 벗어났습니다.")
    if vibration > 0.28:
        reasons.append("진동 또는 기울기 변화가 큽니다.")
    if gyro_noise >= 0.028 or spin > 0.15:
        reasons.append("회전이 감지됐습니다. 보드를 멈추세요.")
    if any(not 0 <= b.received_at - a.received_at <= FRESH_MS for a, b in zip(window, window[1:])):
        reasons.append("수신이 중간에 끊겼습니다.")
    ratio = max(gravity_error / 1.1, vibration / 0.28, gyro_noise / 0.028, spin / 0.15)
    return dict(
        ready=not reasons,
        score=max(0, round(100 - 50 * ratio)) if not reasons else 0,
        age_ms=age,
        samples=len(window),
        vibration=round(vibration, 4),
        gyro_noise=round(gyro_noise, 5),
        spin=round(spin, 4),
        reasons=reasons,
    )


class Timing:
    """Estimate board time in the PC clock using a rolling minimum transport offset."""

    def __init__(self):
        self.offsets = deque(maxlen=128)
        self.stamps = deque(maxlen=128)
        self.arrivals = deque(maxlen=128)
        self.last_aligned = None

    def observe(self, packet: SensorPacket):
        stamp, rx = packet.timestamp_ms, packet.received_at
        if stamp:
            self.offsets.append(rx - stamp)
            aligned = stamp + min(self.offsets)
        else:
            aligned = rx
        if self.last_aligned is not None:
            aligned = max(aligned, self.last_aligned)
        self.last_aligned = aligned
        self.stamps.append(stamp or rx)
        self.arrivals.append(rx)
        return aligned

    def report(self):
        def deltas(values):
            return [b - a for a, b in zip(values, list(values)[1:])]

        ticks = deltas(self.stamps)
        arrival = deltas(self.arrivals)
        return dict(
            hz=round(len(ticks) * 1000 / sum(ticks), 1) if sum(ticks) > 0 else None,
            jitter_ms=round(pstdev(arrival), 2) if len(arrival) > 1 else None,
            offset_ms=min(self.offsets) if self.offsets else None,
        )


class HandPairs:
    """One-to-one pairing of near-simultaneous observations, never extrapolating a missing hand."""

    def __init__(self):
        self.waiting = {k: deque(maxlen=32) for k in ("LEFT", "RIGHT")}
        self.latest = None

    def observe(self, board, stamp, gyro):
        if board not in self.waiting:
            return None
        other = self.waiting["RIGHT" if board == "LEFT" else "LEFT"]
        vector = tuple(gyro[a] for a in "xyz")
        while other and other[0][0] < stamp - PAIR_SKEW_MS:
            other.popleft()
        if not other or abs(stamp - other[0][0]) > PAIR_SKEW_MS:
            self.waiting[board].append((stamp, vector))
            return None
        index = min(range(len(other)), key=lambda i: abs(other[i][0] - stamp))
        for _ in range(index + 1):
            paired, peer = other.popleft()
        speed, peer_speed = math.hypot(*vector), math.hypot(*peer)
        relation = "idle"
        if min(speed, peer_speed) > 0.8:
            similarity = sum(a * b for a, b in zip(vector, peer)) / (speed * peer_speed)
            relation = "parallel" if similarity > 0.75 else "opposite" if similarity < -0.75 else "mixed"
        self.latest = dict(
            aligned_ms=max(stamp, paired),
            skew_ms=abs(stamp - paired),
            relation=relation,
            speed_difference=round(abs(speed - peer_speed), 3),
        )
        return self.latest
