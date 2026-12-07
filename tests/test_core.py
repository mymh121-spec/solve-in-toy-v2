import math
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import app  # noqa: E402
from solve_toy.motion_filter import MotionFilter  # noqa: E402
from solve_toy.protocol import normalize_packet, parse_sensor_line  # noqa: E402


def test_parse_csv_line():
    packet = parse_sensor_line("left,0,0,9.8,0,0,0")
    assert packet["board"] == "LEFT"
    assert packet["accel"]["z"] == 9.8


def test_parse_andrew_units_converted():
    packet = normalize_packet(
        {
            "type": "imu",
            "hand": "L",
            "imu": {"ax_g": 0, "ay_g": 0, "az_g": 1, "gx_dps": 180, "gy_dps": 0, "gz_dps": 0},
        }
    )
    assert packet["board"] == "LEFT"
    assert packet["accel"]["z"] == pytest.approx(9.8067, abs=1e-3)
    assert packet["gyro"]["x"] == pytest.approx(math.pi, abs=1e-3)


@pytest.mark.parametrize("bad", ["", "abc", "1,2,3", "{}", "[1]"])
def test_bad_lines_rejected(bad):
    with pytest.raises((ValueError, TypeError, KeyError)):
        parse_sensor_line(bad)


def test_nan_rejected():
    with pytest.raises(ValueError):
        normalize_packet({"board": "L", "accel": dict(x=float("nan"), y=0, z=0), "gyro": dict(x=0, y=0, z=0)})


def test_filter_level_pose_stays_level():
    flt = MotionFilter()
    for i in range(200):
        packet = normalize_packet(
            {"board": "L", "accel": {"x": 0, "y": 0, "z": 9.80665}, "gyro": {"x": 0, "y": 0, "z": 0}}
        )
        packet["received_at"] = 1000 + i * 10
        out = flt.process(packet)
    assert abs(out["orientation"]["roll"]) < 1
    assert abs(out["orientation"]["pitch"]) < 1


def test_api_validation_errors():
    client = TestClient(app)
    assert client.post("/api/serial/connect", content="not json").status_code == 422
    assert client.post("/api/serial/connect", json=[1]).status_code == 422
    assert client.post("/api/serial/connect", json={"port": "COM1", "baudrate": "x"}).status_code == 422
    assert client.post("/api/serial/command", json={"port": "COM1", "command": "HACK"}).status_code == 422
    assert client.post("/api/sensor", json={"board": "L"}).status_code == 422
    assert client.get("/nope").status_code == 404
    assert client.get("/api/status").status_code == 200
