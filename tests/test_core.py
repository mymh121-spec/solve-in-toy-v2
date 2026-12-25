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


# ---- 6-axis drift mitigation (Signal Level + UX Level + NU-40 button) ------

from solve_toy.yaw_assist import YawAssist, YawAssistConfig  # noqa: E402


@pytest.mark.parametrize(
    "factory",
    [
        PythonMotionFilter,
        MadgwickMotionFilter,
        pytest.param(RustMotionFilter, marks=pytest.mark.skipif(not rust_available(), reason="no rust")),
    ],
)
def test_hardware_timestamp_eliminates_serial_jitter(factory):
    clean, jittered = factory(), factory()
    for i in range(120):
        hw_ts = 1000 + i * 10
        # Simulate severe USB serial burst buffering on received_at (1ms then 19ms gaps).
        burst_rx = 1000 + (i // 2) * 20 + (i % 2)
        p_clean = SensorPacket("L", i, hw_ts, hw_ts, Vec3(0, 0, G), Vec3(0, 0, 1.2), calibrated_on_board=True)
        p_jitter = SensorPacket("L", i, hw_ts, burst_rx, Vec3(0, 0, G), Vec3(0, 0, 1.2), calibrated_on_board=True)
        out_clean = clean.process(p_clean)
        out_jitter = jittered.process(p_jitter)
    assert out_clean["orientation"]["yaw"] == pytest.approx(out_jitter["orientation"]["yaw"], abs=1e-3)


@pytest.mark.parametrize(
    "factory",
    [
        PythonMotionFilter,
        pytest.param(RustMotionFilter, marks=pytest.mark.skipif(not rust_available(), reason="no rust")),
    ],
)
def test_tilted_world_yaw_turn_preserves_full_angle(factory):
    flt = factory()
    pitch = math.radians(40)
    omega = 1.0  # 1 rad/s around world vertical while pitched 40 deg nose-down
    ax, az = -G * math.sin(pitch), G * math.cos(pitch)
    gx, gz = -omega * math.sin(pitch), omega * math.cos(pitch)
    for i in range(101):
        t = 1000 + i * 10
        out = flt.process(SensorPacket("L", i, t, t, Vec3(ax, 0, az), Vec3(gx, 0, gz), calibrated_on_board=True))
    assert out["orientation"]["yaw"] == pytest.approx(math.degrees(1.0), abs=2.0)
    assert abs(out["orientation"]["roll"]) < 1.5


@pytest.mark.parametrize(
    "factory",
    [
        PythonMotionFilter,
        MadgwickMotionFilter,
        pytest.param(RustMotionFilter, marks=pytest.mark.skipif(not rust_available(), reason="no rust")),
    ],
)
def test_board_calibrated_residual_bias_freezes_at_rest(factory):
    """NU-40 firmware with residual thermal bias must still enter stationary and freeze yaw."""
    flt = factory()
    yaws = []
    for i in range(250):
        t = 1000 + i * 10
        # calibrated_on_board=True, board_stationary=False, 0.015 rad/s (~0.86 deg/s) thermal drift
        pkt = SensorPacket("L", i, t, t, Vec3(0, 0, G), Vec3(0, 0, 0.015), calibrated_on_board=True)
        out = flt.process(pkt)
        yaws.append(out["orientation"]["yaw"])
    assert out["stationary"] is True
    # After entering stillness (~frame 20), yaw must stay completely frozen.
    assert yaws[-1] == yaws[30]


def test_constant_rate_tilt_rotation_not_mistaken_for_rest():
    samples = _roll_packets(0.8, 1.2)
    assert PythonMotionFilter._stable_window(samples) is False


@pytest.mark.parametrize(
    "factory",
    [
        PythonMotionFilter,
        MadgwickMotionFilter,
        pytest.param(RustMotionFilter, marks=pytest.mark.skipif(not rust_available(), reason="no rust")),
    ],
)
def test_recenter_yaw_preserves_live_tilt(factory):
    flt = factory()
    tilt = math.radians(25)
    # Start flat so zero_roll=0, then tilt 25 deg and turn in yaw.
    flt.process(make_packet((0, 0, G), (0, 0, 0), 1000, calibrated_on_board=True))
    for i in range(1, 260):
        out = flt.process(
            make_packet(
                (0, G * math.sin(tilt), G * math.cos(tilt)),
                (0, 0, 1.0 if i <= 80 else 0.0),
                1000 + i * 10,
                calibrated_on_board=True,
                board_stationary=(i > 80),
            )
        )
    roll_before = out["orientation"]["roll"]
    assert roll_before == pytest.approx(25.0, abs=1.5)
    assert abs(out["orientation"]["yaw"]) > 30
    flt.recenter_yaw()
    after = flt.process(
        make_packet(
            (0, G * math.sin(tilt), G * math.cos(tilt)),
            (0, 0, 0),
            1000 + 260 * 10,
            calibrated_on_board=True,
            board_stationary=True,
        )
    )
    assert after["orientation"]["yaw"] == 0.0
    assert after["orientation"]["roll"] == pytest.approx(roll_before, abs=0.5)


def test_yaw_assist_edge_clamp_mousepad_effect():
    assist = YawAssist()
    cfg = YawAssistConfig(soft_center=False, edge_clamp=True, edge_clamp_deg=75.0)
    # Turn past +75 deg to +95 deg -> clamps at +75 and shifts offset by +20.
    yaw, _ = assist.apply(95.0, {"x": 0, "y": 0, "z": 1.0}, False, 1000, cfg)
    assert yaw == 75.0
    # Bring hand back by 75 deg (raw = 20 deg) -> lands right back at 0 deg center!
    yaw_back, _ = assist.apply(20.0, {"x": 0, "y": 0, "z": -1.0}, False, 1500, cfg)
    assert yaw_back == 0.0


def test_yaw_assist_soft_center_never_creeps_on_desk_but_heals_hand_sway():
    assist = YawAssist()
    cfg = YawAssistConfig(soft_center=True, soft_center_deg_per_s=10.0, edge_clamp=False)
    # Sitting rigid on desk (stationary=True) at 12 deg: must NOT creep on its own.
    for i in range(50):
        yaw_desk, _ = assist.apply(12.0, {"x": 0, "y": 0, "z": 0}, True, 1000 + i * 20, cfg)
    assert yaw_desk == 12.0
    # Gentle handheld sway (stationary=False, small gyro=0.1 rad/s): smoothly heals toward 0 deg.
    for i in range(60):
        yaw_hand, _ = assist.apply(12.0, {"x": 0.1, "y": 0, "z": 0}, False, 2000 + i * 20, cfg)
    assert yaw_hand < 6.0


def test_nu40_button_recenter_event_and_web_api():
    app = create_app()
    client = TestClient(app)
    with client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "snapshot"
        for i in range(25):
            client.post(
                "/api/sensor",
                json={
                    "board": "LEFT",
                    "seq": i,
                    "timestamp_ms": 1000 + i * 10,
                    "calibrated_on_board": True,
                    "accel": {"x": 0, "y": 0, "z": 9.80665},
                    "gyro": {"x": 0, "y": 0, "z": 1.5},
                },
            )
            last_msg = ws.receive_json()
        assert abs(last_msg["orientation"]["yaw"]) > 10

        # Simulate NU-40 BUTTON2 short press event arriving over USB serial.
        asyncio.run(
            app.state.hub.broadcast_event(
                {"type": "recenter", "board": "LEFT", "trigger": "button"}, "serial:COM3"
            )
        )
        event_msg = ws.receive_json()
        assert event_msg["type"] == "recenter" and event_msg["trigger"] == "button"
        assert app.state.hub.latest["LEFT"]["orientation"]["yaw"] == 0.0

    # Web API recenter & assist endpoints
    assert client.post("/api/recenter/LEFT").json() == {"ok": True, "boards": ["LEFT"]}
    assert client.get("/api/assist").json()["config"]["soft_center"] is True
    updated = client.post("/api/assist", json={"edge_clamp": True, "edge_clamp_deg": 60}).json()
    assert updated["config"]["edge_clamp"] is True and updated["config"]["edge_clamp_deg"] == 60.0
    assert client.post("/api/assist", json={"edge_clamp_deg": 5}).status_code == 422


# ---- Remaining gaps: shared vendor, shortcut mode, Easter egg, auto-reconnect, live filter ----

import threading  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from serial import SerialException  # noqa: E402

from solve_toy.hub import SensorHub  # noqa: E402
from solve_toy.serial_manager import SerialManager  # noqa: E402
from solve_toy.shortcut import ShortcutEngine  # noqa: E402


def test_shared_threejs_vendor_and_experience_pages():
    client = TestClient(create_app())
    assert client.get("/static/vendor/v01851/three.module.min.js").status_code == 200
    assert client.get("/static/vendor/v01851/three.core.min.js").status_code == 200
    for route in ("/lightsaber", "/tennis", "/gun", "/fishing"):
        assert client.get(route).status_code == 200


def test_dual_board_easter_egg_dispatches_easter_on_once():
    dispatched: list[str] = []
    hub = SensorHub()
    hub.set_command_broadcaster(lambda cmd: dispatched.append(cmd) or ["COM3", "COM4"])
    client = TestClient(create_app(hub=hub))

    def send(board: str, count: int, seq: int):
        client.post(
            "/api/sensor",
            json={
                "type": "imu",
                "hand": board[0],
                "seq": seq,
                "ts_ms": 1000 + seq * 10,
                "mode_id": "shortcut",
                "calibration": "ready",
                "zero_valid": True,
                "updown_count": count,
                "imu": {"ax_g": 0, "ay_g": 0, "az_g": 1, "gx_dps": 0, "gy_dps": 0, "gz_dps": 0},
            },
        )

    send("LEFT", 10, 1)
    assert dispatched == []  # RIGHT hasn't reached 10 yet
    send("RIGHT", 10, 2)
    assert dispatched == ["EASTER=ON"]
    # Subsequent packets at >= 10 must not spam EASTER=ON while latched
    send("LEFT", 11, 3)
    send("RIGHT", 12, 4)
    assert dispatched == ["EASTER=ON"]


def test_shortcut_flick_rebound_hysteresis_and_key_dispatch():
    sent_keys: list[tuple[str, ...]] = []
    engine = ShortcutEngine(os_keys_enabled=True, key_dispatcher=lambda keys: sent_keys.append(keys) or True)

    # 1. Left flick (gz = +4.0) in shortcut mode -> UNDO (Ctrl+Z)
    evts, _ = engine.observe("RIGHT", {"mode_id": "shortcut"}, {"x": 0.0, "y": 0.0, "z": 4.0}, 1000)
    assert len(evts) == 1 and evts[0]["action"] == "UNDO"
    assert sent_keys == [("CTRL", "Z")]

    # 2. Immediate rebound right (gz = -3.9) after cooldown without quiet settle must NOT misfire REDO
    evts_rebound, _ = engine.observe("RIGHT", {"mode_id": "shortcut"}, {"x": 0.0, "y": 0.0, "z": -3.9}, 1800)
    assert evts_rebound == []

    # 3. Four quiet frames re-arm the detector; downward flick (gy = +3.8) -> SAVE (Ctrl+S)
    for k in range(4):
        engine.observe("RIGHT", {"mode_id": "shortcut"}, {"x": 0.0, "y": 0.0, "z": 0.0}, 1900 + k * 10)
    evts_save, _ = engine.observe("RIGHT", {"mode_id": "shortcut"}, {"x": 0.0, "y": 3.8, "z": 0.0}, 2000)
    assert len(evts_save) == 1 and evts_save[0]["action"] == "SAVE"
    assert sent_keys[-1] == ("CTRL", "S")


def test_live_filter_switch_and_shortcut_config_api():
    client = TestClient(create_app())
    assert client.get("/api/filter").json()["filter"]["algorithm"] == "complementary"
    res = client.post("/api/filter", json={"algorithm": "madgwick"})
    assert res.status_code == 200 and res.json()["filter"] == {
        "algorithm": "madgwick",
        "backend": "python",
        "available": ["complementary", "madgwick"],
    }
    assert client.post("/api/filter", json={"algorithm": "unknown"}).status_code == 422

    assert client.get("/api/shortcut").json()["shortcut"]["os_keys_enabled"] is False
    assert client.post("/api/shortcut", json={"os_keys_enabled": True}).json()["shortcut"]["os_keys_enabled"] is True
    assert client.post("/api/shortcut", json={"os_keys_enabled": "yes"}).status_code == 422


def test_reconnect_delay_is_capped():
    from solve_toy.serial_manager import reconnect_delay

    assert [reconnect_delay(i) for i in (1, 2, 7, 100)] == pytest.approx([0.9, 1.2, 2.5, 2.5])


def test_serial_manager_auto_reconnects_after_mid_session_drop(monkeypatch):
    hub = SensorHub()
    retries = []
    manager = SerialManager(hub, retry_delay=lambda attempt: retries.append(attempt) or 0.0)
    monkeypatch.setattr(
        "solve_toy.serial_manager.list_ports.comports",
        lambda: [SimpleNamespace(device="COM9")],
    )

    attempts = {"count": 0}
    closed = threading.Event()

    class FakeSerial:
        def __init__(self, port, baudrate, timeout=0.25):
            attempts["count"] += 1
            if attempts["count"] == 2:
                # First reconnect attempt fails while USB cable is still unplugged
                raise SerialException("port temporarily missing")
            self.is_open = True
            self._attempt = attempts["count"]
            self._emitted = False

        def reset_input_buffer(self):
            pass

        def readline(self):
            if not self._emitted:
                self._emitted = True
                seq = 1 if self._attempt == 1 else 2
                return f'{{"board":"LEFT","seq":{seq},"accel":{{"x":0,"y":0,"z":9.8}},"gyro":{{"x":0,"y":0,"z":0}}}}\n'.encode()
            if self._attempt == 1:
                raise SerialException("USB cable wiggled")
            closed.wait(timeout=1)
            return b""

        def close(self):
            self.is_open = False
            if self._attempt == 3:
                closed.set()

    monkeypatch.setattr("solve_toy.serial_manager.serial.Serial", FakeSerial)

    async def run():
        loop = asyncio.get_running_loop()
        delivered = asyncio.Event()
        publish = hub.publish

        async def observed_publish(packet, source):
            await publish(packet, source)
            if hub.stats["LEFT"].received == 2:
                delivered.set()

        monkeypatch.setattr(hub, "publish", observed_publish)
        manager.connect("COM9", 115200, loop)
        try:
            await asyncio.wait_for(delivered.wait(), timeout=5)
            return manager.snapshot()["COM9"]
        finally:
            manager.disconnect("COM9")

    snap = asyncio.run(run())
    assert attempts["count"] == 3
    assert retries == [1, 2]
    assert closed.is_set()
    assert snap["retries"] == 0
    assert snap["status"] == "connected"
    assert hub.stats["LEFT"].received >= 2


# ---- 5th Experience: Orchestra Conductor (yaw-drift-invariant 6-axis beats) --

from solve_toy.conductor import ConductingAnalyzer, dynamics_from_energy  # noqa: E402


def _simulate_conducting_strokes(period_ms: int, amplitude: float, gz_bias: float = 0.0, n_beats: int = 6):
    """Generate sinusoidal down-up baton strokes at exact period_ms intervals."""
    analyzer = ConductingAnalyzer(beats_per_bar=4, initial_bpm=100.0)
    beats = []
    total_ms = period_ms * n_beats
    for t in range(0, total_ms, 10):
        phase = (t % period_ms) / period_ms * (2 * math.pi)
        # Positive gy (downstroke) followed by zero-crossing into negative gy (upstroke)
        gy = amplitude * math.sin(phase)
        gz = gz_bias * math.sin(phase)
        pkt = SensorPacket("RIGHT", t // 10, 1000 + t, 1000 + t, Vec3(0, 0, G), Vec3(0, gy, gz))
        evt = analyzer.observe(pkt)
        if evt is not None:
            beats.append(evt)
    return analyzer, beats


def test_conducting_extracts_bpm_at_60_and_120_bpm():
    _, beats_120 = _simulate_conducting_strokes(period_ms=500, amplitude=2.5, n_beats=7)
    assert len(beats_120) >= 6
    assert beats_120[-1].bpm == pytest.approx(120.0, abs=3.0)
    assert [b.beat_in_bar for b in beats_120[:4]] == [1, 2, 3, 4]

    _, beats_75 = _simulate_conducting_strokes(period_ms=800, amplitude=2.5, n_beats=7)
    assert beats_75[-1].bpm == pytest.approx(75.0, abs=3.0)


def test_conducting_dynamics_and_section_cues_scale_with_stroke():
    _, soft = _simulate_conducting_strokes(period_ms=600, amplitude=1.3, gz_bias=0.0, n_beats=3)
    _, loud_strings = _simulate_conducting_strokes(period_ms=600, amplitude=5.5, gz_bias=2.4, n_beats=3)
    _, loud_brass = _simulate_conducting_strokes(period_ms=600, amplitude=4.2, gz_bias=-2.2, n_beats=3)

    assert soft[-1].dynamics in ("p", "mp") and soft[-1].cue == "tutti"
    assert loud_strings[-1].dynamics == "ff" and loud_strings[-1].cue == "strings"
    assert loud_brass[-1].dynamics in ("f", "ff") and loud_brass[-1].cue == "brass"
    assert dynamics_from_energy(0.4)[0] == "pp"


def test_conductor_route_and_websocket_beat_broadcast():
    client = TestClient(create_app())
    assert client.get("/conductor").status_code == 200
    assert client.get("/orchestra").status_code == 200
    assert client.get("/conductor/static/app.js").status_code == 200
    assert client.get("/conductor/static/synth.js").status_code == 200

    with client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "snapshot"
        saw_beat = False
        for step in range(45):
            gy = 3.2 * math.sin(step / 20 * math.pi)
            client.post(
                "/api/sensor",
                json={
                    "board": "RIGHT",
                    "seq": step,
                    "timestamp_ms": 1000 + step * 10,
                    "calibrated_on_board": True,
                    "accel": {"x": 0, "y": 0, "z": 9.80665},
                    "gyro": {"x": 0, "y": gy, "z": 0},
                },
            )
        # Drain queued WS messages and confirm conducting_beat was emitted
        for _ in range(46):
            msg = ws.receive_json()
            if msg.get("type") == "conducting_beat":
                saw_beat = True
                break
        assert saw_beat is True
