//! The local similarity of the Minutia Cylinder-Code, MCC16
//! (`docs/references-mcc.md`): the cylinder of each minutia, and every
//! anchor pair of two impressions ranked by lambda. The numpy reference is
//! `implementation/references/mcc.py`; every operation is in its order.

use std::f64::consts::PI;
use std::slice::{from_raw_parts, from_raw_parts_mut};

use rigid::{call_cos, call_sin, Minutiae, RADIANS_PER_DEGREE};

use crate::hull::{Hull, Point};

#[link(name = "m")]
extern "C" {
    /// erf of the C library, the one that Python's `math.erf` calls.
    fn erf(value: f64) -> f64;
}

const TWO_PI: f64 = 2.0 * PI;
/// N_S, N_D and min_M.
const N_SIZES: usize = 3;
/// R, sigma_S, sigma_D, mu_Psi, tau_Psi, Omega, min_VC, min_ME, delta_theta.
const N_SETTINGS: usize = 9;
/// A cylinder skips the minutiae farther than R + 3 sigma_S + this margin
/// from its minutia: no centre of a valid cell lies within 3 sigma_S of
/// them. The margin keeps any rounding on the safe side, so that no value
/// changes (`docs/references-mcc.md`).
const NEIGHBOUR_MARGIN_PX: f64 = 1.0;

/// The parameters of `MccParameters` in `mcc.py`.
struct Parameters {
    radius_px: f64,
    n_spatial_cells: usize,
    n_directional_cells: usize,
    sigma_s_px: f64,
    sigma_d_rad: f64,
    sigmoid_mu: f64,
    sigmoid_tau: f64,
    hull_offset_px: f64,
    min_valid_cells: f64,
    min_matchable_cells: f64,
    min_neighbours: usize,
    max_direction_difference_rad: f64,
}

/// `DerivedConstants` of `mcc.py`, in the order of `derive_constants`.
struct Constants {
    cell_side_px: f64,
    cell_angle_rad: f64,
    neighbourhood_square_px2: f64,
    reach_square_px2: f64,
    two_variance_px2: f64,
    spatial_norm_px: f64,
    erf_scale_rad: f64,
    hull_offset_square_px2: f64,
}

/// The parameters, their constants, the offsets (u, v) of the spatial cells
/// with whether each centre lies within R, N_max, and the square of the
/// neighbour cut R + 3 sigma_S + NEIGHBOUR_MARGIN_PX.
struct Model {
    parameters: Parameters,
    constants: Constants,
    offsets: Vec<(f64, f64)>,
    is_within_radius: Vec<bool>,
    n_max: usize,
    cut_square_px2: f64,
}

/// One impression for the model: its positions, its directions in radians
/// and its hull.
struct Impression<'a> {
    points: Vec<Point>,
    directions_rad: Vec<f64>,
    hull: Hull,
    model: &'a Model,
}

/// The cylinders of one impression: `values` (n, N_S^2 N_D), `valid_cells`
/// (n, N_S^2), `valid` (n), and the directions in radians.
struct Cylinders {
    values: Vec<f64>,
    valid_cells: Vec<bool>,
    valid: Vec<bool>,
    directions_rad: Vec<f64>,
}

/// The arrays of the cylinders of one impression, from `Cylinders` or from
/// a C caller.
#[derive(Clone, Copy)]
struct CylinderView<'a> {
    values: &'a [f64],
    valid_cells: &'a [bool],
    valid: &'a [bool],
    directions_rad: &'a [f64],
}

/// The C arguments of the cylinders of one impression: `values`,
/// `valid_cells`, `valid` and `directions_rad`, as `ref_mcc_cylinders`
/// writes them.
type RawCylinders = (*const f64, *const u8, *const u8, *const f64);

/// The cylinders of two impressions, a and b, for the model.
struct CylinderPair<'a> {
    cylinders_a: CylinderView<'a>,
    cylinders_b: CylinderView<'a>,
    model: &'a Model,
}

/// The sums over the elements valid in both cylinders: of (c_a - c_b)^2,
/// of c_a^2 and of c_b^2; and the number of spatial cells valid in both.
#[derive(Default)]
struct SquareSums {
    difference: f64,
    a: f64,
    b: f64,
    n_common_cells: usize,
}

/// The arrays of `ref_mcc_rank`, each n1 n2 long.
struct RankOutputs<'a> {
    order_a: &'a mut [i64],
    order_b: &'a mut [i64],
    similarity: &'a mut [f64],
}

/// The cylinders of the `n_minutiae` minutiae of one impression.
///
/// Inputs: `positions` (n, 2), `directions` (n) in degrees, `sizes` (3) and
/// `settings` (9) as `_pack_parameters` of `mcc.py` packs them.
/// Outputs: `values` (n N_S^2 N_D), 0 in an invalid cell; `valid_cells`
/// (n N_S^2) and `valid` (n), 0 or 1; `directions_rad` (n), in [0, 2 pi).
/// Returns 0; 1 when the list is empty or a size is not positive.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_mcc_cylinders(
    n_minutiae: usize,
    positions: *const f64,
    directions: *const f64,
    sizes: *const i64,
    settings: *const f64,
    values: *mut f64,
    valid_cells: *mut u8,
    valid: *mut u8,
    directions_rad: *mut f64,
) -> i32 {
    let Some(model) = Model::from_raw(sizes, settings) else {
        return 1;
    };
    if n_minutiae == 0 {
        return 1;
    }
    let minutiae = Minutiae::from_raw(n_minutiae, positions, directions);
    let cylinders = Impression::new(&minutiae, &model).build_cylinders();
    from_raw_parts_mut(values, cylinders.values.len()).copy_from_slice(&cylinders.values);
    write_flags(&cylinders.valid_cells, valid_cells);
    write_flags(&cylinders.valid, valid);
    from_raw_parts_mut(directions_rad, n_minutiae).copy_from_slice(&cylinders.directions_rad);
    0
}

/// Every pair (k, l) of the two lists, ranked by lambda descending; a tie
/// takes the lower k, then the lower l.
///
/// Inputs: the two lists as for `ref_mcc_cylinders`, `sizes` and `settings`.
/// Outputs, each n1 n2 long: `order_a`, `order_b` and `similarity`, in
/// rank order. Returns 0; 1 when a list is empty or a size is not positive.
///
/// # Safety
/// Every pointer must point to an array of the size given above.
#[no_mangle]
pub unsafe extern "C" fn ref_mcc_rank(
    n_minutiae_a: usize,
    n_minutiae_b: usize,
    positions_a: *const f64,
    directions_a: *const f64,
    positions_b: *const f64,
    directions_b: *const f64,
    sizes: *const i64,
    settings: *const f64,
    order_a: *mut i64,
    order_b: *mut i64,
    similarity: *mut f64,
) -> i32 {
    let Some(model) = Model::from_raw(sizes, settings) else {
        return 1;
    };
    if n_minutiae_a == 0 || n_minutiae_b == 0 {
        return 1;
    }
    let minutiae_a = Minutiae::from_raw(n_minutiae_a, positions_a, directions_a);
    let minutiae_b = Minutiae::from_raw(n_minutiae_b, positions_b, directions_b);
    let similarities = measure_impression_similarities((&minutiae_a, &minutiae_b), &model);
    write_rank_outputs(&similarities, n_minutiae_b, (order_a, order_b, similarity));
    0
}

/// `ref_mcc_rank` from the cylinders of a and of b, as `ref_mcc_cylinders`
/// writes them: the comparison of a pair when the cylinders are stored.
///
/// Inputs: `n_minutiae_a`, `n_minutiae_b`; for a and for b, `values`,
/// `valid_cells`, `valid` and `directions_rad` of `ref_mcc_cylinders`;
/// `sizes` and `settings`. Outputs as `ref_mcc_rank`. Returns 0; 1 when a
/// list is empty or a size is not positive.
///
/// # Safety
/// Every pointer must point to an array of the size given above, and every
/// flag must be 0 or 1.
#[no_mangle]
pub unsafe extern "C" fn ref_mcc_rank_cylinders(
    n_minutiae_a: usize,
    n_minutiae_b: usize,
    values_a: *const f64,
    valid_cells_a: *const u8,
    valid_a: *const u8,
    directions_rad_a: *const f64,
    values_b: *const f64,
    valid_cells_b: *const u8,
    valid_b: *const u8,
    directions_rad_b: *const f64,
    sizes: *const i64,
    settings: *const f64,
    order_a: *mut i64,
    order_b: *mut i64,
    similarity: *mut f64,
) -> i32 {
    let Some(model) = Model::from_raw(sizes, settings) else {
        return 1;
    };
    if n_minutiae_a == 0 || n_minutiae_b == 0 {
        return 1;
    }
    let raw_a = (values_a, valid_cells_a, valid_a, directions_rad_a);
    let raw_b = (values_b, valid_cells_b, valid_b, directions_rad_b);
    let similarities = CylinderPair {
        cylinders_a: CylinderView::from_raw(n_minutiae_a, raw_a, &model),
        cylinders_b: CylinderView::from_raw(n_minutiae_b, raw_b, &model),
        model: &model,
    }
    .measure_similarities();
    write_rank_outputs(&similarities, n_minutiae_b, (order_a, order_b, similarity));
    0
}

/// The ranking of `similarities` into the C arrays (order_a, order_b,
/// similarity), each as long as `similarities`.
unsafe fn write_rank_outputs(
    similarities: &[f64],
    n_minutiae_b: usize,
    outputs: (*mut i64, *mut i64, *mut f64),
) {
    let n_pairs = similarities.len();
    let mut outputs = RankOutputs {
        order_a: from_raw_parts_mut(outputs.0, n_pairs),
        order_b: from_raw_parts_mut(outputs.1, n_pairs),
        similarity: from_raw_parts_mut(outputs.2, n_pairs),
    };
    write_ranked_pairs(similarities, n_minutiae_b, &mut outputs);
}

unsafe fn write_flags(flags: &[bool], output: *mut u8) {
    let output = from_raw_parts_mut(output, flags.len());
    for (slot, &flag) in output.iter_mut().zip(flags) {
        *slot = flag as u8;
    }
}

/// lambda of every pair (k, l) of the two impressions, at k n_b + l.
fn measure_impression_similarities(
    minutiae_pair: (&Minutiae, &Minutiae),
    model: &Model,
) -> Vec<f64> {
    let cylinders_a = Impression::new(minutiae_pair.0, model).build_cylinders();
    let cylinders_b = Impression::new(minutiae_pair.1, model).build_cylinders();
    CylinderPair {
        cylinders_a: cylinders_a.view(),
        cylinders_b: cylinders_b.view(),
        model,
    }
    .measure_similarities()
}

/// Every pair in rank order: lambda descending, then the lower k, then the
/// lower l.
fn write_ranked_pairs(similarities: &[f64], n_minutiae_b: usize, outputs: &mut RankOutputs) {
    let mut order: Vec<usize> = (0..similarities.len()).collect();
    order.sort_by(|&first, &second| {
        similarities[second]
            .partial_cmp(&similarities[first])
            .unwrap()
            .then(first.cmp(&second))
    });
    for (rank, &pair_index) in order.iter().enumerate() {
        outputs.order_a[rank] = (pair_index / n_minutiae_b) as i64;
        outputs.order_b[rank] = (pair_index % n_minutiae_b) as i64;
        outputs.similarity[rank] = similarities[pair_index];
    }
}

// ------------------------------------------------------------ the model
impl Model {
    /// The model of the packed parameters; None when a size is not positive.
    unsafe fn from_raw(sizes: *const i64, settings: *const f64) -> Option<Model> {
        let sizes = from_raw_parts(sizes, N_SIZES);
        let settings = from_raw_parts(settings, N_SETTINGS);
        if sizes[0] < 1 || sizes[1] < 1 || sizes[2] < 0 {
            return None;
        }
        Some(Model::new(Parameters {
            radius_px: settings[0],
            n_spatial_cells: sizes[0] as usize,
            n_directional_cells: sizes[1] as usize,
            sigma_s_px: settings[1],
            sigma_d_rad: settings[2],
            sigmoid_mu: settings[3],
            sigmoid_tau: settings[4],
            hull_offset_px: settings[5],
            min_valid_cells: settings[6],
            min_matchable_cells: settings[7],
            min_neighbours: sizes[2] as usize,
            max_direction_difference_rad: settings[8],
        }))
    }

    /// A centre lies within R when Delta_S^2 (u^2 + v^2) <= R^2.
    fn new(parameters: Parameters) -> Model {
        let constants = derive_constants(&parameters);
        let offsets = make_offsets(parameters.n_spatial_cells);
        let side_square = constants.cell_side_px * constants.cell_side_px;
        let radius_square = parameters.radius_px * parameters.radius_px;
        let is_within_radius: Vec<bool> = offsets
            .iter()
            .map(|&(u, v)| side_square * (u * u + v * v) <= radius_square)
            .collect();
        let n_max = is_within_radius.iter().filter(|&&within| within).count()
            * parameters.n_directional_cells;
        let cut_px = parameters.radius_px + 3.0 * parameters.sigma_s_px + NEIGHBOUR_MARGIN_PX;
        Model {
            parameters,
            constants,
            offsets,
            is_within_radius,
            n_max,
            cut_square_px2: cut_px * cut_px,
        }
    }

    fn count_spatial_cells(&self) -> usize {
        self.offsets.len()
    }

    fn count_directional_cells(&self) -> usize {
        self.parameters.n_directional_cells
    }

    /// Whether `count` is at least `fraction` N_max.
    fn reaches(&self, count: usize, fraction: f64) -> bool {
        count as f64 >= fraction * self.n_max as f64
    }
}

fn derive_constants(parameters: &Parameters) -> Constants {
    let neighbourhood_px = 3.0 * parameters.sigma_s_px;
    let reach_px = parameters.radius_px + neighbourhood_px;
    Constants {
        cell_side_px: 2.0 * parameters.radius_px / parameters.n_spatial_cells as f64,
        cell_angle_rad: TWO_PI / parameters.n_directional_cells as f64,
        neighbourhood_square_px2: neighbourhood_px * neighbourhood_px,
        reach_square_px2: reach_px * reach_px,
        two_variance_px2: 2.0 * parameters.sigma_s_px * parameters.sigma_s_px,
        spatial_norm_px: parameters.sigma_s_px * TWO_PI.sqrt(),
        erf_scale_rad: parameters.sigma_d_rad * 2.0_f64.sqrt(),
        hull_offset_square_px2: parameters.hull_offset_px * parameters.hull_offset_px,
    }
}

/// (i - (N_S + 1) / 2, j - (N_S + 1) / 2) of each spatial cell, at index
/// (i - 1) N_S + (j - 1).
fn make_offsets(n_cells: usize) -> Vec<(f64, f64)> {
    let middle = (n_cells as f64 + 1.0) / 2.0;
    let steps: Vec<f64> = (1..=n_cells).map(|index| index as f64 - middle).collect();
    steps
        .iter()
        .flat_map(|&u| steps.iter().map(move |&v| (u, v)))
        .collect()
}

/// Degrees to radians in [0, 2 pi): fmod, then 2 pi added to a negative
/// remainder.
pub(crate) fn convert_direction(direction_deg: f64) -> f64 {
    let remainder = (direction_deg * RADIANS_PER_DEGREE) % TWO_PI;
    if remainder < 0.0 {
        remainder + TWO_PI
    } else {
        remainder
    }
}

/// d of eq. (9) of [MCC]: first - second, in [-pi, pi).
fn subtract_angles(first_rad: f64, second_rad: f64) -> f64 {
    let difference = first_rad - second_rad;
    if difference < -PI {
        difference + TWO_PI
    } else if difference >= PI {
        difference - TWO_PI
    } else {
        difference
    }
}

/// G_D of eq. (11): the Gaussian area over the directional cell around
/// `alpha`.
fn compute_directional_weight(alpha: f64, constants: &Constants) -> f64 {
    let half_rad = constants.cell_angle_rad / 2.0;
    let (upper, lower) = unsafe {
        (
            erf((alpha + half_rad) / constants.erf_scale_rad),
            erf((alpha - half_rad) / constants.erf_scale_rad),
        )
    };
    0.5 * (upper - lower)
}

/// Psi of eq. (5): 1 / (1 + exp(-tau_Psi (v - mu_Psi))).
fn apply_sigmoid(sum: f64, parameters: &Parameters) -> f64 {
    1.0 / (1.0 + (-(parameters.sigmoid_tau * (sum - parameters.sigmoid_mu))).exp())
}

fn measure_square_distance(first: Point, second: Point) -> f64 {
    let (difference_x, difference_y) = (first.0 - second.0, first.1 - second.1);
    difference_x * difference_x + difference_y * difference_y
}

// ------------------------------------------------------------ cylinders
impl Cylinders {
    fn view(&self) -> CylinderView<'_> {
        CylinderView {
            values: &self.values,
            valid_cells: &self.valid_cells,
            valid: &self.valid,
            directions_rad: &self.directions_rad,
        }
    }
}

impl CylinderView<'_> {
    /// The cylinders of `n_minutiae` minutiae that a C caller gives.
    ///
    /// # Safety
    /// The arrays must have the sizes of `ref_mcc_cylinders`, and every
    /// flag must be 0 or 1, as a `bool` is.
    unsafe fn from_raw<'a>(
        n_minutiae: usize,
        raw: RawCylinders,
        model: &Model,
    ) -> CylinderView<'a> {
        let (values, valid_cells, valid, directions_rad) = raw;
        let n_spatial = n_minutiae * model.count_spatial_cells();
        CylinderView {
            values: from_raw_parts(values, n_spatial * model.count_directional_cells()),
            valid_cells: from_raw_parts(valid_cells as *const bool, n_spatial),
            valid: from_raw_parts(valid as *const bool, n_minutiae),
            directions_rad: from_raw_parts(directions_rad, n_minutiae),
        }
    }
}

impl<'a> Impression<'a> {
    fn new(minutiae: &Minutiae, model: &'a Model) -> Impression<'a> {
        let points: Vec<Point> = (0..minutiae.count_minutiae())
            .map(|index| minutiae.get_position(index))
            .collect();
        let directions_rad = minutiae
            .directions
            .iter()
            .map(|&direction| convert_direction(direction))
            .collect();
        let hull = Hull::build(&points);
        Impression {
            points,
            directions_rad,
            hull,
            model,
        }
    }

    fn build_cylinders(&self) -> Cylinders {
        let (model, n_minutiae) = (self.model, self.points.len());
        let mut cylinders = Cylinders {
            values: vec![
                0.0;
                n_minutiae * model.count_spatial_cells() * model.count_directional_cells()
            ],
            valid_cells: vec![false; n_minutiae * model.count_spatial_cells()],
            valid: vec![false; n_minutiae],
            directions_rad: self.directions_rad.clone(),
        };
        for minutia in 0..n_minutiae {
            self.fill_cylinder(&mut cylinders, minutia);
            cylinders.valid[minutia] = self.is_valid_cylinder(&cylinders, minutia);
        }
        cylinders
    }

    /// The valid cells of the cylinder of `minutia` and their values.
    fn fill_cylinder(&self, cylinders: &mut Cylinders, minutia: usize) {
        let neighbours = self.list_neighbours(minutia);
        let weights = self.weigh_directions(minutia, &neighbours);
        let (n_spatial, n_directional) = (
            self.model.count_spatial_cells(),
            self.model.count_directional_cells(),
        );
        for cell in 0..n_spatial {
            let Some(centre) = self.find_valid_centre(minutia, cell) else {
                continue;
            };
            cylinders.valid_cells[minutia * n_spatial + cell] = true;
            let start = (minutia * n_spatial + cell) * n_directional;
            let sums = self.sum_contributions(centre, (&neighbours, &weights));
            for (value, sum) in cylinders.values[start..start + n_directional]
                .iter_mut()
                .zip(sums)
            {
                *value = apply_sigmoid(sum, &self.model.parameters);
            }
        }
    }

    /// The centre of a valid cell: within R of the minutia and near the
    /// hull. None for an invalid cell.
    fn find_valid_centre(&self, minutia: usize, cell: usize) -> Option<Point> {
        if !self.model.is_within_radius[cell] {
            return None;
        }
        let centre = self.place_cell_centre(minutia, self.model.offsets[cell]);
        self.hull
            .is_near(centre, self.model.constants.hull_offset_square_px2)
            .then_some(centre)
    }

    /// (x, y) + Delta_S R(theta) (u, v), R(theta) the rotation by theta.
    fn place_cell_centre(&self, minutia: usize, offset: (f64, f64)) -> Point {
        let direction_rad = self.directions_rad[minutia];
        let (cosine, sine) = (call_cos(direction_rad), call_sin(direction_rad));
        let ((x, y), (u, v)) = (self.points[minutia], offset);
        let side = self.model.constants.cell_side_px;
        (
            x + side * (cosine * u - sine * v),
            y + side * (sine * u + cosine * v),
        )
    }

    /// The minutiae t != m within the neighbour cut of `minutia`, in index
    /// order: the only ones that can lie within 3 sigma_S of a valid cell.
    fn list_neighbours(&self, minutia: usize) -> Vec<usize> {
        let centre = self.points[minutia];
        (0..self.points.len())
            .filter(|&other| {
                other != minutia
                    && measure_square_distance(self.points[other], centre)
                        <= self.model.cut_square_px2
            })
            .collect()
    }

    /// G_D of each neighbour t of `neighbours` and directional cell k of
    /// `minutia`, at (position of t) N_D + (k - 1): around d(dphi_k,
    /// d(theta_m, theta_t)).
    fn weigh_directions(&self, minutia: usize, neighbours: &[usize]) -> Vec<f64> {
        let constants = &self.model.constants;
        let cell_angles: Vec<f64> = (1..=self.model.count_directional_cells())
            .map(|index| -PI + (index as f64 - 0.5) * constants.cell_angle_rad)
            .collect();
        let mut weights = Vec::with_capacity(neighbours.len() * cell_angles.len());
        for &neighbour in neighbours {
            let neighbour_rad = self.directions_rad[neighbour];
            let relative_rad = subtract_angles(self.directions_rad[minutia], neighbour_rad);
            weights.extend(cell_angles.iter().map(|&cell_angle| {
                compute_directional_weight(subtract_angles(cell_angle, relative_rad), constants)
            }));
        }
        weights
    }

    /// sum over t != m of G_S(|m_t - p|) G_D for each directional cell of
    /// the cell with centre p, in neighbour order from 0; t counts when
    /// |m_t - p|^2 <= (3 sigma_S)^2. `directional` is (neighbours, their
    /// weights) of `list_neighbours` and `weigh_directions`.
    fn sum_contributions(&self, centre: Point, directional: (&[usize], &[f64])) -> Vec<f64> {
        let ((neighbours, weights), constants) = (directional, &self.model.constants);
        let n_directional = self.model.count_directional_cells();
        let mut sums = vec![0.0; n_directional];
        for (position, &neighbour) in neighbours.iter().enumerate() {
            let square_px2 = measure_square_distance(self.points[neighbour], centre);
            if !(square_px2 <= constants.neighbourhood_square_px2) {
                continue;
            }
            let spatial =
                (-square_px2 / constants.two_variance_px2).exp() / constants.spatial_norm_px;
            let neighbour_weights =
                &weights[position * n_directional..(position + 1) * n_directional];
            for (sum, weight) in sums.iter_mut().zip(neighbour_weights) {
                *sum += spatial * weight;
            }
        }
        sums
    }

    /// At least min_VC N_max valid cells, and at least min_M other minutiae
    /// within R + 3 sigma_S.
    fn is_valid_cylinder(&self, cylinders: &Cylinders, minutia: usize) -> bool {
        let model = self.model;
        let n_spatial = model.count_spatial_cells();
        let cells = &cylinders.valid_cells[minutia * n_spatial..(minutia + 1) * n_spatial];
        let n_valid =
            cells.iter().filter(|&&valid| valid).count() * model.count_directional_cells();
        let n_close = (0..self.points.len())
            .filter(|&other| {
                other != minutia
                    && measure_square_distance(self.points[other], self.points[minutia])
                        <= model.constants.reach_square_px2
            })
            .count();
        model.reaches(n_valid, model.parameters.min_valid_cells)
            && n_close >= model.parameters.min_neighbours
    }
}

// ------------------------------------------------------------ similarity
impl CylinderPair<'_> {
    /// lambda of every pair (k, l), at k n_b + l.
    fn measure_similarities(&self) -> Vec<f64> {
        let n_minutiae_b = self.cylinders_b.valid.len();
        (0..self.cylinders_a.valid.len() * n_minutiae_b)
            .map(|pair_index| {
                self.measure_similarity(pair_index / n_minutiae_b, pair_index % n_minutiae_b)
            })
            .collect()
    }

    /// lambda of eqs. (15)-(17); 0 when a cylinder is not valid or the pair
    /// is not matchable.
    fn measure_similarity(&self, anchor_a: usize, anchor_b: usize) -> f64 {
        if !self.is_matchable_by_direction(anchor_a, anchor_b) {
            return 0.0;
        }
        let sums = self.sum_squares(anchor_a, anchor_b);
        let n_common = sums.n_common_cells * self.model.count_directional_cells();
        let denominator = sums.a.sqrt() + sums.b.sqrt();
        if !self
            .model
            .reaches(n_common, self.model.parameters.min_matchable_cells)
            || denominator == 0.0
        {
            return 0.0;
        }
        1.0 - sums.difference.sqrt() / denominator
    }

    /// Both cylinders valid, and |d_theta(a, b)| <= delta_theta.
    fn is_matchable_by_direction(&self, anchor_a: usize, anchor_b: usize) -> bool {
        let (cylinders_a, cylinders_b) = (self.cylinders_a, self.cylinders_b);
        let relative_rad = subtract_angles(
            cylinders_a.directions_rad[anchor_a],
            cylinders_b.directions_rad[anchor_b],
        );
        cylinders_a.valid[anchor_a]
            && cylinders_b.valid[anchor_b]
            && relative_rad.abs() <= self.model.parameters.max_direction_difference_rad
    }

    /// The SquareSums of the pair, in element order from 0.
    fn sum_squares(&self, anchor_a: usize, anchor_b: usize) -> SquareSums {
        let n_spatial = self.model.count_spatial_cells();
        let (cells_a, cells_b) = (anchor_a * n_spatial, anchor_b * n_spatial);
        let mut sums = SquareSums::default();
        for cell in 0..n_spatial {
            if self.cylinders_a.valid_cells[cells_a + cell]
                && self.cylinders_b.valid_cells[cells_b + cell]
            {
                self.add_cell(&mut sums, (cells_a + cell, cells_b + cell));
            }
        }
        sums
    }

    /// The squares of the directional cells of one spatial cell valid in
    /// both cylinders, at the cell indices (a, b).
    fn add_cell(&self, sums: &mut SquareSums, cells: (usize, usize)) {
        let n_directional = self.model.count_directional_cells();
        let (start_a, start_b) = (cells.0 * n_directional, cells.1 * n_directional);
        let values_a = &self.cylinders_a.values[start_a..start_a + n_directional];
        let values_b = &self.cylinders_b.values[start_b..start_b + n_directional];
        for (&value_a, &value_b) in values_a.iter().zip(values_b) {
            let difference = value_a - value_b;
            sums.difference += difference * difference;
            sums.a += value_a * value_a;
            sums.b += value_b * value_b;
        }
        sums.n_common_cells += 1;
    }
}
