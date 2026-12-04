//! The kernels of the reference methods: Jiang-Yau local structures
//! (`jiang_yau`) and Hough registration (`hough`) of `docs/references.md`,
//! with the E4 verification of given hypotheses; the local similarity of
//! the Minutia Cylinder-Code (`mcc`, with `hull`) of
//! `docs/references-mcc.md`; the centroid order of the IBM patent (`ibm`)
//! and M3gl (`m3gl`) of `docs/references-ibm-m3gl.md`, and the sequential
//! reading of an order (`sequential`). Python loads this
//! library with ctypes (`implementation/references/references.py`,
//! `mcc.py`, `ibm.py` and `m3gl.py`), whose numpy code is the reference
//! that `make reference-backends` compares bit for bit.
//!
//! The verification is the search of `alignment_search`
//! (`implementation/alignment/kernel_search/`); the arithmetic is that of
//! `rigid` (`implementation/common/kernel/`).

pub mod hough;
pub mod hull;
pub mod ibm;
pub mod jiang_yau;
pub mod m3gl;
pub mod mcc;
pub mod sequential;

use std::slice::{from_raw_parts, from_raw_parts_mut};

use alignment_search::{BestOutputs, Hypothesis, MinutiaSets, Search, Tolerances, Transform};
use rigid::Minutiae;

/// The best transform (rotation, tx, ty), then its RMS.
pub(crate) const BEST_LENGTH: usize = 4;
/// The match count and the position of the best hypothesis.
pub(crate) const N_FOUND_COUNTS: usize = 2;

/// The E4 verification of `n_hypotheses` given hypotheses
/// (`initial_rotations_deg`, `initial_tx_px`, `initial_ty_px`): each is
/// counted, refined once when it has two matches or more, and counted
/// again. The best one (more matches, then the smaller RMS, then the earlier
/// hypothesis) is refined until its match set is stable, at most 3 passes.
///
/// Outputs: `best_output` (4): the wrapped rotation, the translation and the
/// RMS; `counts` (2): the match count and the position of its hypothesis;
/// `best_matched_j` (n1). Returns 0; 1 when a set or the list is empty.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_hyp_search(
    n_minutiae_a: usize,
    n_minutiae_b: usize,
    positions_a: *const f64,
    directions_a: *const f64,
    positions_b: *const f64,
    directions_b: *const f64,
    tolerance_px: f64,
    tolerance_deg: f64,
    n_hypotheses: usize,
    initial_rotations_deg: *const f64,
    initial_tx_px: *const f64,
    initial_ty_px: *const f64,
    best_output: *mut f64,
    counts: *mut i64,
    best_matched_j: *mut i64,
) -> i32 {
    if n_minutiae_a == 0 || n_minutiae_b == 0 || n_hypotheses == 0 {
        return 1;
    }
    let given = GivenTransforms {
        rotations_deg: from_raw_parts(initial_rotations_deg, n_hypotheses),
        tx_px: from_raw_parts(initial_tx_px, n_hypotheses),
        ty_px: from_raw_parts(initial_ty_px, n_hypotheses),
    };
    let minutiae_a = Minutiae::from_raw(n_minutiae_a, positions_a, directions_a);
    let minutiae_b = Minutiae::from_raw(n_minutiae_b, positions_b, directions_b);
    let tolerances = Tolerances::new(tolerance_px, tolerance_deg);
    let mut search = Search::new(MinutiaSets::new(minutiae_a, minutiae_b), tolerances);
    search
        .search_list(&given.list_hypotheses())
        .write_with_position(&mut BestOutputs {
            best: from_raw_parts_mut(best_output, BEST_LENGTH),
            counts: from_raw_parts_mut(counts, N_FOUND_COUNTS),
            best_matched_j: from_raw_parts_mut(best_matched_j, n_minutiae_a),
        });
    0
}

/// The hypotheses that `ref_hyp_search` gets, each n_hypotheses long.
struct GivenTransforms<'a> {
    rotations_deg: &'a [f64],
    tx_px: &'a [f64],
    ty_px: &'a [f64],
}

impl GivenTransforms<'_> {
    /// The hypotheses in their order; a tie goes to the earlier one.
    fn list_hypotheses(&self) -> Vec<Hypothesis> {
        let make_hypothesis = |position: usize| Hypothesis {
            initial: Transform::new(
                self.rotations_deg[position],
                self.tx_px[position],
                self.ty_px[position],
            ),
            tie_key: position,
        };
        (0..self.rotations_deg.len()).map(make_hypothesis).collect()
    }
}
