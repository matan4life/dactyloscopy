//! M3gl (`docs/references-ibm-m3gl.md`): the m-triplets of one impression,
//! the local matching of two impressions into the list M, and the global
//! step that chooses a reference pair of M. The numpy reference is
//! `implementation/references/m3gl.py`; every operation is in its order.

use std::collections::{BTreeSet, HashSet};
use std::f64::consts::PI;
use std::slice::{from_raw_parts, from_raw_parts_mut};

use rigid::{call_cos, call_sin, Minutiae};

use crate::mcc::convert_direction;

const TWO_PI: f64 = 2.0 * PI;
/// c, t_l, t_a, t_g and the limit of s_theta.
const N_SETTINGS: usize = 5;
const N_SHIFTS: usize = 3;

/// The parameters of `M3glParameters` in `m3gl.py`.
struct Parameters {
    n_nearest: usize,
    local_distance_px: f64,
    angle_rad: f64,
    global_distance_px: f64,
    direction_limit_rad: f64,
}

/// One m-triplet: its minutiae p_1, p_2, p_3, the sides d_i opposite p_i,
/// the sorted sides, the directions, the angles alpha and beta.
#[derive(Clone, Copy, Default)]
struct Triplet {
    minutiae: [usize; 3],
    sides: [f64; 3],
    sorted_sides: [f64; 3],
    directions: [f64; 3],
    alpha: [f64; 6],
    beta: [f64; 3],
}

/// The triplets of one impression as arrays: the outputs of
/// `ref_m3gl_triplets`, or the inputs of `ref_m3gl_match`. `n_triplets` is
/// the room of the arrays or the number of triplets.
#[repr(C)]
#[derive(Clone, Copy)]
pub struct StoredTriplets {
    n_triplets: usize,
    minutiae: *mut i64,
    sides: *mut f64,
    sorted_sides: *mut f64,
    directions: *mut f64,
    alpha: *mut f64,
    beta: *mut f64,
}

/// A pair (r of a, t of b) with s_inv > 0 and the shift that gives it.
#[derive(Clone, Copy)]
struct TripletMatch {
    similarity: f64,
    query: usize,
    template: usize,
    shift: usize,
}

/// The list M: the anchor pairs in their order of entry, and the s_inv of
/// the triplet pair that brought each.
#[derive(Default)]
struct Matches {
    anchor_a: Vec<usize>,
    anchor_b: Vec<usize>,
    similarity: Vec<f64>,
}

/// The m-triplets of the `n_minutiae` minutiae at `positions` (n, 2) and
/// `directions` (n) in degrees, with `settings` (5) as `_pack_parameters`
/// packs them, written into `stored`, whose room must be n C(c, 2).
/// `n_triplets` receives their number. Returns 0; 1 when the room is short.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_m3gl_triplets(
    n_minutiae: usize,
    positions: *const f64,
    directions: *const f64,
    settings: *const f64,
    stored: *const StoredTriplets,
    n_triplets: *mut i64,
) -> i32 {
    let parameters = read_parameters(settings);
    let minutiae = Minutiae::from_raw(n_minutiae, positions, directions);
    let triplets = build_triplets(&minutiae, &parameters);
    if triplets.len() > (*stored).n_triplets {
        return 1;
    }
    write_triplets(&triplets, &*stored);
    *n_triplets = triplets.len() as i64;
    0
}

/// The local matching of the stored triplets of a and of b: M into
/// `anchor_a`, `anchor_b` and `similarity`, each with `room` entries;
/// `n_matches` receives the length of M. Returns 0; 1 when the room is
/// short.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_m3gl_match(
    stored_a: *const StoredTriplets,
    stored_b: *const StoredTriplets,
    settings: *const f64,
    room: usize,
    anchor_a: *mut i64,
    anchor_b: *mut i64,
    similarity: *mut f64,
    n_matches: *mut i64,
) -> i32 {
    let parameters = read_parameters(settings);
    let triplets_pair = (read_triplets(&*stored_a), read_triplets(&*stored_b));
    let matches = match_triplets((&triplets_pair.0, &triplets_pair.1), &parameters);
    write_matches(&matches, room, (anchor_a, anchor_b, similarity, n_matches))
}

/// The whole filter: the triplets of both lists, then the local matching.
/// Outputs as `ref_m3gl_match`. Returns 0; 1 when the room is short.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_m3gl_rank(
    n_minutiae_a: usize,
    n_minutiae_b: usize,
    positions_a: *const f64,
    directions_a: *const f64,
    positions_b: *const f64,
    directions_b: *const f64,
    settings: *const f64,
    room: usize,
    anchor_a: *mut i64,
    anchor_b: *mut i64,
    similarity: *mut f64,
    n_matches: *mut i64,
) -> i32 {
    let parameters = read_parameters(settings);
    let minutiae_a = Minutiae::from_raw(n_minutiae_a, positions_a, directions_a);
    let minutiae_b = Minutiae::from_raw(n_minutiae_b, positions_b, directions_b);
    let triplets_a = build_triplets(&minutiae_a, &parameters);
    let triplets_b = build_triplets(&minutiae_b, &parameters);
    let matches = match_triplets((&triplets_a, &triplets_b), &parameters);
    write_matches(&matches, room, (anchor_a, anchor_b, similarity, n_matches))
}

/// The global step on the `n_matches` pairs of M (`anchor_a`, `anchor_b`):
/// `counts` (n_matches) receives abs(E) of each reference pair, `best` the
/// position of the first largest. Returns 0; 1 when M is empty.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_m3gl_global(
    n_minutiae_a: usize,
    n_minutiae_b: usize,
    positions_a: *const f64,
    directions_a: *const f64,
    positions_b: *const f64,
    directions_b: *const f64,
    n_matches: usize,
    anchor_a: *const i64,
    anchor_b: *const i64,
    settings: *const f64,
    counts: *mut i64,
    best: *mut i64,
) -> i32 {
    if n_matches == 0 {
        return 1;
    }
    let parameters = read_parameters(settings);
    let query = read_matched(
        &Minutiae::from_raw(n_minutiae_a, positions_a, directions_a),
        from_raw_parts(anchor_a, n_matches),
    );
    let template = read_matched(
        &Minutiae::from_raw(n_minutiae_b, positions_b, directions_b),
        from_raw_parts(anchor_b, n_matches),
    );
    let reference_counts = count_global_matches((&query, &template), &parameters);
    from_raw_parts_mut(counts, n_matches).copy_from_slice(&reference_counts);
    *best = find_first_largest(&reference_counts) as i64;
    0
}

// ------------------------------------------------------------ helpers, Section 2
unsafe fn read_parameters(settings: *const f64) -> Parameters {
    let settings = from_raw_parts(settings, N_SETTINGS);
    Parameters {
        n_nearest: settings[0] as usize,
        local_distance_px: settings[1],
        angle_rad: settings[2],
        global_distance_px: settings[3],
        direction_limit_rad: settings[4],
    }
}

/// ed of eq. (1).
fn measure_distance(first: (f64, f64), second: (f64, f64)) -> f64 {
    let (difference_x, difference_y) = (first.0 - second.0, first.1 - second.1);
    (difference_x * difference_x + difference_y * difference_y).sqrt()
}

/// ad_pi of eq. (2).
fn compute_ad_pi(first_rad: f64, second_rad: f64) -> f64 {
    let difference = (first_rad - second_rad).abs();
    difference.min(TWO_PI - difference)
}

/// ad_2pi of eq. (3).
fn compute_ad_2pi(first_rad: f64, second_rad: f64) -> f64 {
    let difference = second_rad - first_rad;
    if second_rad > first_rad {
        difference
    } else {
        difference + TWO_PI
    }
}

/// ang of eq. (4), with dx = x_first - x_second, dy = y_first - y_second.
fn compute_ang(first: (f64, f64), second: (f64, f64)) -> f64 {
    let (difference_x, difference_y) = (first.0 - second.0, first.1 - second.1);
    let arc = (difference_y / difference_x).atan();
    if difference_x > 0.0 {
        if difference_y >= 0.0 {
            arc
        } else {
            arc + TWO_PI
        }
    } else if difference_x < 0.0 {
        arc + PI
    } else if difference_y > 0.0 {
        PI / 2.0
    } else {
        3.0 * PI / 2.0
    }
}

// ------------------------------------------------------------ triplets
/// The m-triplets sorted by d_max, then by the sorted index triple.
fn build_triplets(minutiae: &Minutiae, parameters: &Parameters) -> Vec<Triplet> {
    let directions_rad: Vec<f64> = minutiae
        .directions
        .iter()
        .map(|&direction| convert_direction(direction))
        .collect();
    let mut triplets: Vec<Triplet> = list_triples(minutiae, parameters)
        .into_iter()
        .filter(|triple| !has_same_place(minutiae, triple))
        .map(|triple| describe_triplet(minutiae, &directions_rad, arrange(minutiae, triple)))
        .collect();
    triplets.sort_by(|first, second| compare_triplets(first, second));
    triplets
}

/// Each minutia with every two of its c nearest minutiae, as sorted index
/// triples, each once.
fn list_triples(minutiae: &Minutiae, parameters: &Parameters) -> BTreeSet<[usize; 3]> {
    let mut triples = BTreeSet::new();
    for minutia in 0..minutiae.count_minutiae() {
        let nearest = find_nearest(minutiae, minutia, parameters.n_nearest);
        triples.extend(
            list_two_of(&nearest).map(|(first, second)| sort_triple([minutia, first, second])),
        );
    }
    triples
}

/// Every two of `values`, in their order.
fn list_two_of(values: &[usize]) -> impl Iterator<Item = (usize, usize)> + '_ {
    (0..values.len()).flat_map(move |position| {
        values[position + 1..]
            .iter()
            .map(move |&second| (values[position], second))
    })
}

fn sort_triple(mut triple: [usize; 3]) -> [usize; 3] {
    triple.sort_unstable();
    triple
}

fn compare_triplets(first: &Triplet, second: &Triplet) -> std::cmp::Ordering {
    let sorted_indices = |triplet: &Triplet| {
        let mut indices = triplet.minutiae;
        indices.sort_unstable();
        indices
    };
    first.sorted_sides[0]
        .partial_cmp(&second.sorted_sides[0])
        .unwrap()
        .then(sorted_indices(first).cmp(&sorted_indices(second)))
}

/// The `n_nearest` minutiae nearest to `minutia` by ed; a tie takes the
/// lower index.
fn find_nearest(minutiae: &Minutiae, minutia: usize, n_nearest: usize) -> Vec<usize> {
    let centre = minutiae.get_position(minutia);
    let distances: Vec<f64> = (0..minutiae.count_minutiae())
        .map(|index| measure_distance(centre, minutiae.get_position(index)))
        .collect();
    let mut others: Vec<usize> = (0..distances.len())
        .filter(|&index| index != minutia)
        .collect();
    others.sort_by(|&first, &second| {
        distances[first]
            .partial_cmp(&distances[second])
            .unwrap()
            .then(first.cmp(&second))
    });
    others.truncate(n_nearest);
    others
}

fn has_same_place(minutiae: &Minutiae, triple: &[usize; 3]) -> bool {
    let place = |index: usize| minutiae.get_position(triple[index]);
    place(0) == place(1) || place(0) == place(2) || place(1) == place(2)
}

/// (p_1, p_2, p_3): p_1 of the lowest index, then clockwise in an image
/// whose y axis points down; on one line, the index order.
fn arrange(minutiae: &Minutiae, triple: [usize; 3]) -> [usize; 3] {
    let [first, second, third] = triple;
    let ((x_1, y_1), (x_2, y_2), (x_3, y_3)) = (
        minutiae.get_position(first),
        minutiae.get_position(second),
        minutiae.get_position(third),
    );
    let cross = (x_2 - x_1) * (y_3 - y_1) - (y_2 - y_1) * (x_3 - x_1);
    if cross < 0.0 {
        [first, third, second]
    } else {
        [first, second, third]
    }
}

fn describe_triplet(minutiae: &Minutiae, directions_rad: &[f64], arranged: [usize; 3]) -> Triplet {
    let point = |place: usize| minutiae.get_position(arranged[place % 3]);
    let mut triplet = Triplet {
        minutiae: arranged,
        ..Triplet::default()
    };
    for place in 0..3 {
        triplet.sides[place] = measure_distance(point(place + 1), point(place + 2));
        triplet.directions[place] = directions_rad[arranged[place]];
    }
    measure_angles(&mut triplet, &point);
    triplet.sorted_sides = triplet.sides;
    triplet
        .sorted_sides
        .sort_by(|first, second| second.partial_cmp(first).unwrap());
    triplet
}

/// alpha: at each p_i, to p_(i+1), then to p_(i+2); beta_i from p_(i+1)
/// onto p_i.
fn measure_angles(triplet: &mut Triplet, point: &impl Fn(usize) -> (f64, f64)) {
    for place in 0..3 {
        for step in 1..=2 {
            triplet.alpha[2 * place + step - 1] = compute_ad_2pi(
                compute_ang(point(place), point(place + step)),
                triplet.directions[place],
            );
        }
        triplet.beta[place] = compute_ad_2pi(
            triplet.directions[place],
            triplet.directions[(place + 1) % 3],
        );
    }
}

// ------------------------------------------------------------ similarity
/// s_inv(t, r) of eq. (11) and the shift that gives it; 0 and shift 0 when
/// a sorted side differs by more than t_l.
fn measure_similarity(
    query: &Triplet,
    template: &Triplet,
    parameters: &Parameters,
) -> (f64, usize) {
    let is_far = (0..3).any(|place| {
        (template.sorted_sides[place] - query.sorted_sides[place]).abs()
            > parameters.local_distance_px
    });
    if is_far {
        return (0.0, 0);
    }
    let mut best = (0.0, 0);
    for shift in 0..N_SHIFTS {
        let part = compute_part_similarity((query, template), shift, parameters);
        if part > best.0 {
            best = (part, shift);
        }
    }
    best
}

/// The largest differences of the directions, the sides, the alpha and the
/// beta of t and of shift^shift(r).
struct Gaps {
    direction: f64,
    side: f64,
    alpha: f64,
    beta: f64,
}

fn measure_gaps((query, template): (&Triplet, &Triplet), shift: usize) -> Gaps {
    let place_of = |place: usize| (place + shift) % 3;
    let three_gaps = |template_values: &[f64; 3], query_values: &[f64; 3]| {
        find_largest(
            (0..3)
                .map(|place| compute_ad_pi(template_values[place], query_values[place_of(place)])),
        )
    };
    Gaps {
        direction: three_gaps(&template.directions, &query.directions),
        side: find_largest(
            (0..3).map(|place| (template.sides[place] - query.sides[place_of(place)]).abs()),
        ),
        alpha: find_largest((0..6).map(|index| {
            compute_ad_pi(
                template.alpha[index],
                query.alpha[2 * place_of(index / 2) + index % 2],
            )
        })),
        beta: three_gaps(&template.beta, &query.beta),
    }
}

/// s_part(t, shift^shift(r)) of eq. (6).
fn compute_part_similarity(
    triplet_pair: (&Triplet, &Triplet),
    shift: usize,
    parameters: &Parameters,
) -> f64 {
    let gaps = measure_gaps(triplet_pair, shift);
    let side_similarity = compute_component_similarity(gaps.side, parameters.local_distance_px);
    let alpha_similarity = compute_component_similarity(gaps.alpha, parameters.angle_rad);
    let beta_similarity = compute_component_similarity(gaps.beta, parameters.angle_rad);
    if gaps.direction > parameters.direction_limit_rad
        || side_similarity == 0.0
        || alpha_similarity == 0.0
        || beta_similarity == 0.0
    {
        return 0.0;
    }
    1.0 - ((1.0 - side_similarity) * (1.0 - alpha_similarity)) * (1.0 - beta_similarity)
}

/// s_d, s_alpha or s_beta of eqs. (8)-(10).
fn compute_component_similarity(gap: f64, threshold: f64) -> f64 {
    if gap > threshold {
        0.0
    } else {
        1.0 - gap / threshold
    }
}

fn find_largest(values: impl Iterator<Item = f64>) -> f64 {
    values.fold(f64::NEG_INFINITY, f64::max)
}

// ------------------------------------------------------------ local matching
fn match_triplets(triplets_pair: (&[Triplet], &[Triplet]), parameters: &Parameters) -> Matches {
    let mut found = find_triplet_matches(triplets_pair, parameters);
    found.sort_by(|first, second| {
        second
            .similarity
            .partial_cmp(&first.similarity)
            .unwrap()
            .then(first.query.cmp(&second.query))
            .then(first.template.cmp(&second.template))
    });
    enter_matches(triplets_pair, &found)
}

/// A: every pair (r, t) with s_inv > 0, with its shift, r first.
fn find_triplet_matches(
    triplets_pair: (&[Triplet], &[Triplet]),
    parameters: &Parameters,
) -> Vec<TripletMatch> {
    let n_triplets_b = triplets_pair.1.len();
    (0..triplets_pair.0.len() * n_triplets_b)
        .map(|pair| {
            measure_pair(
                triplets_pair,
                (pair / n_triplets_b, pair % n_triplets_b),
                parameters,
            )
        })
        .filter(|found| found.similarity > 0.0)
        .collect()
}

/// s_inv of the triplets (r, t) at the positions `positions`.
fn measure_pair(
    (triplets_a, triplets_b): (&[Triplet], &[Triplet]),
    positions: (usize, usize),
    parameters: &Parameters,
) -> TripletMatch {
    let (query, template) = positions;
    let (similarity, shift) =
        measure_similarity(&triplets_a[query], &triplets_b[template], parameters);
    TripletMatch {
        similarity,
        query,
        template,
        shift,
    }
}

/// M: each correspondence of the best shift enters when neither of its
/// minutiae is in M, in the order of r from its p_1.
fn enter_matches(
    (triplets_a, triplets_b): (&[Triplet], &[Triplet]),
    found: &[TripletMatch],
) -> Matches {
    let mut matches = Matches::default();
    let mut used = (HashSet::new(), HashSet::new());
    for triplet_match in found {
        for place in 0..3 {
            let minutia_a = triplets_a[triplet_match.query].minutiae[place];
            let minutia_b =
                triplets_b[triplet_match.template].minutiae[(place + 3 - triplet_match.shift) % 3];
            enter_match(
                &mut matches,
                &mut used,
                (minutia_a, minutia_b, triplet_match.similarity),
            );
        }
    }
    matches
}

/// (minutia_a, minutia_b, similarity) enters M when neither minutia is in M.
fn enter_match(
    matches: &mut Matches,
    (used_a, used_b): &mut (HashSet<usize>, HashSet<usize>),
    (minutia_a, minutia_b, similarity): (usize, usize, f64),
) {
    if used_a.contains(&minutia_a) || used_b.contains(&minutia_b) {
        return;
    }
    used_a.insert(minutia_a);
    used_b.insert(minutia_b);
    matches.anchor_a.push(minutia_a);
    matches.anchor_b.push(minutia_b);
    matches.similarity.push(similarity);
}

// ------------------------------------------------------------ global matching
/// x, y and theta of the matched minutiae, in the order of M.
fn read_matched(minutiae: &Minutiae, anchors: &[i64]) -> Vec<(f64, f64, f64)> {
    anchors
        .iter()
        .map(|&anchor| {
            let (x, y) = minutiae.get_position(anchor as usize);
            (
                x,
                y,
                convert_direction(minutiae.directions[anchor as usize]),
            )
        })
        .collect()
}

/// abs(E) of each reference pair of M. M is one-to-one, so the test that
/// a pair of E holds q_j or p_j never fails.
fn count_global_matches(
    (query, template): (&[(f64, f64, f64)], &[(f64, f64, f64)]),
    parameters: &Parameters,
) -> Vec<i64> {
    (0..query.len())
        .map(|reference| {
            (0..query.len())
                .filter(|&other| {
                    is_global_match(
                        (query[reference], template[reference]),
                        (query[other], template[other]),
                        parameters,
                    )
                })
                .count() as i64
        })
        .collect()
}

/// Step 2(b)ii of [M3gl] Section 5.2 for the pair (q_j, p_j) under the
/// reference pair (q_i, p_i).
fn is_global_match(
    reference: ((f64, f64, f64), (f64, f64, f64)),
    other: ((f64, f64, f64), (f64, f64, f64)),
    parameters: &Parameters,
) -> bool {
    let ((x_1, y_1, theta_1), (x_2, y_2, theta_2)) = reference;
    let ((x_3, y_3, theta_3), (x_4, y_4, theta_4)) = other;
    let rotation_rad = theta_2 - theta_1;
    let (cosine, sine) = (call_cos(rotation_rad), call_sin(rotation_rad));
    let moved_x = cosine * (x_3 - x_1) - sine * (y_3 - y_1) + x_2;
    let moved_y = sine * (x_3 - x_1) + cosine * (y_3 - y_1) + y_2;
    let moved_theta = wrap(theta_3 - theta_1 + theta_2);
    measure_distance((moved_x, moved_y), (x_4, y_4)) <= parameters.global_distance_px
        && compute_ad_pi(
            compute_ad_2pi(theta_2, theta_1),
            compute_ad_2pi(theta_4, theta_3),
        ) <= parameters.angle_rad
        && compute_ad_pi(moved_theta, theta_4) <= parameters.angle_rad
}

/// fmod by 2 pi, plus 2 pi when negative: [0, 2 pi).
fn wrap(angle_rad: f64) -> f64 {
    let remainder = angle_rad % TWO_PI;
    if remainder < 0.0 {
        remainder + TWO_PI
    } else {
        remainder
    }
}

fn find_first_largest(counts: &[i64]) -> usize {
    let largest = counts.iter().copied().max().unwrap_or(0);
    counts
        .iter()
        .position(|&count| count == largest)
        .unwrap_or(0)
}

// ------------------------------------------------------------ the arrays
unsafe fn write_triplets(triplets: &[Triplet], stored: &StoredTriplets) {
    for (row, triplet) in triplets.iter().enumerate() {
        for place in 0..3 {
            *stored.minutiae.add(3 * row + place) = triplet.minutiae[place] as i64;
            *stored.sides.add(3 * row + place) = triplet.sides[place];
            *stored.sorted_sides.add(3 * row + place) = triplet.sorted_sides[place];
            *stored.directions.add(3 * row + place) = triplet.directions[place];
            *stored.beta.add(3 * row + place) = triplet.beta[place];
        }
        from_raw_parts_mut(stored.alpha.add(6 * row), 6).copy_from_slice(&triplet.alpha);
    }
}

unsafe fn read_triplets(stored: &StoredTriplets) -> Vec<Triplet> {
    (0..stored.n_triplets)
        .map(|row| read_triplet(stored, row))
        .collect()
}

unsafe fn read_triplet(stored: &StoredTriplets, row: usize) -> Triplet {
    let read_three = |values: *mut f64| [0, 1, 2].map(|place| *values.add(3 * row + place));
    let mut alpha = [0.0; 6];
    alpha.copy_from_slice(from_raw_parts(stored.alpha.add(6 * row), 6));
    Triplet {
        minutiae: [0, 1, 2].map(|place| *stored.minutiae.add(3 * row + place) as usize),
        sides: read_three(stored.sides),
        sorted_sides: read_three(stored.sorted_sides),
        directions: read_three(stored.directions),
        alpha,
        beta: read_three(stored.beta),
    }
}

unsafe fn write_matches(
    matches: &Matches,
    room: usize,
    outputs: (*mut i64, *mut i64, *mut f64, *mut i64),
) -> i32 {
    let (anchor_a, anchor_b, similarity, n_matches) = outputs;
    let length = matches.anchor_a.len();
    if length > room {
        return 1;
    }
    for position in 0..length {
        *anchor_a.add(position) = matches.anchor_a[position] as i64;
        *anchor_b.add(position) = matches.anchor_b[position] as i64;
        *similarity.add(position) = matches.similarity[position];
    }
    *n_matches = length as i64;
    0
}
