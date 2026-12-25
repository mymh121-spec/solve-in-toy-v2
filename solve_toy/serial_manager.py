"""Serial port connections managed from the dashboard (with auto-reconnect)."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable
from typing import Any

import serial
from serial import SerialException
from serial.tools import list_ports

from .hub import SensorHub
from .protocol import parse_sensor_line

ACTIVE_STATES = {"connecting", "connected", "reconnecting"}
EVENT_TYPES = {"calibration", "recenter", "status", "error", "event"}


def reconnect_delay(retries: int) -> float:
    return min(2.5, 0.6 + retries * 0.3)


class SerialManager:
    """Manage ports explicitly selected from the dashboard, auto-recovering mid-session drops."""

    def __init__(self, hub: SensorHub, *, retry_delay: Callable[[int], float] = reconnect_delay) -> None:
        self._hub = hub
        self._retry_delay = retry_delay
        self._lock = threading.Lock()
        self._connections: dict[str, dict[str, Any]] = {}

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {
                port: {
                    "status": item["status"],
                    "baudrate": item["baudrate"],
                    "error": item.get("error"),
                    "retries": item.get("retries", 0),
                }
                for port, item in self._connections.items()
            }

    def connect(self, port: str, baudrate: int, loop: asyncio.AbstractEventLoop) -> str:
        normalized = port.strip().upper()
        available = {item.device.upper(): item.device for item in list_ports.comports()}
        if normalized not in available:
            raise ValueError(f"{port} 포트를 찾을 수 없습니다. 포트 목록을 새로고침해 주세요.")
        actual_port = available[normalized]
        with self._lock:
            current = self._connections.get(actual_port)
            if current and current["status"] in ACTIVE_STATES:
                raise ValueError(f"{actual_port}는 이미 연결되어 있습니다.")
            stop_event = threading.Event()
            item = {
                "status": "connecting",
                "baudrate": baudrate,
                "error": None,
                "retries": 0,
                "stop": stop_event,
                "device": None,
            }
            self._connections[actual_port] = item
        threading.Thread(
            target=self._worker,
            args=(actual_port, baudrate, loop, stop_event),
            daemon=True,
        ).start()
        return actual_port

    def connect_ports(
        self, ports: list[str], baudrate: int, loop: asyncio.AbstractEventLoop
    ) -> dict[str, list[str]]:
        """Connect multiple candidate ports at once, skipping already-active ones."""
        connected: list[str] = []
        skipped: list[str] = []
        for port in ports:
            normalized = port.strip().upper()
            with self._lock:
                already = any(
                    name.upper() == normalized and item["status"] in ACTIVE_STATES
                    for name, item in self._connections.items()
                )
            if already:
                skipped.append(port)
                continue
            try:
                connected.append(self.connect(port, baudrate, loop))
            except ValueError:
                skipped.append(port)
        return {"connecting": connected, "skipped": skipped}

    def disconnect(self, port: str) -> None:
        normalized = port.strip().upper()
        with self._lock:
            match = next((name for name in self._connections if name.upper() == normalized), None)
            item = self._connections.get(match) if match else None
            if not item:
                raise ValueError(f"{port}는 연결되어 있지 않습니다.")
            was_terminal = item["status"] == "error"
            item["status"] = "disconnecting"
            item["stop"].set()
            device = item.get("device")
            if was_terminal and match:
                self._connections.pop(match, None)
        if device and device.is_open:
            try:
                device.close()
            except SerialException:
                pass

    def send_command(self, port: str, command: str) -> None:
        normalized = port.strip().upper()
        with self._lock:
            match = next((name for name in self._connections if name.upper() == normalized), None)
            item = self._connections.get(match) if match else None
            if not item or item["status"] != "connected" or not item.get("device"):
                raise ValueError(f"{port}가 연결되어 있지 않습니다.")
            device = item["device"]
            try:
                device.write((command + "\n").encode("ascii"))
                device.flush()
            except (SerialException, OSError) as exc:
                raise ValueError(f"{port} 명령 전송 실패: {exc}") from exc

    def broadcast_command(self, command: str) -> list[str]:
        """Send a command to every currently connected serial port (e.g., EASTER=ON)."""
        sent: list[str] = []
        payload = (command + "\n").encode("ascii")
        with self._lock:
            targets = [
                (port, item["device"])
                for port, item in self._connections.items()
                if item["status"] == "connected" and item.get("device") is not None
            ]
        for port, device in targets:
            try:
                device.write(payload)
                device.flush()
                sent.append(port)
            except (SerialException, OSError):
                continue
        return sent

    def _worker(
        self,
        port: str,
        baudrate: int,
        loop: asyncio.AbstractEventLoop,
        stop_event: threading.Event,
    ) -> None:
        ever_connected = False
        retries = 0
        try:
            while not stop_event.is_set():
                device: serial.Serial | None = None
                try:
                    print(f"[serial] 연결 시도: {port} @ {baudrate}")
                    device = serial.Serial(port, baudrate, timeout=0.25)
                    device.reset_input_buffer()
                    with self._lock:
                        item = self._connections.get(port)
                        if not item or item["stop"] is not stop_event:
                            device.close()
                            return
                        item["device"] = device
                        item["status"] = "connected"
                        item["error"] = None
                        item["retries"] = 0
                    was_reconnect = ever_connected and retries > 0
                    ever_connected = True
                    retries = 0
                    print(f"[serial] 연결됨: {port}")
                    if was_reconnect:
                        asyncio.run_coroutine_threadsafe(
                            self._hub.broadcast_event(
                                {"type": "serial_state", "port": port, "status": "reconnected"},
                                f"serial:{port}",
                            ),
                            loop,
                        )

                    while not stop_event.is_set():
                        raw = device.readline()
                        if not raw:
                            continue
                        text = raw.decode("utf-8", errors="replace").strip()
                        if text.startswith("{"):
                            try:
                                decoded = json.loads(text)
                            except json.JSONDecodeError:
                                decoded = None
                            if isinstance(decoded, dict) and decoded.get("type") in EVENT_TYPES:
                                asyncio.run_coroutine_threadsafe(
                                    self._hub.broadcast_event(decoded, f"serial:{port}"), loop
                                )
                                continue
                        try:
                            packet = parse_sensor_line(text)
                        except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                            self._hub.bad_lines += 1
                            continue
                        asyncio.run_coroutine_threadsafe(
                            self._hub.publish(packet, f"serial:{port}"), loop
                        )
                except (SerialException, OSError) as exc:
                    if stop_event.is_set():
                        break
                    if not ever_connected:
                        with self._lock:
                            item = self._connections.get(port)
                            if item and item["stop"] is stop_event:
                                item["status"] = "error"
                                item["error"] = str(exc)
                        print(f"[serial] {port} 초기 연결 오류: {exc}")
                        break
                    retries += 1
                    with self._lock:
                        item = self._connections.get(port)
                        if item and item["stop"] is stop_event:
                            item["device"] = None
                            item["status"] = "reconnecting"
                            item["error"] = str(exc)
                            item["retries"] = retries
                    print(f"[serial] {port} 연결 끊김 · 재연결 대기 ({retries}회): {exc}")
                    if device and device.is_open:
                        try:
                            device.close()
                        except SerialException:
                            pass
                        device = None
                    stop_event.wait(self._retry_delay(retries))
                finally:
                    if device and device.is_open:
                        try:
                            device.close()
                        except SerialException:
                            pass
                    with self._lock:
                        item = self._connections.get(port)
                        if item and item["stop"] is stop_event:
                            item["device"] = None
        finally:
            with self._lock:
                item = self._connections.get(port)
                if item and item["stop"] is stop_event and stop_event.is_set():
                    self._connections.pop(port, None)
