# Solve in Toy

[실행 환경과 의존성 안내](ENVIRONMENT.md) · 필수 프로그램, 선택 기능, API 키, 설치 확인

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
- `_conductor`: 6축 IMU 및 마우스 지휘 기반 3D 오케스트라 지휘봉 & Web Audio 신시사이저 (`solve_toy/conductor.py`)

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
| 오케스트라 지휘봉 | `http://127.0.0.1:8000/conductor` |

`app.py`는 `andrew.ino`가 보내는 g 및 deg/s 값을 대시보드 내부 표준인 m/s² 및
rad/s로 변환합니다. 기존 `board/accel/gyro` JSON과 CSV 형식도 계속 지원합니다.

## 정면 리센터 및 바닥 영점 보정

플레이 중 **정면 정렬(YAW 리셋)**과 초기 **바닥 자이로 영점 보정**을 분리해 사용할 수 있습니다.

- **손에 쥔 채 즉시 정면 리셋 (`YAW = 0°`, 기울기 `roll`/`pitch` 유지)**
  - **NU-40 보드 물리 버튼**: 보드의 `BUTTON2`(P0.12)를 짧게 누르면 즉시 현재 바라보는 방향이 화면 정면(`0°`)으로 맞춰지며 보드 LED가 짧게 깜빡입니다. (`BUTTON1` 짧게 누름은 `raw -> motion -> shortcut` 모드 순환)
  - **키보드 / 웹 UI**: 대시보드 및 모든 3D 체험 화면에서 `Space`(또는 `R`) 키를 누르거나 `정면 리셋` 버튼을 클릭합니다 (`POST /api/recenter`).
- **바닥 영점 보정 (`CAL_GYRO`, 자이로 편차 + 수평 0° 전체 재설정)**
  - 센서를 움직이지 않고 바닥에 평평하게 둔 뒤 대시보드의 `바닥 영점 보정` 버튼을 누릅니다.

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

## 필터 선택 (실시간 전환 지원)

대시보드 화면의 필터 드롭다운(또는 `POST /api/filter`)에서 서버 재시작 없이 **보완 필터(Complementary, Rust 가속)**와 **Madgwick 쿼터니언 필터**를 실시간으로 전환할 수 있습니다. 시작 기본값을 환경 변수로 지정하려면 다음과 같이 실행합니다.

```powershell
$env:SOLVE_TOY_FILTER = "madgwick"
python app.py
```

Madgwick는 `solve_toy/madgwick.py`에 Python 구현만 있습니다. 편향 추정, 정지 감지, 보정 로직은 보완 필터와 공유하고 자세 갱신만 쿼터니언으로 바꿨습니다. Rust 가속은 보완 필터에만 적용됩니다.

## 6축 IMU 한계와 2단계 드리프트 완화 설계

센서(`LSM6DS3TR-C`)가 지자기 없는 6축 IMU라서 yaw(z축 회전)의 절대 방위 기준은 없지만, 상용 6축 콘솔 컨트롤러와 동일한 2단계 설계로 드리프트를 억제합니다(자세한 설계 원칙은 [AGENTS.md](AGENTS.md) 참고).

1. **신호·적분 레벨 (드리프트 속도 억제)**
   - 보드 하드웨어 타이머(`ts_ms` / `timestamp_ms`) 우선 `dt` 계산으로 USB 시리얼 버퍼링 지터 제거
   - 사다리꼴 적분 + 3D ZYX 오일러/쿼터니언 각속도 변환으로 기울어진 채 회전할 때 생기는 축 간 가짜 yaw 오차 제거
   - 보드·PC 양측 정지 감지(ZUPT)로 정지 중 yaw 동결 및 온도 변화에 따른 잔여 자이로 바이어스 실시간 추적
2. **하드웨어·UX 레벨 (드리프트 체감 제거 — `solve_toy/yaw_assist.py`)**
   - NU-40 `BUTTON2` 짧게 누름 / `Space` 단축키 / 웹 버튼으로 0.01초 만에 손에 쥔 채 정면(`YAW 0°`) 즉시 리센터
   - **대기 중 소프트 센터링**: 책상 위 정지 상태(`stationary`)에서는 절대 스스로 움직이지 않고, 손에 들고 가볍게 흔들리는 대기 구간에서만 누적 오차를 정면으로 서서히 흡수 (`/api/assist` 및 화면 토글)
   - **시야각 경계 보정 (`±75°` 마우스패드 효과, 선택형)**: 한계를 넘겨 회전하면 기준점이 함께 밀려 정면 복귀 시 자연스럽게 중앙 정렬
   - **드리프트 신뢰도 표시**: 누적 회전량·경과 시간에 따라 `안정` → `주의` → `리센터 권장` 상태 표시

## 운영 메모

- 기본 바인딩은 `127.0.0.1`입니다. 다른 주소(`--host 0.0.0.0` 등)는 인증이 없으므로 `--allow-remote`를 함께 줘야 시작됩니다.
- Wi-Fi 보드의 `POST /api/sensor`는 `SOLVE_TOY_SENSOR_TOKEN` 환경 변수를 설정하면 `X-Sensor-Token` 헤더가 있어야 받습니다.
- `GET /api/status`에 보드별 `link`(수신, 손실, 재시작 횟수)와 `ws_clients`, `ws_dropped`가 포함됩니다. 손실은 펌웨어 `seq`의 빈 구간으로 셉니다.
- 대시보드의 WebSocket 클라이언트는 각자 제한된 큐를 가지며, 느린 클라이언트는 자기 메시지만 버립니다.
- 시리얼 연결이 플레이 도중 일시적으로 끊기면 `SerialManager`가 자동으로 재연결(`reconnecting`)을 시도하며, `양손 자동 연결`(`POST /api/serial/connect-all`)로 추천 USB 보드들을 한 번에 연결할 수 있습니다.
- 3D 체험 화면에서는 양손 보드가 동시에 연결되어도 선택된 활성 손(`손: 자동(R) / RIGHT / LEFT`, 단축키 `H`)의 패킷만 반영되어 두 보드 간 핑퐁 떨림이 발생하지 않습니다.
- `andrew.ino`의 `MODE_SHORTCUT` 제스처 단축키(손목 스냅 → `Ctrl+Z`, `Ctrl+Y`, `Ctrl+S`, `Ctrl+Shift+S`, 실제 OS 키 입력은 대시보드에서 선택 활성화)와 양손 위아래 10회 왕복 시 두 보드에 `EASTER=ON`을 자동 전송하는 이스터에그가 `solve_toy/shortcut.py`에 구현되어 있습니다.
- 테스트 환경은 `python -m pip install -r requirements-dev.txt`로 준비합니다. GitHub Actions(`.github/workflows/ci.yml`)가 Python 구현과 Rust 구현을 각각 테스트합니다.
