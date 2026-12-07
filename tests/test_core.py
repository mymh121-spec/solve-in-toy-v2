import math
import random
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app  # noqa: E402
from solve_toy.filters import create_filter  # noqa: E402
from solve_toy.models import SensorPacket, Vec3  # noqa: E402
from solve_toy.motion_filter import PythonMotionFilter  # noqa: E402
from solve_toy.protocol import normalize_packet, parse_sensor_line  # noqa: E402
from solve_toy.rust_filter import RustMotionFilter, rust_available  # noqa: E402


def make_packet(accel, gyro, t, **kw) -> SensorPacket:
    return SensorPacket(
        board="L", seq=0, timestamp_ms=t, received_at=t,
        accel=Vec3(*accel), gyro=Vec3(*gyro), **kw,
    )


def test_parse_csv_line():
    packet = parse_sensor_line("left,0,0,9.8,0,0,0")
    assert packet.board == "LEFT"
    assert packet.accel.z == 9.8


def test_packet_to_dict_schema():
    data = parse_sensor_line("left,0,0,9.8,0,0,0").to_dict()
    assert data["type"] == "sensor" and data["accel"] == {"x": 0, "y": 0, "z": 9.8}


def test_parse_andrew_units_converted():
    packet = normalize_packet(
        {
            "type": "imu",
            "hand": "L",
            "imu": {"ax_g": 0, "ay_g": 0, "az_g": 1, "gx_dps": 180, "gy_dps": 0, "gz_dps": 0},
        }
    )
    assert packet.board == "LEFT"
    assert packet.accel.z == pytest.approx(9.8067, abs=1e-3)
    assert packet.gyro.x == pytest.approx(math.pi, abs=1e-3)
    assert packet.to_dict()["firmware_calibration"] == "unknown"


@pytest.mark.parametrize("bad", ["", "abc", "1,2,3", "{}", "[1]"])
def test_bad_lines_rejected(bad):
    with pytest.raises((ValueError, TypeError, KeyError)):
        parse_sensor_line(bad)


def test_nan_rejected():
    with pytest.raises(ValueError):
        normalize_packet({"board": "L", "accel": dict(x=float("nan"), y=0, z=0), "gyro": dict(x=0, y=0, z=0)})


def test_filter_level_pose_stays_level():
    flt = create_filter()
    for i in range(200):
        out = flt.process(make_packet((0, 0, 9.80665), (0, 0, 0), 1000 + i * 10))
    assert abs(out["orientation"]["roll"]) < 1
    assert abs(out["orientation"]["pitch"]) < 1


def test_factory_respects_env(monkeypatch):
    monkeypatch.setenv("SOLVE_TOY_NO_RUST", "1")
    assert isinstance(create_filter(), PythonMotionFilter)


def _scenario(seed: int):
    """Rest, then wave around, then rest again, with sensor noise."""
    rng = random.Random(seed)
    packets = []
    for i in range(700):
        t = 1000 + i * 10 + rng.randint(-2, 2)
        if 250 <= i < 450:
            accel = (rng.uniform(-3, 3), rng.uniform(-3, 3), 9.8 + rng.uniform(-2, 2))
            gyro = tuple(rng.uniform(-2, 2) for _ in range(3))
        else:
            accel = (rng.gauss(0, 0.02), rng.gauss(0.3, 0.02), 9.8 + rng.gauss(0, 0.02))
            gyro = tuple(0.01 + rng.gauss(0, 0.004) for _ in range(3))
        packets.append(make_packet(accel, gyro, t))
    return packets


def _assert_close(a, b, path=""):
    if isinstance(a, dict):
        assert a.keys() == b.keys(), path
        for key in a:
            _assert_close(a[key], b[key], f"{path}/{key}")
    elif isinstance(a, bool) or isinstance(a, str):
        assert a == b, path
    else:
        assert a == pytest.approx(b, abs=2e-3), path


@pytest.mark.skipif(not rust_available(), reason="Rust extension not built")
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_rust_matches_python(seed):
    py, rs = PythonMotionFilter(), RustMotionFilter()
    packets = _scenario(seed)
    for i, packet in enumerate(packets):
        _assert_close(py.process(packet), rs.process(packet), f"pkt{i}")
    window = packets[-120:]
    _assert_close(py.zero_pose(window), rs.zero_pose(window))
    _assert_close(py.manual_calibrate(window), rs.manual_calibrate(window))


@pytest.mark.skipif(not rust_available(), reason="Rust extension not built")
def test_rust_errors_match_python():
    moving = _scenario(1)[300:420]
    for flt in (PythonMotionFilter(), RustMotionFilter()):
        with pytest.raises(ValueError, match="움직이고"):
            flt.manual_calibrate(moving)
        with pytest.raises(ValueError, match="1초"):
            flt.manual_calibrate(moving[:10])
        with pytest.raises(ValueError):
            flt.zero_pose([])


def test_api_validation_errors():
    client = TestClient(create_app())
    assert client.post("/api/serial/connect", content="not json").status_code == 422
    assert client.post("/api/serial/connect", json=[1]).status_code == 422
    assert client.post("/api/serial/connect", json={"port": "COM1", "baudrate": "x"}).status_code == 422
    assert client.post("/api/serial/command", json={"port": "COM1", "command": "HACK"}).status_code == 422
    assert client.post("/api/sensor", json={"board": "L"}).status_code == 422
    assert client.get("/nope").status_code == 404
    assert client.get("/api/status").status_code == 200


def test_sensor_post_roundtrip_and_isolated_hubs():
    first, second = TestClient(create_app()), TestClient(create_app())
    body = {"board": "left", "accel": {"x": 0, "y": 0, "z": 9.8}, "gyro": {"x": 0, "y": 0, "z": 0}}
    assert first.post("/api/sensor", json=body).json() == {"ok": True, "board": "LEFT"}
    assert "LEFT" in first.get("/api/status").json()["boards"]
    assert second.get("/api/status").json()["boards"] == {}


def test_demo_source_runs_in_lifespan():
    with TestClient(create_app(demo=True)) as client:
        import time

        time.sleep(0.3)
        assert {"LEFT", "RIGHT"} <= set(client.get("/api/status").json()["boards"])


# ---- Madgwick -------------------------------------------------------------

from solve_toy.madgwick import MadgwickMotionFilter  # noqa: E402

G = 9.80665


def _roll_packets(rate: float, seconds: float, start=0.0):
    steps = int(seconds * 100)
    return [
        make_packet(
            (0, G * math.sin(start + rate * i / 100), G * math.cos(start + rate * i / 100)),
            (rate, 0, 0),
            1000 + i * 10,
            calibrated_on_board=True,
        )
        for i in range(steps + 1)
    ]


@pytest.mark.parametrize("cls", [PythonMotionFilter, MadgwickMotionFilter])
def test_filters_track_roll_rotation(cls):
    flt = cls()
    for packet in _roll_packets(1.0, 1.0):
        out = flt.process(packet)
    assert out["orientation"]["roll"] == pytest.approx(math.degrees(1.0), abs=4)
    assert abs(out["orientation"]["pitch"]) < 3


def test_madgwick_converges_to_static_tilt():
    flt = MadgwickMotionFilter()
    tilt = math.radians(30)
    for i in range(410):
        angle = 0.0 if i < 10 else tilt  # start flat, then tilt 30 deg
        out = flt.process(
            make_packet((0, G * math.sin(angle), G * math.cos(angle)), (0, 0, 0), 1000 + i * 10,
                calibrated_on_board=True, board_stationary=True,
            )
        )
    assert out["orientation"]["roll"] == pytest.approx(30, abs=1.0)


def test_madgwick_zero_pose_and_calibration_work():
    flt = MadgwickMotionFilter()
    rest = [make_packet((0, 2.0, 9.6), (0, 0, 0), 1000 + i * 10) for i in range(150)]
    for packet in rest:
        flt.process(packet)
    flt.manual_calibrate(rest)
    out = flt.process(make_packet((0, 2.0, 9.6), (0, 0, 0), 3000))
    assert abs(out["orientation"]["roll"]) < 1
    assert out["orientation"]["yaw"] == 0


def test_madgwick_yaw_integrates_and_is_unwrapped():
    flt = MadgwickMotionFilter()
    for i in range(500):  # 5 s at 1 rad/s -> ~286 deg, beyond +/-180
        out = flt.process(make_packet((0, 0, G), (0, 0, 1.0), 1000 + i * 10, calibrated_on_board=True))
    assert out["orientation"]["yaw"] == pytest.approx(math.degrees(4.99), abs=6)


def test_factory_selects_algorithm(monkeypatch):
    assert isinstance(create_filter(algorithm="madgwick"), MadgwickMotionFilter)
    monkeypatch.setenv("SOLVE_TOY_FILTER", "madgwick")
    assert isinstance(create_filter(), MadgwickMotionFilter)
    with pytest.raises(ValueError):
        create_filter(algorithm="kalman")


# ---- link stats, client queues, remote guard, sensor token ----------------

import asyncio  # noqa: E402

from app import is_loopback  # noqa: E402
from solve_toy.hub import BoardStats, ClientChannel  # noqa: E402


def test_board_stats_counts_loss_and_restart():
    stats = BoardStats()
    for seq in (1, 2, 3, 6, 7, 1, 2):  # gap of 2 (4,5), then counter reset
        stats.observe(seq)
    assert stats.as_dict() == {"received": 7, "lost": 2, "restarts": 1}


def test_status_reports_link_stats():
    client = TestClient(create_app())
    for seq in (0, 1, 4):
        body = {"board": "L", "seq": seq, "accel": {"x": 0, "y": 0, "z": 9.8}, "gyro": {"x": 0, "y": 0, "z": 0}}
        client.post("/api/sensor", json=body)
    link = client.get("/api/status").json()["boards"]["L"]["link"]
    assert link == {"received": 3, "lost": 2, "restarts": 0}


def test_slow_client_drops_only_its_own_oldest_messages():
    class StuckSocket:
        async def send_text(self, _):
            await asyncio.sleep(3600)

    async def scenario():
        channel = ClientChannel(StuckSocket(), max_queue=4)
        channel.start()
        for i in range(20):
            channel.offer(str(i))  # must never block or raise
        dropped = channel.dropped
        await channel.close()
        return dropped

    assert asyncio.run(scenario()) >= 15


def test_websocket_receives_published_packets():
    client = TestClient(create_app())
    with client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "snapshot"
        client.post("/api/sensor", json={"board": "R", "accel": {"x": 0, "y": 0, "z": 9.8}, "gyro": {"x": 0, "y": 0, "z": 0}})
        message = ws.receive_json()
        assert message["board"] == "R" and "orientation" in message


@pytest.mark.parametrize("host,expected", [("127.0.0.1", True), ("localhost", True), ("::1", True), ("0.0.0.0", False), ("192.168.0.5", False)])
def test_is_loopback(host, expected):
    assert is_loopback(host) is expected


def test_sensor_token_enforced():
    client = TestClient(create_app(sensor_token="s3cret"))
    body = {"board": "L", "accel": {"x": 0, "y": 0, "z": 9.8}, "gyro": {"x": 0, "y": 0, "z": 0}}
    assert client.post("/api/sensor", json=body).status_code == 401
    assert client.post("/api/sensor", json=body, headers={"X-Sensor-Token": "bad"}).status_code == 401
    assert client.post("/api/sensor", json=body, headers={"X-Sensor-Token": "s3cret"}).status_code == 200
