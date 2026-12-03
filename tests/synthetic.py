"""Synthetic inputs that several test files share, and the checks they share.
Nothing here comes from a corpus."""
from typing import NamedTuple

import numpy as np

from implementation.common import rigid

RIDGE_IMAGE_SIZE_PX = 384
SINGULARITY_OFFSET_PX = 60   # the core lies above the centre, the delta below it
RIDGE_PERIOD_PX = 9.0
GREY_MEAN = 128
GREY_AMPLITUDE = 110
GREY_MAX = 255
MASTER_N_MINUTIAE = 60
MASTER_SIZE_PX = 400
MASTER_SPACING_PX = 12.0
CROP_PX = 300
NOISE_PX = 1.0
NOISE_DEG = 4.0
DROP_FRACTION = 0.1
N_SPURIOUS = 3


def draw_ridges(size_px=RIDGE_IMAGE_SIZE_PX):
    """A ridge field with a core and a delta, period 9 px."""
    y, x = np.mgrid[0:size_px, 0:size_px].astype(float)
    core, delta = ((size_px / 2, size_px / 2 - SINGULARITY_OFFSET_PX),
                   (size_px / 2, size_px / 2 + SINGULARITY_OFFSET_PX))
    phase = 2 * np.pi * (np.hypot(x - core[0], y - core[1])
                         + 2 * np.arctan2(y - core[1], x - core[0])
                         - 2 * np.arctan2(y - delta[1], x - delta[0])) / RIDGE_PERIOD_PX
    return np.clip(np.rint(GREY_MEAN + GREY_AMPLITUDE * np.cos(phase)), 0,
                   GREY_MAX).astype(np.uint8)


class MasterShape(NamedTuple):
    """The master of a made-up finger: n points at least `spacing_px` apart
    in a size x size frame."""
    n_minutiae: int = MASTER_N_MINUTIAE
    size_px: float = MASTER_SIZE_PX
    spacing_px: float = MASTER_SPACING_PX


class Capture(NamedTuple):
    """How an impression is taken of a master: the transform, the crop, the
    noise, the dropped share and the spurious minutiae."""
    transform: tuple
    crop_px: float = CROP_PX
    noise_px: float = NOISE_PX
    noise_deg: float = NOISE_DEG
    drop_fraction: float = DROP_FRACTION
    n_spurious: int = N_SPURIOUS


def make_master_minutiae(random_generator, shape=MasterShape()):
    """The master minutiae of one made-up finger of the MasterShape `shape`,
    with directions in degrees."""
    n_minutiae, size_px, spacing_px = shape
    points = []
    while len(points) < n_minutiae:
        point = random_generator.uniform(0, size_px, 2)
        if all(np.hypot(*(point - other)) >= spacing_px for other in points):
            points.append(point)
    return rigid.Minutiae(np.array(points), random_generator.uniform(-180, 180, n_minutiae))


def make_impression_minutiae(random_generator, master, capture):
    """One impression of `master` under the Capture `capture`: the minutiae
    under its transform, kept inside a crop x crop image, with noise,
    dropped and spurious minutiae, in a shuffled order. Returns the minutiae
    and the master index of each, -1 for a spurious one."""
    transform, crop_px, noise_px, noise_deg, drop_fraction, n_spurious = capture
    positions = rigid.apply_transform(transform, master.positions)
    directions = rigid.wrap_angle(master.directions + transform[0])
    is_kept = (((positions >= 0) & (positions < crop_px)).all(1)
               & (random_generator.random(len(positions)) >= drop_fraction))
    master_index = np.nonzero(is_kept)[0]
    positions = (positions[master_index]
                 + random_generator.normal(0, noise_px, (len(master_index), 2)))
    directions = rigid.wrap_angle(directions[master_index]
                                  + random_generator.normal(0, noise_deg, len(master_index)))
    positions = np.vstack([positions, random_generator.uniform(0, crop_px, (n_spurious, 2))])
    directions = np.concatenate([directions, random_generator.uniform(-180, 180, n_spurious)])
    master_index = np.concatenate([master_index, -np.ones(n_spurious, int)])
    order = random_generator.permutation(len(positions))
    return rigid.Minutiae(positions[order], directions[order]), master_index[order]


def round_minutiae(minutiae):
    """The minutiae with positions and directions rounded to integers."""
    return rigid.Minutiae(np.round(minutiae.positions), np.round(minutiae.directions))


def is_bitwise_equal(first, second):
    """True when two float arrays have the same shape and the same bits."""
    first, second = np.asarray(first), np.asarray(second)
    return first.shape == second.shape and np.array_equal(
        np.ascontiguousarray(first, np.float64).view(np.uint64),
        np.ascontiguousarray(second, np.float64).view(np.uint64))
