//! Kernels of the E0 ground truth. Python loads this library with ctypes
//! (`implementation/alignment/kernels.py`).
//!
//! `gt_search` is `search` in `implementation/alignment/alignment.py`, whole.
//! `gt_count` is its match rule, `_count`, for many hypotheses at once; the
//! tests use it to check the rule on its own.
//!
//! The arithmetic is the arithmetic of the numpy code, in the same order, so
//! that the results are equal bit for bit:
//! - `cos`, `sin`, `atan2` and `hypot` come from the C library, as in numpy;
//!   `radians(x)` is `x * (pi / 180)` and `degrees(x)` is `x * (180 / pi)`;
//! - `wrap(x) = remainder(x + 180, 360) - 180`, with `remainder` as numpy
//!   defines it;
//! - a point moves as numpy's `einsum` moves it, `(0 + r[0] x) + r[1] y`,
//!   then the translation is added;
//! - a sum over the minutiae of one set is numpy's pairwise sum, from 0
//!   (`pairwise`); the two means of a refinement are plain sums, from 0;
//! - in a count, a row keeps the smallest distance, then the lowest j; a
//!   column keeps the smallest distance, then the lowest i; a pair matches
//!   when both agree.
//!
//! A grid over the second set, with cells a little larger than `tol_p`,
//! gives every pair within `tol_p`. The exact test runs on those pairs only.

use std::collections::HashSet;
use std::slice;

const RADIANS: f64 = std::f64::consts::PI / 180.0;
const DEGREES: f64 = 180.0 / std::f64::consts::PI;

/// numpy's remainder: `fmod`, then the sign of the divisor.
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

fn wrap(x: f64) -> f64 {
    remainder(x + 180.0, 360.0) - 180.0
}

// One call each, never merged into a `sincos` call, which is a different
// function of the C library.
#[inline(never)]
fn cos(x: f64) -> f64 {
    x.cos()
}

#[inline(never)]
fn sin(x: f64) -> f64 {
    x.sin()
}

/// `rigid.rots`: the rows of [[c, -s], [s, c]].
fn rot(phi: f64) -> [f64; 4] {
    let r = phi * RADIANS;
    let (c, s) = (cos(r), sin(r));
    [c, -s, s, c]
}

/// `r` applied to (x, y), as `einsum` sums it, before the translation.
fn turn(r: &[f64; 4], x: f64, y: f64) -> (f64, f64) {
    (0.0 + ((0.0 + r[0] * x) + r[1] * y), 0.0 + ((0.0 + r[2] * x) + r[3] * y))
}

/// numpy's pairwise sum of `a` (`@TYPE@_pairwise_sum`).
fn pairwise(a: &[f64]) -> f64 {
    let n = a.len();
    if n < 8 {
        let mut res = -0.0;
        for &x in a {
            res += x;
        }
        res
    } else if n <= 128 {
        let mut r = [a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7]];
        let mut i = 8;
        while i < n - (n % 8) {
            for k in 0..8 {
                r[k] += a[i + k];
            }
            i += 8;
        }
        let mut res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        while i < n {
            res += a[i];
            i += 1;
        }
        res
    } else {
        let mut n2 = n / 2;
        n2 -= n2 % 8;
        pairwise(&a[..n2]) + pairwise(&a[n2..])
    }
}

/// `ndarray.sum` along the last axis: the reduction starts from 0.
fn sum(a: &[f64]) -> f64 {
    0.0 + pairwise(a)
}

/// The two sets of one search.
struct Sets<'a> {
    n1: usize,
    ap: &'a [f64],
    at: &'a [f64],
    bp: &'a [f64],
    bt: &'a [f64],
}

/// The cells of the second set, and for each cell, with a border of one
/// cell, the indices in the 3 x 3 cells around it.
struct Grid {
    x0: f64,
    y0: f64,
    cell: f64,
    cols: i64,
    rows: i64,
    start: Vec<usize>,
    index: Vec<u32>,
}

impl Grid {
    fn new(bp: &[f64], n2: usize, tol_p: f64) -> Grid {
        let cell = tol_p * (1.0 + 1e-9) + 1e-9;
        let (mut x0, mut y0) = (f64::INFINITY, f64::INFINITY);
        let (mut x1, mut y1) = (f64::NEG_INFINITY, f64::NEG_INFINITY);
        for j in 0..n2 {
            x0 = x0.min(bp[2 * j]);
            y0 = y0.min(bp[2 * j + 1]);
            x1 = x1.max(bp[2 * j]);
            y1 = y1.max(bp[2 * j + 1]);
        }
        let cols = ((x1 - x0) / cell).floor() as i64 + 1;
        let rows = ((y1 - y0) / cell).floor() as i64 + 1;
        let mut cells = vec![Vec::new(); (cols * rows) as usize];
        for j in 0..n2 {
            let c = ((bp[2 * j] - x0) / cell).floor() as i64;
            let r = ((bp[2 * j + 1] - y0) / cell).floor() as i64;
            cells[(r * cols + c) as usize].push(j as u32);
        }
        let mut start = Vec::with_capacity(((cols + 2) * (rows + 2) + 1) as usize);
        let mut index = Vec::new();
        for r in -1..=rows {
            for c in -1..=cols {
                start.push(index.len());
                for rr in (r - 1)..=(r + 1) {
                    if rr < 0 || rr >= rows {
                        continue;
                    }
                    for cc in (c - 1)..=(c + 1) {
                        if cc < 0 || cc >= cols {
                            continue;
                        }
                        index.extend_from_slice(&cells[(rr * cols + cc) as usize]);
                    }
                }
            }
        }
        start.push(index.len());
        Grid { x0, y0, cell, cols, rows, start, index }
    }

    /// The indices of the second set in the 3 x 3 cells around (x, y).
    fn near(&self, x: f64, y: f64) -> &[u32] {
        let c = ((x - self.x0) / self.cell).floor();
        let r = ((y - self.y0) / self.cell).floor();
        if !(c >= -1.0 && c <= self.cols as f64 && r >= -1.0 && r <= self.rows as f64) {
            return &[];
        }
        let k = ((r as i64 + 1) * (self.cols + 2) + (c as i64 + 1)) as usize;
        &self.index[self.start[k]..self.start[k + 1]]
    }
}

/// The scratch arrays of one count.
struct Work {
    row_d: Vec<f64>,
    row_j: Vec<usize>,
    col_d: Vec<f64>,
    col_i: Vec<usize>,
}

impl Work {
    fn new(n1: usize, n2: usize) -> Work {
        Work {
            row_d: vec![f64::INFINITY; n1],
            row_j: vec![usize::MAX; n1],
            col_d: vec![f64::INFINITY; n2],
            col_i: vec![usize::MAX; n2],
        }
    }
}

/// The match set of one hypothesis: `ja` (-1 for no match) and `d` (0 for
/// no match), as `_count` gives them.
#[allow(clippy::too_many_arguments)]
fn count(
    s: &Sets,
    g: &Grid,
    w: &mut Work,
    phi: f64,
    r: &[f64; 4],
    tx: f64,
    ty: f64,
    tol_p: f64,
    tol_d: f64,
    ja: &mut [i32],
    d: &mut [f64],
) {
    w.row_d.fill(f64::INFINITY);
    w.row_j.fill(usize::MAX);
    w.col_d.fill(f64::INFINITY);
    w.col_i.fill(usize::MAX);
    for i in 0..s.n1 {
        let (mx, my) = turn(r, s.ap[2 * i], s.ap[2 * i + 1]);
        let (px, py) = (mx + tx, my + ty);
        for &j in g.near(px, py) {
            let j = j as usize;
            let dist = (px - s.bp[2 * j]).hypot(py - s.bp[2 * j + 1]);
            if !(dist <= tol_p) {
                continue;
            }
            if !(wrap((s.bt[j] - s.at[i]) - phi).abs() <= tol_d) {
                continue;
            }
            if dist < w.row_d[i] || (dist == w.row_d[i] && j < w.row_j[i]) {
                w.row_d[i] = dist;
                w.row_j[i] = j;
            }
            if dist < w.col_d[j] || (dist == w.col_d[j] && i < w.col_i[j]) {
                w.col_d[j] = dist;
                w.col_i[j] = i;
            }
        }
    }
    for i in 0..s.n1 {
        let j = w.row_j[i];
        if j != usize::MAX && w.col_i[j] == i {
            ja[i] = j as i32;
            d[i] = w.row_d[i];
        } else {
            ja[i] = -1;
            d[i] = 0.0;
        }
    }
}

/// `_refine` for one hypothesis: one least-squares fit on its matches, or
/// the hypothesis as it is when it has fewer than two.
fn refine(s: &Sets, ja: &[i32], phi: f64, tx: f64, ty: f64, buf: &mut [Vec<f64>; 2]) -> (f64, f64, f64) {
    let n = ja.iter().filter(|&&j| j >= 0).count();
    if n < 2 {
        return (phi, tx, ty);
    }
    let nn = n as f64;
    let q = |i: usize| -> (f64, f64) {
        let j = if ja[i] >= 0 { ja[i] as usize } else { 0 };
        (s.bp[2 * j], s.bp[2 * j + 1])
    };
    let (mut mpx, mut mpy, mut mqx, mut mqy) = (0.0, 0.0, 0.0, 0.0);
    for i in 0..s.n1 {
        let w = if ja[i] >= 0 { 1.0 } else { 0.0 };
        let (qx, qy) = q(i);
        mpx += w * s.ap[2 * i];
        mpy += w * s.ap[2 * i + 1];
        mqx += w * qx;
        mqy += w * qy;
    }
    let (mpx, mpy, mqx, mqy) = (mpx / nn, mpy / nn, mqx / nn, mqy / nn);
    let [sins, coss] = buf;
    sins.clear();
    coss.clear();
    for i in 0..s.n1 {
        let w = if ja[i] >= 0 { 1.0 } else { 0.0 };
        let (qx, qy) = q(i);
        let (ax, ay) = (s.ap[2 * i] - mpx, s.ap[2 * i + 1] - mpy);
        let (bx, by) = (qx - mqx, qy - mqy);
        sins.push(w * (ax * by - ay * bx));
        coss.push(w * (ax * bx + ay * by));
    }
    let phi1 = sum(sins).atan2(sum(coss)) * DEGREES;
    let r = rot(phi1);
    let (ux, uy) = turn(&r, mpx, mpy);
    (phi1, mqx - ux, mqy - uy)
}

/// `_stats` for one hypothesis: the match count and the residual RMS.
fn stats(ja: &[i32], d: &[f64], buf: &mut Vec<f64>) -> (i64, f64) {
    let n = ja.iter().filter(|&&j| j >= 0).count();
    buf.clear();
    buf.extend(d.iter().map(|&x| x * x));
    let rms = (sum(buf) / (n.max(1) as f64)).sqrt();
    (n as i64, if n > 0 { rms } else { f64::INFINITY })
}

/// The match sets of `h` hypotheses (`alignment._count`).
///
/// Inputs, C order: `phi` (h), `rot` (h, 2, 2) and `t` (h, 2) the
/// hypotheses, `ap` (n1, 2) and `at` (n1) the first set, `bp` (n2, 2) and
/// `bt` (n2) the second set.
/// Outputs: `ja` (h, n1) and `best` (h, n1). Returns 0.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn gt_count(
    h: usize,
    n1: usize,
    n2: usize,
    phi: *const f64,
    rot: *const f64,
    t: *const f64,
    ap: *const f64,
    at: *const f64,
    bp: *const f64,
    bt: *const f64,
    tol_p: f64,
    tol_d: f64,
    ja: *mut i64,
    best: *mut f64,
) -> i32 {
    let ja = slice::from_raw_parts_mut(ja, h * n1);
    let best = slice::from_raw_parts_mut(best, h * n1);
    ja.fill(-1);
    best.fill(0.0);
    if h == 0 || n1 == 0 || n2 == 0 {
        return 0;
    }
    let s = Sets {
        n1,
        ap: slice::from_raw_parts(ap, n1 * 2),
        at: slice::from_raw_parts(at, n1),
        bp: slice::from_raw_parts(bp, n2 * 2),
        bt: slice::from_raw_parts(bt, n2),
    };
    let phi = slice::from_raw_parts(phi, h);
    let rot = slice::from_raw_parts(rot, h * 4);
    let t = slice::from_raw_parts(t, h * 2);
    let g = Grid::new(s.bp, n2, tol_p);
    let mut w = Work::new(n1, n2);
    let mut row = vec![0i32; n1];
    for k in 0..h {
        let r = [rot[4 * k], rot[4 * k + 1], rot[4 * k + 2], rot[4 * k + 3]];
        let d = &mut best[k * n1..(k + 1) * n1];
        count(&s, &g, &mut w, phi[k], &r, t[2 * k], t[2 * k + 1], tol_p, tol_d, &mut row, d);
        for i in 0..n1 {
            ja[k * n1 + i] = row[i] as i64;
        }
    }
    0
}

/// `alignment.search` for one pair of sets, both not empty.
///
/// Inputs: `ap` (n1, 2), `at` (n1), `bp` (n2, 2), `bt` (n2), the tolerances,
/// and `keep`, the most candidates to return.
/// Outputs: `best` (4): the wrapped rotation, the translation and the RMS of
/// the best transform; `counts` (3): its match count, the largest exclusive
/// support against it, and the number of candidates; `best_ja` (n1); and for
/// each candidate, `cand_f` (keep, 3) its transform, `cand_i` (keep, 2) its
/// match count and exclusive support, `cand_ja` (keep, n1). Returns 0, or 1
/// when a set is empty.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn gt_search(
    n1: usize,
    n2: usize,
    ap: *const f64,
    at: *const f64,
    bp: *const f64,
    bt: *const f64,
    tol_p: f64,
    tol_d: f64,
    keep: usize,
    best: *mut f64,
    counts: *mut i64,
    best_ja: *mut i64,
    cand_f: *mut f64,
    cand_i: *mut i64,
    cand_ja: *mut i64,
) -> i32 {
    if n1 == 0 || n2 == 0 {
        return 1;
    }
    let s = Sets {
        n1,
        ap: slice::from_raw_parts(ap, n1 * 2),
        at: slice::from_raw_parts(at, n1),
        bp: slice::from_raw_parts(bp, n2 * 2),
        bt: slice::from_raw_parts(bt, n2),
    };
    let best = slice::from_raw_parts_mut(best, 4);
    let counts = slice::from_raw_parts_mut(counts, 3);
    let best_ja = slice::from_raw_parts_mut(best_ja, n1);
    let g = Grid::new(s.bp, n2, tol_p);
    let mut w = Work::new(n1, n2);
    let mut buf = [Vec::with_capacity(n1), Vec::with_capacity(n1)];
    let mut sq = Vec::with_capacity(n1);

    // every minutia pair (i, j) gives the hypothesis h = i n2 + j; each is
    // counted, refined once when it has two matches or more, and counted again
    let hs = n1 * n2;
    let mut phis = vec![0.0; hs];
    let mut ts = vec![0.0; 2 * hs];
    let mut jas = vec![-1i32; hs * n1];
    let mut ds = vec![0.0; hs * n1];
    let mut ns = vec![0i64; hs];
    let mut rmss = vec![0.0; hs];
    for h in 0..hs {
        let (i, j) = (h / n2, h % n2);
        let phi = wrap(s.bt[j] - s.at[i]);
        let r = rot(phi);
        let (ux, uy) = turn(&r, s.ap[2 * i], s.ap[2 * i + 1]);
        let (tx, ty) = (s.bp[2 * j] - ux, s.bp[2 * j + 1] - uy);
        let (ja, d) = (&mut jas[h * n1..(h + 1) * n1], &mut ds[h * n1..(h + 1) * n1]);
        count(&s, &g, &mut w, phi, &r, tx, ty, tol_p, tol_d, ja, d);
        let (phi, tx, ty) = if ja.iter().filter(|&&j| j >= 0).count() >= 2 {
            let (phi1, tx1, ty1) = refine(&s, ja, phi, tx, ty, &mut buf);
            count(&s, &g, &mut w, phi1, &rot(phi1), tx1, ty1, tol_p, tol_d, ja, d);
            (phi1, tx1, ty1)
        } else {
            (phi, tx, ty)
        };
        phis[h] = phi;
        ts[2 * h] = tx;
        ts[2 * h + 1] = ty;
        let (n, rms) = stats(ja, d, &mut sq);
        ns[h] = n;
        rmss[h] = rms;
    }

    // the order: more matches, then the smaller RMS, then the lower i, then
    // the lower j, which is the lower h
    let before = |a: usize, b: usize| -> bool {
        if ns[a] != ns[b] {
            return ns[a] > ns[b];
        }
        if rmss[a] != rmss[b] {
            return rmss[a] < rmss[b];
        }
        a < b
    };
    let mut b = 0;
    for h in 1..hs {
        if before(h, b) {
            b = h;
        }
    }

    // the best one, refined until its match set is stable, at most 3 passes
    let (mut phi, mut tx, mut ty) = (phis[b], ts[2 * b], ts[2 * b + 1]);
    let mut ja = jas[b * n1..(b + 1) * n1].to_vec();
    let mut d = vec![0.0; n1];
    let mut ja_scratch = vec![0i32; n1];
    count(&s, &g, &mut w, phi, &rot(phi), tx, ty, tol_p, tol_d, &mut ja_scratch, &mut d);
    let mut ja2 = vec![0i32; n1];
    let mut d2 = vec![0.0; n1];
    for _ in 0..3 {
        let (phi2, tx2, ty2) = refine(&s, &ja, phi, tx, ty, &mut buf);
        count(&s, &g, &mut w, phi2, &rot(phi2), tx2, ty2, tol_p, tol_d, &mut ja2, &mut d2);
        let stable = ja2 == ja;
        phi = phi2;
        tx = tx2;
        ty = ty2;
        std::mem::swap(&mut ja, &mut ja2);
        std::mem::swap(&mut d, &mut d2);
        if stable {
            break;
        }
    }
    let (n, rms) = stats(&ja, &d, &mut sq);

    // the exclusive support of every hypothesis against the best one
    let mut excl = vec![0i64; hs];
    for h in 0..hs {
        let row = &jas[h * n1..(h + 1) * n1];
        let same = row.iter().zip(ja.iter()).filter(|(&x, &y)| x >= 0 && x == y).count();
        excl[h] = ns[h] - same as i64;
    }
    best[0] = wrap(phi);
    best[1] = tx;
    best[2] = ty;
    best[3] = rms;
    counts[0] = n;
    counts[1] = *excl.iter().max().unwrap();
    counts[2] = 0;
    for i in 0..n1 {
        best_ja[i] = ja[i] as i64;
    }
    if keep == 0 {
        return 0;
    }

    // the candidates: distinct match sets, the largest exclusive support
    // first, then the order above
    let cand_f = slice::from_raw_parts_mut(cand_f, keep * 3);
    let cand_i = slice::from_raw_parts_mut(cand_i, keep * 2);
    let cand_ja = slice::from_raw_parts_mut(cand_ja, keep * n1);
    let mut order: Vec<usize> = (0..hs).collect();
    order.sort_unstable_by(|&a, &b| {
        if before(a, b) {
            std::cmp::Ordering::Less
        } else if a == b {
            std::cmp::Ordering::Equal
        } else {
            std::cmp::Ordering::Greater
        }
    });
    let mut rank = vec![0usize; hs];
    for (k, &h) in order.iter().enumerate() {
        rank[h] = k;
    }
    let mut by_support: Vec<usize> = (0..hs).collect();
    by_support.sort_unstable_by_key(|&h| (-excl[h], rank[h]));
    let mut seen: HashSet<&[i32]> = HashSet::new();
    let mut m = 0;
    for &h in by_support.iter() {
        let row = &jas[h * n1..(h + 1) * n1];
        if !seen.insert(row) {
            continue;
        }
        cand_f[3 * m] = wrap(phis[h]);
        cand_f[3 * m + 1] = ts[2 * h];
        cand_f[3 * m + 2] = ts[2 * h + 1];
        cand_i[2 * m] = ns[h];
        cand_i[2 * m + 1] = excl[h];
        for i in 0..n1 {
            cand_ja[m * n1 + i] = row[i] as i64;
        }
        m += 1;
        if m == keep {
            break;
        }
    }
    counts[2] = m as i64;
    0
}
