"""Tests for `implementation/studies/ground_truth/gt_audit.py`, on made-up images."""
import numpy as np
from PIL import Image

from implementation.alignment import pixels
from implementation.common import rigid
from implementation.studies.ground_truth import gt_audit

WHITE = 255


def test_the_moved_image_lands_where_the_transform_says():
    height_a, height_b, width = 60, 80, 70
    image_a = np.full((height_a, width), WHITE, np.uint8)
    image_a[10:14, 20:24] = 0                     # a dark block: rows 10-13, cols 20-23
    transform = (30.0, 15.0, -5.0)                  # in the .xyt frame, y up
    coefficients = pixels.compute_affine(transform, height_a, height_b)
    moved = np.array(Image.fromarray(image_a).transform(
        (width, height_b), Image.AFFINE, coefficients, resample=Image.NEAREST, fillcolor=WHITE))
    # the centre of the block in the .xyt frame of a, then under T
    x, y = rigid.apply_transform(transform, [[22.0, height_a - 12.0]])[0]
    pixel_column, pixel_row = int(round(x)), int(round(height_b - y))
    assert moved[pixel_row, pixel_column] == 0
    assert (moved == 0).sum() >= 10


def _build_pair_record(edge, share, counts):
    """A pair record: `edge` is (status, provenance), `counts` (N*, N2) of mindtct."""
    status, provenance = edge
    n_star, n_second = counts
    return {"edge_status": status, "provenance": provenance, "overlap_share": share,
            "per_extractor": {"mindtct": {"n_star": n_star, "margin": n_star - n_second},
                              "iso-extract": {"n_star": n_star - 1, "margin": 0}}}


def test_the_audit_list_follows_the_declared_order():
    pair_records = [_build_pair_record(("map", "direct"), 0.9, (30, 2)) for _ in range(12)]
    pair_records[3] = _build_pair_record(("flagged", "map-only"), 0.2, (20, 15))
    pair_records[5] = _build_pair_record(("weak", None), None, (3, 0))
    pair_records[7] = _build_pair_record(("weak", "map-only"), 0.1, (4, 0))
    pair_records[8] = _build_pair_record(("map", "direct"), 0.9, (30, 25))
    chosen = gt_audit.choose(pair_records, 1)
    assert chosen[:3] == [("flagged or disputed", 3), ("no ground truth", 5),
                          ("map-only, smallest overlap", 7)]
    assert ("map-only, smallest overlap", 3) not in chosen
    assert chosen[3] == ("smallest margin", 8)
    assert len({pair_index for _, pair_index in chosen}) == len(chosen)
    assert sum(reason == "random direct" for reason, _ in chosen) <= gt_audit.PAIRS_PER_REASON
    assert gt_audit.choose(pair_records, 1) == chosen
