import * as THREE from "/static/vendor/v01851/three.module.min.js";
import { handleBridgeEvent, onActiveHandPacket, onYawRecenter, resolveActiveBoard } from "/static/mode-overlay.js";
import { Practice, PointerStroke } from "./practice.js";
import { OrchestraSynth, REPERTOIRE } from "./synth.js";

const canvas = document.querySelector("#viewport");
const context = canvas.getContext("webgl2", { antialias: true, alpha: true, powerPreference: "high-performance" });
const renderer = context ? new THREE.WebGLRenderer({ canvas, context, alpha: true }) : null;
if (renderer) {
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setSize(window.innerWidth, window.innerHeight, false);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.2;
}

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(34, window.innerWidth / window.innerHeight, 0.05, 80);
let zoomFactor = 1;
// Frame the stage in the free rectangle between the controls. Keep the canvas
// full-size so the baton and trail can naturally swing past its edges.
function fitStage() {
  const panel = document.querySelector(".podium-panel").getBoundingClientRect();
  const nav = document.querySelector(".motion-nav").getBoundingClientRect();
  const hud = document.querySelector("#yawAssistHud").getBoundingClientRect();
  const stacked = innerWidth <= 640 && innerHeight > 540;
  const left = stacked ? 0 : panel.right;
  const top = (stacked ? panel : nav).bottom;
  const width = Math.max(1, innerWidth - left);
  const height = Math.max(1, hud.top - top);
  camera.setViewOffset(width, height, -left, -top, innerWidth, innerHeight);
  const distance = Math.max(12.7, 4.2 * height / (width * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2))));
  camera.position.set(0, 0.68, distance * zoomFactor);
  camera.lookAt(0, 0.68, 0);
  const fallback = document.querySelector(".fallback-baton");
  fallback.style.left = `${left + width / 2}px`;
  fallback.style.top = `${top + height / 2 - 35}px`;
  fallback.style.width = `${width * 0.85}px`;
}

// Concert hall lighting
scene.add(new THREE.HemisphereLight(0xfff1d6, 0x0b1320, 0.95));
const spot = new THREE.DirectionalLight(0xfff7e8, 4.6);
spot.position.set(-3, 7, 6);
scene.add(spot);
const rim = new THREE.DirectionalLight(0x63e6d3, 2.6);
rim.position.set(5, 2, -5);
scene.add(rim);
const stageWarm = new THREE.PointLight(0xffb85c, 9, 10, 2);
stageWarm.position.set(0, -1.6, 2.5);
scene.add(stageWarm);

// Materials for the maestro baton & orchestra stage
const corkMat = new THREE.MeshStandardMaterial({ color: 0x5c3a21, roughness: 0.78, metalness: 0.06 });
const ebonyMat = new THREE.MeshPhysicalMaterial({ color: 0x161311, roughness: 0.28, metalness: 0.25, clearcoat: 0.55 });
const goldMat = new THREE.MeshPhysicalMaterial({ color: 0xe7b95a, metalness: 0.94, roughness: 0.18, clearcoat: 0.4 });
const pearlMat = new THREE.MeshPhysicalMaterial({ color: 0xf7f4ec, roughness: 0.16, metalness: 0.1, clearcoat: 0.85 });
const shaftMat = new THREE.MeshPhysicalMaterial({ color: 0xf6f1e3, roughness: 0.22, metalness: 0.08, clearcoat: 0.65 });
const tipGlowMat = new THREE.MeshBasicMaterial({ color: 0xffd97d, toneMapped: false });

// 1. 3D Conductor Baton Group (pivots naturally from the grip)
const baton = new THREE.Group();
baton.name = "ConductorBatonAsset";
baton.position.set(-0.2, -1.05, 0.4);
scene.add(baton);

function addPart(geometry, material, y, name) {
  const m = new THREE.Mesh(geometry, material);
  m.position.y = y;
  m.name = name;
  baton.add(m);
  return m;
}

// Sculpted pear-shaped cork grip + ebony butt + pearl pommel + gold ferrule
const pommel = addPart(new THREE.SphereGeometry(0.145, 32, 20), pearlMat, -1.02, "pearl-pommel");
pommel.scale.y = 0.65;
addPart(new THREE.CylinderGeometry(0.17, 0.14, 0.16, 48), ebonyMat, -0.92, "ebony-heel");
const ringBack = addPart(new THREE.TorusGeometry(0.165, 0.022, 14, 48), goldMat, -0.84, "gold-heel-ring");
ringBack.rotation.x = Math.PI / 2;

// Pear-contoured cork handle via lathe profile
const gripPoints = [
  new THREE.Vector2(0.155, -0.84),
  new THREE.Vector2(0.215, -0.66),
  new THREE.Vector2(0.225, -0.44),
  new THREE.Vector2(0.185, -0.18),
  new THREE.Vector2(0.135, 0.04),
  new THREE.Vector2(0.115, 0.14),
];
addPart(new THREE.LatheGeometry(gripPoints, 56), corkMat, 0, "cork-grip");

addPart(new THREE.CylinderGeometry(0.095, 0.12, 0.16, 48), goldMat, 0.22, "gold-ferrule");
const ferruleCollar = addPart(new THREE.TorusGeometry(0.112, 0.02, 14, 48), goldMat, 0.15, "ferrule-collar");
ferruleCollar.rotation.x = Math.PI / 2;

// Slender tapered ivory fiberglass shaft + luminous tip
const shaftLength = 4.35;
addPart(new THREE.CylinderGeometry(0.019, 0.058, shaftLength, 36, 1), shaftMat, 0.30 + shaftLength / 2, "baton-shaft");
const tipOrb = addPart(new THREE.SphereGeometry(0.055, 28, 20), tipGlowMat, 0.30 + shaftLength, "baton-tip");
const tipHalo = addPart(
  new THREE.SphereGeometry(0.13, 24, 16),
  new THREE.MeshBasicMaterial({ color: 0xffc857, transparent: true, opacity: 0.32, blending: THREE.AdditiveBlending, depthWrite: false, toneMapped: false }),
  0.30 + shaftLength,
  "baton-tip-halo"
);
const tipLight = new THREE.PointLight(0xffd166, 12, 5.5, 2);
tipLight.position.y = 0.30 + shaftLength;
baton.add(tipLight);

// 2. Semicircle Orchestra Stage Section Arcs (Strings, Woodwinds, Brass, Timpani)
const stageGroup = new THREE.Group();
stageGroup.position.set(0, -1.55, -1.6);
stageGroup.rotation.x = 0.32;
scene.add(stageGroup);

const SECTIONS = [
  { key: "strings", color: 0x63e6d3, start: Math.PI * 0.68, len: Math.PI * 0.27, radius: 3.35 },
  { key: "woodwinds", color: 0x9ef0b8, start: Math.PI * 0.50, len: Math.PI * 0.16, radius: 2.75 },
  { key: "brass", color: 0xffb85c, start: Math.PI * 0.31, len: Math.PI * 0.17, radius: 2.85 },
  { key: "timpani", color: 0xff7087, start: Math.PI * 0.05, len: Math.PI * 0.24, radius: 3.45 },
];
const sectionMeshes = {};
const sectionLevels = { strings: 0.18, woodwinds: 0.18, brass: 0.18, timpani: 0.15 };

SECTIONS.forEach((sec) => {
  const geo = new THREE.RingGeometry(sec.radius - 0.36, sec.radius, 40, 1, sec.start, sec.len);
  const mat = new THREE.MeshBasicMaterial({
    color: sec.color,
    transparent: true,
    opacity: 0.22,
    side: THREE.DoubleSide,
    toneMapped: false,
  });
  const arc = new THREE.Mesh(geo, mat);
  arc.rotation.x = -Math.PI / 2;
  stageGroup.add(arc);
  sectionMeshes[sec.key] = arc;
});

// 3. 3D Glowing Tip Trail & Beat Ictus Ripple Ring
const TRAIL_POINTS = 40;
const trailHistory = Array.from({ length: TRAIL_POINTS }, () => new THREE.Vector3(0, 1.5, 0.4));
const trailGeo = new THREE.BufferGeometry().setFromPoints(trailHistory);
const trailLine = new THREE.Line(
  trailGeo,
  new THREE.LineBasicMaterial({ color: 0xffc857, transparent: true, opacity: 0.72 })
);
scene.add(trailLine);

const beatRing = new THREE.Mesh(
  new THREE.RingGeometry(0.12, 0.2, 48),
  new THREE.MeshBasicMaterial({ color: 0xffd166, transparent: true, opacity: 0, side: THREE.DoubleSide, toneMapped: false })
);
scene.add(beatRing);
let beatRingScale = 1;
let beatRingAlpha = 0;

// Orientation & conducting state
const baseQuaternion = new THREE.Quaternion().setFromEuler(new THREE.Euler(0.42, -0.18, -0.22, "YXZ"));
const targetQuaternion = baseQuaternion.clone();
baton.quaternion.copy(baseQuaternion);

const synth = new OrchestraSynth();
let sensorActive = false;
let lastSensorAt = 0;
let autoMaestro = false;
let angularEnergy = 0;
let leftExpression = 1.0;
let leftExpressionAt = -Infinity;
let maestroPhase = 0;
let prevMaestroBeat = 0;
const pointer = new PointerStroke();

let liveBpm = REPERTOIRE.ode.defaultBpm;
let liveDyn = "mf";
let liveGain = 0.72;
let liveCue = "tutti";
let beatInBar = 0;
const practice = new Practice(liveBpm);

// UI bindings
const audioBtn = document.querySelector("#audioToggle");
const pieceSelect = document.querySelector("#pieceSelect");
const pieceTitle = document.querySelector("#pieceTitle");
const autoBtn = document.querySelector("#autoMaestroBtn");
const bpmNode = document.querySelector("#bpmReadout");
const dynNode = document.querySelector("#dynReadout");
const cueNode = document.querySelector("#cueReadout");
const hintNode = document.querySelector("#conductHint");

const targetInput = document.querySelector("#targetBpm");
const targetLabel = document.querySelector("#targetLabel");
const guide = document.querySelector("#guideToggle");
const meter = document.querySelector("#meter");
const strip = document.querySelector(".beat-strip");
const comparison = document.querySelector("#comparison");
const bestKey = () => "nu.tempo." + meter.value + "." + practice.targetBpm;
let prior = null;
const practiceResult = document.querySelector("#practiceResult");
const practiceDetail = document.querySelector("#practiceDetail");
const marks = Array.from({ length: 8 }, () => document.querySelector("#errorStrip").appendChild(document.createElement("i")));
const defaultHint = hintNode.textContent;

function renderPractice() {
  const errors = practice.errors;
  const last = Math.round(errors.at(-1));
  if (autoMaestro) {
    practiceResult.textContent = "자동 시연 중";
    practiceDetail.textContent = "연습 기록에서 제외";
  } else if (!errors.length) {
    practiceResult.textContent = practice.count ? "첫 박 · 한 번 더" : "두 박부터 측정합니다";
    practiceDetail.textContent = "최근 8구간 · 평균 절대 오차";
  } else {
    const mean = errors.reduce((sum, e) => sum + Math.abs(e), 0) / errors.length;
    const feedback = last === 0 ? "목표 일치" : `${Math.abs(last)} ms ${last > 0 ? "느림" : "빠름"}`;
    practiceResult.textContent = `${practice.count}박 · ${feedback}`;
    practiceDetail.textContent = `${errors.length}구간 · 평균 오차 ${Math.round(mean)} ms`;
  }
  marks.forEach((mark, index) => {
    const error = errors[index - (marks.length - errors.length)];
    if (error === undefined) {
      mark.removeAttribute("style");
      return;
    }
    mark.style.setProperty("--position", `${50 + Math.max(-40, Math.min(40, error / 3))}%`);
    mark.style.setProperty("--mark", Math.abs(error) <= 30 ? "#63e6d3" : "#ffd166");
  });
}

function resetPractice(target = practice.targetBpm) {
  practice.reset(target);
  pointer.reset();
  targetInput.value = String(target);
  targetLabel.value = String(target);
  try { prior = JSON.parse(localStorage.getItem(bestKey())); } catch { prior = null; }
  comparison.textContent = prior ? "이전 평균 오차 " + prior.mean + " ms" : "이전 기록 없음";
  guide.style.setProperty("--period", `${60000 / target}ms`);
  beatInBar = 0;
  liveBpm = REPERTOIRE[synth.pieceKey].defaultBpm;
  liveDyn = "mf";
  liveGain = 0.72;
  liveCue = "tutti";
  maestroPhase = prevMaestroBeat = 0;
  renderPractice();
  renderConductingHud();
}

function setAuto(enabled) {
  autoMaestro = enabled;
  autoBtn.setAttribute("aria-pressed", String(enabled));
  autoBtn.textContent = enabled ? "시연 중지" : "자동 지휘 시연";
  resetPractice();
}

const CUE_LABELS = { strings: "현악", tutti: "전체", brass: "금관" };

function dynamicsFromEnergy(energy) {
  if (energy < 0.85) return ["pp", 0.24];
  if (energy < 1.65) return ["p", 0.38];
  if (energy < 2.65) return ["mp", 0.54];
  if (energy < 3.85) return ["mf", 0.72];
  if (energy < 5.20) return ["f", 0.88];
  return ["ff", 1.0];
}

function renderConductingHud() {
  // The synth smooths tempo changes; show the measured cadence for practice.
  const tempo = autoMaestro ? liveBpm : practice.bpm;
  bpmNode.innerHTML = `${tempo === null ? "—" : Math.round(tempo)} <small>BPM</small>`;
  dynNode.textContent = liveDyn;
  dynNode.dataset.dyn = liveDyn;
  cueNode.textContent = CUE_LABELS[liveCue] || CUE_LABELS.tutti;
  document.querySelectorAll(".beat-dot").forEach((dot) => {
    dot.classList.toggle("active", Number(dot.dataset.beat) === beatInBar);
  });
}

function triggerBeat({ bpm, dynamics, gain, cue, beat, source = "pointer", at = performance.now(), interval }) {
  if (source !== "auto") {
    if (autoMaestro) setAuto(false);
    if (!practice.accept(source, at, interval)) return;
  }
  liveBpm = bpm ?? (practice.bpm === null ? REPERTOIRE[synth.pieceKey].defaultBpm
    : THREE.MathUtils.clamp(practice.bpm, 40, 210));
  liveDyn = dynamics || liveDyn;
  liveGain = typeof gain === "number" ? gain : liveGain;
  liveCue = cue || liveCue;
  beatInBar = source === "auto" ? beat : ((practice.count - 1) % Number(meter.value)) + 1;
  renderPractice();

  const excited = synth.playBeat({
    bpm: liveBpm,
    gain: liveGain,
    cue: liveCue,
    beatInBar,
    expression: source === "imu:RIGHT" && performance.now() - leftExpressionAt < 2000 ? leftExpression : 1,
  });
  Object.keys(sectionLevels).forEach((k) => {
    sectionLevels[k] = Math.max(sectionLevels[k], excited[k] || 0.25);
  });

  // Spawn golden ictus ripple at the current 3D baton tip position
  const tipWorld = new THREE.Vector3();
  tipOrb.getWorldPosition(tipWorld);
  beatRing.position.copy(tipWorld);
  beatRing.lookAt(camera.position);
  beatRingScale = 0.8;
  beatRingAlpha = 0.92;
  angularEnergy = Math.min(1, 0.35 + liveGain * 0.65);

  renderConductingHud();
}

audioBtn.addEventListener("click", async () => {
  const on = await synth.toggle();
  audioBtn.classList.toggle("active", on);
  audioBtn.textContent = on ? "사운드 켜짐" : "사운드 켜기";
});

pieceSelect.addEventListener("change", () => {
  const piece = synth.setPiece(pieceSelect.value);
  pieceTitle.textContent = piece.title;
  resetPractice(piece.defaultBpm);
});

autoBtn.addEventListener("click", async () => {
  setAuto(!autoMaestro);
  if (autoMaestro && !synth.enabled) {
    const on = await synth.toggle(true);
    audioBtn.classList.toggle("active", on);
    audioBtn.textContent = on ? "사운드 켜짐" : "사운드 켜기";
  }
});

targetInput.addEventListener("input", () => resetPractice(Number(targetInput.value)));
meter.addEventListener("change", () => {
  strip.replaceChildren();
  strip.dataset.meter = meter.value;
  strip.setAttribute("aria-label", meter.selectedOptions[0].textContent+" 연습 박자");
  strip.style.gridTemplateColumns = `repeat(${meter.value}, 1fr)`;
  for (let i=1; i<=Number(meter.value); i++) {
    const dot = document.createElement("span");
    dot.className = "beat-dot";
    dot.dataset.beat = dot.textContent = String(i);
    strip.append(dot);
  }
  resetPractice();
});
document.querySelector("#saveRun").addEventListener("click", () => {
  const errors=practice.errors;
  if (!errors.length) { comparison.textContent="두 박 이상 입력하세요."; return; }
  const mean=Math.round(errors.reduce((s,e)=>s+Math.abs(e),0)/errors.length);
  const previous=prior ? "이전 "+prior.mean+" → " : "";
  prior={mean, count:errors.length};
  comparison.textContent=previous+"이번 "+mean+" ms ("+errors.length+"구간)";
  try { localStorage.setItem(bestKey(),JSON.stringify(prior)); }
  catch { comparison.textContent += " · 저장 불가"; }
});
guide.addEventListener("click", () => {
  guide.setAttribute("aria-pressed", String(guide.getAttribute("aria-pressed") !== "true"));
});
document.querySelector("#resetPractice").addEventListener("click", () => resetPractice());
function tap() {
  pointer.reset();
  triggerBeat({ source: "tap", dynamics: "mf", gain: 0.72, cue: "tutti" });
}
document.querySelector("#tapBeat").addEventListener("click", tap);
window.addEventListener("keydown", event => {
  if (event.repeat || event.altKey || event.ctrlKey || event.metaKey || event.code !== "KeyT") return;
  if (event.target.matches("input:not([type=range]), select, textarea, [contenteditable]")) return;
  event.preventDefault();
  tap();
});
resetPractice();

// Public 3D asset API (matches lightsaber3D / gun3D / fishingRod3D / tennisRacket3D)
function setEuler({ roll = 0, pitch = 0, yaw = 0 }, degrees = true) {
  const unit = degrees ? Math.PI / 180 : 1;
  const motion = new THREE.Quaternion().setFromEuler(new THREE.Euler(pitch * unit, yaw * unit, -roll * unit, "YXZ"));
  targetQuaternion.copy(baseQuaternion).multiply(motion);
  sensorActive = true;
  lastSensorAt = performance.now();
}
function setQuaternion(x, y, z, w) {
  targetQuaternion.copy(baseQuaternion).multiply(new THREE.Quaternion(x, y, z, w).normalize());
  sensorActive = true;
  lastSensorAt = performance.now();
}
function setAngularVelocity(x = 0, y = 0, z = 0) {
  angularEnergy = Math.min(1, Math.hypot(x, y, z) / 5);
}
function resetOrientation() {
  targetQuaternion.copy(baseQuaternion);
  sensorActive = false;
  lastSensorAt = 0;
}

window.conductor3D = Object.freeze({
  object: baton,
  scene,
  camera,
  renderer,
  synth,
  setEuler,
  setQuaternion,
  setAngularVelocity,
  resetOrientation,
  triggerBeat,
});
window.dispatchEvent(new CustomEvent("conductor-ready", { detail: window.conductor3D }));

// Live WebSocket IMU bridge (plus LEFT hand expression support!)
let lastEuler = { roll: 0, pitch: 0, yaw: 0 };
onYawRecenter(() => {
  if (sensorActive) {
    lastEuler = { ...lastEuler, yaw: 0 };
    setEuler(lastEuler, true);
  }
});
onActiveHandPacket((packet) => {
  if (packet?.orientation) {
    lastEuler = { ...packet.orientation };
    setEuler(packet.orientation, true);
  }
});

function connectMotionBridge() {
  const protocol = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${protocol}://${location.host}/ws`);
  socket.addEventListener("message", (event) => {
    const raw = JSON.parse(event.data);
    // Optional dual-hand synergy: LEFT board pitch modulates orchestral expression swell!
    if (raw.type === "sensor" && raw.board === "LEFT" && raw.orientation) {
      leftExpressionAt = raw.mode_id === "shortcut" ? -Infinity : performance.now();
      leftExpression = THREE.MathUtils.clamp(1.0 - raw.orientation.pitch / 75, 0.65, 1.3);
    }
    if (raw.type === "conducting_beat") {
      if (raw.board !== resolveActiveBoard()) return;
      triggerBeat({
        source: `imu:${raw.board}`,
        at: raw.timestamp_ms,
        interval: raw.interval_ms,
        bpm: raw.bpm,
        dynamics: raw.dynamics,
        gain: raw.gain,
        cue: raw.cue,
        beat: raw.beat_in_bar,
      });
      return;
    }
    const packet = handleBridgeEvent(raw);
    if (!packet || packet.type !== "sensor") return;
    pointer.reset();
    const hint = packet.source === "demo" ? "센서 시뮬레이션 중 · T 키로 박자를 찍어 보세요."
      : packet.mode_id === "shortcut" ? "단축키 모드에서는 지휘 박자를 인식하지 않습니다."
      : packet.firmware_calibration === "calibrating" ? "자이로 보정 중입니다. 보드를 움직이지 마세요."
      : packet.firmware_calibration === "error" ? "센서 오류가 발생했습니다. 보드 연결을 확인하세요."
      : `${packet.board} 센서 연결됨 · 아래로 휘두르며 박자를 짚어 보세요.`;
    if (hintNode.textContent !== hint) hintNode.textContent = hint;
    if (packet.orientation) {
      lastEuler = { ...packet.orientation };
      setEuler(packet.orientation, true);
      if (raw.type === "snapshot" && Number.isFinite(raw.server_time_ms)) {
        lastSensorAt -= Math.max(0, raw.server_time_ms - packet.received_at);
      }
    }
    const gyro = packet.gyro_aligned || packet.gyro;
    if (gyro) setAngularVelocity(gyro.x, gyro.y, gyro.z);
  });
  socket.addEventListener("close", () => {
    resetOrientation();
    leftExpressionAt = -Infinity;
    hintNode.textContent = defaultHint;
    if (practice.source?.startsWith("imu:")) resetPractice();
    setTimeout(connectMotionBridge, 1500);
  });
  socket.addEventListener("error", () => socket.close());
}
connectMotionBridge();

// Zero-hardware Mouse / Pointer Conducting (works immediately without any board!)
for (const name of ["pointerleave", "pointercancel", "pointerup"]) {
  canvas.addEventListener(name, () => pointer.reset());
}
window.addEventListener("blur", () => pointer.reset());

canvas.addEventListener("pointerdown", async () => {
  if (!synth.enabled) {
    const on = await synth.toggle(true);
    audioBtn.classList.toggle("active", on);
    audioBtn.textContent = on ? "사운드 켜짐" : "사운드 켜기";
  }
});

canvas.addEventListener("pointermove", (event) => {
  if (!event.isPrimary || (sensorActive && performance.now() - lastSensorAt < 2000)) return;
  if (autoMaestro) return;

  const nx = (event.clientX / window.innerWidth) * 2 - 1;
  const ny = (event.clientY / window.innerHeight) * 2 - 1;

  // Map cursor position smoothly to natural baton angles
  const pitchDeg = -ny * 44;
  const yawDeg = -nx * 40;
  const rollDeg = nx * 24;
  const motion = new THREE.Quaternion().setFromEuler(
    new THREE.Euler(THREE.MathUtils.degToRad(pitchDeg), THREE.MathUtils.degToRad(yawDeg), THREE.MathUtils.degToRad(-rollDeg), "YXZ")
  );
  targetQuaternion.copy(baseQuaternion).multiply(motion);

  const stroke = pointer.observe(nx, ny, event.timeStamp);
  if (stroke) {
    const [dyn, gain] = dynamicsFromEnergy(stroke.speed);
    const cue = stroke.vx < -1.8 ? "strings" : stroke.vx > 1.8 ? "brass" : "tutti";
    triggerBeat({ dynamics: dyn, gain, cue, at: event.timeStamp });
  }
});

canvas.addEventListener("wheel", (event) => {
  zoomFactor = THREE.MathUtils.clamp(zoomFactor + event.deltaY * 0.0006, 0.65, 1.6);
  fitStage();
}, { passive: true });

// Displayed meter groups pulses; existing playback material is unchanged.
function updateAutoMaestro(dt, elapsed) {
  // Subtle musical phrasing: crescendo & gentle rubato
  const phraseWave = 0.5 + 0.5 * Math.sin(elapsed * 0.35);
  const targetBpm = (REPERTOIRE[synth.pieceKey]?.defaultBpm || 104) + Math.sin(elapsed * 0.22) * 6;
  const beatsPerSec = targetBpm / 60;
  const size = Number(meter.value);
  maestroPhase = (maestroPhase + dt * beatsPerSec) % size;

  const currentBeat = Math.floor(maestroPhase) + 1;
  const sub = maestroPhase % 1; // 0..1 within current beat

  const anchorsX = size === 3 ? [0, 0.55, -0.12] : size === 6
    ? [0, -0.28, -0.48, 0.12, 0.53, 0.16] : [0.0, -0.52, 0.56, 0.08];
  const fromX = anchorsX[(currentBeat + size - 2) % size];
  const toX = anchorsX[currentBeat - 1];
  const x = THREE.MathUtils.lerp(fromX, toX, Math.sin(sub * Math.PI * 0.5));
  // Vertical bounce dipping cleanly at sub = 0 (the ictus!) and arcing up mid-beat
  const bounce = Math.sin(sub * Math.PI) * (0.45 + phraseWave * 0.38);
  const baseHeight = currentBeat === 1 ? -0.38 : currentBeat === size ? 0.22 : -0.15;
  const y = baseHeight + bounce;

  const motion = new THREE.Quaternion().setFromEuler(
    new THREE.Euler(y * 0.85, -x * 0.72, -x * 0.4, "YXZ")
  );
  targetQuaternion.copy(baseQuaternion).multiply(motion);

  if (currentBeat !== prevMaestroBeat) {
    prevMaestroBeat = currentBeat;
    const energy = 1.4 + phraseWave * 4.1 + (currentBeat === 1 ? 0.6 : 0);
    const [dyn, gain] = dynamicsFromEnergy(energy);
    const cue = currentBeat === 2 ? "strings" : currentBeat === 3 ? "brass" : "tutti";
    triggerBeat({ source: "auto", bpm: targetBpm, dynamics: dyn, gain, cue, beat: currentBeat });
  }
}

// Main render loop
let lastFrame = performance.now();
let elapsed = 0;
const tipPosTemp = new THREE.Vector3();

function animate() {
  requestAnimationFrame(animate);
  const now = performance.now();
  const dt = Math.min(0.1, (now - lastFrame) / 1000);
  lastFrame = now;
  elapsed += dt;

  if (sensorActive && performance.now() - lastSensorAt >= 2000) {
    sensorActive = false;
    hintNode.textContent = defaultHint;
  }
  if (autoMaestro) {
    updateAutoMaestro(dt, elapsed);
  }

  if (!renderer) return;
  baton.quaternion.slerp(targetQuaternion, 1 - Math.pow(0.78, dt * 60));

  // Update 3D glowing ribbon trail from baton tip world position
  tipOrb.getWorldPosition(tipPosTemp);
  for (let i = 0; i < TRAIL_POINTS - 1; i++) {
    trailHistory[i].copy(trailHistory[i + 1]);
  }
  trailHistory[TRAIL_POINTS - 1].copy(tipPosTemp);
  trailGeo.setFromPoints(trailHistory);

  // Animate ictus beat ring
  if (beatRingAlpha > 0.01) {
    beatRingScale += dt * 4.8;
    beatRingAlpha *= Math.pow(0.06, dt);
    beatRing.scale.setScalar(beatRingScale);
    beatRing.material.opacity = beatRingAlpha;
  } else {
    beatRing.material.opacity = 0;
  }

  // Decay & animate orchestra section stage arcs
  SECTIONS.forEach((sec) => {
    sectionLevels[sec.key] = Math.max(0.14, sectionLevels[sec.key] * Math.pow(0.18, dt));
    const mesh = sectionMeshes[sec.key];
    const lvl = sectionLevels[sec.key];
    mesh.material.opacity = 0.14 + lvl * 0.72;
    mesh.position.y = lvl * 0.18;
  });

  const pulse = 1 + angularEnergy * 0.55;
  tipHalo.scale.setScalar(pulse);
  tipLight.intensity = 10 + angularEnergy * 16;
  angularEnergy *= 0.92;

  renderer.render(scene, camera);
  if (!document.documentElement.classList.contains("webgl-ready")) {
    document.documentElement.classList.add("webgl-ready");
  }
}
const layoutObserver = new ResizeObserver(fitStage);
for (const node of document.querySelectorAll(".podium-panel, .motion-nav, #yawAssistHud")) {
  layoutObserver.observe(node);
}
fitStage();
animate();

addEventListener("resize", () => {
  fitStage();
  if (!renderer) return;
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
  renderer.setSize(innerWidth, innerHeight, false);
});
