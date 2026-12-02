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

The conventions of the pilot are the constants of `alignment/pixels.py` and
those below. They are written into the record.
"""
import json
import os

import numpy as np
from PIL import Image

from implementation.alignment import pixels
from implementation.common import corpus, declarations, runfiles
from implementation.extraction import templates
from implementation.studies.ground_truth import ground_truth as gt
from implementation.common import matching, rigid

BINS = (0.0, 10.0, 20.0, 30.0)       # px: bins of the second-neighbour distance
CONVENTIONS = {"period_band_cycles_per_px": list(pixels.PERIOD_BAND),
               "period_step_cycles_per_px": pixels.PERIOD_STEP,
               "ring_width_of_ridge_frequency": pixels.RING_WIDTH,
               "patch_side_periods": pixels.PATCH_PERIODS,
               "patch_inside_share_min": pixels.PATCH_INSIDE,
               "zone_pixels_min": pixels.ZONE_MIN_PIXELS,
               "second_neighbour_bins_px": list(BINS),
               "separation": "auc@1 as MAN-metrics.v1 defines it, used as a statistic"}


def _patch_ncc(p, q):
    if p is None or q is None:
        return None
    return pixels.ncc(p, q, np.ones(p.shape, bool))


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
        p = pixels.Pair(gray, images, r["a"], r["b"], r["transform"])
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
        p = pixels.Pair(gray, images, a, b, T)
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
