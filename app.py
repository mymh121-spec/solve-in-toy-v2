"""LSM6DS3TR-C serial/Wi-Fi JSON bridge and local dashboard server."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from serial.tools import list_ports

from solve_toy.hub import SensorHub
from solve_toy.protocol import normalize_packet
from solve_toy.serial_manager import SerialManager


ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
EXPERIENCE_STATIC = {
    "lightsaber": ROOT / "_lightsaber" / "static",
    "tennis": ROOT / "_tennis_racket" / "static",
    "tennis-racket": ROOT / "_tennis_racket" / "static",
    "gun": ROOT / "_gun" / "static",
    "fishing": ROOT / "_fishing_rod" / "static",
    "fishing-rod": ROOT / "_fishing_rod" / "static",
}


hub = SensorHub()
serial_manager = SerialManager(hub)
@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    task: asyncio.Task[None] | None = None
    if app.state.config.demo:
        task = asyncio.create_task(demo_worker())
    try:
        yield
    finally:
        if task:
            task.cancel()


app = FastAPI(title="NU IMU Dashboard", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
for experience, static_directory in EXPERIENCE_STATIC.items():
    app.mount(
        f"/{experience}/static",
        StaticFiles(directory=static_directory),
        name=f"{experience}-static",
    )


async def _json_body(request: Request) -> dict[str, Any]:
    """Parse a JSON object body, answering 422 instead of 500 on bad input."""
    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail="요청 본문이 올바른 JSON이 아닙니다.") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="요청 본문은 JSON 객체여야 합니다.")
    return body


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/{experience}")
async def experience_index(experience: str) -> FileResponse:
    """Serve every motion experience from the shared sensor process."""
    static_directory = EXPERIENCE_STATIC.get(experience)
    if static_directory is None:
        raise HTTPException(status_code=404, detail="존재하지 않는 모션 페이지입니다.")
    return FileResponse(static_directory / "index.html")


@app.get("/api/status")
async def api_status() -> dict[str, Any]:
    return {**hub.status(), "serial_connections": serial_manager.snapshot()}


@app.get("/api/serial/ports")
async def api_serial_ports() -> dict[str, Any]:
    usb_hints = (
        "USB SERIAL",
        "USB 직렬",
        "USB-SERIAL",
        "USB TO SERIAL",
        "USB-TO-SERIAL",
        "USB UART",
        "USB CDC",
        "CP210",
        "CH340",
        "CH341",
        "FTDI",
        "ARDUINO",
        "ADAFRUIT",
        "NRF",
    )

    def port_priority(item: Any) -> tuple[int, int, str]:
        identity = " ".join(
            filter(None, (item.description, item.manufacturer, item.product, item.hwid))
        ).upper()
        is_usb_serial = any(hint in identity for hint in usb_hints)
        is_usb = item.vid is not None or "USB" in identity
        digits = "".join(character for character in item.device if character.isdigit())
        return (0 if is_usb_serial else 1 if is_usb else 2, int(digits or 9999), item.device)

    detected = sorted(list_ports.comports(), key=port_priority)
    ports = [
        {
            "device": item.device,
            "description": item.description or "Serial device",
            "hwid": item.hwid,
            "recommended": port_priority(item)[0] <= 1,
        }
        for item in detected
    ]
    return {"ports": ports, "connections": serial_manager.snapshot()}


@app.post("/api/serial/connect")
async def api_serial_connect(request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    port = str(body.get("port", "")).strip()
    try:
        baudrate = int(body.get("baudrate", 115200))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="통신 속도는 숫자여야 합니다.") from exc
    if not port:
        raise HTTPException(status_code=422, detail="연결할 COM 포트를 선택해 주세요.")
    if baudrate not in {9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600}:
        raise HTTPException(status_code=422, detail="지원하지 않는 통신 속도입니다.")
    try:
        serial_manager.connect(port, baudrate, asyncio.get_running_loop())
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "port": port, "status": "connecting"}


@app.delete("/api/serial/connect/{port}")
async def api_serial_disconnect(port: str) -> dict[str, Any]:
    try:
        serial_manager.disconnect(port)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "port": port, "status": "disconnected"}


@app.post("/api/serial/command")
async def api_serial_command(request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    port = str(body.get("port", "")).strip()
    command = str(body.get("command", "")).strip().upper()
    allowed = {"CAL_GYRO", "CAL_STATUS", "RESET_CAL"}
    if command not in allowed:
        raise HTTPException(status_code=422, detail="지원하지 않는 보드 명령입니다.")
    try:
        serial_manager.send_command(port, command)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "port": port, "command": command}


@app.post("/api/sensor")
async def api_sensor(request: Request) -> dict[str, Any]:
    """Wi-Fi boards can POST the same JSON packet to this endpoint."""
    try:
        packet = normalize_packet(await request.json())
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail=f"잘못된 센서 JSON: {exc}") from exc
    await hub.publish(packet, "wifi")
    return {"ok": True, "board": packet["board"]}


@app.post("/api/calibrate/{board}")
async def api_calibrate(board: str) -> dict[str, Any]:
    try:
        return hub.calibrate(board)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    hub.clients.add(websocket)
    try:
        await websocket.send_json({"type": "snapshot", "boards": hub.latest})
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(websocket)


async def demo_worker() -> None:
    seq = 0
    while True:
        now = time.monotonic()
        for board, phase in (("LEFT", 0.0), ("RIGHT", 1.3)):
            packet = normalize_packet(
                {
                    "board": board,
                    "seq": seq,
                    "timestamp_ms": int(now * 1000),
                    "accel": {
                        "x": math.sin(now + phase) * 2,
                        "y": math.cos(now * 0.7 + phase) * 2,
                        "z": 9.81 + math.sin(now * 0.5 + phase) * 0.25,
                    },
                    "gyro": {
                        "x": math.sin(now * 1.4 + phase),
                        "y": math.cos(now * 1.1 + phase) * 0.7,
                        "z": math.sin(now * 0.8 + phase) * 0.5,
                    },
                }
            )
            await hub.publish(packet, "demo")
        seq += 1
        await asyncio.sleep(0.02)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="NU IMU 실시간 웹 대시보드")
    parser.add_argument("--demo", action="store_true", help="센서 없이 데모 데이터 생성")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--web-port", type=int, default=8000)
    return parser


if __name__ == "__main__":
    import uvicorn

    args = build_parser().parse_args()
    app.state.config = args
    uvicorn.run(app, host=args.host, port=args.web_port)
else:
    app.state.config = build_parser().parse_args([])
