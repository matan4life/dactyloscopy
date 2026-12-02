"""The filters of E4: each ranks the anchor pairs of the regions of two
impressions. The first K anchor pairs of a ranking are the candidates of
`prefilter.search`.
"""
import numpy as np

from implementation.common import rigid
from implementation.descriptor import baseline, descriptor, truth

MODEL = ("square", "from_x_axis")   # the region and the angle of the manuscript
FILTERS = ("published", "tuned", "oracle", "baseline", "place", "random")
THRESHOLD_FILTERS = ("published", "tuned", "oracle")


def ranked(name, A, B, ctx):
    """The ranked anchor pairs of one filter, full-list indices:
    {anchor_a, anchor_b, match_ratio (None if the filter has none)}."""
    side, tol_d, tol_a = ctx["published"]
    if name in ("published", "tuned", "oracle"):
        if name == "tuned":
            side, tol_d, tol_a = ctx["tuned"]
        cb = None
        if name == "oracle":
            ca = descriptor.describe(A, *MODEL, side)["centre"]
            cb = rigid.apply(ctx["transform"], ca[None])[0]
        out = descriptor.compare(A, B, *MODEL, side, tol_d, tol_a, centre_b=cb)
        return {"anchor_a": out["anchor_a"], "anchor_b": out["anchor_b"],
                "match_ratio": out["match_ratio"]}
    da = descriptor.describe(A, *MODEL, side)
    db = descriptor.describe(B, *MODEL, side)
    if name == "baseline":
        o = baseline.order(da, db, ctx["baseline_k"])
        return {"anchor_a": o["anchor_a"], "anchor_b": o["anchor_b"], "match_ratio": None}
    ia = np.asarray(da["region_minutiae"], np.int64)
    ib = np.asarray(db["region_minutiae"], np.int64)
    if len(ia) < 2 or len(ib) < 2:
        none = np.zeros(0, np.int64)
        return {"anchor_a": none, "anchor_b": none.copy(), "match_ratio": None}
    aa, ab = np.repeat(ia, len(ib)), np.tile(ib, len(ia))
    if name == "place":
        e = truth.place_error(A, B, aa, ab, da["centre"], db["centre"])
        q = truth.place_order(aa, ab, e)
    elif name == "random":
        q = np.random.default_rng(ctx["random_key"]).permutation(len(aa))
    else:
        raise ValueError("unknown filter %r" % name)
    return {"anchor_a": aa[q], "anchor_b": ab[q], "match_ratio": None}
