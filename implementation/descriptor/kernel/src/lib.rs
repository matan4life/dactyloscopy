//! The descriptor of `docs/descriptor.md`. Python loads this library with
//! ctypes (`implementation/descriptor/descriptor.py`).
//!
//! The steps are those of the definition in `docs/descriptor.md`. The
//! arithmetic:
//! - the centre is the plain sum of the positions, from 0, in index order,
//!   divided by n; or the centre that the caller gives;
//! - `hypot` and `atan2` come from the C library;
//! - `x mod 2 pi` is numpy's remainder: `fmod`, then the sign of the divisor;
//! - degrees become radians as `x * (pi / 180)`;
//! - an angle that does not exist is NaN; no comparison with NaN holds;
//! - the matching sorts the compatible neighbour pairs by (score, k, l) and
//!   takes each pair whose row and column are still free.
//!
//! Region codes: 0 square, 1 disk. Angle codes: 0 from the x-axis, 1 around
//! the centre, 2 from the minutia direction.
//!
//! Return codes: 0 done; 1 an unknown region or angle; 2 a tolerance or a
//! square side that is not positive; 3 an anchor outside its region.
//!
//! `setting` checks the setting, `description` gives steps 1 to 4 and
//! `comparison` steps 5 to 9. `compute_remainder` and `RADIANS_PER_DEGREE`
//! are those of `rigid` (`implementation/common/kernel/`).

mod comparison;
mod description;
mod setting;

use std::f64::consts::PI;

use std::slice::from_raw_parts;

use comparison::Comparison;
use description::{describe, Description};
use rigid::Minutiae;
use setting::check_description_setting;

const TWO_PI: f64 = 2.0 * PI;

const SQUARE: i32 = 0;
const DISK: i32 = 1;
const FROM_X_AXIS: i32 = 0;
const AROUND_CENTRE: i32 = 1;
const FROM_MINUTIA_DIRECTION: i32 = 2;

/// Step 8: a region with fewer minutiae gives no anchor pairs.
const MIN_REGION_MINUTIAE: usize = 2;

/// Steps 1 to 4 for one impression. `index` has room for n entries, the two
/// matrices for n x n; m x m of them are written. `centre` may be null.
/// `out_centre` receives the centre, `counts` [m, undefined angles].
#[no_mangle]
pub unsafe extern "C" fn dsc_describe(
    n_minutiae: usize,
    positions: *const f64,
    directions: *const f64,
    region: i32,
    angle: i32,
    square_side_px: f64,
    centre: *const f64,
    index: *mut i64,
    distances: *mut f64,
    angles: *mut f64,
    out_centre: *mut f64,
    counts: *mut i64,
) -> i32 {
    let setting = match check_description_setting(region, angle, square_side_px) {
        Ok(setting) => setting,
        Err(return_code) => return return_code,
    };
    let minutiae = Minutiae::from_raw(n_minutiae, positions, directions);
    let description = describe(minutiae, setting, read_given_centre(centre));
    write_indices(index, &description.region_indices);
    write_values(distances, &description.distances);
    write_values(angles, &description.angles);
    write_values(out_centre, &description.centre);
    write_values(counts, &description.list_counts());
    0
}

/// Steps 1 to 9 for impressions a and b. The five outputs per anchor pair
/// have room for na x nb entries. `counts` receives [m_a, m_b, undefined
/// angles of a, of b, anchor pairs]; anchor pairs is 0 when a region holds
/// fewer than 2 minutiae. `centres` receives [a x, a y, b x, b y].
#[no_mangle]
pub unsafe extern "C" fn dsc_compare(
    n_minutiae_a: usize,
    positions_a: *const f64,
    directions_a: *const f64,
    n_minutiae_b: usize,
    positions_b: *const f64,
    directions_b: *const f64,
    region: i32,
    angle: i32,
    square_side_px: f64,
    distance_tolerance_px: f64,
    angle_tolerance_deg: f64,
    centre_a: *const f64,
    centre_b: *const f64,
    counts: *mut i64,
    centres: *mut f64,
    anchor_a: *mut i64,
    anchor_b: *mut i64,
    matched: *mut i64,
    score_sum: *mut f64,
    match_ratio: *mut f64,
) -> i32 {
    let impressions = [
        (n_minutiae_a, positions_a, directions_a, centre_a),
        (n_minutiae_b, positions_b, directions_b, centre_b),
    ];
    let setting = (region, angle, square_side_px);
    let tolerances = (distance_tolerance_px, angle_tolerance_deg);
    let comparison = match describe_both(impressions, setting, tolerances) {
        Ok(comparison) => comparison,
        Err(return_code) => return return_code,
    };
    let pair_outputs = (anchor_a, anchor_b, matched, score_sum, match_ratio);
    write_comparison(&comparison, (counts, centres), pair_outputs);
    0
}

/// Steps 5 to 9 for the descriptions of a and b that `dsc_describe` wrote:
/// the comparison of a pair when the descriptions are stored. The setting
/// (region, angle, square side) is the one of the descriptions, checked as
/// in `dsc_compare`; the outputs are those of `dsc_compare`.
///
/// # Safety
/// Each StoredDescription must point to arrays of its sizes; every output
/// must have the room of `dsc_compare`.
#[no_mangle]
pub unsafe extern "C" fn dsc_compare_described(
    description_a: *const StoredDescription,
    description_b: *const StoredDescription,
    region: i32,
    angle: i32,
    square_side_px: f64,
    distance_tolerance_px: f64,
    angle_tolerance_deg: f64,
    counts: *mut i64,
    centres: *mut f64,
    anchor_a: *mut i64,
    anchor_b: *mut i64,
    matched: *mut i64,
    score_sum: *mut f64,
    match_ratio: *mut f64,
) -> i32 {
    let stored = [&*description_a, &*description_b];
    let setting = (region, angle, square_side_px);
    let tolerances = (distance_tolerance_px, angle_tolerance_deg);
    let comparison = match read_descriptions(stored, setting, tolerances) {
        Ok(comparison) => comparison,
        Err(return_code) => return return_code,
    };
    let pair_outputs = (anchor_a, anchor_b, matched, score_sum, match_ratio);
    write_comparison(&comparison, (counts, centres), pair_outputs);
    0
}

/// One description as `dsc_describe` wrote it: m, the region indices (m),
/// the distance and angle matrices (m x m), the centre (2) and the number of
/// undefined angles.
#[repr(C)]
#[derive(Clone, Copy)]
pub struct StoredDescription {
    n_region: usize,
    index: *const i64,
    distances: *const f64,
    angles: *const f64,
    centre: *const f64,
    undefined_angles: usize,
}

/// The C arrays of `dsc_compare` per anchor pair: anchor_a, anchor_b,
/// matched, score_sum and match_ratio.
type RawPairOutputs = (*mut i64, *mut i64, *mut i64, *mut f64, *mut f64);

/// Steps 5 to 9 and the writing of the outputs of `dsc_compare`: (counts,
/// centres), then the arrays per anchor pair.
unsafe fn write_comparison(
    comparison: &Comparison,
    (counts, centres): (*mut i64, *mut f64),
    pair_outputs: RawPairOutputs,
) {
    let (anchor_a, anchor_b, matched, score_sum, match_ratio) = pair_outputs;
    let rows = comparison.rank_anchor_pairs();
    write_values(centres, &comparison.list_centres());
    write_values(counts, &comparison.list_counts(rows.len()));
    write_field(match_ratio, &rows, |row| row.match_ratio);
    write_field(score_sum, &rows, |row| row.score_sum);
    write_field(anchor_a, &rows, |row| row.anchor_a as i64);
    write_field(anchor_b, &rows, |row| row.anchor_b as i64);
    write_field(matched, &rows, |row| row.n_matched as i64);
}

/// The Comparison of two stored descriptions, after the checks of the
/// setting (region, angle, square side) and of the tolerances (distance,
/// angle in degrees); the return code of a failed check.
unsafe fn read_descriptions(
    stored: [&StoredDescription; 2],
    (region, angle, square_side_px): (i32, i32, f64),
    (distance_tolerance_px, angle_tolerance_deg): (f64, f64),
) -> Result<Comparison, i32> {
    let setting = check_description_setting(region, angle, square_side_px)?
        .check_tolerances(distance_tolerance_px, angle_tolerance_deg)?;
    let [description_a, description_b] = stored.map(|description| read_description(description));
    Ok(Comparison {
        description_a,
        description_b,
        tolerances: setting.tolerances,
    })
}

/// The Description that a C caller gives, as `dsc_describe` wrote it.
unsafe fn read_description(stored: &StoredDescription) -> Description {
    let StoredDescription {
        n_region,
        index,
        distances,
        angles,
        centre,
        undefined_angles,
    } = *stored;
    Description {
        region_indices: read_slice(index, n_region)
            .iter()
            .map(|&value| value as usize)
            .collect(),
        distances: read_slice(distances, n_region * n_region).to_vec(),
        angles: read_slice(angles, n_region * n_region).to_vec(),
        centre: [*centre, *centre.add(1)],
        undefined_angles,
    }
}

/// The `length` values at `values`; empty for a null or empty array.
unsafe fn read_slice<'a, T>(values: *const T, length: usize) -> &'a [T] {
    if length == 0 || values.is_null() {
        return &[];
    }
    from_raw_parts(values, length)
}

/// The matching of one anchor pair, given by full-list indices: the
/// neighbour pairs in the order the matching takes them, as full-list
/// indices, with their scores. The outputs have room for min(na, nb)
/// entries; `n_taken` receives their number.
#[no_mangle]
pub unsafe extern "C" fn dsc_match(
    n_minutiae_a: usize,
    positions_a: *const f64,
    directions_a: *const f64,
    n_minutiae_b: usize,
    positions_b: *const f64,
    directions_b: *const f64,
    region: i32,
    angle: i32,
    square_side_px: f64,
    distance_tolerance_px: f64,
    angle_tolerance_deg: f64,
    centre_a: *const f64,
    centre_b: *const f64,
    anchor_a: usize,
    anchor_b: usize,
    n_taken: *mut i64,
    neighbour_a: *mut i64,
    neighbour_b: *mut i64,
    score: *mut f64,
) -> i32 {
    let impressions = [
        (n_minutiae_a, positions_a, directions_a, centre_a),
        (n_minutiae_b, positions_b, directions_b, centre_b),
    ];
    let setting = (region, angle, square_side_px);
    let tolerances = (distance_tolerance_px, angle_tolerance_deg);
    let comparison = match describe_both(impressions, setting, tolerances) {
        Ok(comparison) => comparison,
        Err(return_code) => return return_code,
    };
    let Some(taken) = comparison.match_full_list_anchors(anchor_a, anchor_b) else {
        return 3;
    };
    write_field(neighbour_a, &taken, |pair| pair.neighbour_a as i64);
    write_field(neighbour_b, &taken, |pair| pair.neighbour_b as i64);
    write_field(score, &taken, |pair| pair.score);
    *n_taken = taken.len() as i64;
    0
}

/// The C arguments of one impression: the number of minutiae, the
/// positions, the directions and the given centre, or null for none.
type RawImpression = (usize, *const f64, *const f64, *const f64);

/// Steps 1 to 4 for both impressions, after the checks of the setting
/// (region, angle, square side) and of the tolerances (distance, angle in
/// degrees); the return code of a failed check.
unsafe fn describe_both(
    impressions: [RawImpression; 2],
    (region, angle, square_side_px): (i32, i32, f64),
    (distance_tolerance_px, angle_tolerance_deg): (f64, f64),
) -> Result<Comparison, i32> {
    let setting = check_description_setting(region, angle, square_side_px)?
        .check_tolerances(distance_tolerance_px, angle_tolerance_deg)?;
    let describe_impression = |(n_minutiae, positions, directions, centre): RawImpression| {
        let minutiae = Minutiae::from_raw(n_minutiae, positions, directions);
        describe(minutiae, setting.description, read_given_centre(centre))
    };
    let [description_a, description_b] = impressions.map(describe_impression);
    Ok(Comparison {
        description_a,
        description_b,
        tolerances: setting.tolerances,
    })
}

unsafe fn read_given_centre(centre: *const f64) -> Option<[f64; 2]> {
    if centre.is_null() {
        return None;
    }
    Some([*centre, *centre.add(1)])
}

unsafe fn write_indices(destination: *mut i64, indices: &[usize]) {
    write_field(destination, indices, |&index| index as i64);
}

unsafe fn write_values<T: Copy>(destination: *mut T, values: &[T]) {
    write_field(destination, values, |&value| value);
}

/// Writes `read(item)` for each of `items`, in order, into the C array at
/// `destination`.
unsafe fn write_field<Item, T: Copy>(
    destination: *mut T,
    items: &[Item],
    read: impl Fn(&Item) -> T,
) {
    for (position, item) in items.iter().enumerate() {
        *destination.add(position) = read(item);
    }
}
