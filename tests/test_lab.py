import asyncio
import json
import socket
import time
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app import create_app
from solve_toy.gestures import LABELS
from solve_toy.hub import BoardStats, ClientChannel, SensorHub
from solve_toy.lab import analyze, simulate
from solve_toy.models import SensorPacket, Vec3
from solve_toy.shortcut import ShortcutEngine
from solve_toy.telemetry import HandPairs, Timing, calibration_quality


def packet(n, rx, board="LEFT", gyro=0, ts=None):
    return SensorPacket(
        board,
        n,
        ts if ts is not None else n * 10 + 100,
        rx,
        Vec3(0, 0, 9.80665),
        Vec3(0, gyro, 0),
        calibrated_on_board=True,
    )


def test_absent_mode_disables_keys():
    sent = []
    engine = ShortcutEngine(True, lambda chord: sent.append(chord))
    engine.observe("LEFT", {"mode_id": "shortcut"}, dict(x=0, y=0, z=0), 1000)
    assert engine.observe("LEFT", {}, dict(x=0, y=0, z=4), 61000) == ([], [])
    assert not sent


@pytest.mark.parametrize("delay,passes", [(0, True), (250, True), (251, False), (60000, False)])
def test_pair_requires_actual_threshold_crossings(delay, passes):
    engine = ShortcutEngine(False)
    extra = dict(mode_id="shortcut", updown_count=10)
    rest = dict(x=0, y=0, z=0)
    engine.observe("LEFT", extra, rest, 1000)
    engine.observe("LEFT", extra, rest, 1000 + delay)  # held count cannot refresh the crossing
    _, commands = engine.observe("RIGHT", extra, rest, 1000 + delay)
    assert bool(commands) == passes
    assert not engine.observe("RIGHT", extra, rest, 1001 + delay)[1]


def test_resume_does_not_retrigger_held_counts_or_flicks():
    async def exercise():
        keys, commands = [], []
        hub = SensorHub(shortcut_engine=ShortcutEngine(True, keys.append))
        hub.set_command_broadcaster(commands.append)

        async def both(seq, rx, count, speed=0):
            for hand in ("LEFT", "RIGHT"):
                row = replace(
                    packet(seq, rx, hand, gyro=speed), extra={"mode_id": "shortcut", "updown_count": count}
                )
                await hub.publish(row, "serial")

        await both(1, 1000, 10)
        assert commands == ["EASTER=ON"]
        await both(2, 61000, 10, 5)
        await both(3, 61010, 10, 5)
        assert not keys and commands == ["EASTER=ON"]
        for seq in range(4, 9):
            await both(seq, 61000 + 10 * seq, 9)
        await both(9, 61100, 10)
        assert commands == ["EASTER=ON", "EASTER=ON"]

    asyncio.run(exercise())


def test_fresh_window_and_constant_spin():
    samples = [packet(i, i * 10) for i in range(100)]
    assert calibration_quality(samples, 1490)["ready"]
    assert not calibration_quality(samples, 1491)["ready"]
    assert not calibration_quality([packet(i, i * 10, gyro=0.5) for i in range(100)], 1000)["ready"]


def test_offline_calibration_rejected_and_reconnect_drops_history():
    async def exercise():
        hub = SensorHub()
        now = round(time.time() * 1000)
        for seq in range(50):
            await hub.publish(packet(seq, now - 60000 + seq * 10), "serial:COM1")
        with pytest.raises(ValueError, match="500ms"):
            hub.calibrate("LEFT")
        await hub.publish(packet(51, now), "serial:COM1")
        assert len(hub.samples["LEFT"]) == 1
        with pytest.raises(ValueError, match="40"):
            hub.calibrate("LEFT")

    asyncio.run(exercise())


def test_serial_command_never_sent_when_stale(monkeypatch):
    app = create_app()
    sent = []
    monkeypatch.setattr(app.state.serial_manager, "send_command", lambda *args: sent.append(args))
    hub = app.state.hub
    hub.sources["LEFT"] = "serial:COM4"
    with TestClient(app) as client:
        command = {"port": "COM4", "command": "CAL_GYRO"}
        hub.samples["LEFT"].extend(packet(n, n * 10) for n in range(60))
        assert client.post("/api/serial/command", json=command).status_code == 409
        assert not sent
        hub.samples["LEFT"].clear()
        now = round(time.time() * 1000)
        hub.samples["LEFT"].extend(packet(n, now - 590 + n * 10) for n in range(60))
        assert client.post("/api/serial/command", json=command).status_code == 200
        assert len(sent) == 1


def test_reorder_and_duplicate_do_not_corrupt_filters():
    async def exercise():
        hub = SensorHub()
        for i in [1, 3, 2, 3, 4]:
            await hub.publish(packet(i, 2000 + i * 10), "wifi")
        stats = hub.stats["LEFT"]
        assert stats.as_dict() == {"received": 5, "lost": 0, "restarts": 0}
        assert stats.reordered == stats.duplicates == 1
        assert [s.seq for s in hub.samples["LEFT"]] == [1, 3, 4]

    asyncio.run(exercise())


def test_counter_wrap_and_gap_memory_limit():
    s = BoardStats()
    for n in (0xFFFFFFFE, 0xFFFFFFFF, 0, 1):
        s.observe(n)
    assert s.lost == s.restarts == 0
    s.observe(10**9)
    assert len(s.missing) == 128


def test_slow_client_retains_events_before_samples():
    async def exercise():
        sent = []

        class Socket:
            async def send_text(self, msg):
                sent.append(json.loads(msg)["type"])

        c = ClientChannel(Socket(), max_queue=2)
        for name in ["recenter", "sensor", "sensor", "calibration", "sensor"]:
            c.offer(json.dumps({"type": name}))
        c.start()
        await asyncio.sleep(0)
        await c.close()
        assert sent == ["recenter", "calibration"]
        assert c.dropped == 3 and c.dropped_events == 0

    asyncio.run(exercise())


def test_two_independent_clocks_and_pair_expiration():
    left, right = Timing(), Timing()
    pair = HandPairs()
    a = dict(x=0, y=2, z=0)
    b = dict(x=0, y=-2, z=0)
    for i in range(10):
        l = left.observe(packet(i, 1000 + i * 10, ts=700 + i * 10))
        r = right.observe(packet(i, 1003 + i * 10 + i % 2 * 4, "RIGHT", ts=97000 + i * 10))
        pair.observe("LEFT", l, a)
        result = pair.observe("RIGHT", r, b)
        assert result["skew_ms"] == 3 and result["relation"] == "opposite"
    assert right.report()["hz"] == 100
    assert pair.observe("LEFT", 1200, a) is None
    assert pair.observe("RIGHT", 1241, b) is None


@pytest.mark.parametrize("label", [*LABELS, "rest"])
def test_repeatable_simulation_and_gesture_labels(label):
    data = simulate(dict(pattern=label, seconds=4, loss=3, jitter=9, seed=19))
    assert data == simulate(dict(pattern=label, seconds=4, loss=3, jitter=9, seed=19))
    result = analyze(data)
    assert result["pairs"] > 300
    for info in result["boards"].values():
        assert info["gesture"]["label"] == ("idle" if label == "rest" else label)
    for info in result["filters"].values():
        assert len(info["poses"]) == len(data["frames"])
        assert info["p95_us"] >= info["median_us"] > 0


def test_custom_template_tolerates_rate_change_but_rejects_different_motion():
    data = simulate(dict(pattern="swing", seconds=2))
    template = analyze(data)["boards"]["LEFT"]["gesture"]["signature"]
    for label, expected in [("swing", "my swing"), ("twist", None)]:
        sample = simulate(dict(pattern=label, hz=75, seconds=2, seed=9))
        sample["templates"] = [{"name": "my swing", "values": template}]
        assert analyze(sample)["boards"]["LEFT"]["gesture"]["match"] == expected


def test_replay_does_not_pair_or_calibrate_across_sources():
    data = simulate(dict(pattern="rest", seconds=2, jitter=0))
    rows = data["frames"]
    del rows[100]
    rows[-2]["source"] = "serial:COM2"
    info = analyze(data)["boards"]["LEFT"]
    assert info["resets"] == info["gaps"] == 1
    assert not info["quality"]["ready"] and info["quality"]["samples"] == 1
    assert info["yaw_change"] == {"complementary": 0, "madgwick": 0}


def test_lab_has_no_live_effects():
    hub = SensorHub()
    with TestClient(create_app(hub=hub)) as client:
        assert client.get("/lab").is_success
        data = client.post("/api/lab/simulate", json={"seconds": 2}).json()
        data["frames"][0]["mode_id"] = "shortcut"
        assert client.post("/api/lab/analyze", json=data).is_success
        assert not hub.latest and not hub.shortcut.recent_actions
        for bad in [{"frames": []}, {"frames": [None]}, {**data, "templates": [{}]}]:
            assert client.post("/api/lab/analyze", json=bad).status_code == 422
        assert client.post("/api/lab/simulate", json={"hz": 1000}).status_code == 422


def test_udp_is_local_opt_in_and_decodable():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(2)
        port = sock.getsockname()[1]
        with TestClient(create_app(motion_udp=port)) as client:
            p = packet(1, 1000).to_dict()
            assert client.post("/api/sensor", json=p).is_success
            message = json.loads(sock.recv(2048))
            assert message["schema"] == "nu-pose/1" and message["board"] == "LEFT"
            assert "orientation" in message
            assert client.get("/api/status").json()["motion_udp"]["sent"] == 1
        with TestClient(create_app()) as client:
            assert client.get("/api/status").json()["motion_udp"] is None
