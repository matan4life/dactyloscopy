//! The grid over the second set of a search.

use rigid::Minutiae;

/// The steps to the 3 x 3 cells around a cell, row by row.
pub const NEIGHBOUR_STEPS: [(i64, i64); 9] = [
    (-1, -1),
    (-1, 0),
    (-1, 1),
    (0, -1),
    (0, 0),
    (0, 1),
    (1, -1),
    (1, 0),
    (1, 1),
];
/// A grid cell is this much larger than `tolerance_px`, so that a pair at
/// the tolerance is never two cells apart.
const CELL_MARGIN: f64 = 1e-9;

/// The cells of the second set, and for each cell, with a border of one
/// cell, the indices in the 3 x 3 cells around it.
pub(crate) struct Grid {
    origin_x: f64,
    origin_y: f64,
    cell_size_px: f64,
    n_columns: i64,
    n_rows: i64,
    cell_starts: Vec<usize>,
    cell_indices: Vec<u32>,
}

impl Grid {
    pub(crate) fn new(minutiae_b: &Minutiae, tolerance_px: f64) -> Grid {
        let cell_size_px = tolerance_px * (1.0 + CELL_MARGIN) + CELL_MARGIN;
        let ((origin_x, origin_y), (end_x, end_y)) = find_bounds(minutiae_b);
        let mut grid = Grid {
            origin_x,
            origin_y,
            cell_size_px,
            n_columns: ((end_x - origin_x) / cell_size_px).floor() as i64 + 1,
            n_rows: ((end_y - origin_y) / cell_size_px).floor() as i64 + 1,
            cell_starts: Vec::new(),
            cell_indices: Vec::new(),
        };
        let cells = grid.fill_cells(minutiae_b);
        grid.list_neighbourhoods(&cells);
        grid
    }

    /// The indices of the set in each cell, in index order.
    fn fill_cells(&self, minutiae_b: &Minutiae) -> Vec<Vec<u32>> {
        let mut cells = vec![Vec::new(); (self.n_columns * self.n_rows) as usize];
        for j in 0..minutiae_b.count_minutiae() {
            let (x, y) = minutiae_b.get_position(j);
            let column = ((x - self.origin_x) / self.cell_size_px).floor() as i64;
            let row = ((y - self.origin_y) / self.cell_size_px).floor() as i64;
            cells[(row * self.n_columns + column) as usize].push(j as u32);
        }
        cells
    }

    /// For each cell of the grid and of its border, row by row, the indices
    /// in the 3 x 3 cells around it.
    fn list_neighbourhoods(&mut self, cells: &[Vec<u32>]) {
        let n_bordered_cells = (self.n_columns + 2) * (self.n_rows + 2);
        self.cell_starts = Vec::with_capacity(n_bordered_cells as usize + 1);
        for row in -1..=self.n_rows {
            for column in -1..=self.n_columns {
                self.cell_starts.push(self.cell_indices.len());
                self.append_neighbours(cells, row, column);
            }
        }
        self.cell_starts.push(self.cell_indices.len());
    }

    /// Append the indices of the cells of the grid around (row, column).
    fn append_neighbours(&mut self, cells: &[Vec<u32>], row: i64, column: i64) {
        for &(step_row, step_column) in &NEIGHBOUR_STEPS {
            let (near_row, near_column) = (row + step_row, column + step_column);
            if self.is_inside(near_row, near_column) {
                let cell = (near_row * self.n_columns + near_column) as usize;
                self.cell_indices.extend_from_slice(&cells[cell]);
            }
        }
    }

    fn is_inside(&self, row: i64, column: i64) -> bool {
        row >= 0 && row < self.n_rows && column >= 0 && column < self.n_columns
    }

    /// The indices of the second set in the 3 x 3 cells around (x, y).
    pub(crate) fn list_near(&self, x: f64, y: f64) -> &[u32] {
        let column = ((x - self.origin_x) / self.cell_size_px).floor();
        let row = ((y - self.origin_y) / self.cell_size_px).floor();
        if !self.is_inside_border(row, column) {
            return &[];
        }
        let cell = ((row as i64 + 1) * (self.n_columns + 2) + (column as i64 + 1)) as usize;
        &self.cell_indices[self.cell_starts[cell]..self.cell_starts[cell + 1]]
    }

    /// True when the cell (row, column) lies in the grid or in its border.
    fn is_inside_border(&self, row: f64, column: f64) -> bool {
        column >= -1.0
            && column <= self.n_columns as f64
            && row >= -1.0
            && row <= self.n_rows as f64
    }
}

/// The smallest and the largest x and y of the set.
fn find_bounds(minutiae: &Minutiae) -> ((f64, f64), (f64, f64)) {
    let (mut origin_x, mut origin_y) = (f64::INFINITY, f64::INFINITY);
    let (mut end_x, mut end_y) = (f64::NEG_INFINITY, f64::NEG_INFINITY);
    for j in 0..minutiae.count_minutiae() {
        let (x, y) = minutiae.get_position(j);
        origin_x = origin_x.min(x);
        origin_y = origin_y.min(y);
        end_x = end_x.max(x);
        end_y = end_y.max(y);
    }
    ((origin_x, origin_y), (end_x, end_y))
}
