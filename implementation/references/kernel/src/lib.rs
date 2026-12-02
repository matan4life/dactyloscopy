//! The kernels of the two reference methods of `docs/references.md`:
//! Jiang-Yau local structures and Hough registration, with the E4
//! verification of given hypotheses. Python loads this library with ctypes
//! (`implementation/references/references.py`), whose numpy code is the
//! reference that `make reference-backends` compares bit for bit.
//!
//! The helpers up to `stats` are those of
//! `implementation/alignment/kernel_prefilter/src/lib.rs`,
//! copied without change. This crate is apart from the other kernels, so
//! that their hashes in earlier records stay as they are.

use std::collections::HashMap;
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


// ------------------------------------------------------------ Jiang-Yau

/// The two nearest minutiae of each minutia k, nearest first; a tie takes
/// the lower index. Then F_k = (d1, d2, theta1, theta2, phi1, phi2).
fn jy_features(n: usize, p: &[f64], t: &[f64]) -> Vec<[f64; 6]> {
    let mut out = Vec::with_capacity(n);
    for k in 0..n {
        let (mut d1, mut i1, mut d2, mut i2) = (f64::INFINITY, usize::MAX, f64::INFINITY, usize::MAX);
        for i in 0..n {
            if i == k {
                continue;
            }
            let d = (p[2 * i] - p[2 * k]).hypot(p[2 * i + 1] - p[2 * k + 1]);
            if d < d1 || (d == d1 && i < i1) {
                d2 = d1;
                i2 = i1;
                d1 = d;
                i1 = i;
            } else if d < d2 || (d == d2 && i < i2) {
                d2 = d;
                i2 = i;
            }
        }
        let radial = |i: usize| -> f64 {
            wrap((p[2 * i + 1] - p[2 * k + 1]).atan2(p[2 * i] - p[2 * k]) * DEGREES - t[k])
        };
        out.push([d1, d2, radial(i1), radial(i2), wrap(t[i1] - t[k]), wrap(t[i2] - t[k])]);
    }
    out
}

fn circ(x: f64, y: f64) -> f64 {
    wrap(x - y).abs()
}

/// Every pair (k, l) of the two lists, ranked by the Jiang-Yau
/// dissimilarity ascending; a tie takes the lower k, then the lower l.
///
/// Inputs: `ap` (n1, 2), `at` (n1), `bp` (n2, 2), `bt` (n2), the weights.
/// Outputs, each n1 n2 long: `order_a`, `order_b` and `delta`, in rank
/// order. Returns 0; 1 when a list has fewer than three minutiae.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_jy_rank(
    n1: usize,
    n2: usize,
    ap: *const f64,
    at: *const f64,
    bp: *const f64,
    bt: *const f64,
    w_d: f64,
    w_a: f64,
    order_a: *mut i64,
    order_b: *mut i64,
    delta: *mut f64,
) -> i32 {
    if n1 < 3 || n2 < 3 {
        return 1;
    }
    let fa = jy_features(n1, slice::from_raw_parts(ap, n1 * 2), slice::from_raw_parts(at, n1));
    let fb = jy_features(n2, slice::from_raw_parts(bp, n2 * 2), slice::from_raw_parts(bt, n2));
    let mut dl = vec![0.0; n1 * n2];
    for k in 0..n1 {
        for l in 0..n2 {
            let (x, y) = (&fa[k], &fb[l]);
            let dd = (x[0] - y[0]).abs() + (x[1] - y[1]).abs();
            let aa = (circ(x[2], y[2]) + circ(x[4], y[4])) + (circ(x[3], y[3]) + circ(x[5], y[5]));
            dl[k * n2 + l] = w_d * dd + w_a * aa;
        }
    }
    let mut idx: Vec<usize> = (0..n1 * n2).collect();
    idx.sort_by(|&u, &v| dl[u].partial_cmp(&dl[v]).unwrap().then(u.cmp(&v)));
    let order_a = slice::from_raw_parts_mut(order_a, n1 * n2);
    let order_b = slice::from_raw_parts_mut(order_b, n1 * n2);
    let delta = slice::from_raw_parts_mut(delta, n1 * n2);
    for (q, &h) in idx.iter().enumerate() {
        order_a[q] = (h / n2) as i64;
        order_b[q] = (h % n2) as i64;
        delta[q] = dl[h];
    }
    0
}

// ------------------------------------------------------------ Hough

type Bin = (i64, i64, i64);

/// The bins of the 3 x 3 x 3 neighbourhood of `key`; the rotation axis is
/// circular with `n_theta` bins.
fn around(key: &Bin, n_theta: i64) -> Vec<Bin> {
    let mut ts = vec![(key.0 - 1).rem_euclid(n_theta), key.0, (key.0 + 1).rem_euclid(n_theta)];
    ts.sort();
    ts.dedup();
    let mut out = Vec::with_capacity(27);
    for &a in &ts {
        for dx in -1..=1 {
            for dy in -1..=1 {
                out.push((a, key.1 + dx, key.2 + dy));
            }
        }
    }
    out
}

/// The votes of every pair (i, j), the bins, and the top `kmax` peaks with
/// their hypotheses, as `docs/references.md` defines them.
///
/// Inputs: `ap` (n1, 2), `at` (n1), `bp` (n2, 2), `bt` (n2), the bin sizes
/// `b_theta` (degrees) and `b_t` (pixels), `kmax`. Outputs, each kmax long:
/// `phi`, `tx`, `ty` (the hypotheses), `votes` (the neighbourhood votes);
/// `bins` (kmax, 3); `n_out` (1): the number of peaks written. Returns 0; 1
/// when a set is empty; 2 when a bin size is not positive.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_hough(
    n1: usize,
    n2: usize,
    ap: *const f64,
    at: *const f64,
    bp: *const f64,
    bt: *const f64,
    b_theta: f64,
    b_t: f64,
    kmax: usize,
    phi: *mut f64,
    tx: *mut f64,
    ty: *mut f64,
    votes: *mut i64,
    bins: *mut i64,
    n_out: *mut i64,
) -> i32 {
    let n_out = slice::from_raw_parts_mut(n_out, 1);
    n_out[0] = 0;
    if n1 == 0 || n2 == 0 {
        return 1;
    }
    if !(b_theta > 0.0 && b_t > 0.0) {
        return 2;
    }
    let ap = slice::from_raw_parts(ap, n1 * 2);
    let at = slice::from_raw_parts(at, n1);
    let bp = slice::from_raw_parts(bp, n2 * 2);
    let bt = slice::from_raw_parts(bt, n2);
    let n_theta = (360.0 / b_theta).ceil() as i64;
    let h_all = n1 * n2;
    let (mut vp, mut vx, mut vy) = (vec![0.0; h_all], vec![0.0; h_all], vec![0.0; h_all]);
    let mut cells: HashMap<Bin, Vec<usize>> = HashMap::new();
    for i in 0..n1 {
        for j in 0..n2 {
            let h = i * n2 + j;
            let p = wrap(bt[j] - at[i]);
            let r = rot(p);
            let (ux, uy) = turn(&r, ap[2 * i], ap[2 * i + 1]);
            let (x, y) = (bp[2 * j] - ux, bp[2 * j + 1] - uy);
            vp[h] = p;
            vx[h] = x;
            vy[h] = y;
            let kt = (((p + 180.0) / b_theta).floor() as i64).rem_euclid(n_theta);
            let kx = (x / b_t).floor() as i64;
            let ky = (y / b_t).floor() as i64;
            cells.entry((kt, kx, ky)).or_default().push(h);
        }
    }
    let mut peaks: Vec<(i64, Bin)> = cells
        .keys()
        .map(|key| {
            let s: usize = around(key, n_theta).iter().map(|c| cells.get(c).map_or(0, |v| v.len())).sum();
            (s as i64, *key)
        })
        .collect();
    peaks.sort_by(|a, b| b.0.cmp(&a.0).then(a.1.cmp(&b.1)));
    let m = kmax.min(peaks.len());
    let phi = slice::from_raw_parts_mut(phi, kmax);
    let tx = slice::from_raw_parts_mut(tx, kmax);
    let ty = slice::from_raw_parts_mut(ty, kmax);
    let votes = slice::from_raw_parts_mut(votes, kmax);
    let bins = slice::from_raw_parts_mut(bins, kmax * 3);
    let (mut s_sin, mut s_cos, mut s_x, mut s_y) = (Vec::new(), Vec::new(), Vec::new(), Vec::new());
    for q in 0..m {
        let (count, key) = peaks[q];
        let mut hs: Vec<usize> = Vec::new();
        for c in around(&key, n_theta) {
            if let Some(v) = cells.get(&c) {
                hs.extend_from_slice(v);
            }
        }
        hs.sort();
        s_sin.clear();
        s_cos.clear();
        s_x.clear();
        s_y.clear();
        for &h in &hs {
            let r = vp[h] * RADIANS;
            s_sin.push(sin(r));
            s_cos.push(cos(r));
            s_x.push(vx[h]);
            s_y.push(vy[h]);
        }
        let nn = hs.len() as f64;
        phi[q] = sum(&s_sin).atan2(sum(&s_cos)) * DEGREES;
        tx[q] = sum(&s_x) / nn;
        ty[q] = sum(&s_y) / nn;
        votes[q] = count;
        bins[3 * q] = key.0;
        bins[3 * q + 1] = key.1;
        bins[3 * q + 2] = key.2;
    }
    n_out[0] = m as i64;
    0
}

// ------------------------------------------------------------ verification

/// The E4 verification of `m` given hypotheses (phi, tx, ty): each is
/// counted, refined once when it has two matches or more, and counted
/// again. The best one (more matches, then the smaller RMS, then the earlier
/// hypothesis) is refined until its match set is stable, at most 3 passes.
///
/// Outputs: `best` (4): the wrapped rotation, the translation and the RMS;
/// `counts` (2): the match count and the position of its hypothesis;
/// `best_ja` (n1). Returns 0; 1 when a set or the list is empty.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_hyp_search(
    n1: usize,
    n2: usize,
    ap: *const f64,
    at: *const f64,
    bp: *const f64,
    bt: *const f64,
    tol_p: f64,
    tol_d: f64,
    m: usize,
    phi0: *const f64,
    tx0: *const f64,
    ty0: *const f64,
    best: *mut f64,
    counts: *mut i64,
    best_ja: *mut i64,
) -> i32 {
    if n1 == 0 || n2 == 0 || m == 0 {
        return 1;
    }
    let phi0 = slice::from_raw_parts(phi0, m);
    let tx0 = slice::from_raw_parts(tx0, m);
    let ty0 = slice::from_raw_parts(ty0, m);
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

    let mut ja = vec![-1i32; n1];
    let mut d = vec![0.0; n1];
    let mut b_ja = vec![-1i32; n1];
    let (mut b_n, mut b_rms, mut b_k) = (-1i64, f64::INFINITY, usize::MAX);
    let (mut b_phi, mut b_tx, mut b_ty) = (0.0, 0.0, 0.0);
    for k in 0..m {
        let (phi, tx, ty) = (phi0[k], tx0[k], ty0[k]);
        count(&s, &g, &mut w, phi, &rot(phi), tx, ty, tol_p, tol_d, &mut ja, &mut d);
        let (phi, tx, ty) = if ja.iter().filter(|&&j| j >= 0).count() >= 2 {
            let (phi1, tx1, ty1) = refine(&s, &ja, phi, tx, ty, &mut buf);
            count(&s, &g, &mut w, phi1, &rot(phi1), tx1, ty1, tol_p, tol_d, &mut ja, &mut d);
            (phi1, tx1, ty1)
        } else {
            (phi, tx, ty)
        };
        let (n, rms) = stats(&ja, &d, &mut sq);
        if b_k == usize::MAX || n > b_n || (n == b_n && rms < b_rms) {
            b_n = n;
            b_rms = rms;
            b_k = k;
            b_phi = phi;
            b_tx = tx;
            b_ty = ty;
            b_ja.copy_from_slice(&ja);
        }
    }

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
