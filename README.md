# Solve in Toy

NU40 보드 두 대와 6축 IMU 두 대를 위한 양손형 모션 대시보드입니다.
카메라 없이 USB 시리얼 IMU 데이터만 사용합니다.

## 폴더 구성

- `andrew/andrew.ino`: 좌우 보드 공용 펌웨어
- `app.py`: FastAPI 라우트와 서버 진입점
- `solve_toy/`: 핵심 로직 모듈 (`protocol` 패킷 파싱, `motion_filter` 자세 필터, `hub` WebSocket 배포, `serial_manager` 시리얼 연결)
- `tests/`: pytest 테스트 (`python -m pip install pytest` 후 `python -m pytest`)
- `static`: 메인 대시보드
- `_lightsaber`: IMU 광선검 에셋
- `_tennis_racket`: IMU 테니스 라켓 에셋
- `_gun`: IMU 블래스터 에셋
- `_fishing_rod`: IMU 낚싯대 에셋

각 3D 에셋은 외부 모델 파일을 불러오지 않고 JavaScript 도형으로 생성됩니다.
로컬 Three.js 파일을 함께 포함하므로 에셋 표시에는 인터넷 연결이 필요하지 않습니다.

## 펌웨어 업로드

양쪽 보드에 같은 `andrew.ino`를 사용합니다. 업로드 전에 아래 설정만 변경합니다.

```cpp
// 왼손 보드
#define DEFAULT_HAND_SIDE HAND_LEFT

// 오른손 보드
#define DEFAULT_HAND_SIDE HAND_RIGHT
```

왼손 보드 업로드 후 값을 `HAND_RIGHT`로 바꾸고 오른손 보드에 다시 업로드합니다.

## 실행

`start_dashboard.bat`을 더블클릭합니다. 처음 실행할 때 필요한 Python 패키지가 없으면
`requirements.txt`를 이용해 설치합니다. 대시보드가 열리면 각 보드의 COM 포트를 선택하고
`CONNECT`를 누릅니다.

수동 실행은 다음과 같습니다.

```powershell
python -m pip install -r requirements.txt
python app.py
```

센서 없이 화면을 확인하려면 다음 명령을 사용합니다.

```powershell
python app.py --demo
```

## 화면 주소

| 화면 | 주소 |
| --- | --- |
| 대시보드 | `http://127.0.0.1:8000/` |
| 광선검 | `http://127.0.0.1:8000/lightsaber` |
| 테니스 라켓 | `http://127.0.0.1:8000/tennis` |
| 총 | `http://127.0.0.1:8000/gun` |
| 낚싯대 | `http://127.0.0.1:8000/fishing` |

`app.py`는 `andrew.ino`가 보내는 g 및 deg/s 값을 대시보드 내부 표준인 m/s² 및
rad/s로 변환합니다. 기존 `board/accel/gyro` JSON과 CSV 형식도 계속 지원합니다.

## 영점 보정

센서를 움직이지 않고 평평하게 둔 뒤 대시보드의 영점 보정 버튼을 누릅니다.
대시보드는 보드에 `CAL_GYRO` 명령을 보내며, `andrew.ino`가 보정을 마치면 현재 자세를
화면의 0도 기준으로 다시 설정합니다.

Arduino IDE의 시리얼 모니터가 COM 포트를 사용 중이면 대시보드에서 연결할 수 없으므로
시리얼 모니터를 먼저 닫아야 합니다.


## 구조와 Rust 가속

- `solve_toy/models.py`: 불변 값 객체 (`Vec3`, `SensorPacket`)
- `solve_toy/motion_filter.py`: `OrientationFilter` 인터페이스와 순수 Python 구현
- `solve_toy/rust_filter.py`, `rust/solve_toy_core`: 같은 필터의 Rust(PyO3) 구현
- `solve_toy/filters.py`: `create_filter()`가 Rust 확장이 설치돼 있으면 Rust를, 아니면 Python을 선택합니다. `SOLVE_TOY_NO_RUST=1`이면 Python을 강제합니다.
- `solve_toy/sources.py`: `SensorSource` 인터페이스와 `DemoSource`
- `app.py`의 `create_app()`은 앱마다 독립된 hub와 시리얼 관리자를 만듭니다.

Rust 확장 빌드(선택, Rust 툴체인 필요):

```powershell
python -m pip install maturin
python -m maturin build --release -m rust/solve_toy_core/Cargo.toml -o rust/dist
python -m pip install rust/dist/solve_toy_core-0.1.0-cp310-abi3-win_amd64.whl
```

확장이 없어도 앱은 Python 구현으로 그대로 동작합니다. `tests/test_core.py`가 두 구현의 출력이 같은지 비교합니다.

## 필터 선택

기본은 보완 필터(complementary)입니다. Madgwick 필터를 쓰려면 환경 변수를 설정합니다.

```powershell
$env:SOLVE_TOY_FILTER = "madgwick"
python app.py
```

Madgwick는 `solve_toy/madgwick.py`에 Python 구현만 있습니다. 편향 추정, 정지 감지, 보정 로직은 보완 필터와 공유하고 자세 갱신만 쿼터니언으로 바꿨습니다. Rust 가속은 보완 필터에만 적용됩니다.

## 알려진 한계

센서가 6축 IMU라서 yaw(z축 회전)는 절대 기준이 없고 시간이 지나면 드리프트가 생깁니다. 이는 하드웨어 한계이며, 관련 코드는 일부러 수정하지 않습니다. 자세한 지침은 [AGENTS.md](AGENTS.md)를 참고하세요. yaw가 틀어지면 영점 보정으로 기준을 다시 잡습니다.

## 운영 메모

- 기본 바인딩은 `127.0.0.1`입니다. 다른 주소(`--host 0.0.0.0` 등)는 인증이 없으므로 `--allow-remote`를 함께 줘야 시작됩니다.
- Wi-Fi 보드의 `POST /api/sensor`는 `SOLVE_TOY_SENSOR_TOKEN` 환경 변수를 설정하면 `X-Sensor-Token` 헤더가 있어야 받습니다.
- `GET /api/status`에 보드별 `link`(수신, 손실, 재시작 횟수)와 `ws_clients`, `ws_dropped`가 포함됩니다. 손실은 펌웨어 `seq`의 빈 구간으로 셉니다.
- 대시보드의 WebSocket 클라이언트는 각자 제한된 큐를 가지며, 느린 클라이언트는 자기 메시지만 버립니다.
- 테스트 환경은 `python -m pip install -r requirements-dev.txt`로 준비합니다. GitHub Actions(`.github/workflows/ci.yml`)가 Python 구현과 Rust 구현을 각각 테스트합니다.
