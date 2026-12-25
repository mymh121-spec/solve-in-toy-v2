const boardModes = new Map();
const latestPackets = new Map();
const seenAtMs = new Map();
const recenterListeners = new Set();
const handChangeListeners = new Set();

const LEVEL_TEXT = { good: "안정", fair: "주의", recenter: "리센터 권장" };
const HAND_CYCLE = ["AUTO", "RIGHT", "LEFT"];
const HAND_STORAGE_KEY = "solve_toy_active_hand";

let hudNode = null;
let assistState = { soft_center: true, edge_clamp: false };
let flashTimer = null;
let lastShortcutSummary = "";
let preferredHand = loadPreferredHand();

function loadPreferredHand() {
  try {
    const saved = sessionStorage.getItem(HAND_STORAGE_KEY);
    if (HAND_CYCLE.includes(saved)) return saved;
  } catch {
    // Ignore storage restrictions.
  }
  return "AUTO";
}

function savePreferredHand(mode) {
  preferredHand = mode;
  try {
    sessionStorage.setItem(HAND_STORAGE_KEY, mode);
  } catch {
    // Ignore storage restrictions.
  }
}

function wrapDeg(value) {
  return ((Number(value || 0) + 180) % 360 + 360) % 360 - 180;
}

function online(board) {
  return performance.now() - (seenAtMs.get(board) ?? -Infinity) < 2000;
}

export function resolveActiveBoard() {
  if (preferredHand === "RIGHT" || preferredHand === "LEFT") {
    return preferredHand;
  }
  if (online("RIGHT")) return "RIGHT";
  if (online("LEFT")) return "LEFT";
  return [...latestPackets.keys()].find(online) || "RIGHT";
}

function formatHandButtonText() {
  const active = resolveActiveBoard();
  if (preferredHand === "AUTO") {
    return `손: 자동(${active[0] || "R"})`;
  }
  return `손: ${preferredHand}`;
}

function renderShortcutOverlay() {
  const activeBoards = [...boardModes.entries()]
    .filter(([board, mode]) => mode === "shortcut" && online(board))
    .map(([board]) => board);
  const overlay = document.querySelector("#shortcutModeOverlay");
  if (!overlay) return;
  overlay.hidden = activeBoards.length === 0;
  const label = overlay.querySelector("[data-shortcut-boards]");
  if (label && activeBoards.length) {
    const suffix = lastShortcutSummary ? ` · ${lastShortcutSummary}` : " · 키보드 입력 모드";
    label.textContent = `${activeBoards.join(" + ")}${suffix}`;
  }
}

async function triggerRecenter() {
  try {
    await fetch("/api/recenter", { method: "POST" });
  } catch {
    // WebSocket reconnect will recover state automatically.
  }
}

async function toggleAssist(key) {
  const next = !assistState[key];
  try {
    const response = await fetch("/api/assist", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ [key]: next }),
    });
    const data = await response.json();
    if (response.ok && data.config) applyAssistConfig(data.config);
  } catch {
    // Ignore transient network errors.
  }
}

function cyclePreferredHand() {
  const next = HAND_CYCLE[(HAND_CYCLE.indexOf(preferredHand) + 1) % HAND_CYCLE.length];
  savePreferredHand(next);
  refreshHandLabel();
  const active = resolveActiveBoard();
  const packet = latestPackets.get(active);
  if (packet && online(active)) {
    updateHudFromPacket(packet);
    handChangeListeners.forEach((fn) => fn(packet));
  }
}

function refreshHandLabel() {
  if (!hudNode) return;
  const btn = hudNode.querySelector("[data-hand-select]");
  if (btn) btn.textContent = formatHandButtonText();
}

function ensureYawHud() {
  if (hudNode || typeof document === "undefined" || !document.body) return hudNode;
  hudNode = document.createElement("aside");
  hudNode.id = "yawAssistHud";
  hudNode.className = "yaw-hud";
  hudNode.dataset.level = "good";
  hudNode.setAttribute("aria-label", "활성 손 선택 및 YAW 상태");
  hudNode.innerHTML = `
    <button type="button" class="hud-toggle" data-hand-select aria-pressed="true" title="3D 에셋을 조종할 보드를 선택합니다 (자동: 오른손 우선 / RIGHT 고정 / LEFT 고정)">손: 자동(R)</button>
    <span class="yaw-hud-readout">
      <span data-yaw-deg>YAW 0.0°</span>
      <span class="yaw-hud-badge" data-yaw-badge>안정</span>
    </span>
    <button type="button" data-yaw-recenter title="손에 쥔 채 현재 방향을 화면 정면(YAW 0°)으로 맞춥니다 (NU-40 BUTTON2 또는 Space)">정면 리셋 (Space)</button>
    <button type="button" class="hud-toggle" data-toggle="soft_center" aria-pressed="true" title="대기 중 미세 드리프트를 서서히 정면으로 복원합니다">소프트 센터</button>
    <button type="button" class="hud-toggle" data-toggle="edge_clamp" aria-pressed="false" title="좌우 ±75°를 넘기면 기준점이 함께 밀려 복귀 시 중앙이 맞습니다">±75° 경계</button>
  `;
  hudNode.querySelector("[data-hand-select]").addEventListener("click", cyclePreferredHand);
  hudNode.querySelector("[data-yaw-recenter]").addEventListener("click", triggerRecenter);
  hudNode.querySelectorAll("[data-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => toggleAssist(btn.dataset.toggle));
  });
  document.body.append(hudNode);
  refreshHandLabel();

  window.addEventListener("keydown", (event) => {
    if (event.repeat || event.ctrlKey || event.altKey || event.metaKey) return;
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
    if (event.code === "Space" && tag === "BUTTON") return;
    if (event.code === "Space" || event.code === "KeyR") {
      event.preventDefault();
      triggerRecenter();
    } else if (event.code === "KeyH") {
      event.preventDefault();
      cyclePreferredHand();
    }
  });
  // A lost board no longer sends messages that could clear its shortcut overlay.
  setInterval(() => {
    if ([...boardModes.values()].includes("shortcut")) renderShortcutOverlay();
    refreshHandLabel();
  }, 1000);
  return hudNode;
}

function applyAssistConfig(config) {
  if (!config) return;
  assistState = { ...assistState, ...config };
  const hud = ensureYawHud();
  if (!hud) return;
  hud.querySelectorAll("[data-toggle]").forEach((btn) => {
    const on = Boolean(assistState[btn.dataset.toggle]);
    btn.setAttribute("aria-pressed", String(on));
  });
}

function updateHudFromPacket(packet) {
  const hud = ensureYawHud();
  if (!hud || !packet) return;
  refreshHandLabel();
  if (packet.orientation) {
    const yaw = wrapDeg(packet.orientation.yaw).toFixed(1);
    hud.querySelector("[data-yaw-deg]").textContent = `YAW ${yaw}°`;
  }
  if (packet.yaw_assist && !flashTimer) {
    const level = packet.yaw_assist.level || "good";
    hud.dataset.level = level;
    hud.querySelector("[data-yaw-badge]").textContent = LEVEL_TEXT[level] || "안정";
  }
}

function flashRecenter(event) {
  const active = resolveActiveBoard();
  if (event.board && event.board !== active) return;
  const hud = ensureYawHud();
  if (hud) {
    hud.dataset.level = "good";
    hud.querySelector("[data-yaw-deg]").textContent = "YAW 0.0°";
    const badge = hud.querySelector("[data-yaw-badge]");
    badge.textContent = event.trigger === "button" ? "BTN2 리셋됨" : "정면 리셋됨";
    clearTimeout(flashTimer);
    flashTimer = setTimeout(() => {
      flashTimer = null;
      badge.textContent = "안정";
    }, 1400);
  }
  recenterListeners.forEach((fn) => fn(event));
}

function recordPacket(packet) {
  if (!packet?.board) return;
  latestPackets.set(packet.board, packet);
  seenAtMs.set(packet.board, performance.now());
  boardModes.set(packet.board, String(packet.mode_id || "raw").trim().toLowerCase());
}

export function onYawRecenter(callback) {
  ensureYawHud();
  recenterListeners.add(callback);
  return () => recenterListeners.delete(callback);
}

export function onActiveHandPacket(callback) {
  ensureYawHud();
  handChangeListeners.add(callback);
  return () => handChangeListeners.delete(callback);
}

export function handleBridgeEvent(value) {
  ensureYawHud();
  if (!value) return null;
  if (value.type === "snapshot") {
    applyAssistConfig(value.assist_config);
    latestPackets.clear();
    seenAtMs.clear();
    boardModes.clear();
    for (const packet of Object.values(value.boards || {})) {
      const age = Math.max(0, (value.server_time_ms ?? packet.received_at) - packet.received_at);
      if (age >= 2000) continue;
      recordPacket(packet);
      seenAtMs.set(packet.board, performance.now() - age);
    }
    renderShortcutOverlay();
    const active = resolveActiveBoard();
    const packet = latestPackets.get(active) || null;
    if (packet) updateHudFromPacket(packet);
    return packet;
  }
  if (value.type === "assist") {
    applyAssistConfig(value.config);
    return null;
  }
  if (value.type === "recenter") {
    flashRecenter(value);
    return null;
  }
  if (value.type === "shortcut") {
    lastShortcutSummary = `${value.board} ${value.label || value.action} (${value.hotkey})`;
    renderShortcutOverlay();
    return null;
  }
  if (value.type === "easter_egg" && value.status === "triggered") {
    lastShortcutSummary = "양손 10회 달성 · EASTER GLITCH ON!";
    renderShortcutOverlay();
    return null;
  }
  if (value.type === "sensor") {
    recordPacket(value);
    renderShortcutOverlay();
    const active = resolveActiveBoard();
    refreshHandLabel();
    // Filter out non-selected boards so dual-hand connections never ping-pong a single 3D object.
    if (value.board !== active) return null;
    updateHudFromPacket(value);
    return value;
  }
  return null;
}

export function updateShortcutMode(packet) {
  ensureYawHud();
  recordPacket(packet);
  renderShortcutOverlay();
}

export function updateShortcutSnapshot(boards) {
  ensureYawHud();
  Object.values(boards || {}).forEach(recordPacket);
  renderShortcutOverlay();
}
