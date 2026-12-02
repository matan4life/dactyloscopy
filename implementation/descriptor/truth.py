"""The descriptor against the ground truth: the true anchor pairs of two
regions, the rank of the first true pair in an order, the place error of an
anchor pair, the A3 differences of the true pairs, and the candidate counts
of an anchor pair.
"""
import math

import numpy as np


# ------------------------------------------------------------ true pairs
def true_anchors(pairs, region_a, region_b):
    """The pairs of a ground-truth list whose two minutiae lie in the
    regions."""
    ra, rb = set(int(i) for i in region_a), set(int(j) for j in region_b)
    return [(int(i), int(j)) for i, j in pairs if int(i) in ra and int(j) in rb]


def true_in_regions(lst, da, db):
    """`true_anchors` of two descriptions; none when a region has fewer than
    two minutiae."""
    if len(da["region_minutiae"]) < 2 or len(db["region_minutiae"]) < 2:
        return []
    return true_anchors(lst, da["region_minutiae"], db["region_minutiae"])


def rank(anchor_a, anchor_b, true):
    """The position, from 1, of the first true anchor pair, or None."""
    if not true or not len(anchor_a):
        return None
    big = np.int64(1) << 32
    codes = np.asarray(anchor_a, np.int64) * big + np.asarray(anchor_b, np.int64)
    hit = np.isin(codes, np.array([i * big + j for i, j in true], np.int64))
    return int(np.argmax(hit)) + 1 if hit.any() else None


def rank_in(order, true):
    """`rank` of an order, {anchor_a, anchor_b}; `e1_real.rank_of` with
    numpy."""
    return rank(order["anchor_a"], order["anchor_b"], true)


def a3_differences(da, db, true):
    """The turned differences, in degrees, of the from_minutia_direction
    angle between each true anchor pair and each of its true neighbours."""
    pa = {int(i): q for q, i in enumerate(da["region_minutiae"])}
    pb = {int(j): q for q, j in enumerate(db["region_minutiae"])}
    out = []
    for i, j in true:
        for k, l in true:
            if k == i:
                continue
            x, y = da["angles"][pa[i], pa[k]], db["angles"][pb[j], pb[l]]
            if math.isnan(x) or math.isnan(y):
                continue
            d = abs(x - y)
            out.append(math.degrees(min(d, 2.0 * math.pi - d)))
    return out


# ------------------------------------------------------------ place
def place_error(a, b, anchor_a, anchor_b, centre_a, centre_b):
    """e of each anchor pair."""
    pa = np.asarray(a.p, float).reshape(-1, 2)[np.asarray(anchor_a, int)] - np.asarray(centre_a)
    pb = np.asarray(b.p, float).reshape(-1, 2)[np.asarray(anchor_b, int)] - np.asarray(centre_b)
    d = pb - pa
    return np.hypot(d[:, 0], d[:, 1])


def place_order(anchor_a, anchor_b, e):
    """The anchor pairs ranked by e alone: e ascending, then anchor_a, then
    anchor_b."""
    return np.lexsort((np.asarray(anchor_b), np.asarray(anchor_a), np.asarray(e)))


# ------------------------------------------------------------ candidates
def candidate_counts(da, db, s1, s2_deg):
    """C[i, j]: for anchor pair (i, j), the mean over the neighbours k of i
    of the number of neighbours l of j inside both windows; positions in
    the regions. A neighbour pair whose angle does not exist is outside."""
    Da, Db = da["distances"], db["distances"]
    Aa, Ab = da["angles"], db["angles"]
    na, nb = len(Da), len(Db)
    rad = s2_deg * (math.pi / 180.0)
    C = np.zeros((na, nb))
    if na < 2 or nb < 2:
        return C
    offb = ~np.eye(nb, dtype=bool)
    for i in range(na):
        ks = np.array([k for k in range(na) if k != i])
        dD = np.abs(Da[i, ks][:, None, None] - Db[None, :, :])
        d = np.abs(Aa[i, ks][:, None, None] - Ab[None, :, :])
        dA = np.minimum(d, 2.0 * math.pi - d)
        ok = (dD <= s1) & (dA <= rad) & offb[None, :, :]
        C[i] = ok.sum(axis=2).mean(axis=0)
    return C
