const boards = new Map();
// A real sensor resting on a table is horizontal. Keep the calibrated sensor
// values at 0 degrees, but draw that zero pose as a board leaning away from the
// viewer so it looks laid down instead of standing upright on the screen.
const DISPLAY_ZERO_TILT_DEG = 68;
const order = ["LEFT", "RIGHT"];
const colors = { x: "#63e6d3", y: "#ffb85c", z: "#ff7087" };
const maxPoints = 180;
let socket;
let reconnectTimer;
let packets = 0;
let lastRateAt = performance.now();
let serialConnections = {};
let chartBoardChoice = "AUTO";

async function loadPorts(showMessage = false) {
  const select = document.querySelector("#portSelect");
  const previous = select.value;
  try {
    const response = await fetch("/api/serial/ports");
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "포트 조회 실패");
    serialConnections = data.connections || {};
    select.replaceChildren();
    if (!data.ports.length) {
      select.add(new Option("사용 가능한 포트 없음", ""));
    } else {
      data.ports.forEach(item => {
        const prefix = item.recommended ? "★ " : "";
        select.add(new Option(`${prefix}${item.device} · ${item.description}`, item.device));
      });
      if ([...select.options].some(option => option.value === previous)) select.value = previous;
      else {
        const preferred = data.ports.find(item => item.recommended) || data.ports[0];
        select.value = preferred.device;
      }
    }
    renderConnections();
    if (showMessage) toast(`${data.ports.length}개의 시리얼 포트를 찾았습니다.`);
  } catch (error) {
    document.querySelector("#connectionMessage").textContent = error.message;
  }
}

function renderConnections() {
  const host = document.querySelector("#activeConnections");
  host.replaceChildren();
  Object.entries(serialConnections).forEach(([port, item]) => {
    const chip = document.createElement("span");
    const extraClass = item.status === "error" ? " error" : item.status === "reconnecting" ? " reconnecting" : "";
    chip.className = `connection-chip${extraClass}`;
    const retryInfo = item.status === "reconnecting" && item.retries ? ` (${item.retries}회)` : "";
    chip.textContent = `${port} · ${item.status.toUpperCase()}${retryInfo}${item.error ? " · " + item.error : ""}`;
    host.append(chip);
  });
  const selected = document.querySelector("#portSelect").value;
  const state = serialConnections[selected]?.status;
  document.querySelector("#connectPort").disabled = !selected || ["connecting", "connected", "reconnecting", "disconnecting"].includes(state);
  document.querySelector("#disconnectPort").disabled = !["connecting", "connected", "reconnecting", "error"].includes(state);
  const statuses = Object.values(serialConnections);
  const connected = statuses.filter(item => item.status === "connected").length;
  const reconnecting = statuses.filter(item => item.status === "reconnecting").length;
  const errors = statuses.filter(item => item.status === "error").length;
  document.querySelector("#connectionMessage").textContent = reconnecting
    ? `${reconnecting}개 포트 자동 재연결 시도 중… 케이블 연결을 확인해 주세요.`
    : connected
      ? `${connected}개 포트 연결됨 · 다른 보드도 추가로 연결할 수 있습니다.`
      : errors ? "연결 오류가 있습니다. 포트 점유 여부를 확인해 주세요." : "포트를 선택하고 CONNECT 또는 양손 자동 연결을 누르세요.";
}

async function connectAllPorts() {
  const button = document.querySelector("#connectAllPorts");
  button.disabled = true;
  try {
    const response = await fetch("/api/serial/connect-all", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ baudrate: Number(document.querySelector("#baudSelect").value) }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "일괄 연결 실패");
    const list = result.connecting || [];
    toast(list.length ? `추천 포트 연결 시작: ${list.join(", ")}` : "새로 연결할 추천 USB 포트가 없습니다.");
  } catch (error) {
    toast(error.message);
  } finally {
    button.disabled = false;
  }
  await loadPorts();
}

async function connectPort() {
  const port = document.querySelector("#portSelect").value;
  if (!port) return toast("연결할 COM 포트를 선택해 주세요.");
  const button = document.querySelector("#connectPort");
  button.disabled = true;
  try {
    const response = await fetch("/api/serial/connect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ port, baudrate: Number(document.querySelector("#baudSelect").value) }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "연결 실패");
    toast(`${port} 연결을 시작합니다.`);
  } catch (error) { toast(error.message); }
  await loadPorts();
}

async function disconnectPort() {
  const port = document.querySelector("#portSelect").value;
  if (!port) return;
  try {
    const response = await fetch(`/api/serial/connect/${encodeURIComponent(port)}`, { method: "DELETE" });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "연결 해제 실패");
    toast(`${port} 연결을 해제했습니다.`);
  } catch (error) { toast(error.message); }
  setTimeout(() => loadPorts(), 150);
}

function boardTemplate() {
  return `<article class="board-card">
    <div class="card-top"><h2></h2><span class="board-status"><i class="status-dot"></i><span>데이터 대기</span></span></div>
    <div class="card-body">
      <div class="orientation"><div class="sensor-cube"></div></div>
      <div class="metric-group">
        <div><div class="metric-title">ACCEL · m/s²</div><div class="metrics">${metricCells("a")}</div></div>
        <div><div class="metric-title">GYRO · rad/s · ALIGNED</div><div class="metrics">${metricCells("g")}</div></div>
        <div><div class="metric-title">POSE · deg</div><div class="metrics">${poseCells()}</div></div>
      </div>
    </div>
    <div class="conducting-stats" hidden></div>
    <div class="card-actions">
      <span class="source">source: —</span>
      <div class="card-buttons">
        <button type="button" class="recenter-btn" data-recenter title="손에 쥔 채 현재 방향을 정면(YAW 0°)으로 즉시 맞춥니다 (NU-40 BUTTON2)">정면 리셋</button>
        <button type="button" data-align title="바닥에 평평하게 놓고 자이로 편차와 수평 영점을 보정합니다">바닥 영점 보정</button>
      </div>
    </div>
  </article>`;
}

function poseCells() {
  return [["roll", "ROLL"], ["pitch", "PITCH"], ["yaw", "YAW · 안정"]].map(([key, label]) =>
    `<div class="metric${key === "yaw" ? " yaw-metric" : ""}"${key === "yaw" ? ` data-level="good" title="6축 IMU는 yaw 절대 기준이 없어 시간이 지나면 흐를 수 있습니다. NU-40 보드의 BUTTON2 또는 정면 리셋 버튼으로 즉시 맞추세요."` : ""}><span>${label}</span><b data-value="${key}">0.0</b></div>`).join("");
}

function wrapDegrees(value) {
  return ((value + 180) % 360 + 360) % 360 - 180;
}

function metricCells(prefix) {
  return ["x", "y", "z"].map(axis => `<div class="metric"><span>${axis.toUpperCase()}</span><b data-value="${prefix}${axis}">0.000</b></div>`).join("");
}

function ensureBoard(id) {
  if (boards.has(id)) return boards.get(id);
  const host = document.querySelector("#boards");
  host.insertAdjacentHTML("beforeend", boardTemplate());
  const card = host.lastElementChild;
  card.dataset.board = id;
  card.querySelector("h2").textContent = id;
  card.querySelector(".sensor-cube").textContent = id[0] || "?";
  card.querySelector("[data-recenter]").dataset.recenter = id;
  card.querySelector("[data-align]").dataset.align = id;
  const state = { id, card, source: null, boardCalibrationCapable: false, modeId: "raw", updownCount: 0, easter: false, lastAt: 0, roll: 0, pitch: 0, yaw: 0, history: { x: [], y: [], z: [] } };
  boards.set(id, state);
  sortCards();
  return state;
}

function sortCards() {
  const host = document.querySelector("#boards");
  [...boards.values()].sort((a, b) => {
    const ai = order.indexOf(a.id), bi = order.indexOf(b.id);
    return (ai < 0 ? 99 : ai) - (bi < 0 ? 99 : bi) || a.id.localeCompare(b.id);
  }).forEach(item => host.append(item.card));
}

function updateShortcutVisual() {
  const now = performance.now();
  const activeBoards = [...boards.values()].filter(state =>
    state.modeId === "shortcut" && now - state.lastAt < 2000
  );
  const visual = document.querySelector("#shortcutVisual");
  visual.hidden = activeBoards.length === 0;
  if (activeBoards.length) {
    document.querySelector("#shortcutBoards").textContent =
      `${activeBoards.map(state => state.id).join(" + ")} · 키보드 입력 모드 활성화`;
    const leftCount = activeBoards.find(state => state.id === "LEFT")?.updownCount || 0;
    const rightCount = activeBoards.find(state => state.id === "RIGHT")?.updownCount || 0;
    const easterActive = activeBoards.some(state => state.easter);
    const progress = document.querySelector("#easterProgress");
    if (progress) {
      progress.textContent = easterActive
        ? `양손 이스터에그 발동 중! (LEFT ${leftCount}/10 · RIGHT ${rightCount}/10 · LED GLITCH ON)`
        : `양손 10회 도달 시차 250ms 이내 · LEFT ${leftCount}/10 · RIGHT ${rightCount}/10`;
    }
  }
}

function syncFilterControl(info) {
  if (!info?.algorithm) return;
  const select = document.querySelector("#filterSelect");
  if (!select) return;
  select.value = info.algorithm;
  const compOpt = select.querySelector('option[value="complementary"]');
  if (compOpt && info.backend) {
    compOpt.textContent = info.backend === "rust" ? "보완 필터 (Rust 가속)" : "보완 필터 (Python)";
  }
}

function syncShortcutControl(shortcut) {
  if (!shortcut) return;
  const toggle = document.querySelector("#toggleOsKeys");
  if (toggle && typeof shortcut.os_keys_enabled === "boolean") {
    toggle.checked = shortcut.os_keys_enabled;
  }
}

async function changeFilterAlgorithm(algorithm) {
  try {
    const response = await fetch("/api/filter", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ algorithm }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "필터 전환 실패");
    syncFilterControl(result.filter);
    toast(`자세 필터 전환: ${result.filter.algorithm.toUpperCase()} (${result.filter.backend})`);
  } catch (error) {
    toast(error.message);
  }
}

async function changeShortcutOsKeys(enabled) {
  try {
    const response = await fetch("/api/shortcut", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ os_keys_enabled: enabled }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "단축키 설정 변경 실패");
    syncShortcutControl(result.shortcut);
    toast(enabled ? "실제 OS 단축키 입력이 켜졌습니다." : "실제 OS 단축키 입력이 꺼졌습니다.");
  } catch (error) {
    toast(error.message);
  }
}

function setValue(card, key, value) {
  card.querySelector(`[data-value="${key}"]`).textContent = Number(value || 0).toFixed(3);
}

function setPose(card, key, value) {
  card.querySelector(`[data-value="${key}"]`).textContent = Number(value || 0).toFixed(1);
}

const DRIFT_LABELS = { good: "YAW · 안정", fair: "YAW · 주의", recenter: "YAW · 리센터 권장" };

function updateYawHealth(card, assist) {
  const cell = card.querySelector(".yaw-metric");
  if (!cell || !assist) return;
  const level = assist.level || "good";
  cell.dataset.level = level;
  const label = cell.querySelector("span");
  if (label) label.textContent = DRIFT_LABELS[level] || "YAW";
}

function syncAssistControls(config) {
  if (!config) return;
  const soft = document.querySelector("#toggleSoftCenter");
  const clamp = document.querySelector("#toggleEdgeClamp");
  if (soft && typeof config.soft_center === "boolean") soft.checked = config.soft_center;
  if (clamp && typeof config.edge_clamp === "boolean") clamp.checked = config.edge_clamp;
}

async function recenterYaw(boardId = null) {
  try {
    const url = boardId ? `/api/recenter/${encodeURIComponent(boardId)}` : "/api/recenter";
    const response = await fetch(url, { method: "POST" });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "정면 리셋 실패");
  } catch (error) {
    toast(error.message);
  }
}

async function pushAssistConfig(patch) {
  try {
    const response = await fetch("/api/assist", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "보조 설정 변경 실패");
    syncAssistControls(result.config);
  } catch (error) {
    toast(error.message);
  }
}

function handleRecenterEvent(event) {
  const state = boards.get(event.board);
  if (state) {
    state.yaw = 0;
    setPose(state.card, "yaw", 0);
    updateYawHealth(state.card, { level: "good" });
    const cube = state.card.querySelector(".sensor-cube");
    cube.style.transform = `rotateX(${DISPLAY_ZERO_TILT_DEG + state.pitch}deg) rotateY(0deg) rotateZ(${state.roll}deg)`;
  }
  const sourceLabel = event.trigger === "button" ? "NU-40 버튼" : "정면 리셋";
  toast(`${event.board} · ${sourceLabel}으로 YAW 0° 정렬 완료`);
}

function updateBoard(packet, ageMs = 0) {
  const state = ensureBoard(packet.board);
  const now = performance.now();
  const dt = state.lastAt ? Math.min((now - state.lastAt) / 1000, .1) : 0;
  state.lastAt = now - ageMs;
  state.source = packet.source || state.source;
  state.boardCalibrationCapable = Boolean(packet.board_calibration_capable);
  state.modeId = String(packet.mode_id || "raw").trim().toLowerCase();
  state.updownCount = Number(packet.updown_count) || 0;
  state.easter = Boolean(packet.easter);
  const gyro = packet.gyro_aligned || packet.gyro;
  ["x", "y", "z"].forEach(axis => {
    setValue(state.card, `a${axis}`, packet.accel[axis]);
    setValue(state.card, `g${axis}`, gyro[axis]);
    state.history[axis].push(gyro[axis]);
    if (state.history[axis].length > maxPoints) state.history[axis].shift();
  });

  if (packet.orientation) {
    state.roll = packet.orientation.roll;
    state.pitch = packet.orientation.pitch;
    state.yaw = packet.orientation.yaw;
  } else {
    state.roll += gyro.x * dt * 57.2958;
    state.pitch += gyro.y * dt * 57.2958;
    state.yaw += gyro.z * dt * 57.2958;
  }
  const cube = state.card.querySelector(".sensor-cube");
  setPose(state.card, "roll", state.roll);
  setPose(state.card, "pitch", state.pitch);
  setPose(state.card, "yaw", wrapDegrees(state.yaw));
  updateYawHealth(state.card, packet.yaw_assist);
  cube.style.transform = `rotateX(${DISPLAY_ZERO_TILT_DEG + state.pitch}deg) rotateY(${state.yaw}deg) rotateZ(${state.roll}deg)`;
  state.card.querySelector(".status-dot").classList.add("online");
  state.card.querySelector(".board-status span").textContent = packet.calibrated_on_board
    ? (packet.stationary ? "BOARD CAL · STILL" : "BOARD CAL · LIVE")
    : (state.boardCalibrationCapable ? "BOARD CAL REQUIRED" : "FIRMWARE UPDATE");
  state.card.querySelector(".source").textContent = `source: ${packet.source || "unknown"}`;
  const stats = packet.conducting;
  if (stats) {
    const summary = state.card.querySelector(".conducting-stats");
    summary.hidden = !(stats.total_beats || stats.expired_strokes);
    const interval = stats.interval_ms ? ` · 직전 ${stats.interval_ms} ms` : "";
    const text = `지휘 ${stats.total_beats}박${interval} · 너무 빠름 ${stats.rejected_beats}회 · 동작 만료 ${stats.expired_strokes}회`;
    if (summary.textContent !== text) summary.textContent = text;
  }
  updateShortcutVisual();
  packets++;
}

function connect() {
  clearTimeout(reconnectTimer);
  const protocol = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${protocol}://${location.host}/ws`);
  socket.addEventListener("open", () => setServer(true));
  socket.addEventListener("message", event => {
    const data = JSON.parse(event.data);
    if (data.type === "snapshot") {
      syncAssistControls(data.assist_config);
      syncFilterControl(data.filter);
      syncShortcutControl(data.shortcut);
      for (const packet of Object.values(data.boards || {})) {
        const age = Math.max(0, (data.server_time_ms ?? packet.received_at) - packet.received_at);
        if (age < 2000) updateBoard(packet, age);
      }
    } else if (data.type === "sensor") updateBoard(data);
    else if (data.type === "recenter") handleRecenterEvent(data);
    else if (data.type === "assist") syncAssistControls(data.config);
    else if (data.type === "filter") syncFilterControl(data.filter);
    else if (data.type === "shortcut_config") syncShortcutControl(data.shortcut);
    else if (data.type === "shortcut") {
      const label = document.querySelector("#shortcutLastAction");
      const text = `최근 감지: ${data.board} · ${data.label} (${data.hotkey})${data.injected ? " · OS 전송됨" : ""}`;
      if (label) label.textContent = text;
      toast(text);
    } else if (data.type === "easter_egg" && data.status === "triggered") {
      toast("양손 위아래 10회 달성! 양쪽 보드에 EASTER=ON 글리치를 전송했습니다.");
    } else if (data.type === "serial_state" && data.status === "reconnected") {
      toast(`${data.port} 시리얼 재연결 완료`);
      loadPorts();
    } else if (data.type === "calibration") handleCalibrationEvent(data);
    else if (data.type === "error") toast(data.message || "보드 오류가 발생했습니다.");
  });
  socket.addEventListener("close", () => { setServer(false); reconnectTimer = setTimeout(connect, 1200); });
  socket.addEventListener("error", () => socket.close());
}

function setServer(online) {
  document.querySelector("#serverDot").classList.toggle("online", online);
  document.querySelector("#serverText").textContent = online ? "서버 연결됨" : "재연결 중";
}

async function calibrate(id) {
  const button = boards.get(id)?.card.querySelector("[data-align]");
  if (button) button.disabled = true;
  try {
    const state = boards.get(id);
    if (!state?.source?.startsWith("serial:")) {
      throw new Error(`${id} 보드의 시리얼 포트가 연결되어 있지 않습니다.`);
    }
    if (!state.boardCalibrationCapable) {
      throw new Error("보드 보정 펌웨어를 먼저 업로드해 주세요.");
    }
    const port = state.source.slice("serial:".length);
    const response = await fetch("/api/serial/command", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ port, command: "CAL_GYRO" }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "보드 명령 전송 실패");
    toast(`${id} 보정 중 · 바닥에 평평하게 놓고 움직이지 마세요.`);
    setTimeout(() => { if (button) button.disabled = false; }, 5000);
  } catch (error) {
    toast(error.message);
    if (button) button.disabled = false;
  }
}

function handleCalibrationEvent(event) {
  const button = boards.get(event.board)?.card.querySelector("[data-align]");
  if (button) button.disabled = event.status === "started";
  if (event.status === "started") {
    toast(`${event.board} 보드 보정 시작 · 그대로 두세요.`);
  } else if (event.status === "complete") {
    const state = boards.get(event.board);
    if (state) state.roll = state.pitch = state.yaw = 0;
    toast(event.pose_zeroed === false
      ? `${event.board} 자이로 보정 완료 · 자세 데이터 수신 후 한 번 더 눌러주세요.`
      : `${event.board} 보정 완료 · 현재 바닥 자세가 0°로 설정되었습니다.`);
  } else if (event.status === "failed") {
    toast(`${event.board} 보정 실패 · 센서를 움직이지 말고 다시 시도하세요.`);
  }
}

function toast(message) {
  const node = document.querySelector("#toast");
  node.textContent = message;
  node.classList.add("show");
  clearTimeout(node.timer);
  node.timer = setTimeout(() => node.classList.remove("show"), 2600);
}

function pickChartBoard() {
  if (chartBoardChoice !== "AUTO") {
    return boards.get(chartBoardChoice) || null;
  }
  const now = performance.now();
  const right = boards.get("RIGHT");
  if (right && now - right.lastAt < 2000) return right;
  const left = boards.get("LEFT");
  if (left && now - left.lastAt < 2000) return left;
  return right || left || [...boards.values()][0] || null;
}

function drawChart() {
  const canvas = document.querySelector("#gyroChart");
  const dpr = Math.min(devicePixelRatio || 1, 2);
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (canvas.width !== width * dpr || canvas.height !== height * dpr) { canvas.width = width * dpr; canvas.height = height * dpr; }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  ctx.strokeStyle = "rgba(184,218,231,.09)"; ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) { const y = i * height / 4; ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(width, y); ctx.stroke(); }
  const selected = pickChartBoard();
  if (selected) ["x", "y", "z"].forEach(axis => {
    const values = selected.history[axis];
    ctx.strokeStyle = colors[axis]; ctx.lineWidth = 1.6; ctx.beginPath();
    values.forEach((value, index) => {
      const x = index * width / (maxPoints - 1);
      const y = height / 2 - Math.max(-4, Math.min(4, value)) * height / 9;
      index ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    });
    ctx.stroke();
  });
  requestAnimationFrame(drawChart);
}

document.addEventListener("click", event => {
  const alignId = event.target.dataset.align;
  if (alignId) calibrate(alignId);
  const recenterId = event.target.dataset.recenter;
  if (recenterId) recenterYaw(recenterId);
  const chartTab = event.target.closest("[data-chart-board]");
  if (chartTab) {
    chartBoardChoice = chartTab.dataset.chartBoard;
    document.querySelectorAll("[data-chart-board]").forEach(btn => {
      btn.classList.toggle("active", btn === chartTab);
    });
  }
});
document.querySelector("#recenterAll").addEventListener("click", () => recenterYaw());
document.querySelector("#connectAllPorts").addEventListener("click", connectAllPorts);
document.querySelector("#filterSelect").addEventListener("change", event => {
  changeFilterAlgorithm(event.target.value);
});
document.querySelector("#toggleOsKeys").addEventListener("change", event => {
  changeShortcutOsKeys(event.target.checked);
});
document.querySelector("#toggleSoftCenter").addEventListener("change", event => {
  pushAssistConfig({ soft_center: event.target.checked });
});
document.querySelector("#toggleEdgeClamp").addEventListener("change", event => {
  pushAssistConfig({ edge_clamp: event.target.checked });
});
document.addEventListener("keydown", event => {
  if (event.repeat || event.ctrlKey || event.altKey || event.metaKey) return;
  const tag = document.activeElement?.tagName;
  if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
  if (event.code === "Space" || event.code === "KeyR") {
    event.preventDefault();
    recenterYaw();
  }
});
document.querySelector("#alignAll").addEventListener("click", async () => {
  const ids = [...boards.keys()];
  if (!ids.length) return toast("아직 수신된 센서 데이터가 없습니다.");
  for (const id of ids) await calibrate(id);
});
document.querySelector("#refreshPorts").addEventListener("click", () => loadPorts(true));
document.querySelector("#connectPort").addEventListener("click", connectPort);
document.querySelector("#disconnectPort").addEventListener("click", disconnectPort);
document.querySelector("#portSelect").addEventListener("change", renderConnections);
setInterval(() => {
  const now = performance.now();
  const rate = packets * 1000 / (now - lastRateAt);
  document.querySelector("#packetRate").textContent = `${rate.toFixed(0)} packets/s`;
  packets = 0; lastRateAt = now;
  boards.forEach(state => {
    if (now - state.lastAt > 2000) {
      state.card.querySelector(".status-dot").classList.remove("online");
      state.card.querySelector(".board-status span").textContent = "OFFLINE";
    }
  });
  updateShortcutVisual();
}, 1000);
setInterval(() => loadPorts(), 1200);

ensureBoard("LEFT"); ensureBoard("RIGHT"); loadPorts(); connect(); drawChart();
