"""Replay recorded IMU samples without publishing to the live hub or invoking commands."""

from __future__ import annotations

import math
import random
import statistics
import time
from collections import defaultdict
from dataclasses import replace

from .filters import ALGORITHMS, create_filter
from .gestures import LABELS, features, recognize
from .protocol import normalize_packet
from .telemetry import FRESH_MS, HandPairs, Timing, calibration_quality

MAX_FRAMES = 12000


def bounded(options, key, default, low, high):
    v = options.get(key, default)
    if type(v) not in (int, float) or not low <= v <= high:
        raise ValueError(f"{key} 범위는 {low}~{high}입니다.")
    return v


def simulate(options):
    """Deterministic dual-board signal with independent boot times and delivery jitter."""
    rng = random.Random(int(bounded(options, "seed", 42, 0, 1000000)))
    hz = int(bounded(options, "hz", 100, 25, 200))
    seconds = bounded(options, "seconds", 6, 1, 30)
    noise = bounded(options, "noise", 0.01, 0, 0.5)
    bias = bounded(options, "bias", 0, -1, 1)
    jitter = int(bounded(options, "jitter", 5, 0, 100))
    loss = bounded(options, "loss", 0, 0, 50)
    pattern = options.get("pattern", "swing")
    if pattern not in (*LABELS, "rest"):
        raise ValueError("지원하지 않는 동작입니다.")
    frames = []
    for hand, origin, side in (("LEFT", 1000, 1), ("RIGHT", 37000, -1)):
        arrival = 0
        for i in range(round(hz * seconds)):
            if rng.random() * 100 < loss:
                continue
            t = i / hz
            # One movement per two-second cycle, with quiet margins for calibration.
            u = (t % 2 - 0.55) / 0.9
            acc, gyro = [0.0, 0.0, 9.80665], [0.0, 0.0, bias]
            if 0 <= u <= 1:
                angle = u * math.tau
                wave = math.sin(angle)
                if pattern == "swing":
                    gyro[1] = 4 * wave * side
                elif pattern == "twist":
                    gyro[0] = 4 * wave * side
                elif pattern == "shake":
                    gyro[1] = 4 * math.sin(4 * angle)
                elif pattern == "circle":
                    gyro[1] = 3 * wave
                    gyro[2] += 3 * math.cos(angle) * side
                elif pattern == "thrust":
                    acc[0] = 10 * wave
            stamp = round(t * 1000)
            arrival = max(arrival, stamp + rng.randint(0, jitter))

            def noisy(values):
                return dict(zip("xyz", (round(v + rng.gauss(0, noise), 5) for v in values)))

            frames.append(
                dict(
                    board=hand,
                    seq=i,
                    timestamp_ms=origin + stamp,
                    received_at=arrival,
                    accel=noisy(acc),
                    gyro=noisy(gyro),
                    calibrated_on_board=True,
                )
            )
    frames.sort(key=lambda f: f["received_at"])
    return {"schema": "nu-motion/1", "frames": frames}


def parse_frames(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_FRAMES:
        raise ValueError(f"1~{MAX_FRAMES}개 표본을 선택하세요.")
    packets, boards = [], set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("센서 행 형식을 확인하세요.")
        rx = row.get("received_at")
        if type(rx) is not int or not 0 <= rx <= 2**53 - 1 or (packets and rx < packets[-1].received_at):
            raise ValueError("수신 시각은 밀리초 단위의 오름차순 정수여야 합니다.")
        p = normalize_packet({**row, "type": "sensor", "stationary": row.get("board_stationary", False)})
        if any(abs(v) > 10000 for v in (*p.accel.as_tuple(), *p.gyro.as_tuple())):
            raise ValueError("센서 축 단위를 확인하세요.")
        boards.add(p.board)
        if len(boards) > 8:
            raise ValueError("한 번에 최대 8개 보드를 분석할 수 있습니다.")
        packets.append(replace(p, received_at=rx, numbered=p.numbered and row.get("numbered", True) is True))
    return packets


def validate_templates(templates):
    if not isinstance(templates, list) or len(templates) > 16:
        raise ValueError("개인 동작은 최대 16개까지 등록합니다.")
    for item in templates:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or not 1 <= len(item["name"].strip()) <= 32
            or not isinstance(item.get("values"), list)
            or len(item["values"]) != 32
            or any(
                not isinstance(row, list)
                or len(row) != 6
                or any(type(v) not in (int, float) or not -20000 <= v <= 20000 for v in row)
                for row in item["values"]
            )
        ):
            raise ValueError("개인 동작 표본이 올바르지 않습니다.")


def stream_breaks(packets, frames):
    """A replay must start a new pose and clock on the same boundaries as live input."""
    previous = {}
    breaks = set()
    for index, (packet, frame) in enumerate(zip(packets, frames)):
        source = frame.get("source")
        if packet.board in previous:
            before, origin = previous[packet.board]
            if (
                source != origin
                or packet.received_at - before.received_at > FRESH_MS
                or packet.timestamp_ms < before.timestamp_ms
                or bool(packet.timestamp_ms) != bool(before.timestamp_ms)
                or (
                    packet.numbered
                    and before.numbered
                    and packet.seq < before.seq
                    and not (0xFFFFFF80 <= before.seq <= 0xFFFFFFFF and packet.seq < 128)
                )
            ):
                breaks.add(index)
        previous[packet.board] = packet, source
    return breaks


def benchmark(packets, algorithm, breaks):
    filters = defaultdict(lambda: create_filter(algorithm=algorithm))
    elapsed, poses = [], []
    started = time.thread_time_ns()
    for i, p in enumerate(packets):
        if i in breaks:
            filters.pop(p.board, None)
        flt = filters[p.board]
        t = time.perf_counter_ns()
        pose = flt.process(p)["orientation"]
        elapsed.append(time.perf_counter_ns() - t)
        poses.append([pose[axis] for axis in ("roll", "pitch", "yaw")])
    cpu = time.thread_time_ns() - started
    elapsed.sort()
    return dict(
        backend=type(flt).__name__,
        poses=poses,
        cpu_ms=round(cpu / 1e6, 2) if cpu else None,
        processing_ms=round(sum(elapsed) / 1e6, 3),
        median_us=round(statistics.median(elapsed) / 1000, 2),
        p95_us=round(elapsed[math.ceil(len(elapsed) * 0.95) - 1] / 1000, 2),
    )


def analyze(data):
    packets = parse_frames(data.get("frames"))
    templates = data.get("templates", [])
    validate_templates(templates)
    breaks = stream_breaks(packets, data["frames"])
    runs = {key: benchmark(packets, key, breaks) for key in ALGORITHMS}
    groups = defaultdict(list)
    clocks = defaultdict(Timing)
    pairs = HandPairs()
    skews, aligned = [], []
    for i, p in enumerate(packets):
        indices = groups[p.board]
        if i in breaks:
            clocks[p.board] = Timing()
            pairs = HandPairs()
        indices.append(i)
        stamp = clocks[p.board].observe(p)
        aligned.append(stamp)
        pair = pairs.observe(p.board, stamp, p.gyro.as_dict())
        if pair:
            skews.append(pair["skew_ms"])
    reports = {}
    a, b = runs["complementary"]["poses"], runs["madgwick"]["poses"]

    def difference(i, axis):
        return abs((a[i][axis] - b[i][axis] + 180) % 360 - 180)

    for board, indices in groups.items():
        rows = [packets[i] for i in indices]
        vectors = [features(p.accel.as_dict(), p.gyro.as_dict()) for p in rows]
        # Pick one continuous stroke. Two separate swings must not become a shake.
        segments = []
        epoch = 0
        for i, v in enumerate(vectors):
            if indices[i] in breaks:
                epoch = i
            if math.hypot(*v[:3]) < 0.65 and math.dist(v[3:], vectors[epoch][3:]) < 0.65:
                continue
            if (
                not segments
                or segments[-1][-1] < epoch
                or rows[i].received_at - rows[segments[-1][-1]].received_at > 160
            ):
                segments.append([])
            segments[-1].append(i)
        active = max(segments, key=len, default=[])
        motion = []
        if active:
            first = active[0]
            if first and indices[first] not in breaks:
                first -= 1
            motion = vectors[first : active[-1] + 1]
        delta = [round(statistics.mean(difference(i, k) for i in indices), 3) for k in range(3)]
        yaw = {
            key: round(run["poses"][indices[-1]][2] - run["poses"][indices[epoch]][2], 3)
            for key, run in runs.items()
        }
        gaps = sum(
            max(0, rows[i].seq - rows[i - 1].seq - 1)
            for i in range(1, len(rows))
            if indices[i] not in breaks and rows[i].numbered and rows[i - 1].numbered
        )
        reports[board] = dict(
            samples=len(rows),
            timing=clocks[board].report(),
            angle_mae=delta,
            yaw_change=yaw,
            peak_rad_s=round(max(math.hypot(*r[:3]) for r in vectors), 3),
            gaps=gaps,
            resets=sum(i in breaks for i in indices),
            quality=calibration_quality(rows[epoch:], rows[-1].received_at),
            gesture=recognize(motion, templates),
        )
    return dict(
        filters=runs,
        boards=reports,
        aligned_ms=aligned,
        pairs=len(skews),
        median_skew_ms=statistics.median(skews) if skews else None,
    )
