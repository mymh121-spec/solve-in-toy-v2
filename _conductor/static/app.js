import * as THREE from "/static/vendor/v01851/three.module.min.js";
import { handleBridgeEvent, onActiveHandPacket, onYawRecenter } from "/static/mode-overlay.js";
import { OrchestraSynth, REPERTOIRE } from "./synth.js";

const canvas = document.querySelector("#viewport");
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "high-performance" });
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
renderer.setSize(window.innerWidth, window.innerHeight, false);
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.2;

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(34, window.innerWidth / window.innerHeight, 0.05, 80);
const fittedDistance = () => Math.max(9.2, 4.4 / (Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) * (innerWidth / innerHeight)));
camera.position.set(0, 0.45, fittedDistance());
camera.lookAt(0, 0.25, 0);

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

let liveBpm = REPERTOIRE.ode.defaultBpm;
let liveDyn = "mf";
let liveGain = 0.72;
let liveCue = "tutti";
let beatInBar = 1;
const beatTimes = [];
let lastBeatAt = 0;

// UI bindings
const audioBtn = document.querySelector("#audioToggle");
const pieceSelect = document.querySelector("#pieceSelect");
const pieceTitle = document.querySelector("#pieceTitle");
const autoBtn = document.querySelector("#autoMaestroBtn");
const bpmNode = document.querySelector("#bpmReadout");
const dynNode = document.querySelector("#dynReadout");
const cueNode = document.querySelector("#cueReadout");
const hintNode = document.querySelector("#conductHint");

const CUE_LABELS = { strings: "현악 (Strings)", tutti: "전체 (Tutti)", brass: "금관 (Brass)" };

function dynamicsFromEnergy(energy) {
  if (energy < 0.85) return ["pp", 0.24];
  if (energy < 1.65) return ["p", 0.38];
  if (energy < 2.65) return ["mp", 0.54];
  if (energy < 3.85) return ["mf", 0.72];
  if (energy < 5.20) return ["f", 0.88];
  return ["ff", 1.0];
}

function renderConductingHud() {
  bpmNode.innerHTML = `${Math.round(liveBpm)} <small>BPM</small>`;
  dynNode.textContent = liveDyn;
  dynNode.dataset.dyn = liveDyn;
  cueNode.textContent = CUE_LABELS[liveCue] || "전체 (Tutti)";
  document.querySelectorAll(".beat-dot").forEach((dot) => {
    dot.classList.toggle("active", Number(dot.dataset.beat) === beatInBar);
  });
}

function triggerBeat({ bpm, dynamics, gain, cue, beat }) {
  const now = performance.now();
  if (now - lastBeatAt < 230) return;
  if (typeof bpm === "number") {
    liveBpm = bpm;
  } else if (lastBeatAt && now - lastBeatAt < 1650) {
    beatTimes.push(now - lastBeatAt);
    if (beatTimes.length > 4) beatTimes.shift();
    const sorted = [...beatTimes].sort((a, b) => a - b);
    const median = sorted[Math.floor(sorted.length / 2)];
    const measured = Math.max(42, Math.min(208, 60000 / median));
    liveBpm = liveBpm * 0.35 + measured * 0.65;
  } else if (now - lastBeatAt >= 1650) {
    beatTimes.length = 0;
    beatInBar = 0;
  }
  lastBeatAt = now;

  liveDyn = dynamics || liveDyn;
  liveGain = typeof gain === "number" ? gain : liveGain;
  liveCue = cue || liveCue;
  beatInBar = beat || (beatInBar % 4) + 1;

  const excited = synth.playBeat({
    bpm: liveBpm,
    gain: liveGain,
    cue: liveCue,
    beatInBar,
    expression: leftExpression,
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
  liveBpm = piece.defaultBpm;
  beatInBar = 1;
  renderConductingHud();
});

autoBtn.addEventListener("click", async () => {
  autoMaestro = !autoMaestro;
  autoBtn.setAttribute("aria-pressed", String(autoMaestro));
  autoBtn.textContent = autoMaestro ? "시연 중지" : "자동 지휘 시연";
  if (autoMaestro && !synth.enabled) {
    const on = await synth.toggle(true);
    audioBtn.classList.toggle("active", on);
    audioBtn.textContent = on ? "사운드 켜짐" : "사운드 켜기";
  }
});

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
      leftExpression = THREE.MathUtils.clamp(1.0 - raw.orientation.pitch / 75, 0.65, 1.3);
    }
    if (raw.type === "conducting_beat") {
      autoMaestro = false;
      autoBtn.setAttribute("aria-pressed", "false");
      autoBtn.textContent = "자동 지휘 시연";
      triggerBeat({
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
    hintNode.textContent = `${packet.board} 센서 지휘 연결됨 · 아래로 휘두르며 박자를 짚어 보세요.`;
    if (packet.orientation) {
      lastEuler = { ...packet.orientation };
      setEuler(packet.orientation, true);
    }
    const gyro = packet.gyro_aligned || packet.gyro;
    if (gyro) setAngularVelocity(gyro.x, gyro.y, gyro.z);
  });
  socket.addEventListener("close", () => setTimeout(connectMotionBridge, 1500));
  socket.addEventListener("error", () => socket.close());
}
connectMotionBridge();

// Zero-hardware Mouse / Pointer Conducting (works immediately without any board!)
let prevPtrY = null;
let prevPtrX = null;
let prevPtrAt = 0;
let prevVelY = 0;
let downArmed = false;
let strokePeakSpeed = 0;
let strokePeakVx = 0;

canvas.addEventListener("pointerdown", async () => {
  if (!synth.enabled) {
    const on = await synth.toggle(true);
    audioBtn.classList.toggle("active", on);
    audioBtn.textContent = on ? "사운드 켜짐" : "사운드 켜기";
  }
});

canvas.addEventListener("pointermove", (event) => {
  if (sensorActive && performance.now() - lastSensorAt < 1500) return;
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

  const now = performance.now();
  if (prevPtrY !== null && now - prevPtrAt > 8) {
    const dt = Math.min(0.08, (now - prevPtrAt) / 1000);
    const vy = (ny - prevPtrY) / dt; // positive = moving downward on screen
    const vx = (nx - prevPtrX) / dt; // negative = left, positive = right
    const speed = Math.hypot(vx, vy) * 1.15;

    if (!downArmed && vy > 1.25) {
      downArmed = true;
      strokePeakSpeed = speed;
      strokePeakVx = vx;
    }
    if (downArmed) {
      if (speed > strokePeakSpeed) strokePeakSpeed = speed;
      if (Math.abs(vx) > Math.abs(strokePeakVx)) strokePeakVx = vx;
    }
    // Bottom turnaround (ictus): armed downward stroke reaches bottom reversal!
    if (downArmed && vy <= 0.08) {
      downArmed = false;
      const [dyn, gain] = dynamicsFromEnergy(strokePeakSpeed);
      const cue = strokePeakVx < -1.8 ? "strings" : strokePeakVx > 1.8 ? "brass" : "tutti";
      triggerBeat({ dynamics: dyn, gain, cue });
      strokePeakSpeed = 0;
      strokePeakVx = 0;
    }
    prevVelY = vy;
  }
  prevPtrY = ny;
  prevPtrX = nx;
  prevPtrAt = now;
});

canvas.addEventListener("wheel", (event) => {
  camera.position.z = THREE.MathUtils.clamp(camera.position.z + event.deltaY * 0.006, 7.2, 15);
}, { passive: true });

// Auto-Maestro 4/4 conducting pattern generator (Down - Left - Right - Up)
let maestroPhase = 0;
let prevMaestroBeat = 0;

function updateAutoMaestro(dt, elapsed) {
  // Subtle musical phrasing: crescendo & gentle rubato
  const phraseWave = 0.5 + 0.5 * Math.sin(elapsed * 0.35);
  const targetBpm = (REPERTOIRE[synth.pieceKey]?.defaultBpm || 104) + Math.sin(elapsed * 0.22) * 6;
  const beatsPerSec = targetBpm / 60;
  maestroPhase = (maestroPhase + dt * beatsPerSec) % 4;

  const currentBeat = Math.floor(maestroPhase) + 1;
  const sub = maestroPhase % 1; // 0..1 within current beat

  // Classic 4/4 baton trajectory: 1(Down center), 2(Left), 3(Right), 4(Up)
  const anchorsX = [0.0, -0.52, 0.56, 0.08];
  const fromX = anchorsX[(currentBeat + 2) % 4];
  const toX = anchorsX[currentBeat - 1];
  const x = THREE.MathUtils.lerp(fromX, toX, Math.sin(sub * Math.PI * 0.5));
  // Vertical bounce dipping cleanly at sub = 0 (the ictus!) and arcing up mid-beat
  const bounce = Math.sin(sub * Math.PI) * (0.45 + phraseWave * 0.38);
  const baseHeight = currentBeat === 1 ? -0.38 : currentBeat === 4 ? 0.22 : -0.15;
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
    triggerBeat({ bpm: targetBpm, dynamics: dyn, gain, cue, beat: currentBeat });
  }
}

// Main render loop
const clock = new THREE.Clock();
const tipPosTemp = new THREE.Vector3();

function animate() {
  requestAnimationFrame(animate);
  const dt = Math.min(0.05, clock.getDelta());
  const elapsed = clock.elapsedTime;

  if (sensorActive && lastSensorAt && performance.now() - lastSensorAt > 2200) {
    sensorActive = false;
  }
  if (autoMaestro) {
    updateAutoMaestro(dt, elapsed);
  }

  baton.quaternion.slerp(targetQuaternion, 0.22);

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
animate();

addEventListener("resize", () => {
  camera.aspect = innerWidth / innerHeight;
  camera.updateProjectionMatrix();
  camera.position.z = fittedDistance();
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
  renderer.setSize(innerWidth, innerHeight, false);
});
