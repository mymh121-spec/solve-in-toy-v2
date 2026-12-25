"""NU IMU dashboard server entry point (FastAPI app factory)."""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import os
import secrets
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from serial.tools import list_ports

from solve_toy.hub import SensorHub
from solve_toy.bridge import MotionOutput
from solve_toy.lab import analyze, simulate
from solve_toy.protocol import normalize_packet
from solve_toy.serial_manager import SerialManager
from solve_toy.sources import DemoSource

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
EXPERIENCE_STATIC = {
    "lightsaber": ROOT / "_lightsaber" / "static",
    "tennis": ROOT / "_tennis_racket" / "static",
    "tennis-racket": ROOT / "_tennis_racket" / "static",
    "gun": ROOT / "_gun" / "static",
    "fishing": ROOT / "_fishing_rod" / "static",
    "fishing-rod": ROOT / "_fishing_rod" / "static",
    "conductor": ROOT / "_conductor" / "static",
    "orchestra": ROOT / "_conductor" / "static",
}
ALLOWED_BAUDRATES = {9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600}
ALLOWED_COMMANDS = {
    "CAL_GYRO",
    "CAL_STATUS",
    "RESET_CAL",
    "RECENTER",
    "EASTER=ON",
    "EASTER=OFF",
    "ZERO",
    "ZERO=CLEAR",
    "ZERO=CLEAR_ALL",
    "MODE=RAW",
    "MODE=MOTION",
    "MODE=SHORTCUT",
}
USB_HINTS = (
    "USB SERIAL", "USB 직렬", "USB-SERIAL", "USB TO SERIAL", "USB-TO-SERIAL",
    "USB UART", "USB CDC", "CP210", "CH340", "CH341", "FTDI", "ARDUINO", "ADAFRUIT", "NRF",
)


def _port_priority(item: Any) -> tuple[int, int, str]:
    identity = " ".join(
        filter(None, (item.description, item.manufacturer, item.product, item.hwid))
    ).upper()
    is_usb_serial = any(hint in identity for hint in USB_HINTS)
    is_usb = item.vid is not None or "USB" in identity
    digits = "".join(character for character in item.device if character.isdigit())
    return (0 if is_usb_serial else 1 if is_usb else 2, int(digits or 9999), item.device)


async def _json_body(request: Request) -> dict[str, Any]:
    """Parse a JSON object body, answering 422 instead of 500 on bad input."""
    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail="요청 본문이 올바른 JSON이 아닙니다.") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="요청 본문은 JSON 객체여야 합니다.")
    return body


def create_app(
    demo: bool = False, hub: SensorHub | None = None, sensor_token: str | None = None,
    motion_udp: int | None = None,
) -> FastAPI:
    """Build an app with its own hub, serial manager and optional demo source."""
    hub = hub or SensorHub()
    serial_manager = SerialManager(hub)
    if hub._command_broadcaster is None:
        hub.set_command_broadcaster(serial_manager.broadcast_command)
    demo_source = DemoSource(hub) if demo else None

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        output = MotionOutput(motion_udp) if motion_udp is not None else None
        if output:
            hub.motion_sink = output
        if demo_source:
            demo_source.start()
        try:
            yield
        finally:
            if output:
                hub.motion_sink = None
                output.close()
            if demo_source:
                await demo_source.stop()

    app = FastAPI(title="NU IMU Dashboard", version="1.1.0", lifespan=lifespan)
    app.state.hub = hub
    app.state.serial_manager = serial_manager

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    for experience, static_directory in EXPERIENCE_STATIC.items():
        app.mount(
            f"/{experience}/static",
            StaticFiles(directory=static_directory),
            name=f"{experience}-static",
        )

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/lab")
    async def lab_page() -> FileResponse:
        return FileResponse(STATIC / "lab.html")

    @app.post("/api/lab/simulate")
    async def simulate_motion(request: Request):
        try:
            return await asyncio.to_thread(simulate, await _json_body(request))
        except (ValueError, TypeError, OverflowError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/lab/analyze")
    async def analyze_motion(request: Request):
        try:
            return await asyncio.to_thread(analyze, await _json_body(request))
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            raise HTTPException(status_code=422, detail=f"분석할 데이터를 확인하세요. {exc}") from exc

    @app.get("/{experience}")
    async def experience_index(experience: str) -> FileResponse:
        """Serve every motion experience from the shared sensor process."""
        static_directory = EXPERIENCE_STATIC.get(experience)
        if static_directory is None:
            raise HTTPException(status_code=404, detail="존재하지 않는 모션 페이지입니다.")
        return FileResponse(static_directory / "index.html")

    @app.get("/api/status")
    async def api_status() -> dict[str, Any]:
        output = hub.motion_sink
        bridge = (dict(port=motion_udp, sent=output.sent, dropped=output.dropped)
                  if isinstance(output, MotionOutput) else None)
        return {**hub.status(), "serial_connections": serial_manager.snapshot(), "motion_udp": bridge}

    @app.get("/api/serial/ports")
    async def api_serial_ports() -> dict[str, Any]:
        detected = sorted(list_ports.comports(), key=_port_priority)
        ports = [
            {
                "device": item.device,
                "description": item.description or "Serial device",
                "hwid": item.hwid,
                "recommended": _port_priority(item)[0] <= 1,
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
        if baudrate not in ALLOWED_BAUDRATES:
            raise HTTPException(status_code=422, detail="지원하지 않는 통신 속도입니다.")
        try:
            serial_manager.connect(port, baudrate, asyncio.get_running_loop())
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True, "port": port, "status": "connecting"}

    @app.post("/api/serial/connect-all")
    async def api_serial_connect_all(request: Request) -> dict[str, Any]:
        body = await _json_body(request)
        try:
            baudrate = int(body.get("baudrate", 115200))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="통신 속도는 숫자여야 합니다.") from exc
        if baudrate not in ALLOWED_BAUDRATES:
            raise HTTPException(status_code=422, detail="지원하지 않는 통신 속도입니다.")
        detected = sorted(list_ports.comports(), key=_port_priority)
        recommended = [item.device for item in detected if _port_priority(item)[0] <= 1]
        result = serial_manager.connect_ports(recommended, baudrate, asyncio.get_running_loop())
        return {"ok": True, **result}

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
        if command not in ALLOWED_COMMANDS:
            raise HTTPException(status_code=422, detail="지원하지 않는 보드 명령입니다.")
        try:
            if command == "CAL_GYRO":
                matching = [board for board, source in hub.sources.items()
                            if source.upper() == f"SERIAL:{port.upper()}"]
                if not matching:
                    raise ValueError("연결된 보드의 정지 표본을 기다리세요.")
                for board in matching:
                    hub.calibration_window(board)
            serial_manager.send_command(port, command)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True, "port": port, "command": command}

    @app.post("/api/sensor")
    async def api_sensor(request: Request) -> dict[str, Any]:
        """Wi-Fi boards can POST the same JSON packet to this endpoint.

        If SOLVE_TOY_SENSOR_TOKEN is set, boards must send it in X-Sensor-Token.
        """
        expected = sensor_token or os.environ.get("SOLVE_TOY_SENSOR_TOKEN")
        if expected and not secrets.compare_digest(
            request.headers.get("x-sensor-token", ""), expected
        ):
            raise HTTPException(status_code=401, detail="센서 토큰이 올바르지 않습니다.")
        try:
            packet = normalize_packet(await request.json())
        except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=422, detail=f"잘못된 센서 JSON: {exc}") from exc
        await hub.publish(packet, "wifi")
        return {"ok": True, "board": packet.board}

    @app.post("/api/calibrate/{board}")
    async def api_calibrate(board: str) -> dict[str, Any]:
        try:
            return hub.calibrate(board)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/recenter")
    async def api_recenter_all() -> dict[str, Any]:
        boards = hub.recenter(None, trigger="web")
        return {"ok": True, "boards": boards}

    @app.post("/api/recenter/{board}")
    async def api_recenter_board(board: str) -> dict[str, Any]:
        boards = hub.recenter(board, trigger="web")
        return {"ok": True, "boards": boards}

    @app.get("/api/assist")
    async def api_get_assist() -> dict[str, Any]:
        return {"ok": True, "config": hub.assist_config.as_dict()}

    @app.post("/api/assist")
    async def api_set_assist(request: Request) -> dict[str, Any]:
        body = await _json_body(request)
        try:
            config = hub.update_assist(body)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True, "config": config}

    @app.get("/api/filter")
    async def api_get_filter() -> dict[str, Any]:
        return {"ok": True, "filter": hub.filter_info()}

    @app.post("/api/filter")
    async def api_set_filter(request: Request) -> dict[str, Any]:
        body = await _json_body(request)
        algorithm = str(body.get("algorithm", "")).strip()
        try:
            info = hub.set_algorithm(algorithm)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True, "filter": info}

    @app.get("/api/shortcut")
    async def api_get_shortcut() -> dict[str, Any]:
        return {"ok": True, "shortcut": hub.shortcut.status(round(time.time() * 1000))}

    @app.post("/api/shortcut")
    async def api_set_shortcut(request: Request) -> dict[str, Any]:
        body = await _json_body(request)
        try:
            state = hub.update_shortcut(body)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True, "shortcut": state}

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        channel = hub.connect(websocket)
        try:
            await websocket.send_json(
                {
                    "type": "snapshot",
                    "server_time_ms": round(time.time() * 1000),
                    "boards": hub.latest,
                    "assist_config": hub.assist_config.as_dict(),
                    "filter": hub.filter_info(),
                    "shortcut": hub.shortcut.status(round(time.time() * 1000)),
                }
            )
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await hub.disconnect(channel)

    return app


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="NU IMU 실시간 웹 대시보드")
    parser.add_argument("--demo", action="store_true", help="센서 없이 데모 데이터 생성")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--web-port", type=int, default=8000)
    parser.add_argument("--motion-udp", type=int, help="지정한 로컬 UDP 포트로 자세 전송 (기본 꺼짐)")
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="127.0.0.1 이외 주소에 바인딩하는 것을 허용 (인증이 없으므로 신뢰하는 네트워크에서만)",
    )
    return parser


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


app = create_app()

if __name__ == "__main__":
    import uvicorn

    args = build_parser().parse_args()
    if not is_loopback(args.host):
        if not args.allow_remote:
            sys.exit(
                f"--host {args.host} 는 같은 네트워크의 누구나 시리얼 명령과 센서 입력에 접근하게 만듭니다. "
                "의도한 것이면 --allow-remote 를 함께 지정하세요."
            )
        print("[경고] 외부 접근이 열려 있습니다. 대시보드 API에는 인증이 없습니다.")
    uvicorn.run(create_app(demo=args.demo, motion_udp=args.motion_udp), host=args.host, port=args.web_port)
