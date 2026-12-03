//! The search of one pair of sets: the count, the refinement and the
//! search of a list of hypotheses.

use rigid::{build_rotation_matrix, rotate_point, sum_from_zero, wrap_angle, DEGREES_PER_RADIAN};

use crate::grid::Grid;
use crate::nearest_pairs::NearestPairs;
use crate::{
    count_matches, BestHypothesis, CountedHypothesis, Hypothesis, Leader, MatchSet, MinutiaSets,
    RankKey, Score, Tolerances, Transform,
};

/// `alignment.MAX_REFINEMENT_PASSES`.
pub const MAX_REFINEMENT_PASSES: usize = 3;
/// The matches that a hypothesis needs for a refinement.
pub const MIN_MATCHES_TO_REFINE: usize = 2;

/// The search of one pair of sets: the sets, the grid over the second set,
/// the tolerances and the arrays that each count reuses.
pub struct Search<'a> {
    pub sets: MinutiaSets<'a>,
    grid: Grid,
    tolerances: Tolerances,
    nearest: NearestPairs,
    sine_terms: Vec<f64>,
    cosine_terms: Vec<f64>,
    squares: Vec<f64>,
}

impl<'a> Search<'a> {
    pub fn new(sets: MinutiaSets<'a>, tolerances: Tolerances) -> Search<'a> {
        let n_minutiae_a = sets.minutiae_a.count_minutiae();
        let n_minutiae_b = sets.minutiae_b.count_minutiae();
        Search {
            grid: Grid::new(&sets.minutiae_b, tolerances.tolerance_px),
            nearest: NearestPairs::new(n_minutiae_a, n_minutiae_b),
            sine_terms: Vec::with_capacity(n_minutiae_a),
            cosine_terms: Vec::with_capacity(n_minutiae_a),
            squares: Vec::with_capacity(n_minutiae_a),
            sets,
            tolerances,
        }
    }

    /// The search of a list of hypotheses, not empty: each one is counted
    /// and refined once (`count_and_refine`); the first in the E0 order is
    /// refined until its match set is stable (`refine_best`).
    pub fn search_list(&mut self, hypotheses: &[Hypothesis]) -> BestHypothesis {
        let leader = self.find_leader(hypotheses);
        self.refine_best(leader)
    }

    /// The first hypothesis of the list in the E0 order, after
    /// `count_and_refine`.
    fn find_leader(&mut self, hypotheses: &[Hypothesis]) -> Leader {
        let mut match_set = MatchSet::new(self.sets.minutiae_a.count_minutiae());
        let mut leader = Leader::new(match_set.matched_j.len());
        for (position, hypothesis) in hypotheses.iter().enumerate() {
            let counted_hypothesis = self.count_and_refine(hypothesis.initial, &mut match_set);
            let rank_key = RankKey {
                score: counted_hypothesis.score,
                tie_key: hypothesis.tie_key,
            };
            if rank_key.is_before(&leader.rank_key) {
                leader.rank_key = rank_key;
                leader.position = position;
                leader.transform = counted_hypothesis.transform;
                leader.matched_j.copy_from_slice(&match_set.matched_j);
            }
        }
        leader
    }

    /// `alignment.count_and_refine` for one hypothesis: count it, refine it
    /// once when it has `MIN_MATCHES_TO_REFINE` matches or more, and count it
    /// again. `match_set` receives its last match set.
    pub fn count_and_refine(
        &mut self,
        initial: Transform,
        match_set: &mut MatchSet,
    ) -> CountedHypothesis {
        self.find_match_set(&initial, match_set);
        let mut transform = initial;
        if match_set.count_matches() >= MIN_MATCHES_TO_REFINE {
            transform = self.refine(&match_set.matched_j, &initial);
            self.find_match_set(&transform, match_set);
        }
        CountedHypothesis {
            transform,
            score: self.measure(match_set),
        }
    }

    /// `alignment.refine_best`: the best hypothesis, refined until its match
    /// set is stable, with its score.
    pub fn refine_best(&mut self, leader: Leader) -> BestHypothesis {
        let (transform, match_set) = self.refine_until_stable(leader.transform, leader.matched_j);
        let score = self.measure(&match_set);
        BestHypothesis {
            position: leader.position,
            transform,
            match_set,
            score,
        }
    }

    /// `transform` and its match set `matched_j`, refined until the match
    /// set is stable, at most `MAX_REFINEMENT_PASSES` passes.
    fn refine_until_stable(
        &mut self,
        mut transform: Transform,
        matched_j: Vec<i32>,
    ) -> (Transform, MatchSet) {
        let n_minutiae_a = matched_j.len();
        let mut current = MatchSet {
            matched_j,
            match_distance_px: vec![0.0; n_minutiae_a],
        };
        let mut next = MatchSet::new(n_minutiae_a);
        for _ in 0..MAX_REFINEMENT_PASSES {
            let refined_transform = self.refine(&current.matched_j, &transform);
            self.find_match_set(&refined_transform, &mut next);
            let is_stable = next.matched_j == current.matched_j;
            transform = refined_transform;
            std::mem::swap(&mut current, &mut next);
            if is_stable {
                break;
            }
        }
        (transform, current)
    }

    /// `alignment.find_match_sets` for one transform: the pairs that are
    /// nearest to each other and within both tolerances.
    pub fn find_match_set(&mut self, transform: &Transform, match_set: &mut MatchSet) {
        self.nearest.reset();
        for i in 0..self.sets.minutiae_a.count_minutiae() {
            self.offer_neighbours(transform, i);
        }
        self.nearest.write_mutual_pairs(match_set);
    }

    /// Offer each minutia of b near the minutia i of a, moved by
    /// `transform`, when the pair is within both tolerances.
    fn offer_neighbours(&mut self, transform: &Transform, i: usize) {
        let (x_a, y_a) = self.sets.minutiae_a.get_position(i);
        let (moved_x, moved_y) = transform.move_point(x_a, y_a);
        for &j in self.grid.list_near(moved_x, moved_y) {
            let j = j as usize;
            let (x_b, y_b) = self.sets.minutiae_b.get_position(j);
            let distance_px = (moved_x - x_b).hypot(moved_y - y_b);
            if self.is_within_tolerances(transform, (i, j), distance_px) {
                self.nearest.offer(i, j, distance_px);
            }
        }
    }

    fn is_within_tolerances(
        &self,
        transform: &Transform,
        (i, j): (usize, usize),
        distance_px: f64,
    ) -> bool {
        if !(distance_px <= self.tolerances.tolerance_px) {
            return false;
        }
        let turn_deg = self.sets.minutiae_b.directions[j] - self.sets.minutiae_a.directions[i];
        wrap_angle(turn_deg - transform.rotation_deg).abs() <= self.tolerances.tolerance_deg
    }

    /// `alignment.refine` for one hypothesis: one least-squares fit on its
    /// matches, or the transform as it is when it has fewer than
    /// `MIN_MATCHES_TO_REFINE`.
    pub fn refine(&mut self, matched_j: &[i32], transform: &Transform) -> Transform {
        let n_matches = count_matches(matched_j);
        if n_matches < MIN_MATCHES_TO_REFINE {
            return *transform;
        }
        let means = self.compute_matched_means(matched_j, n_matches as f64);
        let rotation_deg = self.fit_rotation(matched_j, &means);
        let matrix = build_rotation_matrix(rotation_deg);
        let (turned_x, turned_y) = rotate_point(&matrix, means.mean_a_x, means.mean_a_y);
        Transform {
            rotation_deg,
            matrix,
            tx_px: means.mean_b_x - turned_x,
            ty_px: means.mean_b_y - turned_y,
        }
    }

    /// The means of the matched minutiae of a and of their matches in b:
    /// plain sums from 0 over all minutiae of a, each weighted by 1 when it
    /// has a match and by 0 when it has none.
    fn compute_matched_means(&self, matched_j: &[i32], n_matches: f64) -> MatchedMeans {
        let (mut sum_a_x, mut sum_a_y, mut sum_b_x, mut sum_b_y) = (0.0, 0.0, 0.0, 0.0);
        for i in 0..matched_j.len() {
            let weight = weigh_match(matched_j[i]);
            let (x_a, y_a) = self.sets.minutiae_a.get_position(i);
            let (x_b, y_b) = self.get_matched_position(matched_j, i);
            sum_a_x += weight * x_a;
            sum_a_y += weight * y_a;
            sum_b_x += weight * x_b;
            sum_b_y += weight * y_b;
        }
        MatchedMeans {
            mean_a_x: sum_a_x / n_matches,
            mean_a_y: sum_a_y / n_matches,
            mean_b_x: sum_b_x / n_matches,
            mean_b_y: sum_b_y / n_matches,
        }
    }

    /// The rotation of the least-squares fit: the angle of the pairwise sums
    /// of the cross and the dot products of the centred pairs.
    fn fit_rotation(&mut self, matched_j: &[i32], means: &MatchedMeans) -> f64 {
        self.sine_terms.clear();
        self.cosine_terms.clear();
        for i in 0..matched_j.len() {
            let weight = weigh_match(matched_j[i]);
            let (x_a, y_a) = self.sets.minutiae_a.get_position(i);
            let (x_b, y_b) = self.get_matched_position(matched_j, i);
            let (centred_a_x, centred_a_y) = (x_a - means.mean_a_x, y_a - means.mean_a_y);
            let (centred_b_x, centred_b_y) = (x_b - means.mean_b_x, y_b - means.mean_b_y);
            let cross = centred_a_x * centred_b_y - centred_a_y * centred_b_x;
            let dot = centred_a_x * centred_b_x + centred_a_y * centred_b_y;
            self.sine_terms.push(weight * cross);
            self.cosine_terms.push(weight * dot);
        }
        let (sine_sum, cosine_sum) = (
            sum_from_zero(&self.sine_terms),
            sum_from_zero(&self.cosine_terms),
        );
        sine_sum.atan2(cosine_sum) * DEGREES_PER_RADIAN
    }

    /// The position in b of the match of the minutia i of a; the first
    /// minutia of b when it has none, as numpy indexes with 0.
    fn get_matched_position(&self, matched_j: &[i32], i: usize) -> (f64, f64) {
        let j = if matched_j[i] >= 0 {
            matched_j[i] as usize
        } else {
            0
        };
        self.sets.minutiae_b.get_position(j)
    }

    /// `alignment.count_matches_and_rms` for one match set.
    pub fn measure(&mut self, match_set: &MatchSet) -> Score {
        let n_matches = match_set.count_matches();
        self.squares.clear();
        let distances_px = &match_set.match_distance_px;
        self.squares.extend(
            distances_px
                .iter()
                .map(|&distance_px| distance_px * distance_px),
        );
        let rms_px = (sum_from_zero(&self.squares) / (n_matches.max(1) as f64)).sqrt();
        Score {
            n_matches: n_matches as i64,
            rms_px: if n_matches > 0 { rms_px } else { f64::INFINITY },
        }
    }
}

/// The means of a refinement, as `compute_matched_means` gives them.
struct MatchedMeans {
    mean_a_x: f64,
    mean_a_y: f64,
    mean_b_x: f64,
    mean_b_y: f64,
}

/// The weight of a minutia of a in a refinement: 1 with a match, 0 without.
fn weigh_match(j: i32) -> f64 {
    if j >= 0 {
        1.0
    } else {
        0.0
    }
}
