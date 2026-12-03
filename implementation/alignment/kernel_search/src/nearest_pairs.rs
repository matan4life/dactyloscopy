//! The nearest pairs of a count.

use crate::MatchSet;

/// For each minutia of a, the nearest minutia of b offered so far, and for
/// each minutia of b, the nearest minutia of a.
pub(crate) struct NearestPairs {
    row_distance_px: Vec<f64>,
    row_nearest_j: Vec<usize>,
    column_distance_px: Vec<f64>,
    column_nearest_i: Vec<usize>,
}

impl NearestPairs {
    pub(crate) fn new(n_minutiae_a: usize, n_minutiae_b: usize) -> NearestPairs {
        NearestPairs {
            row_distance_px: vec![f64::INFINITY; n_minutiae_a],
            row_nearest_j: vec![usize::MAX; n_minutiae_a],
            column_distance_px: vec![f64::INFINITY; n_minutiae_b],
            column_nearest_i: vec![usize::MAX; n_minutiae_b],
        }
    }

    pub(crate) fn reset(&mut self) {
        self.row_distance_px.fill(f64::INFINITY);
        self.row_nearest_j.fill(usize::MAX);
        self.column_distance_px.fill(f64::INFINITY);
        self.column_nearest_i.fill(usize::MAX);
    }

    /// Offer the pair (i, j): a row keeps the smallest distance, then the
    /// lowest j; a column keeps the smallest distance, then the lowest i.
    pub(crate) fn offer(&mut self, i: usize, j: usize, distance_px: f64) {
        if is_nearer(
            (distance_px, j),
            (self.row_distance_px[i], self.row_nearest_j[i]),
        ) {
            self.row_distance_px[i] = distance_px;
            self.row_nearest_j[i] = j;
        }
        if is_nearer(
            (distance_px, i),
            (self.column_distance_px[j], self.column_nearest_i[j]),
        ) {
            self.column_distance_px[j] = distance_px;
            self.column_nearest_i[j] = i;
        }
    }

    /// Write into `match_set` the pairs whose row and column agree.
    pub(crate) fn write_mutual_pairs(&self, match_set: &mut MatchSet) {
        for i in 0..self.row_nearest_j.len() {
            let j = self.row_nearest_j[i];
            let is_mutual = j != usize::MAX && self.column_nearest_i[j] == i;
            match_set.matched_j[i] = if is_mutual { j as i32 } else { -1 };
            match_set.match_distance_px[i] = if is_mutual {
                self.row_distance_px[i]
            } else {
                0.0
            };
        }
    }
}

/// True when `offered` (distance, index) is nearer than `kept`: a smaller
/// distance, then a lower index.
pub fn is_nearer(offered: (f64, usize), kept: (f64, usize)) -> bool {
    offered.0 < kept.0 || (offered.0 == kept.0 && offered.1 < kept.1)
}
