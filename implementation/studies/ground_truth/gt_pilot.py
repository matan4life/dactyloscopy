"""Step 11 of E0: the image pilot. It does not feed the ground truth, and no
decision is made from it in brief RECS-1b.

For each pair with a ground truth, impression a is band-passed, moved into
the frame of b by the transform, and compared with band-passed b by a
normalised correlation over the overlap zone: the foreground of b and the
moved foreground of a. The correlation is phase-sensitive: a shift by half
a ridge period turns it negative.

Sets:
- the pairs with a ground truth, under their transform;
- the same pairs, with the transform moved by one ridge period along the
  mean ridge normal of the overlap zone;
- the impostor pairs, under their best mindtct hypothesis at the
  tolerances;
- patches: around each true pair (i, j) at tau = delta, and around the pair
  of the same minutia i with the nearest minutia of b other than j, by the
  distance of that neighbour.

The conventions of the pilot are the constants below. They are written into
the record.
"""
import json
import os

import numpy as np
from PIL import Image

from implementation.common import corpus, declarations, runfiles
from implementation.extraction import templates
from implementation.studies.ground_truth import ground_truth as gt
from implementation.common import matching, rigid
from implementation.studies.ground_truth.gt_audit import _affine

PERIOD_BAND = (1 / 20.0, 1 / 4.0)   # cycles/px searched for the ridge period
PERIOD_STEP = 0.0025                 # cycles/px: bin of the radial spectrum
RING_WIDTH = 0.25                    # sigma of the band-pass ring / ridge frequency
PATCH_PERIODS = 4                    # side of a patch, in ridge periods
PATCH_INSIDE = 0.8                   # least share of a patch inside the zone
ZONE_MIN_PIXELS = 400                # a smaller zone is skipped and counted
BINS = (0.0, 10.0, 20.0, 30.0)       # px: bins of the second-neighbour distance
CONVENTIONS = {"period_band_cycles_per_px": list(PERIOD_BAND),
               "period_step_cycles_per_px": PERIOD_STEP,
               "ring_width_of_ridge_frequency": RING_WIDTH,
               "patch_side_periods": PATCH_PERIODS,
               "patch_inside_share_min": PATCH_INSIDE,
               "zone_pixels_min": ZONE_MIN_PIXELS,
               "second_neighbour_bins_px": list(BINS),
               "separation": "auc@1 as MAN-metrics.v1 defines it, used as a statistic"}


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


def _move(arr, T, height_a, shape_b, nearest=False):
    im = Image.fromarray(np.asarray(arr, np.float32), "F")
    out = im.transform((shape_b[1], shape_b[0]), Image.AFFINE,
                       _affine(T, height_a, shape_b[0]),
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
        self.moved = _move(self.ba, self.T, self.ha, self.shape)

    def zone_for(self, T):
        return self.fg_b & (_move(self.fg_a, T, self.ha, self.shape, nearest=True) > 0.5)

    def correlation(self, T=None):
        if T is None:
            return ncc(self.moved, self.bb, self.zone)
        return ncc(_move(self.ba, T, self.ha, self.shape), self.bb, self.zone_for(T))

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


def _patch_ncc(p, q):
    if p is None or q is None:
        return None
    return ncc(p, q, np.ones(p.shape, bool))


def _sep(pos, neg):
    pos = [v for v in pos if v is not None]
    neg = [v for v in neg if v is not None]
    if not pos or not neg:
        return {"positives": len(pos), "negatives": len(neg)}
    return {"positives": len(pos), "negatives": len(neg),
            "auc": float(matching.auc_at_1(pos, neg))}


def run(repo_root, subset_id, derived_root):
    decl, decl_ref = declarations.read(repo_root, gt.DECLARATION)
    gt_dir = runfiles.recs_dir(derived_root, "gt", subset_id)
    with open(os.path.join(gt_dir, "pairs.json"), encoding="utf-8") as fp:
        records = json.load(fp)
    with open(os.path.join(gt_dir, "true_pairs.json"), encoding="utf-8") as fp:
        lists = json.load(fp)
    with open(os.path.join(gt_dir, "record.json"), encoding="utf-8") as fp:
        gt_record = json.load(fp)
    tol = {e: (v["position_px"], v["direction_deg"])
           for e, v in gt_record["result"]["tolerance"].items()}
    res = matching.resolve(repo_root, subset_id)
    corpus.verify_images(res)
    names = sorted(res["checksum_list"]["expected"])
    dirs = {e: templates.load_input(derived_root, subset_id, e)[0]
            for e in templates.EXTRACTORS}
    images = templates.load_images(dirs, names)
    gray = {n: np.asarray(Image.open(os.path.join(res["subset_dir"], n)).convert("L"),
                          np.float64) for n in names}

    per_pair, skipped = [], 0
    patches = {e: {"true": [], "second": {}} for e in templates.EXTRACTORS}
    for k, r in enumerate(records):
        if not r["provenance"]:
            continue
        p = Pair(gray, images, r["a"], r["b"], r["transform"])
        if not p.ok:
            skipped += 1
            continue
        row = {"a": r["a"], "b": r["b"], "provenance": r["provenance"],
               "period_px": p.period, "zone_pixels": int(p.zone.sum()),
               "ncc": p.correlation(), "ncc_shifted": p.correlation(p.shifted())}
        per_pair.append(row)
        for e in templates.EXTRACTORS:
            A, B = images[r["a"]][e]["all"], images[r["b"]][e]["all"]
            TA = rigid.apply(p.T, A.p) if len(A.p) else np.zeros((0, 2))
            for i, j in lists[str(k)][e]["delta"]:
                own = p.patch(TA[i], True)
                patches[e]["true"].append(_patch_ncc(own, p.patch(B.p[j], False)))
                d = np.hypot(*(B.p - TA[i]).T)
                rest = [m for m in np.argsort(d, kind="stable") if m != j]
                if not rest:
                    continue
                j2 = int(rest[0])
                bin_ = str(max(b for b in BINS if b <= d[j2]))
                patches[e]["second"].setdefault(bin_, []).append(
                    _patch_ncc(own, p.patch(B.p[j2], False)))

    impostors = [(a, b) for k, a in enumerate(names) for b in names[k + 1:]
                 if corpus.finger_of(a) != corpus.finger_of(b)]
    found = gt.search_all(images, impostors, tol, keep=0)
    imp = []
    for k, (a, b) in enumerate(impostors):
        T = found[(k, "mindtct")]["T"]
        if T is None:
            continue
        p = Pair(gray, images, a, b, T)
        if p.ok:
            imp.append(p.correlation())

    gt_ncc = [r["ncc"] for r in per_pair]
    sh_ncc = [r["ncc_shifted"] for r in per_pair]
    result = {
        "pairs": len(per_pair), "pairs_skipped_small_zone": skipped,
        "impostor_pairs": len(imp),
        "ncc": {"ground truth": gt.dist(gt_ncc), "one-period shift": gt.dist(sh_ncc),
                "impostors": gt.dist(imp)},
        "ground_truth_above_its_shift": sum(
            1 for g, s in zip(gt_ncc, sh_ncc) if g is not None and s is not None and g > s),
        "separation": {"ground truth vs one-period shift": _sep(gt_ncc, sh_ncc),
                       "ground truth vs impostors": _sep(gt_ncc, imp)},
        "patches": {e: {"true": gt.dist(patches[e]["true"]),
                        "second neighbour": {b: gt.dist(v) for b, v in
                                             sorted(patches[e]["second"].items(),
                                                    key=lambda kv: float(kv[0]))},
                        "separation by second-neighbour distance": {
                            b: _sep(patches[e]["true"], v) for b, v in
                            sorted(patches[e]["second"].items(),
                                   key=lambda kv: float(kv[0]))}}
                    for e in templates.EXTRACTORS},
        "period_px": gt.dist([r["period_px"] for r in per_pair]),
    }
    code, provisional = gt.extraction.provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in
                       gt.MODULES + ("implementation/studies/ground_truth/gt_pilot.py",
                                     "implementation/studies/ground_truth/gt_audit.py")}
    code["backend"] = gt.alignment.BACKEND
    code["kernels"] = (gt.kernels.info() if gt.alignment.BACKEND == "rust"
                       else None)
    record = {"record": {"kind": "image pilot", "schema": "E0 pilot v1",
                         "provisional": provisional or gt_record["record"]["provisional"]},
              "declaration": decl_ref, "dataset": {"id": subset_id},
              "ground_truth_record_sha256": corpus.sha256_of(
                  os.path.join(gt_dir, "record.json")),
              "conventions": CONVENTIONS, "code": code, "result": result}
    out = os.path.join(derived_root, "recs", "pilot", subset_id.replace("/", "_"))
    os.makedirs(out, exist_ok=True)
    runfiles.write_json(os.path.join(out, "pilot.json"), record)
    runfiles.write_json(os.path.join(out, "pairs.json"), per_pair)
    return out, record
