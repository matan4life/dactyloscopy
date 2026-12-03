//! Kernels of the E0 ground truth. Python loads this library with ctypes
//! (`implementation/alignment/kernels.py`).
//!
//! `gt_search` is `search` in `implementation/alignment/alignment.py`,
//! whole. `gt_count` is its match rule, `find_match_sets`, for many
//! hypotheses at once; the tests use it to check the rule on its own. The
//! match rule, the refinement and the arithmetic are those of
//! `alignment_search` (`implementation/alignment/kernel_search/`) and
//! `rigid` (`implementation/common/kernel/`).

mod exhaustive_search;

use std::slice::{from_raw_parts, from_raw_parts_mut};

use alignment_search::{BestOutputs, MatchSet, MinutiaSets, Search, Tolerances, Transform};
use rigid::Minutiae;

use exhaustive_search::{
    search_every_pair, CandidateOutputs, N_CANDIDATE_COUNTS, TRANSFORM_LENGTH,
};

/// The best transform (rotation, tx, ty), then its RMS.
const BEST_LENGTH: usize = 4;
/// n, n2 and the number of candidates found.
const N_SEARCH_COUNTS: usize = 3;
/// A rotation matrix, row by row.
const MATRIX_LENGTH: usize = 4;

/// The match sets of `n_hypotheses` hypotheses (`alignment.find_match_sets`).
///
/// Inputs, C order: `rotations_deg` (h), `rotation_matrices` (h, 2, 2) and
/// `translations_px` (h, 2) the hypotheses, `positions_a` (n1, 2) and
/// `directions_a` (n1) the first set, `positions_b` (n2, 2) and
/// `directions_b` (n2) the second set. h is `n_hypotheses`; n1 and n2 are
/// `n_minutiae_a` and `n_minutiae_b`.
/// Outputs: `matched_j` (h, n1) and `match_distance_px` (h, n1). Returns 0.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn gt_count(
    n_hypotheses: usize,
    n_minutiae_a: usize,
    n_minutiae_b: usize,
    rotations_deg: *const f64,
    rotation_matrices: *const f64,
    translations_px: *const f64,
    positions_a: *const f64,
    directions_a: *const f64,
    positions_b: *const f64,
    directions_b: *const f64,
    tolerance_px: f64,
    tolerance_deg: f64,
    matched_j: *mut i64,
    match_distance_px: *mut f64,
) -> i32 {
    let n_outputs = n_hypotheses * n_minutiae_a;
    let mut outputs = CountOutputs {
        matched_j: from_raw_parts_mut(matched_j, n_outputs),
        match_distance_px: from_raw_parts_mut(match_distance_px, n_outputs),
    };
    outputs.clear();
    if n_hypotheses == 0 || n_minutiae_a == 0 || n_minutiae_b == 0 {
        return 0;
    }
    let minutiae_a = Minutiae::from_raw(n_minutiae_a, positions_a, directions_a);
    let minutiae_b = Minutiae::from_raw(n_minutiae_b, positions_b, directions_b);
    let given = GivenTransforms {
        rotations_deg: from_raw_parts(rotations_deg, n_hypotheses),
        rotation_matrices: from_raw_parts(rotation_matrices, n_hypotheses * MATRIX_LENGTH),
        translations_px: from_raw_parts(translations_px, n_hypotheses * 2),
    };
    let tolerances = Tolerances::new(tolerance_px, tolerance_deg);
    let mut search = Search::new(MinutiaSets::new(minutiae_a, minutiae_b), tolerances);
    count_given(&mut search, &given, &mut outputs);
    0
}

/// `alignment.search` for one pair of sets, both not empty.
///
/// Inputs: `positions_a` (n1, 2), `directions_a` (n1), `positions_b` (n2, 2),
/// `directions_b` (n2), the tolerances, and `n_candidates`, the most
/// candidates to return.
/// Outputs: `best_output` (4): the wrapped rotation, the translation and the
/// RMS of the best transform; `counts` (3): its match count, the largest
/// exclusive support against it, and the number of candidates;
/// `best_matched_j` (n1); and for each candidate, `candidate_transforms`
/// (n_candidates, 3) its transform, `candidate_counts` (n_candidates, 2) its
/// match count and exclusive support, `candidate_matched_j` (n_candidates,
/// n1). Returns 0, or 1 when a set is empty.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn gt_search(
    n_minutiae_a: usize,
    n_minutiae_b: usize,
    positions_a: *const f64,
    directions_a: *const f64,
    positions_b: *const f64,
    directions_b: *const f64,
    tolerance_px: f64,
    tolerance_deg: f64,
    n_candidates: usize,
    best_output: *mut f64,
    counts: *mut i64,
    best_matched_j: *mut i64,
    candidate_transforms: *mut f64,
    candidate_counts: *mut i64,
    candidate_matched_j: *mut i64,
) -> i32 {
    if n_minutiae_a == 0 || n_minutiae_b == 0 {
        return 1;
    }
    let minutiae_a = Minutiae::from_raw(n_minutiae_a, positions_a, directions_a);
    let minutiae_b = Minutiae::from_raw(n_minutiae_b, positions_b, directions_b);
    let tolerances = Tolerances::new(tolerance_px, tolerance_deg);
    let search = Search::new(MinutiaSets::new(minutiae_a, minutiae_b), tolerances);
    let mut outputs = BestOutputs {
        best: from_raw_parts_mut(best_output, BEST_LENGTH),
        counts: from_raw_parts_mut(counts, N_SEARCH_COUNTS),
        best_matched_j: from_raw_parts_mut(best_matched_j, n_minutiae_a),
    };
    let candidate_outputs = (n_candidates > 0).then(|| CandidateOutputs {
        transforms: from_raw_parts_mut(candidate_transforms, n_candidates * TRANSFORM_LENGTH),
        counts: from_raw_parts_mut(candidate_counts, n_candidates * N_CANDIDATE_COUNTS),
        matched_j: from_raw_parts_mut(candidate_matched_j, n_candidates * n_minutiae_a),
    });
    search_every_pair(search).write(&mut outputs, candidate_outputs);
    0
}

/// The arrays that `gt_count` fills: `matched_j` (h, n1) and
/// `match_distance_px` (h, n1).
struct CountOutputs<'a> {
    matched_j: &'a mut [i64],
    match_distance_px: &'a mut [f64],
}

impl CountOutputs<'_> {
    /// Fill the outputs with no match.
    fn clear(&mut self) {
        self.matched_j.fill(-1);
        self.match_distance_px.fill(0.0);
    }
}

/// The hypotheses that `gt_count` gets: `rotations_deg` (h),
/// `rotation_matrices` (h, 2, 2) and `translations_px` (h, 2).
struct GivenTransforms<'a> {
    rotations_deg: &'a [f64],
    rotation_matrices: &'a [f64],
    translations_px: &'a [f64],
}

impl GivenTransforms<'_> {
    /// The transform of the hypothesis h, with the matrix that it gets.
    fn get_transform(&self, hypothesis: usize) -> Transform {
        let matrix = &self.rotation_matrices[MATRIX_LENGTH * hypothesis..][..MATRIX_LENGTH];
        Transform {
            rotation_deg: self.rotations_deg[hypothesis],
            matrix: [matrix[0], matrix[1], matrix[2], matrix[3]],
            tx_px: self.translations_px[2 * hypothesis],
            ty_px: self.translations_px[2 * hypothesis + 1],
        }
    }
}

/// The match set of each given hypothesis, into its row of the outputs.
fn count_given(search: &mut Search, given: &GivenTransforms, outputs: &mut CountOutputs) {
    let n_minutiae_a = search.sets.minutiae_a.count_minutiae();
    let mut match_set = MatchSet::new(n_minutiae_a);
    for hypothesis in 0..given.rotations_deg.len() {
        search.find_match_set(&given.get_transform(hypothesis), &mut match_set);
        let row = hypothesis * n_minutiae_a..(hypothesis + 1) * n_minutiae_a;
        let matched_row = &mut outputs.matched_j[row.clone()];
        for (output, &j) in matched_row.iter_mut().zip(&match_set.matched_j) {
            *output = j as i64;
        }
        outputs.match_distance_px[row].copy_from_slice(&match_set.match_distance_px);
    }
}
