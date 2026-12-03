//! The E0 match rule, its refinement and the search of a list of
//! hypotheses, as `implementation/alignment/alignment.py` defines them. The
//! kernels of E0 (`implementation/alignment/kernel/`), of E4
//! (`implementation/alignment/kernel_prefilter/`) and of the reference
//! verification (`implementation/references/kernel/`) share them, so that
//! each hypothesis has the arithmetic of the E0 search bit for bit.
//!
//! The arithmetic is that of `rigid`, in the order of the numpy
//! code. In a count, a row keeps the smallest distance, then the lowest j; a
//! column keeps the smallest distance, then the lowest i; a pair matches
//! when both agree. The two means of a refinement are plain sums, from 0.
//!
//! A grid over the second set, with cells a little larger than
//! `tolerance_px`, gives every pair within `tolerance_px`. The exact test
//! runs on those pairs only.

mod grid;
mod hypothesis;
mod match_set;
mod minutia_sets;
mod nearest_pairs;
mod search;
mod transform;

pub use grid::NEIGHBOUR_STEPS;
pub use hypothesis::{BestHypothesis, BestOutputs, CountedHypothesis, Hypothesis, Leader};
pub use match_set::{count_matches, MatchSet, RankKey, Score};
pub use minutia_sets::{MinutiaSets, Tolerances};
pub use nearest_pairs::is_nearer;
pub use search::{Search, MAX_REFINEMENT_PASSES, MIN_MATCHES_TO_REFINE};
pub use transform::Transform;
