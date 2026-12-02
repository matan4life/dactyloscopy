//! The search of E0 restricted to a list of candidate minutia pairs: E4 of
//! `experiments/E2E3-DB1A.toml`. Python loads this library with ctypes
//! (`implementation/alignment/prefilter.py`).
//!
//! The helpers up to `stats` are those of
//! `implementation/alignment/kernel/src/lib.rs`, copied without
//! change, so that each hypothesis has the arithmetic of the E0 search bit
//! for bit. This crate is apart from the E0 kernel, so that the hashes in
//! the E0 records stay as they are.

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

/// `alignment.search` restricted to the candidates (ci[k], cj[k]).
///
/// Each candidate gives one hypothesis: counted, refined once when it has
/// two matches or more, and counted again. The best one in the E0 order
/// (more matches, then the smaller RMS, then the lower i, then the lower j)
/// is refined until its match set is stable, at most 3 passes.
///
/// Inputs: `ap` (n1, 2), `at` (n1), `bp` (n2, 2), `bt` (n2), the tolerances,
/// and `m` candidates `ci` (m) and `cj` (m), indices into the two sets.
/// Outputs: `best` (4): the wrapped rotation, the translation and the RMS of
/// the best transform; `counts` (2): its match count and the position of
/// its candidate; `best_ja` (n1). Returns 0; 1 when a set or the list is
/// empty; 2 when an index is out of range.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn pf_search(
    n1: usize,
    n2: usize,
    ap: *const f64,
    at: *const f64,
    bp: *const f64,
    bt: *const f64,
    tol_p: f64,
    tol_d: f64,
    m: usize,
    ci: *const i64,
    cj: *const i64,
    best: *mut f64,
    counts: *mut i64,
    best_ja: *mut i64,
) -> i32 {
    if n1 == 0 || n2 == 0 || m == 0 {
        return 1;
    }
    let ci = slice::from_raw_parts(ci, m);
    let cj = slice::from_raw_parts(cj, m);
    for k in 0..m {
        if ci[k] < 0 || ci[k] as usize >= n1 || cj[k] < 0 || cj[k] as usize >= n2 {
            return 2;
        }
    }
    let s = Sets {
        n1,
        ap: slice::from_raw_parts(ap, n1 * 2),
        at: slice::from_raw_parts(at, n1),
        bp: slice::from_raw_parts(bp, n2 * 2),
        bt: slice::from_raw_parts(bt, n2),
    };
    let best = slice::from_raw_parts_mut(best, 4);
    let counts = slice::from_raw_parts_mut(counts, 2);
    let best_ja = slice::from_raw_parts_mut(best_ja, n1);
    let g = Grid::new(s.bp, n2, tol_p);
    let mut w = Work::new(n1, n2);
    let mut buf = [Vec::with_capacity(n1), Vec::with_capacity(n1)];
    let mut sq = Vec::with_capacity(n1);

    // each candidate, as gt_search treats the hypothesis h = i n2 + j; the
    // best one so far is kept
    let mut ja = vec![-1i32; n1];
    let mut d = vec![0.0; n1];
    let mut b_ja = vec![-1i32; n1];
    let (mut b_n, mut b_rms, mut b_h, mut b_k) = (-1i64, f64::INFINITY, usize::MAX, 0usize);
    let (mut b_phi, mut b_tx, mut b_ty) = (0.0, 0.0, 0.0);
    for k in 0..m {
        let (i, j) = (ci[k] as usize, cj[k] as usize);
        let h = i * n2 + j;
        let phi = wrap(s.bt[j] - s.at[i]);
        let r = rot(phi);
        let (ux, uy) = turn(&r, s.ap[2 * i], s.ap[2 * i + 1]);
        let (tx, ty) = (s.bp[2 * j] - ux, s.bp[2 * j + 1] - uy);
        count(&s, &g, &mut w, phi, &r, tx, ty, tol_p, tol_d, &mut ja, &mut d);
        let (phi, tx, ty) = if ja.iter().filter(|&&j| j >= 0).count() >= 2 {
            let (phi1, tx1, ty1) = refine(&s, &ja, phi, tx, ty, &mut buf);
            count(&s, &g, &mut w, phi1, &rot(phi1), tx1, ty1, tol_p, tol_d, &mut ja, &mut d);
            (phi1, tx1, ty1)
        } else {
            (phi, tx, ty)
        };
        let (n, rms) = stats(&ja, &d, &mut sq);
        let first = b_h == usize::MAX;
        let before = n > b_n || (n == b_n && (rms < b_rms || (rms == b_rms && h < b_h)));
        if first || before {
            b_n = n;
            b_rms = rms;
            b_h = h;
            b_k = k;
            b_phi = phi;
            b_tx = tx;
            b_ty = ty;
            b_ja.copy_from_slice(&ja);
        }
    }

    // the best one, refined until its match set is stable, at most 3 passes
    let (mut phi, mut tx, mut ty) = (b_phi, b_tx, b_ty);
    let mut ja = b_ja;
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
    best[0] = wrap(phi);
    best[1] = tx;
    best[2] = ty;
    best[3] = rms;
    counts[0] = n;
    counts[1] = b_k as i64;
    for i in 0..n1 {
        best_ja[i] = ja[i] as i64;
    }
    0
}
