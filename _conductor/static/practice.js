// Only compare adjacent beats from the same input and clock.
export class Practice {
  constructor(targetBpm) {
    this.reset(targetBpm);
  }

  reset(targetBpm = this.targetBpm) {
    this.targetBpm = targetBpm;
    this.source = null;
    this.lastAt = null;
    this.intervals = [];
    this.count = 0;
  }

  accept(source, at, boardInterval) {
    const delta = at - this.lastAt;
    // An explicit null interval marks a new phrase on the server. A mismatch
    // indicates a dropped event or a stream change; don't score across it.
    const fresh = this.source !== source || delta < 0 || delta > 1650 ||
      (boardInterval !== undefined && boardInterval !== delta);
    if (fresh) this.reset();
    else if (delta < 260) return false;
    else {
      this.intervals.push(delta);
      if (this.intervals.length > 8) this.intervals.shift();
    }
    this.source = source;
    this.lastAt = at;
    this.count++;
    return true;
  }

  get bpm() {
    const sorted = this.intervals.slice(-5).sort((a, b) => a - b);
    if (!sorted.length) return null;
    const mid = Math.floor(sorted.length / 2);
    const median = (sorted[mid] + sorted[Math.floor((sorted.length - 1) / 2)]) / 2;
    return 60000 / median;
  }

  get errors() {
    return this.intervals.map(ms => ms - 60000 / this.targetBpm);
  }
}

export class PointerStroke {
  reset() {
    this.previous = null;
    this.peak = null;
    this.waitForRelease = false;
  }

  observe(x, y, at) {
    const prev = this.previous;
    if (!prev || at - prev.at > 250 || at < prev.at) {
      this.reset();
      this.previous = { x, y, at };
      return null;
    }
    // Accumulate small deltas instead of discarding every high-rate mouse event.
    if (at - prev.at < 8) return null;
    this.previous = { x, y, at };
    const dt = (at - prev.at) / 1000;
    const vy = (y - prev.y) / dt;
    const vx = (x - prev.x) / dt;
    if (this.peak && at - this.peak.at > 1000) {
      this.peak = null;
      this.waitForRelease = true;
    }
    if (this.waitForRelease) {
      this.waitForRelease = vy > 0.08;
      return null;
    }
    if (!this.peak && vy > 1.25) this.peak = { at, speed: 0, vx: 0 };
    if (!this.peak) return null;
    this.peak.speed = Math.max(this.peak.speed, Math.hypot(vx, vy) * 1.15);
    if (Math.abs(vx) > Math.abs(this.peak.vx)) this.peak.vx = vx;
    if (vy > 0.08) return null;
    const stroke = this.peak;
    this.peak = null;
    return stroke;
  }
}
