"""A pair of impressions under a transform, pixel by pixel: the overlap zone
of the foregrounds, its ridge period, the band-passed images and their
normalised correlation. The constants are the conventions of the E0 image
pilot; `gt_pilot` writes them into its record.
"""
import numpy as np
from PIL import Image

from implementation.common import rigid
from implementation.extraction import templates

PERIOD_BAND = (1 / 20.0, 1 / 4.0)   # cycles/px searched for the ridge period
PERIOD_STEP = 0.0025                 # cycles/px: bin of the radial spectrum
RING_WIDTH = 0.25                    # sigma of the band-pass ring / ridge frequency
PATCH_PERIODS = 4                    # side of a patch, in ridge periods
PATCH_INSIDE = 0.8                   # least share of a patch inside the zone
ZONE_MIN_PIXELS = 400                # a smaller zone is skipped and counted


def affine(T, height_a, height_b):
    """PIL AFFINE coefficients: a pixel (col, row) of b to a pixel of a."""
    inv = rigid.inverse(T)

    def to_a(col, row):
        x, y = rigid.apply(inv, [[col, height_b - row]])[0]
        return x, height_a - y

    o, ex, ey = to_a(0, 0), to_a(1, 0), to_a(0, 1)
    return (ex[0] - o[0], ey[0] - o[0], o[0], ex[1] - o[1], ey[1] - o[1], o[1])


def _freq(shape):
    return np.hypot(np.fft.fftfreq(shape[0])[:, None], np.fft.fftfreq(shape[1])[None, :])


def ridge_period(img, mask):
    """The ridge period of `img` inside `mask`: the peak of the radial power
    spectrum inside `PERIOD_BAND`."""
    v = np.where(mask, img - img[mask].mean(), 0.0)
    power = np.abs(np.fft.fft2(v)) ** 2
    r = _freq(img.shape)
    edges = np.arange(PERIOD_BAND[0], PERIOD_BAND[1] + PERIOD_STEP, PERIOD_STEP)
    means = [power[(r >= lo) & (r < hi)].mean() for lo, hi in zip(edges[:-1], edges[1:])]
    k = int(np.argmax(means))
    return 2.0 / (edges[k] + edges[k + 1])


def bandpass(img, period):
    f0 = 1.0 / period
    ring = np.exp(-(_freq(img.shape) - f0) ** 2 / (2 * (RING_WIDTH * f0) ** 2))
    return np.real(np.fft.ifft2(np.fft.fft2(img - img.mean()) * ring))


def move(arr, T, height_a, shape_b, nearest=False):
    im = Image.fromarray(np.asarray(arr, np.float32), "F")
    out = im.transform((shape_b[1], shape_b[0]), Image.AFFINE,
                       affine(T, height_a, shape_b[0]),
                       resample=Image.NEAREST if nearest else Image.BILINEAR,
                       fillcolor=0.0)
    return np.array(out)


def pixel_foreground(entry, shape):
    m = np.kron(entry["fg"], np.ones((templates.BLOCK, templates.BLOCK), bool))
    return m[:shape[0], :shape[1]]


def ncc(u, v, mask):
    if mask.sum() < 2:
        return None
    a, b = u[mask] - u[mask].mean(), v[mask] - v[mask].mean()
    den = np.sqrt((a * a).sum() * (b * b).sum())
    return float((a * b).sum() / den) if den > 0 else None


def _ridge_normal(img, mask):
    gy, gx = np.gradient(img)
    jxx, jyy, jxy = (gx * gx)[mask].sum(), (gy * gy)[mask].sum(), (gx * gy)[mask].sum()
    return 0.5 * np.arctan2(2 * jxy, jxx - jyy)


class Pair:
    """One pair under one transform, in the pixel frame of b."""

    def __init__(self, gray, images, a, b, T):
        self.a, self.b, self.T = a, b, tuple(T)
        self.gb, ga = gray[b], gray[a]
        self.ha, self.shape = ga.shape[0], self.gb.shape
        self.fg_a = pixel_foreground(images[a], ga.shape).astype(np.float32)
        self.fg_b = pixel_foreground(images[b], self.shape)
        self.zone = self.zone_for(self.T)
        self.ok = self.zone.sum() >= ZONE_MIN_PIXELS
        if not self.ok:
            return
        self.period = ridge_period(self.gb, self.zone)
        self.bb = bandpass(self.gb, self.period)
        self.ba = bandpass(ga, self.period)
        self.moved = move(self.ba, self.T, self.ha, self.shape)

    def zone_for(self, T):
        return self.fg_b & (move(self.fg_a, T, self.ha, self.shape, nearest=True) > 0.5)

    def correlation(self, T=None):
        if T is None:
            return ncc(self.moved, self.bb, self.zone)
        return ncc(move(self.ba, T, self.ha, self.shape), self.bb, self.zone_for(T))

    def shifted(self, sign=1):
        """The transform moved by one ridge period along the mean ridge
        normal; `sign` -1 moves it the other way."""
        alpha = _ridge_normal(self.bb, self.zone)
        dx, dy = (sign * self.period * np.cos(alpha),
                  -sign * self.period * np.sin(alpha))
        return (self.T[0], self.T[1] + dx, self.T[2] + dy)

    def patch(self, xyt, moved):
        """The patch of moved a (`moved` True) or of b around a point of the
        .xyt frame of b, or None when too little of it lies in the zone."""
        side = int(round(PATCH_PERIODS * self.period)) | 1
        h = side // 2
        c, r = int(round(xyt[0])), int(round(self.shape[0] - xyt[1]))
        if r - h < 0 or c - h < 0 or r + h + 1 > self.shape[0] or c + h + 1 > self.shape[1]:
            return None
        sl = (slice(r - h, r + h + 1), slice(c - h, c + h + 1))
        if self.zone[sl].mean() < PATCH_INSIDE:
            return None
        return (self.moved if moved else self.bb)[sl]
