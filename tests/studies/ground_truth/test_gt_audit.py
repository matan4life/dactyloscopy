"""Tests for `implementation/studies/ground_truth/gt_audit.py`, on made-up images."""
import numpy as np
from PIL import Image

from implementation.alignment import pixels
from implementation.common import rigid
from implementation.studies.ground_truth import gt_audit


def test_the_moved_image_lands_where_the_transform_says():
    ha, hb, w = 60, 80, 70
    a = np.full((ha, w), 255, np.uint8)
    a[10:14, 20:24] = 0                     # a dark block: rows 10-13, cols 20-23
    T = (30.0, 15.0, -5.0)                  # in the .xyt frame, y up
    coef = pixels.affine(T, ha, hb)
    moved = np.array(Image.fromarray(a).transform(
        (w, hb), Image.AFFINE, coef, resample=Image.NEAREST, fillcolor=255))
    # the centre of the block in the .xyt frame of a, then under T
    x, y = rigid.apply(T, [[22.0, ha - 12.0]])[0]
    col, row = int(round(x)), int(round(hb - y))
    assert moved[row, col] == 0
    assert (moved == 0).sum() >= 10


def _rec(status, prov, share, n, n2):
    return {"edge_status": status, "provenance": prov, "overlap_share": share,
            "per_extractor": {"mindtct": {"n_star": n, "margin": n - n2},
                              "iso-extract": {"n_star": n - 1, "margin": 0}}}


def test_the_audit_list_follows_the_declared_order():
    recs = [_rec("map", "direct", 0.9, 30, 2) for _ in range(12)]
    recs[3] = _rec("flagged", "map-only", 0.2, 20, 15)
    recs[5] = _rec("weak", None, None, 3, 0)
    recs[7] = _rec("weak", "map-only", 0.1, 4, 0)
    recs[8] = _rec("map", "direct", 0.9, 30, 25)
    got = gt_audit.choose(recs, 1)
    assert got[:3] == [("flagged or disputed", 3), ("no ground truth", 5),
                       ("map-only, smallest overlap", 7)]
    assert ("map-only, smallest overlap", 3) not in got
    assert got[3] == ("smallest margin", 8)
    assert len({k for _, k in got}) == len(got)
    assert sum(r == "random direct" for r, _ in got) <= 5
    assert gt_audit.choose(recs, 1) == got
