//! Rust port of solve_toy.motion_filter.PythonMotionFilter.
//!
//! The numeric core only; rounding and dict building stay in Python so results
//! match the reference implementation bit-for-bit where possible.

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use std::collections::VecDeque;

const GRAVITY: f64 = 9.80665;
const WINDOW: usize = 120;

type Sample = [f64; 6]; // ax ay az gx gy gz

fn median(values: &mut [f64]) -> f64 {
    values.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let n = values.len();
    if n % 2 == 1 {
        values[n / 2]
    } else {
        (values[n / 2 - 1] + values[n / 2]) / 2.0
    }
}

fn pstdev(values: &[f64]) -> f64 {
    let n = values.len() as f64;
    let mean = values.iter().sum::<f64>() / n;
    (values.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / n).sqrt()
}

fn robust_noise(values: &[f64]) -> f64 {
    let mut v = values.to_vec();
    let center = median(&mut v);
    let mut dev: Vec<f64> = values.iter().map(|x| (x - center).abs()).collect();
    (median(&mut dev) * 1.4826).max(0.001)
}

fn accel_angles(s: &Sample) -> (f64, f64) {
    let roll = s[1].atan2(s[2]);
    let pitch = (-s[0]).atan2(s[1].hypot(s[2]));
    (roll, pitch)
}

fn blend_angle(current: f64, target: f64, weight: f64) -> f64 {
    let two_pi = 2.0 * std::f64::consts::PI;
    let delta = (target - current + std::f64::consts::PI).rem_euclid(two_pi) - std::f64::consts::PI;
    current + delta * weight
}

fn norm3(a: f64, b: f64, c: f64) -> f64 {
    (a * a + b * b + c * c).sqrt()
}

fn stable_window(samples: &[Sample]) -> bool {
    if samples.len() < 40 {
        return false;
    }
    let norms: Vec<f64> = samples.iter().map(|s| norm3(s[0], s[1], s[2])).collect();
    let mut sorted = norms.clone();
    if (median(&mut sorted) - GRAVITY).abs() > 1.1 {
        return false;
    }
    if pstdev(&norms) > 0.28 {
        return false;
    }
    if (0..3).any(|axis| {
        let vals: Vec<f64> = samples.iter().map(|s| s[axis]).collect();
        pstdev(&vals) > 0.28
    }) {
        return false;
    }
    (3..6).all(|axis| {
        let vals: Vec<f64> = samples.iter().map(|s| s[axis]).collect();
        pstdev(&vals) < 0.028
    })
}

#[pyclass]
pub struct RustMotionFilter {
    offset: [f64; 3],
    noise: [f64; 3],
    deadzone: [f64; 3],
    calibrated: bool,
    auto_calibrated: bool,
    stationary: bool,
    stationary_count: u32,
    last_received_at: Option<i64>,
    last_timestamp_ms: Option<i64>,
    roll: f64,
    pitch: f64,
    yaw: f64,
    zero_roll: f64,
    zero_pitch: f64,
    initialized: bool,
    prev_aligned: [f64; 3],
    window: VecDeque<Sample>,
}

impl RustMotionFilter {
    fn set_pose(&mut self, roll: f64, pitch: f64) {
        self.roll = roll;
        self.pitch = pitch;
        self.yaw = 0.0;
        self.prev_aligned = [0.0; 3];
    }

    fn compute_dt(&mut self, timestamp_ms: i64, received_at: i64) -> f64 {
        let rx_dt = match self.last_received_at {
            None => 0.0,
            Some(prev) => (((received_at - prev) as f64) / 1000.0).max(0.001).min(0.05),
        };
        self.last_received_at = Some(received_at);

        if timestamp_ms > 0 {
            let prev_ts = self.last_timestamp_ms;
            self.last_timestamp_ms = Some(timestamp_ms);
            match prev_ts {
                None => return rx_dt,
                Some(prev) => {
                    let delta_ms = timestamp_ms - prev;
                    if delta_ms > 0 && delta_ms <= 500 {
                        return ((delta_ms as f64) / 1000.0).max(0.0005).min(0.05);
                    }
                    if delta_ms < 0 {
                        return 0.0;
                    }
                }
            }
        }
        rx_dt
    }

    fn apply_calibration(&mut self, samples: &[Sample], automatic: bool) {
        for axis in 0..3 {
            let values: Vec<f64> = samples.iter().map(|s| s[3 + axis]).collect();
            let mut v = values.clone();
            self.offset[axis] = median(&mut v);
            self.noise[axis] = robust_noise(&values);
            self.deadzone[axis] = (self.noise[axis] * 3.5).max(0.008).min(0.05);
        }
        let mut rolls: Vec<f64> = Vec::with_capacity(samples.len());
        let mut pitches: Vec<f64> = Vec::with_capacity(samples.len());
        for s in samples {
            let (r, p) = accel_angles(s);
            rolls.push(r);
            pitches.push(p);
        }
        self.zero_roll = median(&mut rolls);
        self.zero_pitch = median(&mut pitches);
        self.set_pose(self.zero_roll, self.zero_pitch);
        self.initialized = true;
        self.calibrated = true;
        self.auto_calibrated = automatic;
        self.stationary = true;
        self.stationary_count = 30;
    }
}

#[pymethods]
impl RustMotionFilter {
    #[new]
    fn new() -> Self {
        Self {
            offset: [0.0; 3],
            noise: [0.006; 3],
            deadzone: [0.012; 3],
            calibrated: false,
            auto_calibrated: false,
            stationary: false,
            stationary_count: 0,
            last_received_at: None,
            last_timestamp_ms: None,
            roll: 0.0,
            pitch: 0.0,
            yaw: 0.0,
            zero_roll: 0.0,
            zero_pitch: 0.0,
            initialized: false,
            prev_aligned: [0.0; 3],
            window: VecDeque::with_capacity(WINDOW + 1),
        }
    }

    /// Returns (aligned[3], roll_rel, pitch_rel, yaw, stationary, calibrated,
    /// auto_calibrated, offset[3], deadzone[3]); angles in radians.
    #[allow(clippy::type_complexity)]
    #[pyo3(signature = (ax, ay, az, gx, gy, gz, timestamp_ms, received_at, board_calibrated, board_stationary))]
    #[allow(clippy::too_many_arguments)]
    fn process(
        &mut self,
        ax: f64,
        ay: f64,
        az: f64,
        gx: f64,
        gy: f64,
        gz: f64,
        timestamp_ms: i64,
        received_at: i64,
        board_calibrated: bool,
        board_stationary: bool,
    ) -> ([f64; 3], f64, f64, f64, bool, bool, bool, [f64; 3], [f64; 3]) {
        let sample: Sample = [ax, ay, az, gx, gy, gz];
        let gyro = [gx, gy, gz];

        if board_calibrated && !self.calibrated {
            self.offset = [0.0; 3];
            self.deadzone = [0.008; 3];
            self.calibrated = true;
            self.auto_calibrated = false;
        }

        if self.window.len() == WINDOW {
            self.window.pop_front();
        }
        self.window.push_back(sample);

        if !board_calibrated && !self.calibrated && self.window.len() >= 100 {
            let auto: Vec<Sample> = self.window.iter().copied().collect();
            if stable_window(&auto) {
                self.apply_calibration(&auto, true);
            }
        }

        let dt = self.compute_dt(timestamp_ms, received_at);

        let accel_norm = norm3(ax, ay, az);
        let accel_is_gravity = (accel_norm - GRAVITY).abs() < 0.75;

        let mut corrected = [0.0; 3];
        for axis in 0..3 {
            corrected[axis] = gyro[axis] - self.offset[axis];
        }
        let noise_norm = norm3(self.noise[0], self.noise[1], self.noise[2]);
        let gyro_limit = (noise_norm * 4.5).min(0.11).max(0.045);
        let computed_quiet = self.calibrated
            && accel_is_gravity
            && norm3(corrected[0], corrected[1], corrected[2]) < gyro_limit;
        let quiet_now = board_stationary || computed_quiet;
        self.stationary_count = if quiet_now { (self.stationary_count + 1).min(60) } else { 0 };
        self.stationary = if board_stationary { true } else { self.stationary_count >= 18 };

        if self.stationary {
            let alpha = 0.004;
            for axis in 0..3 {
                self.offset[axis] = (1.0 - alpha) * self.offset[axis] + alpha * gyro[axis];
                corrected[axis] = gyro[axis] - self.offset[axis];
            }
        }

        let mut aligned = [0.0; 3];
        for axis in 0..3 {
            aligned[axis] = if corrected[axis].abs() <= self.deadzone[axis] {
                0.0
            } else {
                corrected[axis]
            };
        }
        if self.stationary {
            aligned = [0.0; 3];
        }

        let (accel_roll, accel_pitch) = accel_angles(&sample);
        if !self.initialized {
            self.set_pose(accel_roll, accel_pitch);
            self.prev_aligned = aligned;
            self.zero_roll = accel_roll;
            self.zero_pitch = accel_pitch;
            self.initialized = true;
        } else if dt != 0.0 {
            let rate = [
                0.5 * (self.prev_aligned[0] + aligned[0]),
                0.5 * (self.prev_aligned[1] + aligned[1]),
                0.5 * (self.prev_aligned[2] + aligned[2]),
            ];
            self.prev_aligned = aligned;

            let (sr, cr) = self.roll.sin_cos();
            let sp = self.pitch.sin();
            let cp_raw = self.pitch.cos();
            let cp = cp_raw.abs().max(0.15).copysign(cp_raw);

            let roll_rate = rate[0] + (rate[1] * sr + rate[2] * cr) * (sp / cp);
            let pitch_rate = rate[1] * cr - rate[2] * sr;
            let yaw_rate = (rate[1] * sr + rate[2] * cr) / cp;

            self.roll += roll_rate * dt;
            self.pitch += pitch_rate * dt;
            if accel_is_gravity {
                let correction = if self.stationary { 0.035 } else { 0.012 };
                self.roll = blend_angle(self.roll, accel_roll, correction);
                self.pitch = blend_angle(self.pitch, accel_pitch, correction);
            }
            if !self.stationary {
                self.yaw += yaw_rate * dt;
            }
        }

        (
            aligned,
            self.roll - self.zero_roll,
            self.pitch - self.zero_pitch,
            self.yaw,
            self.stationary,
            self.calibrated,
            self.auto_calibrated,
            self.offset,
            self.deadzone,
        )
    }

    /// samples: [(ax, ay, az, gx, gy, gz), ...]. Returns
    /// (count, offset[3], deadzone[3], zero_roll, zero_pitch).
    fn manual_calibrate(
        &mut self,
        samples: Vec<Sample>,
    ) -> PyResult<(usize, [f64; 3], [f64; 3], f64, f64)> {
        let start = samples.len().saturating_sub(WINDOW);
        let window = &samples[start..];
        if window.len() < 40 {
            return Err(PyValueError::new_err("정렬하려면 해당 센서를 1초 이상 연결해 주세요."));
        }
        if !stable_window(window) {
            return Err(PyValueError::new_err(
                "센서가 움직이고 있습니다. 평평하게 두고 1초 후 다시 정렬해 주세요.",
            ));
        }
        self.apply_calibration(window, false);
        Ok((window.len(), self.offset, self.deadzone, self.zero_roll, self.zero_pitch))
    }

    /// samples: [(ax, ay, az), ...]. Returns (roll, pitch) in radians.
    fn zero_pose(&mut self, samples: Vec<[f64; 3]>) -> PyResult<(f64, f64)> {
        let start = samples.len().saturating_sub(WINDOW);
        let window = &samples[start..];
        if window.is_empty() {
            return Err(PyValueError::new_err("기준 자세를 설정할 센서 데이터가 없습니다."));
        }
        let mut reference = [0.0; 3];
        for axis in 0..3 {
            let mut v: Vec<f64> = window.iter().map(|s| s[axis]).collect();
            reference[axis] = median(&mut v);
        }
        let (roll, pitch) = accel_angles(&[reference[0], reference[1], reference[2], 0.0, 0.0, 0.0]);
        self.set_pose(roll, pitch);
        self.zero_roll = roll;
        self.zero_pitch = pitch;
        self.initialized = true;
        self.last_received_at = None;
        self.last_timestamp_ms = None;
        Ok((roll, pitch))
    }

    fn recenter_yaw(&mut self) -> f64 {
        self.yaw = 0.0;
        0.0
    }
}

#[pymodule]
fn solve_toy_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<RustMotionFilter>()?;
    Ok(())
}
