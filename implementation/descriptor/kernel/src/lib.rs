//! The descriptor of `docs/descriptor.md`. Python loads this library with
//! ctypes (`implementation/descriptor/descriptor.py`).
//!
//! The steps are those of the definition in `docs/descriptor.md`. The
//! arithmetic:
//! - the centre is the plain sum of the positions, from 0, in index order,
//!   divided by n; or the centre that the caller gives;
//! - `hypot` and `atan2` come from the C library;
//! - `x mod 2 pi` is numpy's remainder: `fmod`, then the sign of the divisor;
//! - degrees become radians as `x * (pi / 180)`;
//! - an angle that does not exist is NaN; no comparison with NaN holds;
//! - the matching sorts the compatible neighbour pairs by (score, k, l) and
//!   takes each pair whose row and column are still free.
//!
//! Region codes: 0 square, 1 disk. Angle codes: 0 from the x-axis, 1 around
//! the centre, 2 from the minutia direction.
//!
//! Return codes: 0 done; 1 an unknown region or angle; 2 a tolerance or a
//! square side that is not positive; 3 an anchor outside its region.

use std::f64::consts::PI;
use std::slice;

const TWO_PI: f64 = 2.0 * PI;
const RADIANS: f64 = PI / 180.0;

const SQUARE: i32 = 0;
const DISK: i32 = 1;
const FROM_X_AXIS: i32 = 0;
const AROUND_CENTRE: i32 = 1;
const FROM_MINUTIA_DIRECTION: i32 = 2;

/// numpy's remainder: `fmod`, then the sign of the divisor. NaN stays NaN.
fn remainder(a: f64, b: f64) -> f64 {
    let m = a % b;
    if m != 0.0 {
        if (b < 0.0) != (m < 0.0) {
            m + b
        } else {
            m
        }
    } else {
        0.0_f64.copysign(b)
    }
}

/// Steps 1 to 4 for one impression. `index` holds the full-list index of
/// each region minutia, in index order; the matrices are m x m, row-major.
struct Descriptor {
    index: Vec<usize>,
    distances: Vec<f64>,
    angles: Vec<f64>,
    centre: [f64; 2],
    undefined_angles: usize,
}

fn describe(p: &[f64], t: &[f64], region: i32, angle: i32, side: f64,
            centre: Option<[f64; 2]>) -> Descriptor {
    let n = t.len();
    let centre = centre.unwrap_or_else(|| {
        let (mut sx, mut sy) = (0.0_f64, 0.0_f64);
        for k in 0..n {
            sx += p[2 * k];
            sy += p[2 * k + 1];
        }
        [sx / n as f64, sy / n as f64]
    });
    let half = side / 2.0;
    let radius = side / PI.sqrt();
    let index: Vec<usize> = (0..n)
        .filter(|&k| {
            let dx = p[2 * k] - centre[0];
            let dy = p[2 * k + 1] - centre[1];
            if region == SQUARE {
                dx.abs() <= half && dy.abs() <= half
            } else {
                dx.hypot(dy) <= radius
            }
        })
        .collect();
    let m = index.len();
    // the polar angle of each region minutia about the centre (around_centre)
    let polar: Vec<f64> = index
        .iter()
        .map(|&k| {
            let dx = p[2 * k] - centre[0];
            let dy = p[2 * k + 1] - centre[1];
            if dx == 0.0 && dy == 0.0 { f64::NAN } else { dy.atan2(dx) }
        })
        .collect();
    let mut distances = vec![0.0_f64; m * m];
    let mut angles = vec![f64::NAN; m * m];
    let mut undefined_angles = 0;
    for i in 0..m {
        for j in 0..m {
            if i == j {
                continue;
            }
            let (ki, kj) = (index[i], index[j]);
            let dx = p[2 * kj] - p[2 * ki];
            let dy = p[2 * kj + 1] - p[2 * ki + 1];
            distances[i * m + j] = dx.hypot(dy);
            let coincident = dx == 0.0 && dy == 0.0;
            let a = match angle {
                FROM_X_AXIS => {
                    if coincident { f64::NAN } else { remainder(dy.atan2(dx), TWO_PI) }
                }
                AROUND_CENTRE => remainder(polar[i] - polar[j], TWO_PI),
                _ => {
                    if coincident {
                        f64::NAN
                    } else {
                        remainder(dy.atan2(dx) - t[ki] * RADIANS, TWO_PI)
                    }
                }
            };
            if a.is_nan() {
                undefined_angles += 1;
            }
            angles[i * m + j] = a;
        }
    }
    Descriptor { index, distances, angles, centre, undefined_angles }
}

/// Steps 5 and 6 for the anchor pair (i, j), region indices: every
/// compatible neighbour pair (score, k, l), sorted by score, then k, then l.
fn compatible(a: &Descriptor, b: &Descriptor, i: usize, j: usize, tol_d: f64,
              tol_a: f64, pairs: &mut Vec<(f64, usize, usize)>) {
    pairs.clear();
    let (ma, mb) = (a.index.len(), b.index.len());
    for k in 0..ma {
        if k == i {
            continue;
        }
        let dk = a.distances[i * ma + k];
        let ak = a.angles[i * ma + k];
        for l in 0..mb {
            if l == j {
                continue;
            }
            let dd = (dk - b.distances[j * mb + l]).abs();
            if !(dd <= tol_d) {
                continue;
            }
            let delta = (ak - b.angles[j * mb + l]).abs();
            let da = delta.min(TWO_PI - delta);
            if !(da <= tol_a) {
                continue;
            }
            pairs.push((0.5 * (dd / tol_d + da / tol_a), k, l));
        }
    }
    pairs.sort_by(|x, y| {
        x.0.partial_cmp(&y.0).unwrap().then(x.1.cmp(&y.1)).then(x.2.cmp(&y.2))
    });
}

/// Step 7: the greedy matching of sorted pairs. Returns the number of pairs
/// taken and the sum of their scores; `taken` receives them in order.
fn greedy(pairs: &[(f64, usize, usize)], ma: usize, mb: usize, free_a: &mut Vec<bool>,
          free_b: &mut Vec<bool>, mut taken: Option<&mut Vec<(usize, usize, f64)>>)
          -> (usize, f64) {
    free_a.clear();
    free_a.resize(ma, true);
    free_b.clear();
    free_b.resize(mb, true);
    let (mut n, mut sum) = (0_usize, 0.0_f64);
    for &(s, k, l) in pairs {
        if free_a[k] && free_b[l] {
            free_a[k] = false;
            free_b[l] = false;
            n += 1;
            sum += s;
            if let Some(t) = taken.as_deref_mut() {
                t.push((k, l, s));
            }
        }
    }
    (n, sum)
}

unsafe fn points<'a>(n: usize, p: *const f64, t: *const f64) -> (&'a [f64], &'a [f64]) {
    if n == 0 {
        (&[], &[])
    } else {
        (slice::from_raw_parts(p, 2 * n), slice::from_raw_parts(t, n))
    }
}

unsafe fn given(c: *const f64) -> Option<[f64; 2]> {
    if c.is_null() { None } else { Some([*c, *c.add(1)]) }
}

fn check(region: i32, angle: i32, side: f64, tol_d: f64, tol_a_deg: f64) -> i32 {
    if !(region == SQUARE || region == DISK)
        || !(angle == FROM_X_AXIS || angle == AROUND_CENTRE || angle == FROM_MINUTIA_DIRECTION) {
        return 1;
    }
    if !(side > 0.0 && tol_d > 0.0 && tol_a_deg > 0.0) {
        return 2;
    }
    0
}

/// Steps 1 to 4 for one impression. `index` has room for n entries, the two
/// matrices for n x n; m x m of them are written. `centre` may be null.
/// `out_centre` receives the centre, `counts` [m, undefined angles].
#[no_mangle]
pub unsafe extern "C" fn dsc_describe(n: usize, p: *const f64, t: *const f64, region: i32,
                                      angle: i32, side: f64, centre: *const f64,
                                      index: *mut i64, distances: *mut f64,
                                      angles: *mut f64, out_centre: *mut f64,
                                      counts: *mut i64) -> i32 {
    let rc = check(region, angle, side, 1.0, 1.0);
    if rc != 0 {
        return rc;
    }
    let (p, t) = points(n, p, t);
    let d = describe(p, t, region, angle, side, given(centre));
    let m = d.index.len();
    for (q, &k) in d.index.iter().enumerate() {
        *index.add(q) = k as i64;
    }
    for q in 0..m * m {
        *distances.add(q) = d.distances[q];
        *angles.add(q) = d.angles[q];
    }
    *out_centre = d.centre[0];
    *out_centre.add(1) = d.centre[1];
    *counts = m as i64;
    *counts.add(1) = d.undefined_angles as i64;
    0
}

/// Steps 1 to 9 for impressions a and b. The five outputs per anchor pair
/// have room for na x nb entries. `counts` receives [m_a, m_b, undefined
/// angles of a, of b, anchor pairs]; anchor pairs is 0 when a region holds
/// fewer than 2 minutiae. `centres` receives [a x, a y, b x, b y].
#[no_mangle]
pub unsafe extern "C" fn dsc_compare(na: usize, pa: *const f64, ta: *const f64, nb: usize,
                                     pb: *const f64, tb: *const f64, region: i32, angle: i32,
                                     side: f64, tol_d: f64, tol_a_deg: f64,
                                     centre_a: *const f64, centre_b: *const f64,
                                     counts: *mut i64, centres: *mut f64,
                                     anchor_a: *mut i64, anchor_b: *mut i64,
                                     matched: *mut i64, score_sum: *mut f64,
                                     match_ratio: *mut f64) -> i32 {
    let rc = check(region, angle, side, tol_d, tol_a_deg);
    if rc != 0 {
        return rc;
    }
    let tol_a = tol_a_deg * RADIANS;
    let (pa, ta) = points(na, pa, ta);
    let (pb, tb) = points(nb, pb, tb);
    let a = describe(pa, ta, region, angle, side, given(centre_a));
    let b = describe(pb, tb, region, angle, side, given(centre_b));
    let (ma, mb) = (a.index.len(), b.index.len());
    *centres = a.centre[0];
    *centres.add(1) = a.centre[1];
    *centres.add(2) = b.centre[0];
    *centres.add(3) = b.centre[1];
    *counts = ma as i64;
    *counts.add(1) = mb as i64;
    *counts.add(2) = a.undefined_angles as i64;
    *counts.add(3) = b.undefined_angles as i64;
    *counts.add(4) = 0;
    if ma < 2 || mb < 2 {
        return 0;
    }
    let denominator = (ma.min(mb) - 1) as f64;
    let mut rows: Vec<(f64, f64, usize, usize, usize)> = Vec::with_capacity(ma * mb);
    let mut pairs = Vec::new();
    let (mut free_a, mut free_b) = (Vec::new(), Vec::new());
    for i in 0..ma {
        for j in 0..mb {
            compatible(&a, &b, i, j, tol_d, tol_a, &mut pairs);
            let (n, sum) = greedy(&pairs, ma, mb, &mut free_a, &mut free_b, None);
            rows.push((n as f64 / denominator, sum, a.index[i], b.index[j], n));
        }
    }
    rows.sort_by(|x, y| {
        y.0.partial_cmp(&x.0).unwrap()
            .then(x.1.partial_cmp(&y.1).unwrap())
            .then(x.2.cmp(&y.2))
            .then(x.3.cmp(&y.3))
    });
    for (q, r) in rows.iter().enumerate() {
        *match_ratio.add(q) = r.0;
        *score_sum.add(q) = r.1;
        *anchor_a.add(q) = r.2 as i64;
        *anchor_b.add(q) = r.3 as i64;
        *matched.add(q) = r.4 as i64;
    }
    *counts.add(4) = rows.len() as i64;
    0
}

/// The matching of one anchor pair, given by full-list indices: the
/// neighbour pairs in the order the matching takes them, as full-list
/// indices, with their scores. The outputs have room for min(na, nb)
/// entries; `count` receives their number.
#[no_mangle]
pub unsafe extern "C" fn dsc_match(na: usize, pa: *const f64, ta: *const f64, nb: usize,
                                   pb: *const f64, tb: *const f64, region: i32, angle: i32,
                                   side: f64, tol_d: f64, tol_a_deg: f64,
                                   centre_a: *const f64, centre_b: *const f64,
                                   anchor_a: usize, anchor_b: usize, count: *mut i64,
                                   neighbour_a: *mut i64, neighbour_b: *mut i64,
                                   score: *mut f64) -> i32 {
    let rc = check(region, angle, side, tol_d, tol_a_deg);
    if rc != 0 {
        return rc;
    }
    let tol_a = tol_a_deg * RADIANS;
    let (pa, ta) = points(na, pa, ta);
    let (pb, tb) = points(nb, pb, tb);
    let a = describe(pa, ta, region, angle, side, given(centre_a));
    let b = describe(pb, tb, region, angle, side, given(centre_b));
    let i = match a.index.iter().position(|&k| k == anchor_a) {
        Some(i) => i,
        None => return 3,
    };
    let j = match b.index.iter().position(|&k| k == anchor_b) {
        Some(j) => j,
        None => return 3,
    };
    let mut pairs = Vec::new();
    compatible(&a, &b, i, j, tol_d, tol_a, &mut pairs);
    let mut taken = Vec::new();
    let (mut free_a, mut free_b) = (Vec::new(), Vec::new());
    greedy(&pairs, a.index.len(), b.index.len(), &mut free_a, &mut free_b, Some(&mut taken));
    for (q, &(k, l, s)) in taken.iter().enumerate() {
        *neighbour_a.add(q) = a.index[k] as i64;
        *neighbour_b.add(q) = b.index[l] as i64;
        *score.add(q) = s;
    }
    *count = taken.len() as i64;
    0
}
