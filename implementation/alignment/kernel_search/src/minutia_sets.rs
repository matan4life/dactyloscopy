//! The two sets of minutiae of a search and the tolerances of a match.

use rigid::Minutiae;

/// The two sets of one search: minutiae a onto minutiae b.
pub struct MinutiaSets<'a> {
    pub minutiae_a: Minutiae<'a>,
    pub minutiae_b: Minutiae<'a>,
}

impl<'a> MinutiaSets<'a> {
    pub fn new(minutiae_a: Minutiae<'a>, minutiae_b: Minutiae<'a>) -> MinutiaSets<'a> {
        MinutiaSets {
            minutiae_a,
            minutiae_b,
        }
    }
}

/// The position and the direction tolerance of a match.
#[derive(Clone, Copy)]
pub struct Tolerances {
    pub tolerance_px: f64,
    pub tolerance_deg: f64,
}

impl Tolerances {
    pub fn new(tolerance_px: f64, tolerance_deg: f64) -> Tolerances {
        Tolerances {
            tolerance_px,
            tolerance_deg,
        }
    }
}
