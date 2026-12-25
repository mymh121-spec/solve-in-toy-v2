import assert from "node:assert/strict";
import test from "node:test";
import { Practice, PointerStroke } from "../_conductor/static/practice.js";
import { handleBridgeEvent, resolveActiveBoard } from "../static/mode-overlay.js";
import { damp, distanceToStroke } from "../static/drills.js";

test("smoothing response matches across refresh rates", () => {
  for (const rate of [30,60,120,144]) {
    const decay = (1 - damp(0.1,1/rate)) ** rate;
    assert.ok(Math.abs(decay - 0.9 ** 60) < 1e-10);
  }
});

test("fast stroke checks its entire segment and respects endpoints", () => {
  assert.equal(distanceToStroke(5,0,{x:0,y:0},{x:10,y:0}),0);
  assert.equal(distanceToStroke(14,0,{x:0,y:0},{x:10,y:0}),4);
  assert.equal(distanceToStroke(3,4,{x:0,y:0},{x:0,y:0}),5);
});

test("reconnect ignores stale snapshots and automatically prefers the live right hand", () => {
  globalThis.document = { querySelector: () => null };
  try {
    const left = { type: "sensor", board: "LEFT", received_at: 4900 };
    const right = { type: "sensor", board: "RIGHT", received_at: 3000 };
    const snapshot = { type: "snapshot", server_time_ms: 5000, boards: { LEFT: left, RIGHT: right } };
    assert.equal(handleBridgeEvent(snapshot), left);
    assert.equal(resolveActiveBoard(), "LEFT");
    assert.equal(handleBridgeEvent({ ...right, received_at: 5010 }).board, "RIGHT");
    assert.equal(handleBridgeEvent(left), null);
    assert.equal(resolveActiveBoard(), "RIGHT");
    assert.equal(handleBridgeEvent({ ...snapshot, server_time_ms: 8000 }), null);
  } finally {
    delete globalThis.document;
  }
});

test("a missing mode clears the shortcut overlay immediately", () => {
  const overlay = { hidden: true, querySelector: () => null };
  globalThis.document = { querySelector: id => id === "#shortcutModeOverlay" ? overlay : null };
  try {
    const packet = { type: "sensor", board: "RIGHT" };
    handleBridgeEvent({ ...packet, mode_id: "shortcut" });
    assert.equal(overlay.hidden, false);
    handleBridgeEvent(packet);
    assert.equal(overlay.hidden, true);
  } finally {
    delete globalThis.document;
  }
});

test("first tap at page load starts on beat one and fast taps are consumed", () => {
  const p = new Practice(120);
  assert.ok(p.accept("tap", 0));
  assert.equal(p.bpm, null);
  assert.equal(p.accept("tap", 150), false);
  assert.ok(p.accept("tap", 500));
  assert.equal(p.count, 2);
  assert.equal(p.bpm, 120);
  assert.deepEqual(p.errors, [0]);
});

test("device timestamps survive batched delivery and skip discontinuities", () => {
  const p = new Practice(120);
  p.accept("imu:RIGHT", 1000, null);
  p.accept("imu:RIGHT", 1490, 490);
  p.accept("imu:RIGHT", 2000, 510);
  assert.deepEqual(p.errors, [-10, 10]);
  assert.equal(p.bpm, 120);
  p.accept("imu:RIGHT", 3000, 500); // missed a beat
  assert.deepEqual(p.errors, []);
  p.accept("imu:LEFT", 3500, 500);
  assert.equal(p.count, 1);
  p.accept("imu:LEFT", 4000, null);
  assert.equal(p.count, 1);
  p.accept("imu:LEFT", 100, null);
  assert.equal(p.count, 1);
});

test("rolling eight-interval feedback resets for a new target, input or phrase", () => {
  const p = new Practice(120);
  for (let i = 0; i < 11; i++) p.accept("pointer", i * 530);
  assert.equal(p.count, 11);
  assert.deepEqual(p.errors, Array(8).fill(30));
  p.accept("tap", 5800);
  assert.equal(p.count, 1);
  p.accept("tap", 6060);
  assert.equal(p.count, 2);
  p.accept("tap", 7711);
  assert.equal(p.count, 1);
  p.reset(100);
  assert.equal(p.count, 0);
  assert.equal(p.targetBpm, 100);
  assert.deepEqual(p.errors, []);
});

test("high-rate pointer events accumulate rather than starving the detector", () => {
  const pointer = new PointerStroke();
  for (let i = 0; i <= 8; i++) assert.equal(pointer.observe(0, i / 200, i), null);
  assert.ok(pointer.observe(0, 0, 16).speed > 1.25);
  assert.equal(pointer.observe(0, 0, 24), null);
});

test("lost pointer, long holds and motion gaps cannot leave a pending beat", () => {
  const pointer = new PointerStroke();
  pointer.observe(0, 0, 0);
  pointer.observe(0, 0.5, 30);
  pointer.reset();
  assert.equal(pointer.observe(0, 0, 60), null);
  pointer.observe(0, 0.5, 90);
  assert.equal(pointer.observe(0, 0, 400), null);
  for (let i = 1; i < 14; i++) pointer.observe(0, i / 5, 400 + i * 100);
  assert.equal(pointer.observe(0, 0, 1800), null);
});
