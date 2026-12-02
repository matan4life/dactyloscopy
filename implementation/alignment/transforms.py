"""Two transforms of one pair of impressions, compared: the zone of the pair
under a transform, how far apart two transforms put that zone, and whether a
kept transform succeeds against the ground truth. Also the tolerance of each
extractor.
"""
import numpy as np

from implementation.common import rigid
from implementation.extraction import templates


def tolerances(tol):
    """A tolerance for each extractor, {e: (position, direction)}, from such
    a dict or from one (position, direction) pair for both."""
    if isinstance(tol, dict):
        return {e: (float(tol[e][0]), float(tol[e][1])) for e in templates.EXTRACTORS}
    return {e: (float(tol[0]), float(tol[1])) for e in templates.EXTRACTORS}


def zone(images, a, b, T):
    """The minutiae of a, both extractors, whose image under T lies in the
    foreground of b."""
    P = np.vstack([images[a][e]["all"].p for e in templates.EXTRACTORS])
    return P[templates.in_foreground(images[b], rigid.apply(T, P))]


def apart(images, a, b, T1, T2):
    """The larger, over the zones of T1 and T2, median displacement of the
    zone minutiae between T1 and T2; 0 when both zones are empty."""
    out = 0.0
    for T in (T1, T2):
        pts = zone(images, a, b, T)
        if len(pts):
            out = max(out, float(np.median(rigid.displacement(T1, T2, pts))))
    return out


def success(images, a, b, T, T_gt, limit):
    """(succeeded, apart in px); no transform fails."""
    if T is None:
        return False, None
    d = apart(images, a, b, tuple(T), tuple(T_gt))
    return bool(d <= limit), float(d)
