//! Hough registration: the votes of every minutia pair for a transform,
//! and the peaks of the votes (`docs/references.md`).

use std::collections::HashMap;
use std::slice::from_raw_parts_mut;

use alignment_search::{MinutiaSets, Transform, NEIGHBOUR_STEPS};
use rigid::Minutiae;
use rigid::{call_cos, call_sin, sum_from_zero, DEGREES_PER_RADIAN, RADIANS_PER_DEGREE};

/// A Hough bin: rotation, x, y.
const BIN_LENGTH: usize = 3;
/// The bins of a 3 x 3 x 3 neighbourhood.
const N_NEIGHBOUR_BINS: usize = 27;

type Bin = (i64, i64, i64);

/// The votes of every pair (i, j), the bins, and the top `n_peaks` peaks with
/// their hypotheses, as `docs/references.md` defines them.
///
/// Inputs: `positions_a` (n1, 2), `directions_a` (n1), `positions_b` (n2, 2),
/// `directions_b` (n2), the bin sizes `b_theta` (degrees) and `b_t`
/// (pixels), `n_peaks`. Outputs, each n_peaks long: `peak_rotations_deg`,
/// `peak_tx_px`, `peak_ty_px` (the hypotheses), `votes` (the neighbourhood
/// votes); `bins` (n_peaks, 3); `n_out` (1): the number of peaks written.
/// Returns 0; 1 when a set is empty; 2 when a bin size is not positive.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_hough(
    n_minutiae_a: usize,
    n_minutiae_b: usize,
    positions_a: *const f64,
    directions_a: *const f64,
    positions_b: *const f64,
    directions_b: *const f64,
    b_theta: f64,
    b_t: f64,
    n_peaks: usize,
    peak_rotations_deg: *mut f64,
    peak_tx_px: *mut f64,
    peak_ty_px: *mut f64,
    votes: *mut i64,
    bins: *mut i64,
    n_out: *mut i64,
) -> i32 {
    *n_out = 0;
    if n_minutiae_a == 0 || n_minutiae_b == 0 {
        return 1;
    }
    if !(b_theta > 0.0 && b_t > 0.0) {
        return 2;
    }
    let minutiae_a = Minutiae::from_raw(n_minutiae_a, positions_a, directions_a);
    let minutiae_b = Minutiae::from_raw(n_minutiae_b, positions_b, directions_b);
    let sets = MinutiaSets::new(minutiae_a, minutiae_b);
    let pair_votes = vote_every_pair(&sets, &BinSizes::new(b_theta, b_t));
    let mut outputs = PeakOutputs {
        rotations_deg: from_raw_parts_mut(peak_rotations_deg, n_peaks),
        tx_px: from_raw_parts_mut(peak_tx_px, n_peaks),
        ty_px: from_raw_parts_mut(peak_ty_px, n_peaks),
        votes: from_raw_parts_mut(votes, n_peaks),
        bins: from_raw_parts_mut(bins, n_peaks * BIN_LENGTH),
    };
    *n_out = pair_votes.write_peaks(&mut outputs) as i64;
    0
}

/// The bin sizes of `docs/references.md`, `b_theta` (degrees) and `b_t`
/// (pixels), and the bins of the circular rotation axis.
struct BinSizes {
    b_theta: f64,
    b_t: f64,
    n_rotation_bins: i64,
}

impl BinSizes {
    fn new(b_theta: f64, b_t: f64) -> BinSizes {
        BinSizes {
            b_theta,
            b_t,
            n_rotation_bins: (360.0 / b_theta).ceil() as i64,
        }
    }
}

/// The arrays of `ref_hough`, each `n_peaks` long; `bins` (n_peaks, 3).
struct PeakOutputs<'a> {
    rotations_deg: &'a mut [f64],
    tx_px: &'a mut [f64],
    ty_px: &'a mut [f64],
    votes: &'a mut [i64],
    bins: &'a mut [i64],
}

/// The transform of every pair (i, j), at i n2 + j, and the pairs in each
/// bin.
struct Votes {
    transforms: Vec<Transform>,
    cells: HashMap<Bin, Vec<usize>>,
    n_rotation_bins: i64,
}

/// The transform of every pair (i, j) and its vote in its bin.
fn vote_every_pair(sets: &MinutiaSets, bin_sizes: &BinSizes) -> Votes {
    let n_minutiae_b = sets.minutiae_b.count_minutiae();
    let n_pairs = sets.minutiae_a.count_minutiae() * n_minutiae_b;
    let mut votes = Votes {
        transforms: Vec::with_capacity(n_pairs),
        cells: HashMap::new(),
        n_rotation_bins: bin_sizes.n_rotation_bins,
    };
    for pair_index in 0..n_pairs {
        let (i, j) = (pair_index / n_minutiae_b, pair_index % n_minutiae_b);
        let transform = Transform::from_pair(sets, i, j);
        let bin = find_bin(&transform, bin_sizes);
        votes.cells.entry(bin).or_default().push(pair_index);
        votes.transforms.push(transform);
    }
    votes
}

fn find_bin(transform: &Transform, bin_sizes: &BinSizes) -> Bin {
    let bin_rotation = (((transform.rotation_deg + 180.0) / bin_sizes.b_theta).floor() as i64)
        .rem_euclid(bin_sizes.n_rotation_bins);
    let bin_x = (transform.tx_px / bin_sizes.b_t).floor() as i64;
    let bin_y = (transform.ty_px / bin_sizes.b_t).floor() as i64;
    (bin_rotation, bin_x, bin_y)
}

impl Votes {
    /// Write the top peaks (`rank_peaks`) with their hypotheses into
    /// `outputs`; return their number.
    fn write_peaks(&self, outputs: &mut PeakOutputs) -> usize {
        let peaks = self.rank_peaks();
        let n_written = outputs.votes.len().min(peaks.len());
        for (peak, &(n_votes, key)) in peaks[..n_written].iter().enumerate() {
            let (rotation_deg, tx_px, ty_px) = self.compute_peak_transform(&key);
            outputs.rotations_deg[peak] = rotation_deg;
            outputs.tx_px[peak] = tx_px;
            outputs.ty_px[peak] = ty_px;
            outputs.votes[peak] = n_votes;
            outputs.bins[BIN_LENGTH * peak..][..BIN_LENGTH].copy_from_slice(&[key.0, key.1, key.2]);
        }
        n_written
    }

    /// Each bin that holds a pair, with the votes of its neighbourhood: the
    /// most votes first, then the lower bin.
    fn rank_peaks(&self) -> Vec<(i64, Bin)> {
        let mut peaks: Vec<(i64, Bin)> = self
            .cells
            .keys()
            .map(|key| (self.count_neighbourhood_votes(key), *key))
            .collect();
        peaks.sort_by(|first, second| second.0.cmp(&first.0).then(first.1.cmp(&second.1)));
        peaks
    }

    /// The pairs in the 3 x 3 x 3 neighbourhood of `key`.
    fn count_neighbourhood_votes(&self, key: &Bin) -> i64 {
        let count_cell = |bin: &Bin| self.cells.get(bin).map_or(0, |cell_pairs| cell_pairs.len());
        let n_votes: usize = list_neighbour_bins(key, self.n_rotation_bins)
            .iter()
            .map(count_cell)
            .sum();
        n_votes as i64
    }

    /// The mean transform of the pairs in the neighbourhood of `key`: the
    /// rotation from the pairwise sums of the sines and the cosines, the
    /// translation from the pairwise sums.
    fn compute_peak_transform(&self, key: &Bin) -> (f64, f64, f64) {
        let peak_pairs = self.list_neighbourhood_pairs(key);
        let (mut sines, mut cosines) = (Vec::new(), Vec::new());
        let (mut x_values, mut y_values) = (Vec::new(), Vec::new());
        for &pair_index in &peak_pairs {
            let transform = &self.transforms[pair_index];
            let rotation_rad = transform.rotation_deg * RADIANS_PER_DEGREE;
            sines.push(call_sin(rotation_rad));
            cosines.push(call_cos(rotation_rad));
            x_values.push(transform.tx_px);
            y_values.push(transform.ty_px);
        }
        let n_peak_pairs = peak_pairs.len() as f64;
        (
            sum_from_zero(&sines).atan2(sum_from_zero(&cosines)) * DEGREES_PER_RADIAN,
            sum_from_zero(&x_values) / n_peak_pairs,
            sum_from_zero(&y_values) / n_peak_pairs,
        )
    }

    /// The pairs in the neighbourhood of `key`, in index order.
    fn list_neighbourhood_pairs(&self, key: &Bin) -> Vec<usize> {
        let mut peak_pairs: Vec<usize> = Vec::new();
        for neighbour_bin in list_neighbour_bins(key, self.n_rotation_bins) {
            if let Some(cell_pairs) = self.cells.get(&neighbour_bin) {
                peak_pairs.extend_from_slice(cell_pairs);
            }
        }
        peak_pairs.sort();
        peak_pairs
    }
}

/// The bins of the 3 x 3 x 3 neighbourhood of `key`; the rotation axis is
/// circular with `n_rotation_bins` bins.
fn list_neighbour_bins(key: &Bin, n_rotation_bins: i64) -> Vec<Bin> {
    let mut rotation_bins = vec![
        (key.0 - 1).rem_euclid(n_rotation_bins),
        key.0,
        (key.0 + 1).rem_euclid(n_rotation_bins),
    ];
    rotation_bins.sort();
    rotation_bins.dedup();
    let mut bins = Vec::with_capacity(N_NEIGHBOUR_BINS);
    for &rotation_bin in &rotation_bins {
        for &(step_x, step_y) in &NEIGHBOUR_STEPS {
            bins.push((rotation_bin, key.1 + step_x, key.2 + step_y));
        }
    }
    bins
}
