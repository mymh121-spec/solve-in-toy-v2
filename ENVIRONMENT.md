# Solve in Toy 실행 환경과 의존성

**센서 없이 체험하려면 Python과 브라우저만 준비하고 `--demo`로 실행합니다.** Rust/Cargo는 선택형 가속 모듈을 직접 빌드할 때 사용합니다. 기본 대시보드와 시연에는 외부 API 키가 필요하지 않습니다.

## 필수 의존성

| 항목 | 필요한 이유 |
|---|---|
| Python 3.10 이상, pip, venv | [CI](.github/workflows/ci.yml)는 Python 3.10과 3.12에서 대시보드 코드를 검사합니다. |
| [requirements.txt](requirements.txt) | FastAPI와 Uvicorn이 로컬 서버를 실행합니다. pySerial은 USB 통신에 쓰이며 시연 모드에서도 함께 설치합니다. |
| 웹 브라우저 | WebSocket으로 센서값을 받고, 3D 화면에는 WebGL을 사용합니다. Three.js 파일은 저장소에 포함돼 있습니다. |

## 기본 실행

저장소 루트에서 실행합니다. 아래는 Windows PowerShell 예시입니다. macOS와 Linux에서는 `source .venv/bin/activate`로 가상환경을 활성화합니다.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py --demo
```

브라우저에서 `http://127.0.0.1:8000/`을 엽니다. 가상 입력을 종료하려면 터미널에서 Ctrl+C를 누릅니다. 실제 보드를 연결할 때는 `python app.py` 또는 Windows용 [start_dashboard.bat](start_dashboard.bat)을 사용합니다.

## 선택 의존성

| 기능 | 추가로 준비할 항목 |
|---|---|
| 양손 동작 입력 | NU40 보드 두 대, 6축 IMU 두 대, USB 데이터 케이블과 인식된 시리얼 포트가 필요합니다. 대시보드에서 좌우 포트를 연결합니다. |
| 펌웨어 올리기 | NU40용 보드 설정을 갖춘 Arduino 개발 환경에서 [andrew.ino](andrew/andrew.ino)의 `DEFAULT_HAND_SIDE`를 좌우에 맞게 변경해 각각 업로드합니다. 펌웨어가 준비된 보드로 실행할 때는 개발 환경을 생략합니다. |
| 보완 필터 가속 | [Rust 확장](rust/solve_toy_core/Cargo.toml)을 빌드할 때 Rust/Cargo, 플랫폼용 링커와 Maturin이 필요합니다. Windows MSVC 환경에서는 C++ Build Tools와 Windows SDK를 준비합니다. |
| 3D 지휘봉 소리 | Web Audio를 지원하는 브라우저에서 소리 재생을 허용합니다. |

### Rust 가속을 직접 빌드할 때

기본 가상환경을 활성화한 상태에서 다음 명령을 실행합니다.

```sh
python -m pip install "maturin>=1.5,<2"
python -m maturin build --release -m rust/solve_toy_core/Cargo.toml -o rust/dist
python -m pip install --no-index --find-links rust/dist solve_toy_core
```

현재 Python과 운영체제에 맞게 빌드한 휠을 설치하면 [필터 선택 코드](solve_toy/filters.py)가 보완 필터에 Rust 구현을 사용합니다. 확장이 없거나 `SOLVE_TOY_NO_RUST=1`이면 Python 구현을 사용합니다. Madgwick 필터는 Python으로 실행합니다.

## 외부 API와 키

시연과 USB 연결은 로컬에서 동작합니다. `GET /api/status`와 `POST /api/sensor`는 [앱 자체의 API](app.py)입니다. 외부 서비스에 가입할 필요가 없습니다.

네트워크 센서 입력에서 `SOLVE_TOY_SENSOR_TOKEN`을 설정했다면 송신 측의 `X-Sensor-Token` 헤더에 같은 값을 넣습니다. 이 설정은 센서 입력 경로에만 적용됩니다. 기본 서버 주소는 `127.0.0.1`입니다.

## 설치 확인과 테스트

```sh
python -m pip check
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

[개발용 패키지](requirements-dev.txt)에 pytest, HTTPX와 Maturin이 포함됩니다. Python 구현만 검사할 때는 PowerShell에서 `$env:SOLVE_TOY_NO_RUST = "1"`을 먼저 설정합니다. Rust 구현과 비교할 때는 새 터미널에서 가상환경을 활성화하고 확장을 설치한 뒤 같은 테스트를 실행합니다. 실제 USB 통신은 보드를 연결해 별도로 확인합니다.

[README로 돌아가기](README.md)
