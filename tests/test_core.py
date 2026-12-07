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
