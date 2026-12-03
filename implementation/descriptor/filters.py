"""The filters of E4: each ranks the anchor pairs of the regions of two
impressions. The first K anchor pairs of a ranking are the candidates of
`prefilter.search`.
"""
from typing import NamedTuple

import numpy as np

from implementation.common import rigid
from implementation.descriptor import baseline, descriptor, truth

MODEL = ("square", "from_x_axis")   # the region and the angle of the manuscript
FILTERS = ("published", "tuned", "oracle", "baseline", "place", "random")
THRESHOLD_FILTERS = ("published", "tuned", "oracle")


class _Impressions(NamedTuple):
    """Two impressions and their descriptions under MODEL."""
    minutiae_a: rigid.Minutiae
    minutiae_b: rigid.Minutiae
    description_a: dict
    description_b: dict


def rank_anchor_pairs(name, minutiae_pair, context):
    """The ranked anchor pairs of one filter for the impressions
    `minutiae_pair` (a, b), full-list indices: {anchor_a, anchor_b,
    match_ratio (None if the filter has none)}."""
    square_side_px, _, _ = context["published"]
    minutiae_a, minutiae_b = minutiae_pair
    if name in THRESHOLD_FILTERS:
        return _rank_by_match_ratio(name, minutiae_pair, context)
    impressions = _Impressions(minutiae_a, minutiae_b,
                               descriptor.describe(minutiae_a, *MODEL, square_side_px),
                               descriptor.describe(minutiae_b, *MODEL, square_side_px))
    if name == "baseline":
        return _rank_by_baseline(impressions, context["baseline_k"])
    return _rank_without_descriptor(name, impressions, context)


def _rank_by_match_ratio(name, minutiae_pair, context):
    """The order of `descriptor.compare` with the published or the tuned
    parameters; the oracle filter centres b on the moved centre of a."""
    square_side_px, distance_tolerance_px, angle_tolerance_deg = context[
        "tuned" if name == "tuned" else "published"]
    minutiae_a, minutiae_b = minutiae_pair
    centre_b = (_find_oracle_centre(minutiae_a, square_side_px, context) if name == "oracle"
                else None)
    out = descriptor.compare(minutiae_a, minutiae_b, *MODEL, square_side_px,
                             distance_tolerance_px, angle_tolerance_deg, centre_b=centre_b)
    return {"anchor_a": out["anchor_a"], "anchor_b": out["anchor_b"],
            "match_ratio": out["match_ratio"]}


def _find_oracle_centre(minutiae_a, square_side_px, context):
    """The centre of a under `context["transform"]`."""
    centre_a = descriptor.describe(minutiae_a, *MODEL, square_side_px)["centre"]
    return rigid.apply_transform(context["transform"], centre_a[None])[0]


def _rank_by_baseline(impressions, n_neighbours):
    baseline_order = baseline.order_anchor_pairs(impressions.description_a,
                                                 impressions.description_b, n_neighbours)
    return {"anchor_a": baseline_order["anchor_a"], "anchor_b": baseline_order["anchor_b"],
            "match_ratio": None}


def _rank_without_descriptor(name, impressions, context):
    """Every anchor pair of the two regions, ranked by the place error or at
    random; none when a region gives no anchor pairs."""
    region_minutiae_a = np.asarray(impressions.description_a["region_minutiae"], np.int64)
    region_minutiae_b = np.asarray(impressions.description_b["region_minutiae"], np.int64)
    if not descriptor.has_anchor_pairs(len(region_minutiae_a), len(region_minutiae_b)):
        empty = np.zeros(0, np.int64)
        return {"anchor_a": empty, "anchor_b": empty.copy(), "match_ratio": None}
    anchor_a, anchor_b = (np.repeat(region_minutiae_a, len(region_minutiae_b)),
                          np.tile(region_minutiae_b, len(region_minutiae_a)))
    if name == "place":
        ranking = _order_by_place_error(impressions, (anchor_a, anchor_b))
    elif name == "random":
        ranking = np.random.default_rng(context["random_key"]).permutation(len(anchor_a))
    else:
        raise ValueError("unknown filter %r" % name)
    return {"anchor_a": anchor_a[ranking], "anchor_b": anchor_b[ranking], "match_ratio": None}


def _order_by_place_error(impressions, anchors):
    anchor_a, anchor_b = anchors
    place_error_px = truth.compute_place_error(
        (impressions.minutiae_a, impressions.minutiae_b), (anchor_a, anchor_b),
        (impressions.description_a["centre"], impressions.description_b["centre"]))
    return truth.order_by_place_error(anchor_a, anchor_b, place_error_px)
