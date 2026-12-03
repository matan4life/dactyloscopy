//! Steps 1 to 4 of `docs/descriptor.md` for one impression: the centre,
//! the region, and the distance and angle matrices of the region minutiae.

use std::f64::consts::PI;

use rigid::{compute_remainder, Minutiae, RADIANS_PER_DEGREE};

use crate::setting::DescriptionSetting;
use crate::{AROUND_CENTRE, FROM_X_AXIS, SQUARE, TWO_PI};

pub(crate) fn describe(
    minutiae: Minutiae,
    setting: DescriptionSetting,
    given_centre: Option<[f64; 2]>,
) -> Description {
    let centre = given_centre.unwrap_or_else(|| compute_mean_centre(minutiae));
    let region_indices = select_region_minutiae(minutiae, centre, setting);
    let region = RegionMinutiae {
        minutiae,
        region_indices: &region_indices,
        polar_angles: compute_polar_angles(minutiae, &region_indices, centre),
        angle: setting.angle,
    };
    let matrices = compute_matrices(&region);
    Description {
        region_indices,
        distances: matrices.distances,
        angles: matrices.angles,
        centre,
        undefined_angles: matrices.undefined_angles,
    }
}

/// Steps 1 to 4 for one impression. `region_indices` holds the full-list index of
/// each region minutia, in index order; the matrices are m x m, row-major.
pub(crate) struct Description {
    pub(crate) region_indices: Vec<usize>,
    pub(crate) distances: Vec<f64>,
    pub(crate) angles: Vec<f64>,
    pub(crate) centre: [f64; 2],
    pub(crate) undefined_angles: usize,
}

impl Description {
    pub(crate) fn count_region_minutiae(&self) -> usize {
        self.region_indices.len()
    }

    /// [m, undefined angles].
    pub(crate) fn list_counts(&self) -> [i64; 2] {
        [
            self.count_region_minutiae() as i64,
            self.undefined_angles as i64,
        ]
    }

    /// The region index of the minutia with full-list index `minutia`, or
    /// None when it lies outside the region.
    pub(crate) fn find_region_index(&self, minutia: usize) -> Option<usize> {
        self.region_indices
            .iter()
            .position(|&region_minutia| region_minutia == minutia)
    }

    /// Row `anchor` of both matrices.
    pub(crate) fn view_anchor(&self, anchor: usize) -> Anchor<'_> {
        let n_region = self.count_region_minutiae();
        let row = anchor * n_region..(anchor + 1) * n_region;
        Anchor {
            index: anchor,
            distances: &self.distances[row.clone()],
            angles: &self.angles[row],
        }
    }
}

/// The difference of two positions, in pixels.
#[derive(Clone, Copy)]
struct Offset {
    x: f64,
    y: f64,
}

impl Offset {
    fn is_zero(self) -> bool {
        self.x == 0.0 && self.y == 0.0
    }
}

/// Step 1: the mean of the positions of all minutiae.
fn compute_mean_centre(minutiae: Minutiae) -> [f64; 2] {
    let n_minutiae = minutiae.count_minutiae();
    let (mut sum_x, mut sum_y) = (0.0_f64, 0.0_f64);
    for minutia in 0..n_minutiae {
        sum_x += minutiae.positions[2 * minutia];
        sum_y += minutiae.positions[2 * minutia + 1];
    }
    [sum_x / n_minutiae as f64, sum_y / n_minutiae as f64]
}

/// Step 2: the full-list index of each minutia inside the region, in index
/// order.
fn select_region_minutiae(
    minutiae: Minutiae,
    centre: [f64; 2],
    setting: DescriptionSetting,
) -> Vec<usize> {
    (0..minutiae.count_minutiae())
        .filter(|&minutia| is_in_region(measure_offset(minutiae, minutia, centre), setting))
        .collect()
}

fn is_in_region(offset: Offset, setting: DescriptionSetting) -> bool {
    if setting.region == SQUARE {
        let half_side_px = setting.square_side_px / 2.0;
        return offset.x.abs() <= half_side_px && offset.y.abs() <= half_side_px;
    }
    let disk_radius_px = setting.square_side_px / PI.sqrt();
    offset.x.hypot(offset.y) <= disk_radius_px
}

/// The polar angle of each region minutia about the centre, for
/// `around_centre`; NaN for a minutia at the centre.
fn compute_polar_angles(
    minutiae: Minutiae,
    region_indices: &[usize],
    centre: [f64; 2],
) -> Vec<f64> {
    region_indices
        .iter()
        .map(|&minutia| compute_polar_angle(measure_offset(minutiae, minutia, centre)))
        .collect()
}

fn compute_polar_angle(offset: Offset) -> f64 {
    if offset.is_zero() {
        return f64::NAN;
    }
    offset.y.atan2(offset.x)
}

/// The position of `minutia` minus `origin`.
fn measure_offset(minutiae: Minutiae, minutia: usize, origin: [f64; 2]) -> Offset {
    let (x, y) = minutiae.get_position(minutia);
    Offset {
        x: x - origin[0],
        y: y - origin[1],
    }
}

/// The region minutiae of one impression and what their angles need.
struct RegionMinutiae<'a> {
    minutiae: Minutiae<'a>,
    region_indices: &'a [usize],
    polar_angles: Vec<f64>,
    angle: i32,
}

/// Steps 3 and 4: m x m, row-major. The diagonal holds 0 and NaN;
/// `undefined_angles` counts the NaN off the diagonal.
struct Matrices {
    distances: Vec<f64>,
    angles: Vec<f64>,
    undefined_angles: usize,
}

fn compute_matrices(region: &RegionMinutiae) -> Matrices {
    let n_region = region.region_indices.len();
    let mut matrices = Matrices {
        distances: vec![0.0_f64; n_region * n_region],
        angles: vec![f64::NAN; n_region * n_region],
        undefined_angles: 0,
    };
    for i in 0..n_region {
        for j in 0..n_region {
            matrices.fill_pair(region, i, j);
        }
    }
    matrices
}

impl Matrices {
    /// The distance and the angle of the ordered pair (i, j) of region
    /// minutiae. The diagonal keeps its 0 and NaN.
    fn fill_pair(&mut self, region: &RegionMinutiae, i: usize, j: usize) {
        if i == j {
            return;
        }
        let entry = i * region.region_indices.len() + j;
        let offset = region.measure_pair_offset(i, j);
        self.distances[entry] = offset.x.hypot(offset.y);
        let pair_angle = region.compute_pair_angle(i, j, offset);
        if pair_angle.is_nan() {
            self.undefined_angles += 1;
        }
        self.angles[entry] = pair_angle;
    }
}

impl RegionMinutiae<'_> {
    /// The position of region minutia j minus that of region minutia i.
    fn measure_pair_offset(&self, i: usize, j: usize) -> Offset {
        let (x, y) = self.minutiae.get_position(self.region_indices[i]);
        measure_offset(self.minutiae, self.region_indices[j], [x, y])
    }

    /// Step 4 for the ordered pair (i, j); NaN for an angle that does not
    /// exist.
    fn compute_pair_angle(&self, i: usize, j: usize, offset: Offset) -> f64 {
        match self.angle {
            AROUND_CENTRE => compute_remainder(self.polar_angles[i] - self.polar_angles[j], TWO_PI),
            _ if offset.is_zero() => f64::NAN,
            FROM_X_AXIS => compute_remainder(offset.y.atan2(offset.x), TWO_PI),
            _ => compute_remainder(
                offset.y.atan2(offset.x) - self.read_direction_rad(i),
                TWO_PI,
            ),
        }
    }

    fn read_direction_rad(&self, i: usize) -> f64 {
        self.minutiae.directions[self.region_indices[i]] * RADIANS_PER_DEGREE
    }
}

/// Row `index` of the matrices of a description: from this anchor to each
/// region minutia.
pub(crate) struct Anchor<'a> {
    pub(crate) index: usize,
    pub(crate) distances: &'a [f64],
    pub(crate) angles: &'a [f64],
}

/// A neighbour k or l of an anchor: its region index, its distance and its
/// angle from the anchor.
#[derive(Clone, Copy)]
pub(crate) struct Neighbour {
    pub(crate) index: usize,
    pub(crate) distance_px: f64,
    pub(crate) angle_rad: f64,
}

impl Anchor<'_> {
    /// Every region minutia but the anchor, in index order.
    pub(crate) fn list_neighbours(&self) -> impl Iterator<Item = Neighbour> + '_ {
        (0..self.distances.len())
            .filter(move |&neighbour| neighbour != self.index)
            .map(move |neighbour| self.read_neighbour(neighbour))
    }

    fn read_neighbour(&self, neighbour: usize) -> Neighbour {
        Neighbour {
            index: neighbour,
            distance_px: self.distances[neighbour],
            angle_rad: self.angles[neighbour],
        }
    }
}
