"""Rigid transforms of the plane, and the match rule of E0.

A transform is a tuple (phi, tx, ty): a rotation by phi degrees about the
origin, then a translation. It maps a point p to R(phi) p + t. There is no
scale and no reflection.

A minutia set is a `Minutiae`: positions `p`, shape (n, 2), and directions
`t` in degrees, shape (n,), in one frame.
"""
from collections import namedtuple

import numpy as np

Minutiae = namedtuple("Minutiae", "p t")


def minutiae(rows):
    """A `Minutiae` from rows that start with x, y, theta."""
    p = np.array([r[:2] for r in rows], float).reshape(-1, 2)
    t = np.array([r[2] for r in rows], float).reshape(-1)
    return Minutiae(p, t)


def subset(m, keep):
    """The minutiae whose index is in the boolean or integer array `keep`."""
    return Minutiae(m.p[keep], m.t[keep])


def wrap(deg):
    """Degrees to [-180, 180)."""
    return (np.asarray(deg, float) + 180.0) % 360.0 - 180.0


def rot(phi):
    c, s = np.cos(np.radians(phi)), np.sin(np.radians(phi))
    return np.array([[c, -s], [s, c]])


def rots(phi):
    """Rotation matrices for an array of angles, shape (H, 2, 2)."""
    c, s = np.cos(np.radians(phi)), np.sin(np.radians(phi))
    return np.stack([np.stack([c, -s], -1), np.stack([s, c], -1)], -2)


def apply(T, P):
    return np.asarray(P, float) @ rot(T[0]).T + np.array(T[1:], float)


def compose(T2, T1):
    """The transform `T2` after `T1`."""
    t = rot(T2[0]) @ np.array(T1[1:], float) + np.array(T2[1:], float)
    return (float(wrap(T1[0] + T2[0])), float(t[0]), float(t[1]))


def inverse(T):
    t = -(rot(-T[0]) @ np.array(T[1:], float))
    return (float(wrap(-T[0])), float(t[0]), float(t[1]))


def fit(P, Q):
    """The least-squares rotation and translation that map `P` onto `Q`.
    None for fewer than two point pairs."""
    P, Q = np.asarray(P, float), np.asarray(Q, float)
    if len(P) < 2:
        return None
    mp, mq = P.mean(0), Q.mean(0)
    a, b = P - mp, Q - mq
    phi = np.degrees(np.arctan2((a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum(),
                                (a * b).sum()))
    t = mq - rot(phi) @ mp
    return (float(phi), float(t[0]), float(t[1]))


def match(T, A, B, tol_p, tol_d=None):
    """The match set of `T` from `A` to `B`, as an array of (i, j) rows.

    The candidates are the pairs inside both tolerances; of these, the mutual
    nearest neighbours by position. A tie takes the lower index. With
    `tol_d` None, the direction is not checked."""
    if not len(A.p) or not len(B.p):
        return np.zeros((0, 2), int)
    pa = apply(T, A.p)
    d = np.hypot(pa[:, None, 0] - B.p[None, :, 0], pa[:, None, 1] - B.p[None, :, 1])
    ok = d <= tol_p
    if tol_d is not None:
        ok &= np.abs(wrap(B.t[None, :] - A.t[:, None] - T[0])) <= tol_d
    dm = np.where(ok, d, np.inf)
    ja, ib = dm.argmin(1), dm.argmin(0)
    rows = np.arange(len(pa))
    keep = np.isfinite(dm[rows, ja]) & (ib[ja] == rows)
    i = np.nonzero(keep)[0]
    return np.stack([i, ja[i]], 1)


def exclusive(m2, m1):
    """|m2 \\ m1| for two match sets given as arrays of (i, j) rows."""
    return len({tuple(r) for r in np.asarray(m2).tolist()}
               - {tuple(r) for r in np.asarray(m1).tolist()})


def displacement(T1, T2, P):
    """||T1(p) - T2(p)|| for each point of `P`."""
    P = np.asarray(P, float).reshape(-1, 2)
    return np.hypot(*(apply(T1, P) - apply(T2, P)).T) if len(P) else np.zeros(0)
