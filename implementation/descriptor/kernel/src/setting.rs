//! The setting of the descriptor: region, angle and square side (steps 1
//! to 4), and the tolerances of step 5.

use rigid::RADIANS_PER_DEGREE;

use crate::{AROUND_CENTRE, DISK, FROM_MINUTIA_DIRECTION, FROM_X_AXIS, SQUARE};

/// The region, the angle and the side of the square: the setting of steps
/// 1 to 4.
#[derive(Clone, Copy)]
pub(crate) struct DescriptionSetting {
    pub(crate) region: i32,
    pub(crate) angle: i32,
    pub(crate) square_side_px: f64,
}

/// The setting of steps 1 to 4 and the tolerances of step 5.
#[derive(Clone, Copy)]
pub(crate) struct ComparisonSetting {
    pub(crate) description: DescriptionSetting,
    pub(crate) tolerances: Tolerances,
}

/// The two tolerances of step 5, the angle one in radians.
#[derive(Clone, Copy)]
pub(crate) struct Tolerances {
    pub(crate) distance_px: f64,
    pub(crate) angle_rad: f64,
}

/// Return code 1 for an unknown region or angle, 2 for a square side that
/// is not positive.
pub(crate) fn check_description_setting(
    region: i32,
    angle: i32,
    square_side_px: f64,
) -> Result<DescriptionSetting, i32> {
    if !is_known_variant(region, angle) {
        return Err(1);
    }
    if !(square_side_px > 0.0) {
        return Err(2);
    }
    Ok(DescriptionSetting {
        region,
        angle,
        square_side_px,
    })
}

fn is_known_variant(region: i32, angle: i32) -> bool {
    let is_known_region = region == SQUARE || region == DISK;
    let is_known_angle =
        angle == FROM_X_AXIS || angle == AROUND_CENTRE || angle == FROM_MINUTIA_DIRECTION;
    is_known_region && is_known_angle
}

impl DescriptionSetting {
    /// Return code 2 for a tolerance that is not positive. The check reads
    /// the angle tolerance in degrees, as the caller gives it.
    pub(crate) fn check_tolerances(
        self,
        distance_tolerance_px: f64,
        angle_tolerance_deg: f64,
    ) -> Result<ComparisonSetting, i32> {
        if !(distance_tolerance_px > 0.0 && angle_tolerance_deg > 0.0) {
            return Err(2);
        }
        let tolerances = Tolerances {
            distance_px: distance_tolerance_px,
            angle_rad: angle_tolerance_deg * RADIANS_PER_DEGREE,
        };
        Ok(ComparisonSetting {
            description: self,
            tolerances,
        })
    }
}
