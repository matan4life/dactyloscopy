"""The baseline of Brief RECS-4, step A2, as the section Baseline of
`docs/descriptor.md` defines it: the region and the centre of
(square, from_x_axis), the sorted distances from each region minutia to the
other region minutiae, no angles, nothing learned. numpy only.
"""
import numpy as np

from implementation.descriptor import descriptor

REGION = "square"
ANGLE = "from_x_axis"
K_VALUES = tuple(range(1, 9))   # Brief RECS-4, A2: convention


def profiles(distances, k):
    """v(m) of each region minutia: its k smallest distances to the other
    region minutiae, ascending. `distances` is the matrix of step 3."""
    D = np.array(distances, float)
    n = len(D)
    if n < 2:
        return np.zeros((n, 0))
    np.fill_diagonal(D, np.inf)
    return np.sort(D, axis=1)[:, :min(int(k), n - 1)]


def order(da, db, k):
    """Every anchor pair of M'_a x M'_b with its score, in the order of the
    baseline: score ascending, then anchor_a, then anchor_b. `da` and `db`
    come from `descriptor.describe`. A region with fewer than 2 minutiae
    gives no anchor pairs."""
    ia = np.asarray(da["region_minutiae"], np.int64)
    ib = np.asarray(db["region_minutiae"], np.int64)
    na, nb = len(ia), len(ib)
    if na < 2 or nb < 2:
        none = np.zeros(0, np.int64)
        return {"anchor_pairs_defined": False, "anchor_a": none, "anchor_b": none.copy(),
                "score": np.zeros(0), "k_used": 0}
    kk = min(int(k), na - 1, nb - 1)
    va, vb = profiles(da["distances"], kk), profiles(db["distances"], kk)
    S = np.abs(va[:, None, :] - vb[None, :, :]).sum(axis=2).ravel()
    A = np.repeat(ia, nb)
    B = np.tile(ib, na)
    q = np.lexsort((B, A, S))
    return {"anchor_pairs_defined": True, "anchor_a": A[q], "anchor_b": B[q], "score": S[q],
            "k_used": kk}


def compare(a, b, k, square_side_px, centre_a=None, centre_b=None):
    """The baseline order for impressions `a` and `b`."""
    da = descriptor.describe(a, REGION, ANGLE, square_side_px, centre=centre_a)
    db = descriptor.describe(b, REGION, ANGLE, square_side_px, centre=centre_b)
    return order(da, db, k)
