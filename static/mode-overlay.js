const boardModes = new Map();
const recenterListeners = new Set();
const LEVEL_TEXT = { good: "안정", fair: "주의", recenter: "리센터 권장" };

let hudNode = null;
let assistState = { soft_center: true, edge_clamp: false };
let flashTimer = null;

function wrapDeg(value) {
  return ((Number(value || 0) + 180) % 360 + 360) % 360 - 180;
}

function renderShortcutOverlay() {
  const activeBoards = [...boardModes.entries()]
    .filter(([, mode]) => mode === "shortcut")
    .map(([board]) => board);
  const overlay = document.querySelector("#shortcutModeOverlay");
  if (!overlay) return;
  overlay.hidden = activeBoards.length === 0;
  const label = overlay.querySelector("[data-shortcut-boards]");
  if (label && activeBoards.length) {
    label.textContent = `${activeBoards.join(" + ")} · 키보드 입력 모드`;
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

function ensureYawHud() {
  if (hudNode || typeof document === "undefined" || !document.body) return hudNode;
  hudNode = document.createElement("aside");
  hudNode.id = "yawAssistHud";
  hudNode.className = "yaw-hud";
  hudNode.dataset.level = "good";
  hudNode.setAttribute("aria-label", "YAW 상태 및 정면 리셋");
  hudNode.innerHTML = `
    <span class="yaw-hud-readout">
      <span data-yaw-deg>YAW 0.0°</span>
      <span class="yaw-hud-badge" data-yaw-badge>안정</span>
    </span>
    <button type="button" data-yaw-recenter title="손에 쥔 채 현재 방향을 화면 정면(YAW 0°)으로 맞춥니다 (NU-40 BUTTON2 또는 Space)">정면 리셋 (Space)</button>
    <button type="button" class="hud-toggle" data-toggle="soft_center" aria-pressed="true" title="대기 중 미세 드리프트를 서서히 정면으로 복원합니다">소프트 센터</button>
    <button type="button" class="hud-toggle" data-toggle="edge_clamp" aria-pressed="false" title="좌우 ±75°를 넘기면 기준점이 함께 밀려 복귀 시 중앙이 맞습니다">±75° 경계</button>
  `;
  hudNode.querySelector("[data-yaw-recenter]").addEventListener("click", triggerRecenter);
  hudNode.querySelectorAll("[data-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => toggleAssist(btn.dataset.toggle));
  });
  document.body.append(hudNode);

  window.addEventListener("keydown", (event) => {
    if (event.repeat || event.ctrlKey || event.altKey || event.metaKey) return;
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
    if (event.code === "Space" || event.code === "KeyR") {
      event.preventDefault();
      triggerRecenter();
    }
  });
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

export function onYawRecenter(callback) {
  ensureYawHud();
  recenterListeners.add(callback);
  return () => recenterListeners.delete(callback);
}

export function handleBridgeEvent(value) {
  ensureYawHud();
  if (!value) return null;
  if (value.type === "snapshot") {
    applyAssistConfig(value.assist_config);
    updateShortcutSnapshot(value.boards);
    const packet =
      Object.values(value.boards || {}).find((v) => v.board === "RIGHT") ||
      Object.values(value.boards || {})[0] ||
      null;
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
  if (value.type === "sensor") {
    updateShortcutMode(value);
    updateHudFromPacket(value);
    return value;
  }
  return null;
}

export function updateShortcutMode(packet) {
  ensureYawHud();
  if (!packet?.board || packet.mode_id == null) return;
  boardModes.set(packet.board, String(packet.mode_id).toLowerCase());
  renderShortcutOverlay();
  updateHudFromPacket(packet);
}

export function updateShortcutSnapshot(boards) {
  ensureYawHud();
  Object.values(boards || {}).forEach(updateShortcutMode);
  renderShortcutOverlay();
}
