# Solve in Toy

[실행 환경과 의존성 안내](ENVIRONMENT.md) · [모션 분석실과 연습 모드 사용법](MOTION_LAB.md)

NU40 보드 두 대와 6축 IMU 두 대를 위한 양손형 모션 대시보드입니다.
카메라 없이 USB 시리얼이나 HTTP로 6축 센서 데이터를 받습니다. 장비 없이도 합성 데이터를 만들고 마우스로 연습할 수 있습니다.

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
| 모션 분석실 | `http://127.0.0.1:8000/lab` |
| 광선검 | `http://127.0.0.1:8000/lightsaber` |
| 테니스 라켓 | `http://127.0.0.1:8000/tennis` |
| 총 | `http://127.0.0.1:8000/gun` |
| 낚싯대 | `http://127.0.0.1:8000/fishing` |
| 오케스트라 지휘봉 | `http://127.0.0.1:8000/conductor` |

`app.py`는 `andrew.ino`가 보내는 g 및 deg/s 값을 대시보드 내부 표준인 m/s² 및
rad/s로 변환합니다. 기존 `board/accel/gyro` JSON과 CSV 형식도 계속 지원합니다.

## 녹화, 필터 비교와 연습 모드

[모션 분석실](http://127.0.0.1:8000/lab)에서 **합성 데이터 만들기**를 누르면 양손 파형과 자세를 바로 재생할 수 있습니다. 보드 연결 후에는 **녹화 시작**을 누르세요. 원하는 구간을 골라 두 필터의 처리 시간과 각도를 비교하거나 개인 동작으로 등록할 수 있습니다.

광선검, 테니스, 블래스터, 낚싯대는 각 화면에서 **연습 시작**으로 점수를 기록합니다. [사용 안내](MOTION_LAB.md)에 동작 판정 기준과 로컬 UDP 연동 예제를 정리했습니다.

## 지휘봉으로 템포 연습하기

1. `python app.py`로 서버를 시작하고 [지휘봉 화면](http://127.0.0.1:8000/conductor)을 엽니다. 보드 없이도 마우스를 아래로 움직였다가 방향을 바꾸거나 **박자 찍기** 버튼과 **T** 키로 연습할 수 있습니다. `--demo`에서는 가상 센서가 지휘봉을 움직이므로 버튼이나 T 키를 사용하세요.
2. 곡을 고르면 해당 곡의 기본 속도가 목표로 설정됩니다. 슬라이더로 **40~210 BPM** 사이에서 조절하고 **박자등**을 켜면 그 속도에 맞춰 불빛이 깜박입니다. 박자등과 자동 시연은 연습 점수에 포함되지 않습니다.
3. 첫 박은 기준점입니다. 두 번째부터 직전 간격이 목표보다 얼마나 빠르거나 느린지 표시합니다. 예를 들어 120 BPM의 목표 간격은 500ms입니다. 실제 간격이 480ms이면 20ms 빠름으로 표시합니다.
4. 그래프는 오른쪽이 최신 구간입니다. 가운데 선보다 위면 빠르고 아래면 느립니다. 오차가 ±30ms 이내면 청록색입니다. 평균 오차는 최근 최대 8구간에서 간격 차이의 절댓값을 평균합니다. 불빛과 손동작이 일치하는 시점까지 채점하지는 않습니다.
5. **3/4**, **4/4**, **6/8** 중 연습할 박자를 고릅니다. **기록 비교**를 누르면 현재 평균 오차를 이전 값과 비교하고 이 브라우저에 저장합니다. 같은 박자와 목표 BPM 조합마다 직전 기록 하나를 유지합니다.
6. **초기화**는 목표와 저장한 비교 기록을 유지하고 현재 연습만 지웁니다. 목표나 입력 수단을 바꾸거나 1.65초 넘게 쉬면 다음 박부터 새로 측정합니다.

양손을 연결하면 자동으로 오른손을 우선합니다. **H** 키나 하단의 손 선택 버튼으로 지휘할 손을 고릅니다. 선택한 손만 박자를 만들고 오른손으로 지휘할 때는 왼손 기울기로 표현 강도를 조절할 수 있습니다. 단축키 모드와 펌웨어 보정 진행·오류 상태에서는 해당 보드의 지휘 판정을 중단합니다.

### 판정과 진단

- 보드의 밀리초 타이머를 우선하고, 타이머가 없는 입력에는 PC 수신 시각을 씁니다. USB 패킷이 몰려와도 브라우저는 서버가 보낸 박자 시각으로 계산합니다. 화면의 BPM은 최근 최대 5구간의 중앙값을 기준으로 계산하고 음원 재생 속도에는 급격한 변화를 줄이는 보정을 적용합니다.
- 직전 박자에서 260ms 미만인 반전 동작은 한 번만 제외합니다. 하강 중 입력 간격이 250ms를 초과하거나 하강이 1초를 넘으면 해당 동작을 만료시킵니다. 보드 시계가 뒤로 가거나 입력 출처가 바뀌면 이전 동작을 이어서 판정하지 않습니다.
- 대시보드의 보드별 진단과 `GET /api/status`의 `boards.<보드>.conducting`에서 서버 실행 중의 인정 박자 수(`total_beats`), 너무 빠른 반전 수(`rejected_beats`), 만료 수(`expired_strokes`), 직전 간격(`interval_ms`)을 확인할 수 있습니다. 첫 박의 간격은 `null`입니다. 브라우저에서 선택하지 않은 손도 서버는 별도로 집계합니다.
- JSON의 시각과 순번은 0 이상의 64비트 부호 있는 정수 또는 같은 값의 숫자 문자열을 사용합니다. 상태 플래그는 JSON 불리언이나 정수 0, 1로 보냅니다. 잘못된 센서 입력은 HTTP에서 422로 거절하고 시리얼에서는 `bad_lines`로 집계합니다.

### 장비 없이 검증하기

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
node --test tests/practice.test.mjs
```

Node.js 24는 브라우저 연습 로직의 테스트에만 사용합니다. [박자 회귀 검사](tests/test_conducting.py)는 50Hz와 100Hz로 합성한 40·60·75·100·120·150·180·210 BPM 동작, 마지막 정지 구간, 시계 초기화, 패킷 묶음 수신 등을 확인합니다. 이 결과는 실제 손동작 인식률이나 USB 지연 측정값을 의미하지 않습니다.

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
- `MODE_SHORTCUT`의 손목 스냅으로 저장·실행 취소·다시 실행·캡처를 요청할 수 있습니다. 실제 OS 키 입력은 대시보드에서 켤 수 있습니다. 양손이 위아래 왕복 10회에 도달한 시점이 PC 수신 시각 기준 250ms 이내일 때 두 보드에 `EASTER=ON`을 한 번 보냅니다.
- 테스트 환경은 `python -m pip install -r requirements-dev.txt`로 준비합니다. GitHub Actions(`.github/workflows/ci.yml`)가 Python 구현과 Rust 구현을 각각 테스트합니다.
