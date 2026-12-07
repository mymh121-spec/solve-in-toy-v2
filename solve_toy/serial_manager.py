"""Serial port connections managed from the dashboard."""

from __future__ import annotations

import asyncio
import json
import threading
from typing import Any

import serial
from serial import SerialException
from serial.tools import list_ports

from .hub import SensorHub
from .protocol import parse_sensor_line


class SerialManager:
    """Manage ports explicitly selected from the dashboard."""

    def __init__(self, hub: SensorHub) -> None:
        self._hub = hub
        self._lock = threading.Lock()
        self._connections: dict[str, dict[str, Any]] = {}

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {
                port: {
                    "status": item["status"],
                    "baudrate": item["baudrate"],
                    "error": item.get("error"),
                }
                for port, item in self._connections.items()
            }

    def connect(self, port: str, baudrate: int, loop: asyncio.AbstractEventLoop) -> None:
        normalized = port.strip().upper()
        available = {item.device.upper(): item.device for item in list_ports.comports()}
        if normalized not in available:
            raise ValueError(f"{port} 포트를 찾을 수 없습니다. 포트 목록을 새로고침해 주세요.")
        actual_port = available[normalized]
        with self._lock:
            current = self._connections.get(actual_port)
            if current and current["status"] in {"connecting", "connected"}:
                raise ValueError(f"{actual_port}는 이미 연결되어 있습니다.")
            stop_event = threading.Event()
            item = {
                "status": "connecting",
                "baudrate": baudrate,
                "error": None,
                "stop": stop_event,
                "device": None,
            }
            self._connections[actual_port] = item
        threading.Thread(
            target=self._worker,
            args=(actual_port, baudrate, loop, stop_event),
            daemon=True,
        ).start()

    def disconnect(self, port: str) -> None:
        with self._lock:
            item = self._connections.get(port)
            if not item:
                raise ValueError(f"{port}는 연결되어 있지 않습니다.")
            item["status"] = "disconnecting"
            item["stop"].set()
            device = item.get("device")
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

    def _worker(
        self,
        port: str,
        baudrate: int,
        loop: asyncio.AbstractEventLoop,
        stop_event: threading.Event,
    ) -> None:
        device: serial.Serial | None = None
        try:
            print(f"[serial] 수동 연결 시도: {port} @ {baudrate}")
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
            print(f"[serial] 연결됨: {port}")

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
                    if isinstance(decoded, dict) and decoded.get("type") in {
                        "calibration",
                        "recenter",
                        "status",
                        "error",
                        "event",
                    }:
                        asyncio.run_coroutine_threadsafe(
                            self._hub.broadcast_event(decoded, f"serial:{port}"), loop
                        )
                        continue
                try:
                    packet = parse_sensor_line(text)
                except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                    self._hub.bad_lines += 1
                    continue
                asyncio.run_coroutine_threadsafe(self._hub.publish(packet, f"serial:{port}"), loop)
        except (SerialException, OSError) as exc:
            if not stop_event.is_set():
                with self._lock:
                    item = self._connections.get(port)
                    if item and item["stop"] is stop_event:
                        item["status"] = "error"
                        item["error"] = str(exc)
                print(f"[serial] {port} 연결 오류: {exc}")
        finally:
            if device and device.is_open:
                device.close()
            with self._lock:
                item = self._connections.get(port)
                if item and item["stop"] is stop_event and stop_event.is_set():
                    self._connections.pop(port, None)
                elif item and item["stop"] is stop_event:
                    item["device"] = None
