"""Rigid transforms of the plane, and the match rule of E0.

A transform is a tuple (phi, tx, ty): a rotation by phi degrees about the
origin, then a translation. It maps a point p to R(phi) p + t. There is no
scale and no reflection.

A minutia set is a `Minutiae`: `positions`, shape (n, 2), and `directions`
in degrees, shape (n,), in one frame.
"""
from collections import namedtuple

import numpy as np

Minutiae = namedtuple("Minutiae", "positions directions")
ROW_AXIS = -2    # the axis of the rows in a stack of 2 x 2 matrices


def build_minutiae(rows):
    """A `Minutiae` from rows that start with x, y, theta."""
    positions = np.array([row[:2] for row in rows], float).reshape(-1, 2)
    directions = np.array([row[2] for row in rows], float).reshape(-1)
    return Minutiae(positions, directions)


def select(minutiae, keep):
    """The minutiae whose index is in the boolean or integer array `keep`."""
    return Minutiae(minutiae.positions[keep], minutiae.directions[keep])


def match(transform, minutiae_pair, tolerances):
    """The match set of `transform` from minutiae a to minutiae b,
    `minutiae_pair`, as an array of (i, j) rows.

    The candidates are the pairs inside both `tolerances` (tolerance_px,
    tolerance_deg); of these, the mutual nearest neighbours by position. A
    tie takes the lower index."""
    minutiae_a, minutiae_b = minutiae_pair
    tolerance_px, tolerance_deg = tolerances
    if not len(minutiae_a.positions) or not len(minutiae_b.positions):
        return np.zeros((0, 2), int)
    distance_px = _measure_moved_distances(transform, minutiae_pair)
    is_inside = distance_px <= tolerance_px
    is_inside &= np.abs(
        wrap_angle(minutiae_b.directions[None, :] - minutiae_a.directions[:, None]
                   - transform[0])) <= tolerance_deg
    return _find_mutual_nearest(np.where(is_inside, distance_px, np.inf))


def match_by_position(transform, minutiae_pair, tolerance_px):
    """`match` without the direction tolerance: the candidates are the
    pairs inside `tolerance_px`."""
    minutiae_a, minutiae_b = minutiae_pair
    if not len(minutiae_a.positions) or not len(minutiae_b.positions):
        return np.zeros((0, 2), int)
    distance_px = _measure_moved_distances(transform, minutiae_pair)
    is_inside = distance_px <= tolerance_px
    return _find_mutual_nearest(np.where(is_inside, distance_px, np.inf))


def _measure_moved_distances(transform, minutiae_pair):
    """The distance of each minutia of b to each minutia of a under
    `transform`: shape (n_a, n_b)."""
    minutiae_a, minutiae_b = minutiae_pair
    moved_a = apply_transform(transform, minutiae_a.positions)
    return np.hypot(moved_a[:, None, 0] - minutiae_b.positions[None, :, 0],
                    moved_a[:, None, 1] - minutiae_b.positions[None, :, 1])


def _find_mutual_nearest(inside_distance_px):
    """The (i, j) rows of the pairs that are each other's nearest inside the
    tolerances; `inside_distance_px` is infinite outside them."""
    nearest_j, nearest_i = inside_distance_px.argmin(1), inside_distance_px.argmin(0)
    every_i = np.arange(len(inside_distance_px))
    is_mutual = (np.isfinite(inside_distance_px[every_i, nearest_j])
                 & (nearest_i[nearest_j] == every_i))
    i = np.nonzero(is_mutual)[0]
    return np.stack([i, nearest_j[i]], 1)


def count_exclusive(matches, other_matches):
    """|matches \\ other_matches| for two match sets given as arrays of (i, j)
    rows."""
    return len({tuple(match) for match in np.asarray(matches).tolist()}
               - {tuple(match) for match in np.asarray(other_matches).tolist()})


def measure_displacement(transform_1, transform_2, points):
    """||transform_1(p) - transform_2(p)|| for each point p of `points`."""
    points = np.asarray(points, float).reshape(-1, 2)
    return (
        np.hypot(*(apply_transform(transform_1, points) - apply_transform(transform_2, points)).T)
        if len(points) else np.zeros(0))


def fit_transform(source_points, target_points):
    """The least-squares rotation and translation that map `source_points` onto `target_points`.
    None for fewer than two point pairs."""
    source_points, target_points = (np.asarray(source_points, float),
                                    np.asarray(target_points, float))
    if len(source_points) < 2:
        return None
    source_mean, target_mean = source_points.mean(0), target_points.mean(0)
    source_centred, target_centred = source_points - source_mean, target_points - target_mean
    rotation_deg = np.degrees(np.arctan2((source_centred[:, 0] * target_centred[:, 1]
                                          - source_centred[:, 1] * target_centred[:, 0]).sum(),
                                         (source_centred * target_centred).sum()))
    translation_px = target_mean - build_rotation_matrix(rotation_deg) @ source_mean
    return (float(rotation_deg), float(translation_px[0]), float(translation_px[1]))


def compose_transforms(transform_2, transform_1):
    """The transform `transform_2` after `transform_1`."""
    translation_px = (build_rotation_matrix(transform_2[0]) @ np.array(transform_1[1:], float)
                      + np.array(transform_2[1:], float))
    return (float(wrap_angle(transform_1[0] + transform_2[0])), float(translation_px[0]),
            float(translation_px[1]))


def invert_transform(transform):
    translation_px = -(build_rotation_matrix(-transform[0]) @ np.array(transform[1:], float))
    return (float(wrap_angle(-transform[0])), float(translation_px[0]), float(translation_px[1]))


def apply_transform(transform, points):
    return (np.asarray(points, float) @ build_rotation_matrix(transform[0]).T
            + np.array(transform[1:], float))


def build_rotation_matrices(rotations_deg):
    """Rotation matrices for an array of angles, shape (H, 2, 2)."""
    cosine, sine = np.cos(np.radians(rotations_deg)), np.sin(np.radians(rotations_deg))
    return np.stack([np.stack([cosine, -sine], -1), np.stack([sine, cosine], -1)], ROW_AXIS)


def build_rotation_matrix(rotation_deg):
    cosine, sine = np.cos(np.radians(rotation_deg)), np.sin(np.radians(rotation_deg))
    return np.array([[cosine, -sine], [sine, cosine]])


def wrap_angle(angle_deg):
    """Degrees to [-180, 180)."""
    return (np.asarray(angle_deg, float) + 180.0) % 360.0 - 180.0
