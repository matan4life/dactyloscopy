"""Two transforms of one pair of impressions, compared: the zone of the pair
under a transform, how far apart two transforms put that zone, and whether a
kept transform succeeds against the ground truth. Also the tolerance of each
extractor.
"""
from typing import NamedTuple

import numpy as np

from implementation.common import rigid
from implementation.extraction import templates


def build_tolerances(tolerance):
    """A tolerance for each extractor, {e: (position, direction)}, from such
    a dict or from one (position, direction) pair for both."""
    if isinstance(tolerance, dict):
        return {extractor: _convert_tolerance(tolerance[extractor])
                for extractor in templates.EXTRACTORS}
    return {extractor: _convert_tolerance(tolerance) for extractor in templates.EXTRACTORS}


def _convert_tolerance(tolerance):
    """(position, direction) as floats."""
    return float(tolerance[0]), float(tolerance[1])


class ImagePair(NamedTuple):
    """The images of a subset, as `templates.load_images` gives them, and
    the names of the two impressions of a pair."""
    images: dict
    name_a: str
    name_b: str


def check_success(image_pair, transforms, limit_px):
    """(succeeded, apart in px) of a kept transform against the true one,
    `transforms` (kept, true), on the ImagePair; no transform fails."""
    transform, true_transform = transforms
    if transform is None:
        return False, None
    apart_px = measure_apart(image_pair, (tuple(transform), tuple(true_transform)))
    return bool(apart_px <= limit_px), float(apart_px)


def measure_apart(image_pair, transforms):
    """The larger, over the zones of the two `transforms` of the ImagePair,
    median displacement of the zone minutiae between the two; 0 when both
    zones are empty."""
    transform_1, transform_2 = transforms
    out = 0.0
    for transform in (transform_1, transform_2):
        positions = find_zone_positions(image_pair, transform)
        if len(positions):
            out = max(out, float(
                np.median(rigid.measure_displacement(transform_1, transform_2, positions))))
    return out


def find_zone_positions(image_pair, transform):
    """The minutiae of a of the ImagePair, both extractors, whose image
    under T lies in the foreground of b."""
    images, name_a, name_b = image_pair
    positions = np.vstack(
        [images[name_a][extractor]["all"].positions for extractor in templates.EXTRACTORS])
    return positions[templates.is_in_foreground(images[name_b],
                                                rigid.apply_transform(transform, positions))]
