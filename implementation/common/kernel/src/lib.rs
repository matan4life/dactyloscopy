//! The Rust side of `implementation/common/rigid.py`: its `Minutiae`
//! (`minutiae`), and the arithmetic of numpy and of `rigid.py` that the
//! Rust kernels repeat bit for bit, in the order of the numpy code:
//! - `cos`, `sin`, `atan2` and `hypot` come from the C library, as in numpy;
//!   `radians(x)` is `x * (pi / 180)` and `degrees(x)` is `x * (180 / pi)`;
//! - `wrap_angle(x) = compute_remainder(x + 180, 360) - 180`, with
//!   `compute_remainder` as numpy defines it;
//! - a point turns as numpy's `einsum` turns it, `(0 + r[0] x) + r[1] y`;
//! - a sum over the minutiae of one set is numpy's pairwise sum
//!   (`sum_pairwise`), from 0 for `ndarray.sum` (`sum_from_zero`).
//!
//! The small functions are `#[inline]`, so that a kernel can inline them
//! as it did when it had its own copy. Inlining does not change a result.

mod minutiae;

pub use minutiae::Minutiae;

pub const RADIANS_PER_DEGREE: f64 = std::f64::consts::PI / 180.0;
pub const DEGREES_PER_RADIAN: f64 = 180.0 / std::f64::consts::PI;

/// numpy's `PW_BLOCKSIZE`: a longer sum splits in two.
const PAIRWISE_BLOCK: usize = 128;
/// The running sums of numpy's pairwise sum.
const N_LANES: usize = 8;

/// `rigid.wrap_angle`: the angle in [-180, 180).
#[inline]
pub fn wrap_angle(angle_deg: f64) -> f64 {
    compute_remainder(angle_deg + 180.0, 360.0) - 180.0
}

/// numpy's remainder: `fmod`, then the sign of the divisor. NaN stays NaN.
#[inline]
pub fn compute_remainder(dividend: f64, divisor: f64) -> f64 {
    let modulo = dividend % divisor;
    if modulo == 0.0 {
        return 0.0_f64.copysign(divisor);
    }
    if (divisor < 0.0) != (modulo < 0.0) {
        modulo + divisor
    } else {
        modulo
    }
}

/// `rigid.build_rotation_matrices` for one rotation: the rows of
/// [[cosine, -sine], [sine, cosine]].
#[inline]
pub fn build_rotation_matrix(rotation_deg: f64) -> [f64; 4] {
    let rotation_rad = rotation_deg * RADIANS_PER_DEGREE;
    let (cosine, sine) = (call_cos(rotation_rad), call_sin(rotation_rad));
    [cosine, -sine, sine, cosine]
}

// One call each, never merged into a `sincos` call, which is a different
// function of the C library.
#[inline(never)]
pub fn call_cos(angle_rad: f64) -> f64 {
    angle_rad.cos()
}

#[inline(never)]
pub fn call_sin(angle_rad: f64) -> f64 {
    angle_rad.sin()
}

/// `matrix` applied to (x, y), as `einsum` sums it, before the translation.
#[inline]
pub fn rotate_point(matrix: &[f64; 4], x: f64, y: f64) -> (f64, f64) {
    (
        0.0 + ((0.0 + matrix[0] * x) + matrix[1] * y),
        0.0 + ((0.0 + matrix[2] * x) + matrix[3] * y),
    )
}

/// `ndarray.sum` along the last axis: the reduction starts from 0.
#[inline]
pub fn sum_from_zero(values: &[f64]) -> f64 {
    0.0 + sum_pairwise(values)
}

/// numpy's pairwise sum of `values` (`@TYPE@_pairwise_sum`).
pub fn sum_pairwise(values: &[f64]) -> f64 {
    let n_values = values.len();
    if n_values < N_LANES {
        return sum_in_order(values);
    }
    if n_values <= PAIRWISE_BLOCK {
        return sum_in_lanes(values);
    }
    let mut half_length = n_values / 2;
    half_length -= half_length % N_LANES;
    sum_pairwise(&values[..half_length]) + sum_pairwise(&values[half_length..])
}

/// The plain sum, from -0, as numpy starts it.
fn sum_in_order(values: &[f64]) -> f64 {
    let mut total = -0.0;
    for &value in values {
        total += value;
    }
    total
}

/// Eight running sums over the blocks of eight values, added as a tree,
/// then the values after the last whole block, in order.
fn sum_in_lanes(values: &[f64]) -> f64 {
    let n_in_blocks = values.len() - values.len() % N_LANES;
    let mut lane_sums = [0.0; N_LANES];
    lane_sums.copy_from_slice(&values[..N_LANES]);
    for block in values[N_LANES..n_in_blocks].chunks_exact(N_LANES) {
        for lane in 0..N_LANES {
            lane_sums[lane] += block[lane];
        }
    }
    let mut total = ((lane_sums[0] + lane_sums[1]) + (lane_sums[2] + lane_sums[3]))
        + ((lane_sums[4] + lane_sums[5]) + (lane_sums[6] + lane_sums[7]));
    for &value in &values[n_in_blocks..] {
        total += value;
    }
    total
}
