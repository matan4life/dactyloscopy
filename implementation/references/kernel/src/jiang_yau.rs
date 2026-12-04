//! Jiang-Yau local structures: the ranking of every minutia pair by the
//! dissimilarity of their structures (`docs/references.md`), whole or in
//! two parts: the features of one impression, and the ranking from them.

use std::slice::{from_raw_parts, from_raw_parts_mut};

use alignment_search::is_nearer;
use rigid::Minutiae;
use rigid::{wrap_angle, DEGREES_PER_RADIAN};

/// A local structure needs a minutia and its two nearest neighbours.
const MIN_MINUTIAE_JIANG_YAU: usize = 3;
/// F_k = (d1, d2, theta1, theta2, phi1, phi2).
const N_FEATURES: usize = 6;

/// Every pair (i, j) of the two lists, ranked by the Jiang-Yau
/// dissimilarity ascending; a tie takes the lower i, then the lower j.
///
/// Inputs: `positions_a` (n1, 2), `directions_a` (n1), `positions_b` (n2, 2),
/// `directions_b` (n2), the weights.
/// Outputs, each n1 n2 long: `order_a`, `order_b` and `delta`, in rank
/// order. Returns 0; 1 when a list has fewer than three minutiae.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_jy_rank(
    n_minutiae_a: usize,
    n_minutiae_b: usize,
    positions_a: *const f64,
    directions_a: *const f64,
    positions_b: *const f64,
    directions_b: *const f64,
    w_d: f64,
    w_a: f64,
    order_a: *mut i64,
    order_b: *mut i64,
    delta: *mut f64,
) -> i32 {
    if n_minutiae_a < MIN_MINUTIAE_JIANG_YAU || n_minutiae_b < MIN_MINUTIAE_JIANG_YAU {
        return 1;
    }
    let minutiae_a = Minutiae::from_raw(n_minutiae_a, positions_a, directions_a);
    let minutiae_b = Minutiae::from_raw(n_minutiae_b, positions_b, directions_b);
    let dissimilarities = compute_dissimilarities(
        &compute_jiang_yau_features(&minutiae_a),
        &compute_jiang_yau_features(&minutiae_b),
        &Weights { w_d, w_a },
    );
    write_rank_outputs(&dissimilarities, n_minutiae_b, (order_a, order_b, delta));
    0
}

/// F_k of each minutia of one impression, as `ref_jy_rank` builds them:
/// the features of an impression when they are stored.
///
/// Inputs: `positions` (n, 2), `directions` (n). Output: `features` (n, 6).
/// Returns 0; 1 when the list has fewer than three minutiae.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_jy_features(
    n_minutiae: usize,
    positions: *const f64,
    directions: *const f64,
    features: *mut f64,
) -> i32 {
    if n_minutiae < MIN_MINUTIAE_JIANG_YAU {
        return 1;
    }
    let minutiae = Minutiae::from_raw(n_minutiae, positions, directions);
    let output = from_raw_parts_mut(features, n_minutiae * N_FEATURES);
    for (row, feature) in output
        .chunks_exact_mut(N_FEATURES)
        .zip(compute_jiang_yau_features(&minutiae))
    {
        row.copy_from_slice(&feature);
    }
    0
}

/// `ref_jy_rank` from the features (n1, 6) of a and (n2, 6) of b that
/// `ref_jy_features` writes: the comparison of a pair when the features are
/// stored. Outputs as `ref_jy_rank`. Returns 0; 1 when a list has fewer than
/// three minutiae.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_jy_rank_features(
    n_minutiae_a: usize,
    n_minutiae_b: usize,
    features_a: *const f64,
    features_b: *const f64,
    w_d: f64,
    w_a: f64,
    order_a: *mut i64,
    order_b: *mut i64,
    delta: *mut f64,
) -> i32 {
    if n_minutiae_a < MIN_MINUTIAE_JIANG_YAU || n_minutiae_b < MIN_MINUTIAE_JIANG_YAU {
        return 1;
    }
    let dissimilarities = compute_dissimilarities(
        &read_features(features_a, n_minutiae_a),
        &read_features(features_b, n_minutiae_b),
        &Weights { w_d, w_a },
    );
    write_rank_outputs(&dissimilarities, n_minutiae_b, (order_a, order_b, delta));
    0
}

/// The features (n, 6) that a C caller gives.
unsafe fn read_features(features: *const f64, n_minutiae: usize) -> Vec<[f64; N_FEATURES]> {
    from_raw_parts(features, n_minutiae * N_FEATURES)
        .chunks_exact(N_FEATURES)
        .map(|row| <[f64; N_FEATURES]>::try_from(row).unwrap())
        .collect()
}

/// The ranking of `dissimilarities` into the C arrays (order_a, order_b,
/// delta), each as long as `dissimilarities`.
unsafe fn write_rank_outputs(
    dissimilarities: &[f64],
    n_minutiae_b: usize,
    outputs: (*mut i64, *mut i64, *mut f64),
) {
    let n_pairs = dissimilarities.len();
    let mut outputs = RankOutputs {
        order_a: from_raw_parts_mut(outputs.0, n_pairs),
        order_b: from_raw_parts_mut(outputs.1, n_pairs),
        delta: from_raw_parts_mut(outputs.2, n_pairs),
    };
    write_ranked_pairs(dissimilarities, n_minutiae_b, &mut outputs);
}

/// The weights of the distance and of the angle term.
struct Weights {
    w_d: f64,
    w_a: f64,
}

/// The arrays of `ref_jy_rank`, each n1 n2 long.
struct RankOutputs<'a> {
    order_a: &'a mut [i64],
    order_b: &'a mut [i64],
    delta: &'a mut [f64],
}

/// F_k of each minutia k: its two nearest minutiae, nearest first, give
/// F_k = (d1, d2, theta1, theta2, phi1, phi2).
fn compute_jiang_yau_features(minutiae: &Minutiae) -> Vec<[f64; N_FEATURES]> {
    let describe = |centre: usize| describe_local_structure(minutiae, centre);
    (0..minutiae.count_minutiae()).map(describe).collect()
}

fn describe_local_structure(minutiae: &Minutiae, centre: usize) -> [f64; N_FEATURES] {
    let [(nearest_distance_px, nearest), (second_distance_px, second)] =
        find_two_nearest(minutiae, centre);
    let direction_deg = minutiae.directions[centre];
    [
        nearest_distance_px,
        second_distance_px,
        compute_radial_angle(minutiae, centre, nearest),
        compute_radial_angle(minutiae, centre, second),
        wrap_angle(minutiae.directions[nearest] - direction_deg),
        wrap_angle(minutiae.directions[second] - direction_deg),
    ]
}

/// The (distance, index) of the two nearest minutiae of `centre`, nearest
/// first; a tie takes the lower index.
fn find_two_nearest(minutiae: &Minutiae, centre: usize) -> [(f64, usize); 2] {
    let mut nearest = [(f64::INFINITY, usize::MAX); 2];
    let (centre_x, centre_y) = minutiae.get_position(centre);
    for i in 0..minutiae.count_minutiae() {
        if i == centre {
            continue;
        }
        let (x, y) = minutiae.get_position(i);
        offer_neighbour(&mut nearest, ((x - centre_x).hypot(y - centre_y), i));
    }
    nearest
}

/// Keep `offered` in place of a kept neighbour that it is nearer than.
fn offer_neighbour(nearest: &mut [(f64, usize); 2], offered: (f64, usize)) {
    if is_nearer(offered, nearest[0]) {
        nearest[1] = nearest[0];
        nearest[0] = offered;
    } else if is_nearer(offered, nearest[1]) {
        nearest[1] = offered;
    }
}

/// The direction from `centre` to `neighbour`, against the direction of
/// `centre`.
fn compute_radial_angle(minutiae: &Minutiae, centre: usize, neighbour: usize) -> f64 {
    let (centre_x, centre_y) = minutiae.get_position(centre);
    let (x, y) = minutiae.get_position(neighbour);
    let radial_deg = (y - centre_y).atan2(x - centre_x) * DEGREES_PER_RADIAN;
    wrap_angle(radial_deg - minutiae.directions[centre])
}

/// The dissimilarity of every pair (i, j), at i n2 + j.
fn compute_dissimilarities(
    features_a: &[[f64; N_FEATURES]],
    features_b: &[[f64; N_FEATURES]],
    weights: &Weights,
) -> Vec<f64> {
    let mut dissimilarities = Vec::with_capacity(features_a.len() * features_b.len());
    for feature_a in features_a {
        for feature_b in features_b {
            dissimilarities.push(measure_dissimilarity(feature_a, feature_b, weights));
        }
    }
    dissimilarities
}

/// w_d times the distance term plus w_a times the angle term.
fn measure_dissimilarity(
    feature_a: &[f64; N_FEATURES],
    feature_b: &[f64; N_FEATURES],
    weights: &Weights,
) -> f64 {
    let distance_term = (feature_a[0] - feature_b[0]).abs() + (feature_a[1] - feature_b[1]).abs();
    let angle_term = (measure_circular_distance(feature_a[2], feature_b[2])
        + measure_circular_distance(feature_a[4], feature_b[4]))
        + (measure_circular_distance(feature_a[3], feature_b[3])
            + measure_circular_distance(feature_a[5], feature_b[5]));
    weights.w_d * distance_term + weights.w_a * angle_term
}

fn measure_circular_distance(angle_a_deg: f64, angle_b_deg: f64) -> f64 {
    wrap_angle(angle_a_deg - angle_b_deg).abs()
}

/// Every pair (i, j) in rank order: the dissimilarity ascending, then the
/// lower i, then the lower j.
fn write_ranked_pairs(dissimilarities: &[f64], n_minutiae_b: usize, outputs: &mut RankOutputs) {
    let mut order: Vec<usize> = (0..dissimilarities.len()).collect();
    order.sort_by(|&first, &second| {
        dissimilarities[first]
            .partial_cmp(&dissimilarities[second])
            .unwrap()
            .then(first.cmp(&second))
    });
    for (rank, &pair_index) in order.iter().enumerate() {
        outputs.order_a[rank] = (pair_index / n_minutiae_b) as i64;
        outputs.order_b[rank] = (pair_index % n_minutiae_b) as i64;
        outputs.delta[rank] = dissimilarities[pair_index];
    }
}
