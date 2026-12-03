//! The E0 search over every minutia pair, its exclusive support and its
//! candidates (`alignment._search_with_numpy`).

use std::cmp::Ordering;
use std::collections::HashSet;

use alignment_search::{
    BestHypothesis, BestOutputs, Leader, MatchSet, RankKey, Score, Search, Transform,
};
use rigid::wrap_angle;

/// Rotation, tx, ty.
pub(crate) const TRANSFORM_LENGTH: usize = 3;
/// The match count and the exclusive support of a candidate.
pub(crate) const N_CANDIDATE_COUNTS: usize = 2;

/// The arrays of `gt_search` that receive the candidates: `transforms`
/// (n_candidates, 3), `counts` (n_candidates, 2) and `matched_j`
/// (n_candidates, n1).
pub(crate) struct CandidateOutputs<'a> {
    pub(crate) transforms: &'a mut [f64],
    pub(crate) counts: &'a mut [i64],
    pub(crate) matched_j: &'a mut [i64],
}

/// An E0 search: every hypothesis after `count_and_refine`, the best one
/// after its last refinement, and the exclusive support of each hypothesis
/// against the best one.
pub(crate) struct ExhaustiveSearch {
    table: HypothesisTable,
    best: BestHypothesis,
    exclusive_support: Vec<i64>,
}

/// `alignment.search_hypotheses` over every minutia pair.
pub(crate) fn search_every_pair(mut search: Search) -> ExhaustiveSearch {
    let table = count_every_pair(&mut search);
    let first = table.find_first();
    let best = search.refine_best(Leader {
        rank_key: table.get_rank_key(first),
        position: first,
        transform: table.transforms[first],
        matched_j: table.get_matched_row(first).to_vec(),
    });
    let exclusive_support = table.count_exclusive_support(&best.match_set.matched_j);
    ExhaustiveSearch {
        table,
        best,
        exclusive_support,
    }
}

/// Every minutia pair (i, j) gives the hypothesis h = i n2 + j; each is
/// counted and refined once.
fn count_every_pair(search: &mut Search) -> HypothesisTable {
    let n_minutiae_a = search.sets.minutiae_a.count_minutiae();
    let n_minutiae_b = search.sets.minutiae_b.count_minutiae();
    let mut table = HypothesisTable::new(n_minutiae_a, n_minutiae_b);
    let mut match_set = MatchSet::new(n_minutiae_a);
    for hypothesis in 0..n_minutiae_a * n_minutiae_b {
        let (i, j) = (hypothesis / n_minutiae_b, hypothesis % n_minutiae_b);
        let initial = Transform::from_pair(&search.sets, i, j);
        let counted_hypothesis = search.count_and_refine(initial, &mut match_set);
        table.transforms.push(counted_hypothesis.transform);
        table.scores.push(counted_hypothesis.score);
        table.matched_j.extend_from_slice(&match_set.matched_j);
    }
    table
}

impl ExhaustiveSearch {
    /// Write the best transform and its RMS, its match count, the largest
    /// exclusive support against it and its match set; then the candidates,
    /// when there are outputs for them, and their number.
    pub(crate) fn write(
        &self,
        outputs: &mut BestOutputs,
        candidate_outputs: Option<CandidateOutputs>,
    ) {
        self.best.write(outputs);
        outputs.counts[1] = *self.exclusive_support.iter().max().unwrap();
        outputs.counts[2] = 0;
        if let Some(candidate_outputs) = candidate_outputs {
            outputs.counts[2] = self.write_candidates(candidate_outputs) as i64;
        }
    }

    /// Write the candidates (`list_candidates`) into the outputs; return
    /// their number.
    fn write_candidates(&self, mut outputs: CandidateOutputs) -> usize {
        let n_candidates = outputs.counts.len() / N_CANDIDATE_COUNTS;
        let candidates = self.list_candidates(n_candidates);
        for (position, &hypothesis) in candidates.iter().enumerate() {
            self.write_candidate(&mut outputs, position, hypothesis);
        }
        candidates.len()
    }

    /// Up to `n_candidates` hypotheses with distinct match sets: the largest
    /// exclusive support first, then the E0 order.
    fn list_candidates(&self, n_candidates: usize) -> Vec<usize> {
        let rank = self.table.rank_in_e0_order();
        let mut by_support: Vec<usize> = (0..rank.len()).collect();
        by_support.sort_unstable_by_key(|&hypothesis| {
            (-self.exclusive_support[hypothesis], rank[hypothesis])
        });
        self.table
            .skip_repeated_match_sets(&by_support, n_candidates)
    }

    fn write_candidate(&self, outputs: &mut CandidateOutputs, position: usize, hypothesis: usize) {
        let transform = &self.table.transforms[hypothesis];
        let start = TRANSFORM_LENGTH * position;
        outputs.transforms[start] = wrap_angle(transform.rotation_deg);
        outputs.transforms[start + 1] = transform.tx_px;
        outputs.transforms[start + 2] = transform.ty_px;
        outputs.counts[N_CANDIDATE_COUNTS * position] = self.table.scores[hypothesis].n_matches;
        outputs.counts[N_CANDIDATE_COUNTS * position + 1] = self.exclusive_support[hypothesis];
        let n_minutiae_a = self.table.n_minutiae_a;
        let matched_row = &mut outputs.matched_j[position * n_minutiae_a..][..n_minutiae_a];
        for (output, &j) in matched_row
            .iter_mut()
            .zip(self.table.get_matched_row(hypothesis))
        {
            *output = j as i64;
        }
    }
}

/// Every hypothesis of an E0 search after `count_and_refine`: its
/// transform, its score and its match set, a row of `matched_j` (h, n1).
struct HypothesisTable {
    n_minutiae_a: usize,
    transforms: Vec<Transform>,
    scores: Vec<Score>,
    matched_j: Vec<i32>,
}

impl HypothesisTable {
    fn new(n_minutiae_a: usize, n_minutiae_b: usize) -> HypothesisTable {
        let n_hypotheses = n_minutiae_a * n_minutiae_b;
        HypothesisTable {
            n_minutiae_a,
            transforms: Vec::with_capacity(n_hypotheses),
            scores: Vec::with_capacity(n_hypotheses),
            matched_j: Vec::with_capacity(n_hypotheses * n_minutiae_a),
        }
    }

    fn get_matched_row(&self, hypothesis: usize) -> &[i32] {
        &self.matched_j[hypothesis * self.n_minutiae_a..][..self.n_minutiae_a]
    }

    /// The key of the hypothesis h in the E0 order: its score, then h.
    fn get_rank_key(&self, hypothesis: usize) -> RankKey {
        RankKey {
            score: self.scores[hypothesis],
            tie_key: hypothesis,
        }
    }

    /// The first hypothesis in the E0 order.
    fn find_first(&self) -> usize {
        let mut best = 0;
        for hypothesis in 1..self.scores.len() {
            if self
                .get_rank_key(hypothesis)
                .is_before(&self.get_rank_key(best))
            {
                best = hypothesis;
            }
        }
        best
    }

    /// For each hypothesis, its matches that the best match set does not
    /// share.
    fn count_exclusive_support(&self, best_matched_j: &[i32]) -> Vec<i64> {
        let count_exclusive = |hypothesis: usize| -> i64 {
            let n_shared = count_shared(self.get_matched_row(hypothesis), best_matched_j);
            self.scores[hypothesis].n_matches - n_shared as i64
        };
        (0..self.scores.len()).map(count_exclusive).collect()
    }

    /// The position of each hypothesis in the E0 order.
    fn rank_in_e0_order(&self) -> Vec<usize> {
        let mut order: Vec<usize> = (0..self.scores.len()).collect();
        order.sort_unstable_by(|&first, &second| self.compare_in_e0_order(first, second));
        let mut rank = vec![0usize; order.len()];
        for (position, &hypothesis) in order.iter().enumerate() {
            rank[hypothesis] = position;
        }
        rank
    }

    fn compare_in_e0_order(&self, first: usize, second: usize) -> Ordering {
        if self
            .get_rank_key(first)
            .is_before(&self.get_rank_key(second))
        {
            Ordering::Less
        } else if first == second {
            Ordering::Equal
        } else {
            Ordering::Greater
        }
    }

    /// The hypotheses of `order` whose match set no earlier one has, at most
    /// `n_kept`.
    fn skip_repeated_match_sets(&self, order: &[usize], n_kept: usize) -> Vec<usize> {
        let mut seen: HashSet<&[i32]> = HashSet::new();
        let mut kept = Vec::new();
        for &hypothesis in order {
            if kept.len() == n_kept {
                break;
            }
            if seen.insert(self.get_matched_row(hypothesis)) {
                kept.push(hypothesis);
            }
        }
        kept
    }
}

/// The matches of a hypothesis that the best match set has too.
fn count_shared(matched_row: &[i32], best_matched_j: &[i32]) -> usize {
    let is_shared =
        |(&hypothesis_j, &best_j): (&i32, &i32)| hypothesis_j >= 0 && hypothesis_j == best_j;
    matched_row
        .iter()
        .zip(best_matched_j)
        .filter(|&pair| is_shared(pair))
        .count()
}
