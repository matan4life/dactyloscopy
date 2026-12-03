//! The transform of a hypothesis.

use rigid::{build_rotation_matrix, rotate_point, wrap_angle};

use crate::MinutiaSets;

/// A transform (rotation_deg, tx_px, ty_px) with the matrix of its rotation.
#[derive(Clone, Copy)]
pub struct Transform {
    pub rotation_deg: f64,
    pub matrix: [f64; 4],
    pub tx_px: f64,
    pub ty_px: f64,
}

impl Transform {
    /// The transform with the matrix of `rotation_deg`.
    pub fn new(rotation_deg: f64, tx_px: f64, ty_px: f64) -> Transform {
        let matrix = build_rotation_matrix(rotation_deg);
        Transform {
            rotation_deg,
            matrix,
            tx_px,
            ty_px,
        }
    }

    /// The hypothesis of the minutia pair (i, j): the turn from the direction
    /// of i to the direction of j, then the shift of the turned i onto j.
    pub fn from_pair(sets: &MinutiaSets, i: usize, j: usize) -> Transform {
        let (minutiae_a, minutiae_b) = (&sets.minutiae_a, &sets.minutiae_b);
        let rotation_deg = wrap_angle(minutiae_b.directions[j] - minutiae_a.directions[i]);
        let matrix = build_rotation_matrix(rotation_deg);
        let (x_a, y_a) = minutiae_a.get_position(i);
        let (turned_x, turned_y) = rotate_point(&matrix, x_a, y_a);
        let (x_b, y_b) = minutiae_b.get_position(j);
        Transform {
            rotation_deg,
            matrix,
            tx_px: x_b - turned_x,
            ty_px: y_b - turned_y,
        }
    }

    /// The point (x, y), turned, then moved.
    pub fn move_point(&self, x: f64, y: f64) -> (f64, f64) {
        let (turned_x, turned_y) = rotate_point(&self.matrix, x, y);
        (turned_x + self.tx_px, turned_y + self.ty_px)
    }
}
