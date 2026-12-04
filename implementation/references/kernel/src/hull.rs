//! The convex hull of the minutiae of one impression, enlarged by an
//! offset, as `build_hull` and `is_near_hull` of
//! `implementation/references/mcc.py` build and test it.

/// A point (x, y) in pixels.
pub type Point = (f64, f64);

/// The vertices of a convex hull, counter-clockwise: one vertex for one
/// point, two for points on a line.
pub struct Hull {
    vertices: Vec<Point>,
}

impl Hull {
    /// The hull of `points` by the monotone chain; a repeated point counts
    /// once.
    pub fn build(points: &[Point]) -> Hull {
        let ordered = sort_unique(points);
        if ordered.len() < 3 {
            return Hull { vertices: ordered };
        }
        let mut lower = build_chain(ordered.iter());
        let mut upper = build_chain(ordered.iter().rev());
        lower.pop();
        upper.pop();
        lower.extend(upper);
        Hull { vertices: lower }
    }

    /// Whether `point` lies in the hull or within the offset of it: inside
    /// every edge, or within the offset of an edge or of the one vertex.
    pub fn is_near(&self, point: Point, offset_square_px2: f64) -> bool {
        let vertices = &self.vertices;
        match vertices.len() {
            0 => false,
            1 => measure_square_distance(vertices[0], point) <= offset_square_px2,
            2 => {
                measure_segment_square_distance((vertices[0], vertices[1]), point)
                    <= offset_square_px2
            }
            _ => self.is_inside(point) || self.is_near_edge(point, offset_square_px2),
        }
    }

    fn list_edges(&self) -> impl Iterator<Item = (Point, Point)> + '_ {
        let n_vertices = self.vertices.len();
        (0..n_vertices).map(move |index| {
            (
                self.vertices[index],
                self.vertices[(index + 1) % n_vertices],
            )
        })
    }

    fn is_inside(&self, point: Point) -> bool {
        self.list_edges()
            .all(|(start, end)| compute_cross(start, end, point) >= 0.0)
    }

    fn is_near_edge(&self, point: Point, offset_square_px2: f64) -> bool {
        self.list_edges()
            .any(|edge| measure_segment_square_distance(edge, point) <= offset_square_px2)
    }
}

/// The points sorted by x, then y, each once; equal points keep the first.
fn sort_unique(points: &[Point]) -> Vec<Point> {
    let mut ordered = points.to_vec();
    ordered.sort_by(|first, second| {
        first
            .0
            .partial_cmp(&second.0)
            .unwrap()
            .then(first.1.partial_cmp(&second.1).unwrap())
    });
    ordered.dedup();
    ordered
}

/// One chain of the monotone chain: a point that does not turn left is
/// dropped.
fn build_chain<'a>(points: impl Iterator<Item = &'a Point>) -> Vec<Point> {
    let mut chain: Vec<Point> = Vec::new();
    for &point in points {
        while chain.len() >= 2
            && compute_cross(chain[chain.len() - 2], chain[chain.len() - 1], point) <= 0.0
        {
            chain.pop();
        }
        chain.push(point);
    }
    chain
}

/// (first - origin) x (second - origin); positive for a left turn.
fn compute_cross(origin: Point, first: Point, second: Point) -> f64 {
    (first.0 - origin.0) * (second.1 - origin.1) - (first.1 - origin.1) * (second.0 - origin.0)
}

fn measure_square_distance(vertex: Point, point: Point) -> f64 {
    let (difference_x, difference_y) = (point.0 - vertex.0, point.1 - vertex.1);
    difference_x * difference_x + difference_y * difference_y
}

/// The square of the distance from `point` to the segment (start, end):
/// the projection, clamped to [0, 1], of the point on the segment.
fn measure_segment_square_distance(segment: (Point, Point), point: Point) -> f64 {
    let ((start_x, start_y), (end_x, end_y)) = segment;
    let (edge_x, edge_y) = (end_x - start_x, end_y - start_y);
    let (from_x, from_y) = (point.0 - start_x, point.1 - start_y);
    let position = ((from_x * edge_x + from_y * edge_y) / (edge_x * edge_x + edge_y * edge_y))
        .max(0.0)
        .min(1.0);
    let (difference_x, difference_y) = (from_x - position * edge_x, from_y - position * edge_y);
    difference_x * difference_x + difference_y * difference_y
}
