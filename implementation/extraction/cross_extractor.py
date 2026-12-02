"""Two extractors on the same images, compared with no transform.

The check reads the kept templates of one subset: the `.xyt` and `.min` of
`mindtct`, and the `.xyt` and `.ist` of `iso-extract`. Both `.xyt` files are
in the frame of the `mindtct` `.xyt`. The check measures two things:

- position: for each `iso-extract` minutia, the distance to the nearest
  `mindtct` minutia. A frame error, for example a flip of y, moves the median
  over images far above the spread of the extractors.
- direction: for the mutual nearest pairs within `ANGLE_RADIUS`, the angle
  difference, split by the types of the two minutiae. A direction that turns
  by half a circle with the type shows as a group near 180 degrees. The
  difference is measured twice: with the `iso-extract` angle of the `.xyt`,
  rounded to a degree, and with the exact angle of the `.ist`, as INV-014
  measured it.

The record carries counts and aggregate statistics only. It carries no
position and no angle of a minutia.
"""
import datetime
import json
import os

import numpy as np

from implementation.common import corpus
from implementation.extraction import extraction, templates

# The radii of INV-014, so that the counts compare with that investigation.
RADII = (1, 2, 3, 4, 5, 6, 8, 10, 12, 15)
ANGLE_RADIUS = 4            # the radius of the INV-014 angle comparison
WITHIN_DEG = 15             # the band of the INV-014 angle comparison
TURNED_DEG = 165            # at least this far from 0: a half turn
GATE_MEDIAN_PX = 10         # Brief RECS-1, step 3, gate 2
GATE_MEDIAN_DEG = 10        # Brief RECS-1b, version 2, step 2
MODULES = (
    "implementation/extraction/cross_extractor.py",
    "implementation/extraction/extraction.py",
    "implementation/extraction/iso_xyt.py",
    "implementation/extraction/templates.py",
    "implementation/common/corpus.py",
    "implementation/common/matching.py",
)


# ------------------------------------------------------------ the measures
def nearest(a, b):
    """For each point of `a`, the index of the nearest point of `b` and the
    distance to it. On a tie, the lowest index."""
    if not len(a) or not len(b):
        return np.zeros(0, int), np.zeros(0)
    d = np.hypot(a[:, None, 0] - b[None, :, 0], a[:, None, 1] - b[None, :, 1])
    j = d.argmin(axis=1)
    return j, d[np.arange(len(a)), j]


def mutual(a, b):
    """The pairs (i, j, distance) where `b[j]` is the nearest point to `a[i]`
    and `a[i]` is the nearest point to `b[j]`."""
    ja, da = nearest(a, b)
    ib, _ = nearest(b, a)
    return [(i, int(j), float(da[i])) for i, j in enumerate(ja) if ib[j] == i]


def angle_diff(theta_iso, theta_mindtct):
    """The difference in degrees, in [-180, 180)."""
    return (theta_iso - theta_mindtct + 180) % 360 - 180


def type_group(type_mindtct, type_iso):
    """The group of a pair by the types that the two extractors give."""
    if type_iso not in templates.ISO_TYPE.values():
        return "iso-extract " + type_iso
    return "same type" if type_iso == type_mindtct else "ending and bifurcation"


def circular(diffs):
    """Counts and circular statistics of angle differences in degrees."""
    out = {"pairs": len(diffs)}
    if not diffs:
        return out
    a = np.asarray(diffs, float)
    c, s = np.cos(np.radians(a)).mean(), np.sin(np.radians(a)).mean()
    out.update({
        "circular_mean_deg": float(np.degrees(np.arctan2(s, c))),
        "resultant_length": float(np.hypot(c, s)),
        "median_deg": float(np.median(a)),
        "median_abs_deg": float(np.median(np.abs(a))),
        "within_%d_deg" % WITHIN_DEG: int((np.abs(a) <= WITHIN_DEG).sum()),
        "at_least_%d_deg" % TURNED_DEG: int((np.abs(a) >= TURNED_DEG).sum()),
    })
    return out


def _points(rows):
    return np.array([r[:2] for r in rows], float).reshape(-1, 2)


def compare_image(rows_mindtct, rows_iso):
    """The measures of one image, and its angle differences: (with the
    `.xyt` angle, with the exact angle, group) for each pair within
    `ANGLE_RADIUS`. A row of `rows_iso` without an exact angle uses its
    `.xyt` angle."""
    a, b = _points(rows_iso), _points(rows_mindtct)
    _, d = nearest(a, b)
    pairs = mutual(a, b)
    measures = {
        "mindtct": len(rows_mindtct), "iso-extract": len(rows_iso),
        "median_nearest_px": float(np.median(d)) if len(d) else None,
        "mutual_pairs_by_radius_px": {
            str(r): sum(1 for p in pairs if p[2] <= r) for r in RADII},
    }
    angles = [(angle_diff(rows_iso[i][2], rows_mindtct[j][2]),
               angle_diff(rows_iso[i][4] if len(rows_iso[i]) > 4
                          else rows_iso[i][2], rows_mindtct[j][2]),
               type_group(rows_mindtct[j][3], rows_iso[i][3]))
              for i, j, dist in pairs if dist <= ANGLE_RADIUS]
    return measures, angles


def _by_group(angles, column):
    groups = sorted({g for *_, g in angles})
    return dict({"all pairs": circular([a[column] for a in angles])},
                **{g: circular([a[column] for a in angles if a[-1] == g])
                   for g in groups})


def compare(dir_mindtct, dir_iso, names):
    """The result block over the images `names`."""
    per_image, angles = {}, []
    for name in names:
        stem = os.path.splitext(name)[0]
        rows_m, size_m = templates.read_mindtct(dir_mindtct, stem)
        rows_i, size_i = templates.read_iso(dir_iso, stem)
        if size_m != size_i:
            raise ValueError("%s: image size %s in .min, %s in .ist"
                             % (stem, size_m, size_i))
        per_image[name], got = compare_image(rows_m, rows_i)
        angles.extend(got)
    medians = sorted(v["median_nearest_px"] for v in per_image.values()
                     if v["median_nearest_px"] is not None)
    over = float(np.median(medians)) if medians else None
    xyt, exact = _by_group(angles, 0), _by_group(angles, 1)
    median_deg = xyt["all pairs"].get("median_deg")
    position_ok = over is not None and over <= GATE_MEDIAN_PX
    angle_ok = median_deg is not None and abs(median_deg) <= GATE_MEDIAN_DEG
    return {
        "images": len(per_image),
        "minutiae": {e: sum(v[e] for v in per_image.values())
                     for e in templates.EXTRACTORS},
        "median_nearest_px": {
            "images_with_a_value": len(medians),
            "smallest": medians[0] if medians else None,
            "median_over_images": over,
            "largest": medians[-1] if medians else None},
        "mutual_pairs_by_radius_px": {
            str(r): sum(v["mutual_pairs_by_radius_px"][str(r)]
                        for v in per_image.values()) for r in RADII},
        "angle_difference": xyt,
        "angle_difference_exact_iso": exact,
        "gate": {"rule": "the median over images of the per-image median "
                         "nearest distance is at most %d px, and the median "
                         "angle difference of all pairs, with the .xyt angle, "
                         "is at most %d degrees from 0"
                         % (GATE_MEDIAN_PX, GATE_MEDIAN_DEG),
                 "position_passed": position_ok, "angle_passed": angle_ok,
                 "passed": position_ok and angle_ok},
        "per_image": per_image,
    }


# ---------------------------------------------------------------- the run
def record_path(derived_root, subset_id):
    return os.path.join(derived_root, "checks", "%s_cross-extractor.json"
                        % subset_id.replace("/", "_"))


def _settle(path, record):
    """`published` when no record exists, `reproduced` when the kept record
    has the same result, `differs` when it has another. A different result
    goes to `<path>.differs`, and the kept record is not touched."""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fp:
            kept = json.load(fp)
        if kept["result"] == json.loads(json.dumps(record["result"])):
            return "reproduced"
        path += ".differs"
        outcome = "differs"
    else:
        outcome = "published"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as fp:
        json.dump(record, fp, indent=1, sort_keys=True)
        fp.write("\n")
    os.replace(path + ".tmp", path)
    return outcome


def run(repo_root, subset_id, derived_root):
    """Compare the two extractors on one subset and keep the record under
    `derived/checks/`. Returns the outcome, the path and the record."""
    loaded = {e: templates.load_input(derived_root, subset_id, e) for e in templates.EXTRACTORS}
    recs = {e: loaded[e][1] for e in templates.EXTRACTORS}
    if recs["mindtct"]["dataset"]["set"] != recs["iso-extract"]["dataset"]["set"]:
        raise ValueError("the two extractions name different sets")
    images = set(recs["mindtct"]["minutia_count"])
    if images != set(recs["iso-extract"]["minutia_count"]):
        raise ValueError("the two extractions cover different images")
    refused = sorted(set(recs["mindtct"]["extractor_refusals"])
                     | set(recs["iso-extract"]["extractor_refusals"]))
    result = compare(loaded["mindtct"][0], loaded["iso-extract"][0],
                     sorted(images - set(refused)))
    result["images_refused_and_skipped"] = refused

    code, provisional = extraction.provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m))
                       for m in MODULES}
    inputs = {e: loaded[e][2] for e in templates.EXTRACTORS}
    provisional = provisional or any(i["extraction_provisional"]
                                     for i in inputs.values())
    record = {
        "record": {"kind": "cross-extractor check",
                   "schema": "cross-extractor v2",
                   "created": datetime.date.today().isoformat(),
                   "provisional": provisional},
        "dataset": {"id": subset_id, "set": recs["mindtct"]["dataset"]["set"]},
        "inputs": inputs,
        "parameters": {"radii_px": list(RADII), "angle_radius_px": ANGLE_RADIUS,
                       "within_deg": WITHIN_DEG, "turned_deg": TURNED_DEG,
                       "gate_median_px": GATE_MEDIAN_PX,
                       "gate_median_deg": GATE_MEDIAN_DEG,
                       "frame": "both .xyt files, as the extraction kept them",
                       "pairs": "mutual nearest neighbours; a tie takes the "
                                "lowest index"},
        "code": code,
        "seed": None,
        "seed_note": "The check draws nothing at random.",
        "result": result,
    }
    path = record_path(derived_root, subset_id)
    outcome = _settle(path, record)
    return {"outcome": outcome, "path": path, "record": record}
