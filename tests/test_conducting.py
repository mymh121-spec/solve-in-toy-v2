"""Hardware-free timing and stream-boundary regressions."""

import asyncio
import math

import pytest
from fastapi.testclient import TestClient

from app import create_app
from solve_toy.conductor import ConductingAnalyzer
from solve_toy.hub import SensorHub
from solve_toy.models import SensorPacket, Vec3
from solve_toy.protocol import normalize_packet


def sample(t, gy, *, rx=None, gz=0, **extra):
    return SensorPacket(
        board="RIGHT", seq=0, timestamp_ms=t, received_at=t if rx is None else rx,
        accel=Vec3(0, 0, 9.80665), gyro=Vec3(0, gy, gz), extra=extra,
    )


def stroke(analyzer, t, **kw):
    assert analyzer.observe(sample(t - 10, 2, **kw)) is None
    return analyzer.observe(sample(t, 0, **kw))


def test_rejected_turnaround_is_consumed_even_if_the_board_stays_still():
    a = ConductingAnalyzer()
    assert stroke(a, 1000).beat_in_bar == 1
    assert stroke(a, 1100, gz=6) is None
    for t in range(1110, 1500, 10):
        assert a.observe(sample(t, 0)) is None
    beat = stroke(a, 1500)
    assert (beat.beat_in_bar, beat.cue, beat.interval_ms) == (2, "tutti", 500)
    assert a.snapshot()["rejected_beats"] == 1


def test_boundary_and_hardware_time_survive_batched_delivery():
    a = ConductingAnalyzer()
    assert stroke(a, 1000, rx=8000)
    assert stroke(a, 1260, rx=8000).interval_ms == 260
    assert stroke(a, 2910, rx=8000).interval_ms == 1650
    first = stroke(a, 4561, rx=8000)
    assert first.beat_in_bar == 1 and first.interval_ms is None


def test_gap_or_sustained_motion_does_not_turn_into_a_beat_at_rest():
    a = ConductingAnalyzer()
    a.observe(sample(1000, 3))
    assert a.observe(sample(1400, 0)) is None
    for t in range(1500, 2900, 10):
        assert a.observe(sample(t, 2)) is None
    assert a.observe(sample(2900, 0)) is None
    assert stroke(a, 3100).beat_in_bar == 1
    assert a.snapshot()["expired_strokes"] == 2


def test_clock_rewind_and_legacy_clock_switch_restart_phrase():
    a = ConductingAnalyzer()
    assert stroke(a, 89000)
    assert stroke(a, 250).beat_in_bar == 1
    assert a.observe(sample(0, 2, rx=100000)) is None
    assert a.observe(sample(0, 0, rx=100010)).beat_in_bar == 1
    assert stroke(a, 420).beat_in_bar == 1
    assert a.total_beats == 4


@pytest.mark.parametrize("mode", [
    {"mode_id": "shortcut"}, {"firmware_calibration": "calibrating"},
    {"firmware_calibration": "error"},
])
def test_non_motion_modes_cannot_emit_or_carry_over_beats(mode):
    a = ConductingAnalyzer()
    a.observe(sample(900, 2))
    assert a.observe(sample(910, 0, **mode)) is None
    assert stroke(a, 1300, **mode) is None
    assert a.observe(sample(1310, 0)) is None
    assert stroke(a, 1500).beat_in_bar == 1


def body(t, gy):
    return {"board": "RIGHT", "timestamp_ms": t, "calibrated_on_board": True,
            "accel": {"x": 0, "y": 0, "z": 9.80665}, "gyro": {"x": 0, "y": gy, "z": 0}}


def test_ws_and_status_share_only_accepted_beats():
    with TestClient(create_app()) as client, client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "snapshot"
        for t, gy in [(990, 2), (1000, 0), (1090, 2), (1100, 0), (1260, 0), (1490, 2), (1500, 0)]:
            assert client.post("/api/sensor", json=body(t, gy)).is_success
            assert ws.receive_json()["type"] == "sensor"
            if t in (1000, 1500):
                evt = ws.receive_json()
                assert evt["type"] == "conducting_beat"
                assert evt["interval_ms"] == (None if t == 1000 else 500)
        info = client.get("/api/status").json()["boards"]["RIGHT"]["conducting"]
        assert info["total_beats"] == 2 and info["rejected_beats"] == 1
        assert info["interval_ms"] == 500


@pytest.mark.parametrize("invalid", [
    {"timestamp_ms": -1}, {"timestamp_ms": 2**63}, {"timestamp_ms": 1.5},
    {"seq": True}, {"seq": "12.7"}, {"stationary": "false"}, {"board": None},
])
def test_invalid_packet_metadata_rejected_before_filter(invalid):
    data = {**body(1000, 0), **invalid}
    with pytest.raises(ValueError):
        normalize_packet(data)
    with TestClient(create_app()) as client:
        assert client.post("/api/sensor", json=data).status_code == 422
        assert not client.get("/api/status").json()["boards"]


def test_source_filter_and_calibration_changes_discard_pending_strokes():
    async def exercise():
        hub = SensorHub()
        await hub.publish(sample(1000, 2), "serial:COM3")
        await hub.publish(sample(1010, 0), "wifi")
        await hub.publish(sample(1400, 2), "wifi")
        hub.set_algorithm("madgwick")
        await hub.publish(sample(1410, 0), "wifi")
        await hub.publish(sample(1800, 2), "wifi")
        await hub.broadcast_event({"type": "calibration", "status": "complete", "board": "RIGHT"}, "wifi")
        await hub.publish(sample(1810, 0), "wifi")
        assert hub.latest["RIGHT"]["conducting"]["total_beats"] == 0
        await hub.publish(sample(2200, 2), "wifi")
        await hub.publish(sample(2210, 0), "wifi")
        assert hub.latest["RIGHT"]["conducting"]["total_beats"] == 1

    asyncio.run(exercise())


@pytest.mark.parametrize("bpm", [40, 60, 75, 100, 120, 150, 180, 210])
@pytest.mark.parametrize("sample_ms", [10, 20])
def test_tempo_range_without_extra_beats_during_final_rest(bpm, sample_ms):
    analyzer = ConductingAnalyzer()
    duration = 12 * 60000 / bpm
    beats = []
    for t in range(0, math.ceil(duration) + 2000, sample_ms):
        gy = 2.5 * math.sin(2 * math.pi * t * bpm / 60000) if t < duration else 0
        event = analyzer.observe(sample(1000 + t, gy, rx=10000 + (t // 80) * 80))
        if event:
            beats.append(event)
    assert len(beats) == 12
    assert beats[-1].timestamp_ms < 1000 + duration
    assert beats[-1].bpm == pytest.approx(bpm, rel=0.05)


def test_firmware_axis_validation_and_legacy_integer_strings():
    data = {"type": "imu", "hand": "R", "seq": "9", "ts_ms": "1020", "stationary": 0,
            "imu": dict(ax_g=0, ay_g=0, az_g=1, gx_dps=0, gy_dps=0, gz_dps=0)}
    p = normalize_packet(data)
    assert (p.board, p.seq, p.timestamp_ms, p.board_stationary) == ("RIGHT", 9, 1020, False)
    for axis in (True, 10**400, 1e300):
        data["imu"]["gy_dps"] = axis
        with pytest.raises(ValueError):
            normalize_packet(data)
