//! A set of minutiae, as `rigid.Minutiae`, on the arrays that a C caller
//! gives.

use std::slice::from_raw_parts;

/// A set of minutiae, as `rigid.Minutiae`: `positions` (n, 2) in pixels and
/// `directions` (n) in degrees.
#[derive(Clone, Copy)]
pub struct Minutiae<'a> {
    pub positions: &'a [f64],
    pub directions: &'a [f64],
}

impl<'a> Minutiae<'a> {
    /// The `n_minutiae` minutiae at `positions` and `directions`.
    ///
    /// # Safety
    /// `positions` must point to 2 n values and `directions` to n values.
    /// An empty set can come as null pointers, which a slice may not hold.
    pub unsafe fn from_raw(
        n_minutiae: usize,
        positions: *const f64,
        directions: *const f64,
    ) -> Minutiae<'a> {
        if n_minutiae == 0 {
            return Minutiae {
                positions: &[],
                directions: &[],
            };
        }
        Minutiae {
            positions: from_raw_parts(positions, 2 * n_minutiae),
            directions: from_raw_parts(directions, n_minutiae),
        }
    }

    pub fn count_minutiae(&self) -> usize {
        self.directions.len()
    }

    /// The position (x, y) of the minutia `index`.
    pub fn get_position(&self, index: usize) -> (f64, f64) {
        (self.positions[2 * index], self.positions[2 * index + 1])
    }
}
