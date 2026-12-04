//! The sequential reading of an order of candidate pairs: each candidate
//! is verified alone, as `pf_search` verifies a list of one, until one
//! reaches k_min matches. Its numpy reference is
//! `references.search_sequentially_numpy`, a loop over
//! `prefilter.search`.

use std::slice::{from_raw_parts, from_raw_parts_mut};

use alignment_search::{
    BestHypothesis, BestOutputs, Hypothesis, MinutiaSets, Search, Tolerances, Transform,
};
use rigid::Minutiae;

use crate::{BEST_LENGTH, N_FOUND_COUNTS};

/// The candidates (`candidate_i`, `candidate_j`, each `n_candidates` long,
/// indices into the alignment sets) in their order; a candidate with an
/// index below 0 keeps its place and is not verified. Each other candidate
/// is counted, refined once and refined until stable, as a list of one.
///
/// Outputs: `position` (1): the place, from 1, of the first candidate whose
/// match count reaches `k_min`, or 0 when none does; for that candidate
/// `best_output` (4), `counts` (2) and `best_matched_j` (n1), as
/// `ref_hyp_search` writes them. Returns 0; 1 when a set is empty; 2 when
/// an index is out of range.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_sequential_search(
    n_minutiae_a: usize,
    n_minutiae_b: usize,
    positions_a: *const f64,
    directions_a: *const f64,
    positions_b: *const f64,
    directions_b: *const f64,
    tolerance_px: f64,
    tolerance_deg: f64,
    n_candidates: usize,
    candidate_i: *const i64,
    candidate_j: *const i64,
    k_min: i64,
    position: *mut i64,
    best_output: *mut f64,
    counts: *mut i64,
    best_matched_j: *mut i64,
) -> i32 {
    if n_minutiae_a == 0 || n_minutiae_b == 0 {
        return 1;
    }
    let candidates = (
        from_raw_parts(candidate_i, n_candidates),
        from_raw_parts(candidate_j, n_candidates),
    );
    if !is_each_in_range(candidates, (n_minutiae_a, n_minutiae_b)) {
        return 2;
    }
    let minutiae_a = Minutiae::from_raw(n_minutiae_a, positions_a, directions_a);
    let minutiae_b = Minutiae::from_raw(n_minutiae_b, positions_b, directions_b);
    let tolerances = Tolerances::new(tolerance_px, tolerance_deg);
    let mut search = Search::new(MinutiaSets::new(minutiae_a, minutiae_b), tolerances);
    *position = 0;
    if let Some((place, best)) = find_first_reaching(&mut search, candidates, k_min) {
        *position = place as i64;
        write_best(&best, (best_output, counts, best_matched_j), n_minutiae_a);
    }
    0
}

/// The verification of a candidate into the C arrays (best, counts,
/// best_matched_j), as `ref_hyp_search` writes them.
unsafe fn write_best(
    best: &BestHypothesis,
    outputs: (*mut f64, *mut i64, *mut i64),
    n_minutiae_a: usize,
) {
    best.write_with_position(&mut BestOutputs {
        best: from_raw_parts_mut(outputs.0, BEST_LENGTH),
        counts: from_raw_parts_mut(outputs.1, N_FOUND_COUNTS),
        best_matched_j: from_raw_parts_mut(outputs.2, n_minutiae_a),
    });
}

/// The place, from 1, and the verification of the first candidate whose
/// match count reaches `k_min`.
fn find_first_reaching(
    search: &mut Search,
    (candidate_i, candidate_j): (&[i64], &[i64]),
    k_min: i64,
) -> Option<(usize, BestHypothesis)> {
    let n_minutiae_b = search.sets.minutiae_b.count_minutiae();
    for (place, (&i, &j)) in candidate_i.iter().zip(candidate_j).enumerate() {
        if i < 0 || j < 0 {
            continue;
        }
        let (i, j) = (i as usize, j as usize);
        let hypothesis = Hypothesis {
            initial: Transform::from_pair(&search.sets, i, j),
            tie_key: i * n_minutiae_b + j,
        };
        let best = search.search_list(&[hypothesis]);
        if best.score.n_matches >= k_min {
            return Some((place + 1, best));
        }
    }
    None
}

/// True when each index lies below its set size; an index below 0 marks a
/// candidate outside the alignment sets.
fn is_each_in_range((candidate_i, candidate_j): (&[i64], &[i64]), sizes: (usize, usize)) -> bool {
    candidate_i.iter().all(|&i| i < sizes.0 as i64)
        && candidate_j.iter().all(|&j| j < sizes.1 as i64)
}
