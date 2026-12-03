//! The search of E0 restricted to a list of candidate minutia pairs: E4 of
//! `experiments/E2E3-DB1A.toml`. Python loads this library with ctypes
//! (`implementation/alignment/prefilter.py`).
//!
//! The count, the refinement and the order of the hypotheses are those of
//! `alignment_search` (`implementation/alignment/kernel_search/`), which the
//! E0 kernel uses too, so that each hypothesis has the arithmetic of the E0
//! search bit for bit.

use std::slice::{from_raw_parts, from_raw_parts_mut};

use alignment_search::{BestOutputs, Hypothesis, MinutiaSets, Search, Tolerances, Transform};
use rigid::Minutiae;

/// The best transform (rotation, tx, ty), then its RMS.
const BEST_LENGTH: usize = 4;
/// The match count and the position of the best candidate.
const N_FOUND_COUNTS: usize = 2;

/// `alignment.search` restricted to the candidates
/// (candidate_i[k], candidate_j[k]).
///
/// Each candidate gives one hypothesis: counted, refined once when it has
/// two matches or more, and counted again. The best one in the E0 order
/// (more matches, then the smaller RMS, then the lower i, then the lower j)
/// is refined until its match set is stable, at most 3 passes.
///
/// Inputs: `positions_a` (n1, 2), `directions_a` (n1), `positions_b` (n2, 2),
/// `directions_b` (n2), the tolerances, and `n_candidates` candidates
/// `candidate_i` and `candidate_j`, indices into the two sets.
/// Outputs: `best_output` (4): the wrapped rotation, the translation and the
/// RMS of the best transform; `counts` (2): its match count and the position
/// of its candidate; `best_matched_j` (n1). Returns 0; 1 when a set or the
/// list is empty; 2 when an index is out of range.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn pf_search(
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
    best_output: *mut f64,
    counts: *mut i64,
    best_matched_j: *mut i64,
) -> i32 {
    if n_minutiae_a == 0 || n_minutiae_b == 0 || n_candidates == 0 {
        return 1;
    }
    let minutiae_a = Minutiae::from_raw(n_minutiae_a, positions_a, directions_a);
    let minutiae_b = Minutiae::from_raw(n_minutiae_b, positions_b, directions_b);
    let sets = MinutiaSets::new(minutiae_a, minutiae_b);
    let candidate_i = from_raw_parts(candidate_i, n_candidates);
    let candidate_j = from_raw_parts(candidate_j, n_candidates);
    let Some(hypotheses) = list_pair_hypotheses(&sets, candidate_i, candidate_j) else {
        return 2;
    };
    let mut search = Search::new(sets, Tolerances::new(tolerance_px, tolerance_deg));
    search
        .search_list(&hypotheses)
        .write_with_position(&mut BestOutputs {
            best: from_raw_parts_mut(best_output, BEST_LENGTH),
            counts: from_raw_parts_mut(counts, N_FOUND_COUNTS),
            best_matched_j: from_raw_parts_mut(best_matched_j, n_minutiae_a),
        });
    0
}

/// The hypothesis of each candidate pair (i, j), in the E0 order of the
/// hypothesis h = i n2 + j; none when an index is out of range.
fn list_pair_hypotheses(
    sets: &MinutiaSets,
    candidate_i: &[i64],
    candidate_j: &[i64],
) -> Option<Vec<Hypothesis>> {
    let n_minutiae_b = sets.minutiae_b.count_minutiae();
    if !(is_each_in_range(candidate_i, sets.minutiae_a.count_minutiae())
        && is_each_in_range(candidate_j, n_minutiae_b))
    {
        return None;
    }
    let make_hypothesis = |(&i, &j): (&i64, &i64)| {
        let (i, j) = (i as usize, j as usize);
        Hypothesis {
            initial: Transform::from_pair(sets, i, j),
            tie_key: i * n_minutiae_b + j,
        }
    };
    Some(
        candidate_i
            .iter()
            .zip(candidate_j)
            .map(make_hypothesis)
            .collect(),
    )
}

/// True when each of `indices` lies in 0..n_minutiae.
fn is_each_in_range(indices: &[i64], n_minutiae: usize) -> bool {
    indices
        .iter()
        .all(|&index| index >= 0 && (index as usize) < n_minutiae)
}
