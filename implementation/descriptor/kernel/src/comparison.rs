//! Steps 5 to 9 of `docs/descriptor.md`: the compatible neighbour pairs of
//! each anchor pair, their greedy matching, and the order of the anchor
//! pairs.

use crate::description::{Anchor, Description, Neighbour};
use crate::setting::Tolerances;
use crate::{MIN_REGION_MINUTIAE, TWO_PI};

/// The descriptions of a and b and the tolerances of step 5.
pub(crate) struct Comparison {
    pub(crate) description_a: Description,
    pub(crate) description_b: Description,
    pub(crate) tolerances: Tolerances,
}

/// An anchor pair of step 9, as full-list indices, with its result.
pub(crate) struct AnchorPairRow {
    pub(crate) match_ratio: f64,
    pub(crate) score_sum: f64,
    pub(crate) anchor_a: usize,
    pub(crate) anchor_b: usize,
    pub(crate) n_matched: usize,
}

/// A neighbour pair (k, l) and its score. k and l are region indices unless
/// a comment says they are full-list indices.
#[derive(Clone, Copy)]
pub(crate) struct NeighbourPair {
    pub(crate) score: f64,
    pub(crate) neighbour_a: usize,
    pub(crate) neighbour_b: usize,
}

/// The buffers that the matching of each anchor pair reuses.
#[derive(Default)]
struct MatchingBuffers {
    pairs: Vec<NeighbourPair>,
    is_free_a: Vec<bool>,
    is_free_b: Vec<bool>,
    taken: Vec<NeighbourPair>,
}

impl Comparison {
    /// Steps 5 to 9: every anchor pair, in the order of step 9; none when a
    /// region holds fewer than 2 minutiae.
    pub(crate) fn rank_anchor_pairs(&self) -> Vec<AnchorPairRow> {
        let (n_region_a, n_region_b) = self.count_region_minutiae();
        if n_region_a < MIN_REGION_MINUTIAE || n_region_b < MIN_REGION_MINUTIAE {
            return Vec::new();
        }
        let mut rows = Vec::with_capacity(n_region_a * n_region_b);
        let mut buffers = MatchingBuffers::default();
        for i in 0..n_region_a {
            for j in 0..n_region_b {
                rows.push(self.score_anchor_pair(i, j, &mut buffers));
            }
        }
        sort_anchor_pair_rows(&mut rows);
        rows
    }

    /// The neighbour pairs of the anchor pair (anchor_a, anchor_b), both
    /// full-list indices, in the order the matching takes them, as full-list
    /// indices; None when an anchor lies outside its region.
    pub(crate) fn match_full_list_anchors(
        &self,
        anchor_a: usize,
        anchor_b: usize,
    ) -> Option<Vec<NeighbourPair>> {
        let i = self.description_a.find_region_index(anchor_a)?;
        let j = self.description_b.find_region_index(anchor_b)?;
        let mut buffers = MatchingBuffers::default();
        self.match_anchor_pair(i, j, &mut buffers);
        Some(self.convert_to_full_list(&buffers.taken))
    }

    pub(crate) fn list_centres(&self) -> [f64; 4] {
        let (centre_a, centre_b) = (self.description_a.centre, self.description_b.centre);
        [centre_a[0], centre_a[1], centre_b[0], centre_b[1]]
    }

    /// [m_a, m_b, undefined angles of a, of b, anchor pairs].
    pub(crate) fn list_counts(&self, n_anchor_pairs: usize) -> [i64; 5] {
        let (n_region_a, n_region_b) = self.count_region_minutiae();
        [
            n_region_a as i64,
            n_region_b as i64,
            self.description_a.undefined_angles as i64,
            self.description_b.undefined_angles as i64,
            n_anchor_pairs as i64,
        ]
    }

    fn count_region_minutiae(&self) -> (usize, usize) {
        (
            self.description_a.count_region_minutiae(),
            self.description_b.count_region_minutiae(),
        )
    }

    /// Steps 5 to 8 for the anchor pair (i, j), region indices.
    fn score_anchor_pair(
        &self,
        i: usize,
        j: usize,
        buffers: &mut MatchingBuffers,
    ) -> AnchorPairRow {
        self.match_anchor_pair(i, j, buffers);
        let n_matched = buffers.taken.len();
        AnchorPairRow {
            match_ratio: self.compute_match_ratio(n_matched),
            score_sum: sum_scores(&buffers.taken),
            anchor_a: self.description_a.region_indices[i],
            anchor_b: self.description_b.region_indices[j],
            n_matched,
        }
    }

    /// Step 8: the matched pairs over the most that can be matched.
    fn compute_match_ratio(&self, n_matched: usize) -> f64 {
        let (n_region_a, n_region_b) = self.count_region_minutiae();
        n_matched as f64 / (n_region_a.min(n_region_b) - 1) as f64
    }

    /// Steps 5 to 7 for the anchor pair (i, j), region indices: `buffers.taken`
    /// receives the neighbour pairs in the order the matching takes them.
    fn match_anchor_pair(&self, i: usize, j: usize, buffers: &mut MatchingBuffers) {
        self.find_compatible_pairs(i, j, &mut buffers.pairs);
        let (n_region_a, n_region_b) = self.count_region_minutiae();
        buffers.match_greedily(n_region_a, n_region_b);
    }

    /// Steps 5 and 6 for the anchor pair (i, j), region indices: every
    /// compatible neighbour pair, sorted by score, then k, then l.
    fn find_compatible_pairs(&self, i: usize, j: usize, pairs: &mut Vec<NeighbourPair>) {
        pairs.clear();
        let anchor_b = self.description_b.view_anchor(j);
        for neighbour_a in self.description_a.view_anchor(i).list_neighbours() {
            self.collect_compatible_pairs(neighbour_a, &anchor_b, pairs);
        }
        sort_neighbour_pairs(pairs);
    }

    /// Steps 5 and 6 for neighbour k of anchor a and each neighbour l of
    /// anchor b.
    fn collect_compatible_pairs(
        &self,
        neighbour_a: Neighbour,
        anchor_b: &Anchor,
        pairs: &mut Vec<NeighbourPair>,
    ) {
        for neighbour_b in anchor_b.list_neighbours() {
            let Some(score) = score_neighbour_pair(neighbour_a, neighbour_b, self.tolerances)
            else {
                continue;
            };
            pairs.push(NeighbourPair {
                score,
                neighbour_a: neighbour_a.index,
                neighbour_b: neighbour_b.index,
            });
        }
    }

    fn convert_to_full_list(&self, pairs: &[NeighbourPair]) -> Vec<NeighbourPair> {
        pairs
            .iter()
            .map(|pair| NeighbourPair {
                score: pair.score,
                neighbour_a: self.description_a.region_indices[pair.neighbour_a],
                neighbour_b: self.description_b.region_indices[pair.neighbour_b],
            })
            .collect()
    }
}

/// Step 9: `match_ratio` descending, then `score_sum`, then anchor a, then
/// anchor b.
fn sort_anchor_pair_rows(rows: &mut [AnchorPairRow]) {
    rows.sort_by(|first, second| {
        second
            .match_ratio
            .partial_cmp(&first.match_ratio)
            .unwrap()
            .then(first.score_sum.partial_cmp(&second.score_sum).unwrap())
            .then(first.anchor_a.cmp(&second.anchor_a))
            .then(first.anchor_b.cmp(&second.anchor_b))
    });
}

/// `score_sum` of step 7: the scores in the order the matching takes them,
/// from 0.
fn sum_scores(taken: &[NeighbourPair]) -> f64 {
    let mut score_sum = 0.0_f64;
    for pair in taken {
        score_sum += pair.score;
    }
    score_sum
}

/// Steps 5 and 6 for one neighbour pair: its score, or None when the pair
/// is not compatible.
fn score_neighbour_pair(
    neighbour_a: Neighbour,
    neighbour_b: Neighbour,
    tolerances: Tolerances,
) -> Option<f64> {
    let distance_difference = (neighbour_a.distance_px - neighbour_b.distance_px).abs();
    if !(distance_difference <= tolerances.distance_px) {
        return None;
    }
    let raw_angle_difference = (neighbour_a.angle_rad - neighbour_b.angle_rad).abs();
    let angle_difference = raw_angle_difference.min(TWO_PI - raw_angle_difference);
    // written as `!(<=)` so that a NaN angle makes the pair incompatible
    if !(angle_difference <= tolerances.angle_rad) {
        return None;
    }
    Some(
        0.5 * (distance_difference / tolerances.distance_px
            + angle_difference / tolerances.angle_rad),
    )
}

/// Step 7's order: score, then k, then l.
fn sort_neighbour_pairs(pairs: &mut [NeighbourPair]) {
    pairs.sort_by(|first, second| {
        first
            .score
            .partial_cmp(&second.score)
            .unwrap()
            .then(first.neighbour_a.cmp(&second.neighbour_a))
            .then(first.neighbour_b.cmp(&second.neighbour_b))
    });
}

impl MatchingBuffers {
    /// Step 7: the greedy matching of the sorted `pairs`. `taken` receives,
    /// in order, each pair whose row and column are still free.
    fn match_greedily(&mut self, n_region_a: usize, n_region_b: usize) {
        self.reset(n_region_a, n_region_b);
        for &pair in &self.pairs {
            if !(self.is_free_a[pair.neighbour_a] && self.is_free_b[pair.neighbour_b]) {
                continue;
            }
            self.is_free_a[pair.neighbour_a] = false;
            self.is_free_b[pair.neighbour_b] = false;
            self.taken.push(pair);
        }
    }

    fn reset(&mut self, n_region_a: usize, n_region_b: usize) {
        self.is_free_a.clear();
        self.is_free_a.resize(n_region_a, true);
        self.is_free_b.clear();
        self.is_free_b.resize(n_region_b, true);
        self.taken.clear();
    }
}
