"""Small, device-independent gesture features and bounded template matching."""

from __future__ import annotations

import math
from collections import deque

LABELS = ("swing", "thrust", "twist", "shake", "circle")


def features(accel, gyro):
    # Keep axes in the board frame. Scale impulses relative to gravity.
    return (*[gyro[k] for k in "xyz"], *[accel[k] / 3 for k in "xyz"])


def signature(rows):
    if len(rows) < 5:
        raise ValueError("동작 표본이 5개 이상 필요합니다.")
    # A relative acceleration baseline preserves an impulse on a tilted device.
    base = rows[0][3:]
    values = [(*r[:3], *(v - b for v, b in zip(r[3:], base))) for r in rows]
    active = [i for i, r in enumerate(values) if math.hypot(*r) > 0.65]
    if len(active) < 3:
        raise ValueError("뚜렷한 동작을 포함하도록 구간을 선택하세요.")
    motion = values[active[0] : active[-1] + 1]
    return [list(motion[round(i * (len(motion) - 1) / 31)]) for i in range(32)]


def classify(values):
    peaks = [max(abs(v) for v in axis) for axis in zip(*values)]
    axis = max(range(3), key=peaks.__getitem__)
    if max(peaks[3:]) > max(1.1, peaks[axis]):
        return "thrust"
    # Y/Z loop area distinguishes a wrist circle from a repeated straight swing.
    area = sum(a[1] * b[2] - b[1] * a[2] for a, b in zip(values, values[1:]))
    if min(peaks[1:3]) > 0.8 and abs(area) > 2.8 * peaks[1] * peaks[2]:
        return "circle"
    signs = [row[axis] > 0 for row in values if abs(row[axis]) > peaks[axis] * 0.35]
    if sum(a != b for a, b in zip(signs, signs[1:])) >= 3:
        return "shake"
    if peaks[axis] < 0.8:
        return "unknown"
    return "twist" if axis == 0 else "swing"


def dtw(a, b):
    """Mean alignment cost with a bounded Sakoe-Chiba band on 32 samples."""
    last = [0.0] + [math.inf] * len(b)
    for i, row in enumerate(a, 1):
        cur = [math.inf] * (len(b) + 1)
        for j in range(max(1, i - 6), min(len(b), i + 6) + 1):
            cur[j] = math.dist(row, b[j - 1]) + min(cur[j - 1], last[j], last[j - 1])
        last = cur
    return last[-1] / len(a)


def recognize(rows, templates=()):
    try:
        motion = signature(rows)
    except ValueError:
        return {"label": "idle", "match": None, "signature": None}
    scores = sorted((dtw(motion, t["values"]), t["name"]) for t in templates)
    best = scores[0] if scores else None
    return dict(
        label=classify(motion),
        signature=motion,
        match=best[1] if best and best[0] <= 0.85 else None,
        distance=round(best[0], 3) if best else None,
    )


class LiveGesture:
    """Collect one short movement through its return to rest."""

    def __init__(self):
        self.rows = deque(maxlen=256)
        self.rest = None
        self.start = self.last_active = None
        self.last_label = None

    def observe(self, stamp, accel, gyro):
        row = features(accel, gyro)
        if self.rest is None:
            self.rest = row
        moving = math.hypot(*row[:3]) > 0.8 or math.dist(row[3:], self.rest[3:]) > 1.1
        if self.start is None:
            if not moving:
                self.rest = row
                return None
            self.start = stamp
            self.rows.append(self.rest)
        self.rows.append(row)
        if moving:
            self.last_active = stamp
        if stamp - self.last_active < 120 and stamp - self.start < 1800:
            return None
        result = recognize(list(self.rows))
        self.rows.clear()
        self.rest, self.start = row, None
        if result["label"] == "idle":
            return None
        self.last_label = dict(label=result["label"], aligned_ms=stamp)
        return self.last_label
