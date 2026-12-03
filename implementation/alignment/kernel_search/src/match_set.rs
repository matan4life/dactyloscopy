//! A match set, its score and the E0 order of the scores.

/// The match set of one hypothesis, as `alignment.find_match_sets` gives
/// it: `matched_j` (-1 for no match) and `match_distance_px` (0 for no match).
pub struct MatchSet {
    pub matched_j: Vec<i32>,
    pub match_distance_px: Vec<f64>,
}

impl MatchSet {
    /// The match set of `n_minutiae_a` minutiae without a match.
    pub fn new(n_minutiae_a: usize) -> MatchSet {
        MatchSet {
            matched_j: vec![-1; n_minutiae_a],
            match_distance_px: vec![0.0; n_minutiae_a],
        }
    }

    pub fn count_matches(&self) -> usize {
        count_matches(&self.matched_j)
    }
}

/// The match count and the residual RMS of a match set
/// (`alignment.count_matches_and_rms`). The RMS of no match is infinite.
#[derive(Clone, Copy)]
pub struct Score {
    pub n_matches: i64,
    pub rms_px: f64,
}

/// The key of a counted hypothesis in the E0 order: more matches, then the
/// smaller RMS, then the lower `tie_key`.
#[derive(Clone, Copy)]
pub struct RankKey {
    pub score: Score,
    pub tie_key: usize,
}

impl RankKey {
    pub fn is_before(&self, other: &RankKey) -> bool {
        if self.score.n_matches != other.score.n_matches {
            return self.score.n_matches > other.score.n_matches;
        }
        if self.score.rms_px != other.score.rms_px {
            return self.score.rms_px < other.score.rms_px;
        }
        self.tie_key < other.tie_key
    }
}

/// The number of matches in `matched_j`.
pub fn count_matches(matched_j: &[i32]) -> usize {
    matched_j.iter().filter(|&&j| j >= 0).count()
}
