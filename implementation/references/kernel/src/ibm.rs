//! The centroid order of [IBM] and the radial order
//! (`docs/references-ibm-m3gl.md`): the features of one impression (its
//! centre, the distance and the rank of each minutia), and every anchor pair
//! of two impressions ranked from them. The numpy reference is
//! `implementation/references/ibm.py`; every operation is in its order.

use std::slice::{from_raw_parts, from_raw_parts_mut};

/// The order codes of `ref_ibm_rank`.
const IBM_ORDER: i32 = 0;
const RADIAL_ORDER: i32 = 1;

/// The features of one impression: the centre, the distance r of each
/// minutia from it, px, and the rank rho of each minutia by r, from 1.
struct Features {
    centre: [f64; 2],
    distances_px: Vec<f64>,
    ranks: Vec<i64>,
}

/// The arrays of a ranking, each n1 n2 long.
struct RankOutputs<'a> {
    order_a: &'a mut [i64],
    order_b: &'a mut [i64],
    key: &'a mut [f64],
}

/// The features of the `n_minutiae` minutiae at `positions` (n, 2).
/// Outputs: `centre` (2), `distances_px` (n), `ranks` (n). Returns 0; 1
/// when the list is empty.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_ibm_features(
    n_minutiae: usize,
    positions: *const f64,
    centre: *mut f64,
    distances_px: *mut f64,
    ranks: *mut i64,
) -> i32 {
    if n_minutiae == 0 {
        return 1;
    }
    let features = compute_features(from_raw_parts(positions, 2 * n_minutiae));
    from_raw_parts_mut(centre, 2).copy_from_slice(&features.centre);
    from_raw_parts_mut(distances_px, n_minutiae).copy_from_slice(&features.distances_px);
    from_raw_parts_mut(ranks, n_minutiae).copy_from_slice(&features.ranks);
    0
}

/// Every pair (k, l) in the IBM order, from the ranks (n1) of a and (n2) of
/// b: the rank sum ascending, then the lower larger rank, then the lower
/// k, then the lower l. Outputs `order_a`, `order_b` and `key`, the rank
/// sum, each n1 n2 long. Returns 0; 1 when a list is empty.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_ibm_order(
    n_minutiae_a: usize,
    n_minutiae_b: usize,
    ranks_a: *const i64,
    ranks_b: *const i64,
    order_a: *mut i64,
    order_b: *mut i64,
    key: *mut f64,
) -> i32 {
    if n_minutiae_a == 0 || n_minutiae_b == 0 {
        return 1;
    }
    let ranks = (
        from_raw_parts(ranks_a, n_minutiae_a),
        from_raw_parts(ranks_b, n_minutiae_b),
    );
    let mut outputs = make_outputs(n_minutiae_a * n_minutiae_b, (order_a, order_b, key));
    write_ibm_order(ranks, &mut outputs);
    0
}

/// Every pair (k, l) in the radial order, from the distances (n1) of a and
/// (n2) of b: abs(r_a(k) - r_b(l)) ascending, then the lower k, then the
/// lower l. Outputs as `ref_ibm_order`, `key` the difference. Returns 0; 1
/// when a list is empty.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_radial_order(
    n_minutiae_a: usize,
    n_minutiae_b: usize,
    distances_a: *const f64,
    distances_b: *const f64,
    order_a: *mut i64,
    order_b: *mut i64,
    key: *mut f64,
) -> i32 {
    if n_minutiae_a == 0 || n_minutiae_b == 0 {
        return 1;
    }
    let distances = (
        from_raw_parts(distances_a, n_minutiae_a),
        from_raw_parts(distances_b, n_minutiae_b),
    );
    let mut outputs = make_outputs(n_minutiae_a * n_minutiae_b, (order_a, order_b, key));
    write_radial_order(distances, &mut outputs);
    0
}

/// The whole filter: the features of both lists, then the order `order`
/// (0 IBM, 1 radial). Outputs as `ref_ibm_order`. Returns 0; 1 when a list
/// is empty or the order is unknown.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_ibm_rank(
    n_minutiae_a: usize,
    n_minutiae_b: usize,
    positions_a: *const f64,
    positions_b: *const f64,
    order: i32,
    order_a: *mut i64,
    order_b: *mut i64,
    key: *mut f64,
) -> i32 {
    if n_minutiae_a == 0 || n_minutiae_b == 0 || !(order == IBM_ORDER || order == RADIAL_ORDER) {
        return 1;
    }
    let features_a = compute_features(from_raw_parts(positions_a, 2 * n_minutiae_a));
    let features_b = compute_features(from_raw_parts(positions_b, 2 * n_minutiae_b));
    let mut outputs = make_outputs(n_minutiae_a * n_minutiae_b, (order_a, order_b, key));
    if order == IBM_ORDER {
        write_ibm_order((&features_a.ranks, &features_b.ranks), &mut outputs);
    } else {
        write_radial_order(
            (&features_a.distances_px, &features_b.distances_px),
            &mut outputs,
        );
    }
    0
}

unsafe fn make_outputs<'a>(
    n_pairs: usize,
    (order_a, order_b, key): (*mut i64, *mut i64, *mut f64),
) -> RankOutputs<'a> {
    RankOutputs {
        order_a: from_raw_parts_mut(order_a, n_pairs),
        order_b: from_raw_parts_mut(order_b, n_pairs),
        key: from_raw_parts_mut(key, n_pairs),
    }
}

/// The centre (the plain sums from 0 in index order, over n), r and rho.
fn compute_features(positions: &[f64]) -> Features {
    let n_minutiae = positions.len() / 2;
    let centre = [0, 1].map(|axis| sum_in_order(positions, axis) / n_minutiae as f64);
    let distances_px: Vec<f64> = (0..n_minutiae)
        .map(|index| {
            let difference_x = positions[2 * index] - centre[0];
            let difference_y = positions[2 * index + 1] - centre[1];
            (difference_x * difference_x + difference_y * difference_y).sqrt()
        })
        .collect();
    let ranks = rank_by_distance(&distances_px);
    Features {
        centre,
        distances_px,
        ranks,
    }
}

/// The plain sum, from 0, in index order, of one coordinate.
fn sum_in_order(positions: &[f64], axis: usize) -> f64 {
    let mut total = 0.0;
    for index in 0..positions.len() / 2 {
        total += positions[2 * index + axis];
    }
    total
}

/// rho of each minutia: its place, from 1, by r ascending; a tie takes the
/// lower index.
fn rank_by_distance(distances_px: &[f64]) -> Vec<i64> {
    let mut order: Vec<usize> = (0..distances_px.len()).collect();
    order.sort_by(|&first, &second| {
        distances_px[first]
            .partial_cmp(&distances_px[second])
            .unwrap()
            .then(first.cmp(&second))
    });
    let mut ranks = vec![0_i64; distances_px.len()];
    for (place, &index) in order.iter().enumerate() {
        ranks[index] = place as i64 + 1;
    }
    ranks
}

fn write_ibm_order((ranks_a, ranks_b): (&[i64], &[i64]), outputs: &mut RankOutputs) {
    let n_minutiae_b = ranks_b.len();
    let sort_key = |pair_index: usize| {
        let (rank_a, rank_b) = (
            ranks_a[pair_index / n_minutiae_b],
            ranks_b[pair_index % n_minutiae_b],
        );
        (rank_a + rank_b, rank_a.max(rank_b), pair_index)
    };
    let mut order: Vec<usize> = (0..ranks_a.len() * n_minutiae_b).collect();
    order.sort_by_key(|&pair_index| sort_key(pair_index));
    write_pairs(
        &order,
        n_minutiae_b,
        |pair_index| sort_key(pair_index).0 as f64,
        outputs,
    );
}

fn write_radial_order((distances_a, distances_b): (&[f64], &[f64]), outputs: &mut RankOutputs) {
    let n_minutiae_b = distances_b.len();
    let difference = |pair_index: usize| {
        (distances_a[pair_index / n_minutiae_b] - distances_b[pair_index % n_minutiae_b]).abs()
    };
    let mut order: Vec<usize> = (0..distances_a.len() * n_minutiae_b).collect();
    order.sort_by(|&first, &second| {
        difference(first)
            .partial_cmp(&difference(second))
            .unwrap()
            .then(first.cmp(&second))
    });
    write_pairs(&order, n_minutiae_b, difference, outputs);
}

/// Each pair index of `order` as (k, l), with its key.
fn write_pairs(
    order: &[usize],
    n_minutiae_b: usize,
    key: impl Fn(usize) -> f64,
    outputs: &mut RankOutputs,
) {
    for (rank, &pair_index) in order.iter().enumerate() {
        outputs.order_a[rank] = (pair_index / n_minutiae_b) as i64;
        outputs.order_b[rank] = (pair_index % n_minutiae_b) as i64;
        outputs.key[rank] = key(pair_index);
    }
}
