//! The hypotheses of a search: a hypothesis of a list, after its count, as
//! the leader of the E0 order, and as the best one after its last
//! refinement.

use rigid::wrap_angle;

use crate::{MatchSet, RankKey, Score, Transform};

/// A hypothesis of a list: its initial transform and the key that breaks a
/// tie in the E0 order.
pub struct Hypothesis {
    pub initial: Transform,
    pub tie_key: usize,
}

/// A hypothesis after `Search::count_and_refine`: its last transform and
/// its score.
pub struct CountedHypothesis {
    pub transform: Transform,
    pub score: Score,
}

/// The first hypothesis in the E0 order, before its last refinement: its
/// rank key, its position in the list, its transform and its match set.
pub struct Leader {
    pub rank_key: RankKey,
    pub position: usize,
    pub transform: Transform,
    pub matched_j: Vec<i32>,
}

impl Leader {
    /// The leader before the first count. It has -1 matches, so the first
    /// counted hypothesis takes its place.
    pub(crate) fn new(n_minutiae_a: usize) -> Leader {
        let score = Score {
            n_matches: -1,
            rms_px: f64::INFINITY,
        };
        Leader {
            rank_key: RankKey {
                score,
                tie_key: usize::MAX,
            },
            position: 0,
            transform: Transform::new(0.0, 0.0, 0.0),
            matched_j: vec![-1; n_minutiae_a],
        }
    }
}

/// The best hypothesis of a search after its last refinement.
pub struct BestHypothesis {
    pub position: usize,
    pub transform: Transform,
    pub match_set: MatchSet,
    pub score: Score,
}

/// The arrays of a kernel that receive the best hypothesis: `best` (4),
/// `counts` (2 or more) and `best_matched_j` (n1).
pub struct BestOutputs<'a> {
    pub best: &'a mut [f64],
    pub counts: &'a mut [i64],
    pub best_matched_j: &'a mut [i64],
}

impl BestHypothesis {
    /// Write the wrapped rotation, the translation and the RMS into `best`,
    /// the match count into `counts[0]` and the match set into
    /// `best_matched_j`.
    pub fn write(&self, outputs: &mut BestOutputs) {
        outputs.best[0] = wrap_angle(self.transform.rotation_deg);
        outputs.best[1] = self.transform.tx_px;
        outputs.best[2] = self.transform.ty_px;
        outputs.best[3] = self.score.rms_px;
        outputs.counts[0] = self.score.n_matches;
        let matched_j = &self.match_set.matched_j;
        for (output, &j) in outputs.best_matched_j.iter_mut().zip(matched_j) {
            *output = j as i64;
        }
    }

    /// `write`, and the position of the hypothesis in its list into
    /// `counts[1]`.
    pub fn write_with_position(&self, outputs: &mut BestOutputs) {
        self.write(outputs);
        outputs.counts[1] = self.position as i64;
    }
}
