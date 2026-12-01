"""Synthetic inputs that several test files share. Nothing here comes from a
corpus."""
import numpy as np

from implementation.library import rigid


def ridges(size=384):
    """A ridge field with a core and a delta, period 9 px."""
    yy, xx = np.mgrid[0:size, 0:size].astype(float)
    c, d = (size / 2, size / 2 - 60), (size / 2, size / 2 + 60)
    phase = 2 * np.pi * (np.hypot(xx - c[0], yy - c[1])
                         + 2 * np.arctan2(yy - c[1], xx - c[0])
                         - 2 * np.arctan2(yy - d[1], xx - d[0])) / 9.0
    return np.clip(np.rint(128 + 110 * np.cos(phase)), 0, 255).astype(np.uint8)


def finger(rng, n=60, size=400, spacing=12.0):
    """The master minutiae of one made-up finger: n points at least `spacing`
    apart in a size x size frame, with directions in degrees."""
    pts = []
    while len(pts) < n:
        p = rng.uniform(0, size, 2)
        if all(np.hypot(*(p - q)) >= spacing for q in pts):
            pts.append(p)
    return rigid.Minutiae(np.array(pts), rng.uniform(-180, 180, n))


def impression(rng, master, pose, crop=300, noise_p=1.0, noise_t=4.0,
               drop=0.1, spurious=3):
    """One impression of `master`: the minutiae under `pose`, kept inside a
    crop x crop image, with noise, dropped and spurious minutiae, in a
    shuffled order. Returns the minutiae and the master index of each, -1
    for a spurious one."""
    p = rigid.apply(pose, master.p)
    t = rigid.wrap(master.t + pose[0])
    keep = ((p >= 0) & (p < crop)).all(1) & (rng.random(len(p)) >= drop)
    idx = np.nonzero(keep)[0]
    p = p[idx] + rng.normal(0, noise_p, (len(idx), 2))
    t = rigid.wrap(t[idx] + rng.normal(0, noise_t, len(idx)))
    p = np.vstack([p, rng.uniform(0, crop, (spurious, 2))])
    t = np.concatenate([t, rng.uniform(-180, 180, spurious)])
    idx = np.concatenate([idx, -np.ones(spurious, int)])
    order = rng.permutation(len(p))
    return rigid.Minutiae(p[order], t[order]), idx[order]
