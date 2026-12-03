"""Two extractors on the same images, compared with no transform.

The check reads the kept templates of one subset: the `.xyt` and `.min` of
`mindtct`, and the `.xyt` and `.ist` of `iso-extract`. Both `.xyt` files are
in the frame of the `mindtct` `.xyt`. The check measures two things:

- position: for each `iso-extract` minutia, the distance to the nearest
  `mindtct` minutia. A frame error, for example a flip of y, moves the median
  over images far above the spread of the extractors.
- direction: for the mutual nearest pairs within `ANGLE_RADIUS_PX`, the angle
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

from implementation.common import runfiles
from implementation.extraction import extraction, templates

# The radii of INV-014, so that the counts compare with that investigation.
RADII_PX = (1, 2, 3, 4, 5, 6, 8, 10, 12, 15)
ANGLE_RADIUS_PX = 4            # the radius of the INV-014 angle comparison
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
    "implementation/common/runfiles.py",
)


# ---------------------------------------------------------------- the run
def run(repo_root, subset_id, derived_root):
    """Compare the two extractors on one subset and keep the record under
    `derived/checks/`. Returns the outcome, the path and the record."""
    loaded_inputs = templates.load_inputs(derived_root, subset_id)
    images, refused = _find_compared_images(loaded_inputs)
    result = compare(loaded_inputs["mindtct"].directory, loaded_inputs["iso-extract"].directory,
                     sorted(images - set(refused)))
    result["images_refused_and_skipped"] = refused
    record = _build_record(repo_root, subset_id, loaded_inputs)
    record["result"] = result
    path = build_record_path(derived_root, subset_id)
    outcome = _settle(path, record)
    return {"outcome": outcome, "path": path, "record": record}


def _find_compared_images(loaded_inputs):
    """The images of both extractions, and the images that either refused.
    Refuses two extractions of different sets or images."""
    extraction_records = {extractor: loaded.record for extractor, loaded in loaded_inputs.items()}
    if (extraction_records["mindtct"]["dataset"]["set"]
            != extraction_records["iso-extract"]["dataset"]["set"]):
        raise ValueError("the two extractions name different sets")
    images = set(extraction_records["mindtct"]["minutia_count"])
    if images != set(extraction_records["iso-extract"]["minutia_count"]):
        raise ValueError("the two extractions cover different images")
    refused = sorted(set(extraction_records["mindtct"]["extractor_refusals"])
                     | set(extraction_records["iso-extract"]["extractor_refusals"]))
    return images, refused


def _build_record(repo_root, subset_id, loaded_inputs):
    """The record of a check, without its result block."""
    code, is_provisional = extraction.describe_code(repo_root, MODULES)
    return {
        "record": {"kind": "cross-extractor check",
                   "schema": "cross-extractor v2",
                   "created": datetime.date.today().isoformat(),
                   "provisional": (is_provisional
                                   or templates.has_provisional_input(loaded_inputs))},
        "dataset": {"id": subset_id, "set": loaded_inputs["mindtct"].record["dataset"]["set"]},
        "inputs": templates.find_inputs_entries(loaded_inputs),
        "parameters": {"radii_px": list(RADII_PX), "angle_radius_px": ANGLE_RADIUS_PX,
                       "within_deg": WITHIN_DEG, "turned_deg": TURNED_DEG,
                       "gate_median_px": GATE_MEDIAN_PX,
                       "gate_median_deg": GATE_MEDIAN_DEG,
                       "frame": "both .xyt files, as the extraction kept them",
                       "pairs": "mutual nearest neighbours; a tie takes the "
                                "lowest index"},
        "code": code,
        "seed": None,
        "seed_note": "The check draws nothing at random.",
    }


def build_record_path(derived_root, subset_id):
    """The path of the record of the check of one subset."""
    return os.path.join(derived_root, "checks", "%s_cross-extractor.json"
                        % subset_id.replace("/", "_"))


def _settle(path, record):
    """`published` when no record exists, `reproduced` when the kept record
    has the same result, `differs` when it has another. A different result
    goes to `<path>.differs`, and the kept record is not touched."""
    if not os.path.exists(path):
        _write_whole(path, record)
        return "published"
    with open(path, encoding="utf-8") as file:
        kept = json.load(file)
    if kept["result"] == json.loads(json.dumps(record["result"])):
        return "reproduced"
    _write_whole(path + ".differs", record)
    return "differs"


def _write_whole(path, record):
    """Write the record through a temporary file, so that `path` holds a
    whole record or none."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    runfiles.write_json(path + ".tmp", record)
    os.replace(path + ".tmp", path)


# ------------------------------------------------------------ the measures
def compare(directory_mindtct, directory_iso, names):
    """The result block over the images `names`."""
    per_image, angles = _compare_images(directory_mindtct, directory_iso, names)
    medians = sorted(measures["median_nearest_px"] for measures in per_image.values()
                     if measures["median_nearest_px"] is not None)
    median_over_images = float(np.median(medians)) if medians else None
    by_group_xyt, by_group_exact = (_compute_statistics_by_group(angles, 0),
                                    _compute_statistics_by_group(angles, 1))
    return {
        "images": len(per_image),
        "minutiae": {extractor: sum(measures[extractor] for measures in per_image.values())
                     for extractor in templates.EXTRACTORS},
        "median_nearest_px": _describe_medians(medians, median_over_images),
        "mutual_pairs_by_radius_px": _sum_mutual_pairs(per_image),
        "angle_difference": by_group_xyt,
        "angle_difference_exact_iso": by_group_exact,
        "gate": _apply_gate(median_over_images, by_group_xyt["all pairs"].get("median_deg")),
        "per_image": per_image,
    }


def _describe_medians(medians, median_over_images):
    """The per-image median nearest distances: their count, extremes and median."""
    return {"images_with_a_value": len(medians),
            "smallest": medians[0] if medians else None,
            "median_over_images": median_over_images,
            "largest": medians[-1] if medians else None}


def _sum_mutual_pairs(per_image):
    """The mutual pairs of all images, by radius."""
    return {str(radius_px): sum(measures["mutual_pairs_by_radius_px"][str(radius_px)]
                                for measures in per_image.values()) for radius_px in RADII_PX}


def _compare_images(directory_mindtct, directory_iso, names):
    """The measures of each image, and the angle differences of all images."""
    per_image, angles = {}, []
    for name in names:
        stem = os.path.splitext(name)[0]
        rows_mindtct, size_mindtct = templates.read_mindtct(directory_mindtct, stem)
        rows_iso, size_iso = templates.read_iso(directory_iso, stem)
        if size_mindtct != size_iso:
            raise ValueError("%s: image size %s in .min, %s in .ist"
                             % (stem, size_mindtct, size_iso))
        per_image[name], image_angles = compare_image(rows_mindtct, rows_iso)
        angles.extend(image_angles)
    return per_image, angles


def compare_image(rows_mindtct, rows_iso):
    """The measures of one image, and its angle differences: (with the
    `.xyt` angle, with the exact angle, group) for each pair within
    `ANGLE_RADIUS_PX`. A row of `rows_iso` without an exact angle uses its
    `.xyt` angle."""
    points_iso, points_mindtct = _build_points(rows_iso), _build_points(rows_mindtct)
    _, nearest_distances_px = find_nearest(points_iso, points_mindtct)
    pairs = find_mutual_pairs(points_iso, points_mindtct)
    measures = {"mindtct": len(rows_mindtct), "iso-extract": len(rows_iso),
                "median_nearest_px": float(np.median(nearest_distances_px))
                if len(nearest_distances_px) else None, "mutual_pairs_by_radius_px": {
                    str(radius_px): sum(1 for pair in pairs if pair[2] <= radius_px)
                    for radius_px in RADII_PX},}
    angles = [_measure_angles(rows_mindtct[j], rows_iso[i])
              for i, j, distance_px in pairs if distance_px <= ANGLE_RADIUS_PX]
    return measures, angles


def _build_points(rows):
    """The positions of the rows of a reader, as an (n, 2) array."""
    return np.array([row[:2] for row in rows], float).reshape(-1, 2)


def find_nearest(points_a, points_b):
    """For each point of `points_a`, the index of the nearest point of `points_b` and the
    distance to it. On a tie, the lowest index."""
    if not len(points_a) or not len(points_b):
        return np.zeros(0, int), np.zeros(0)
    distances_px = np.hypot(points_a[:, None, 0] - points_b[None, :, 0],
                            points_a[:, None, 1] - points_b[None, :, 1])
    j = distances_px.argmin(axis=1)
    return j, distances_px[np.arange(len(points_a)), j]


def find_mutual_pairs(points_a, points_b):
    """The pairs (i, j, distance) where `b[j]` is the nearest point to `a[i]`
    and `a[i]` is the nearest point to `b[j]`."""
    nearest_j, nearest_distances_px = find_nearest(points_a, points_b)
    nearest_i, _ = find_nearest(points_b, points_a)
    return [(i, int(j), float(nearest_distances_px[i])) for i, j in enumerate(nearest_j)
            if nearest_i[j] == i]


def _measure_angles(row_mindtct, row_iso):
    """The angle differences of one pair, with the `.xyt` angle and with the
    exact angle, and the group of the pair by type."""
    exact_angle_deg = (row_iso[templates.EXACT_ANGLE_FIELD]
                       if len(row_iso) > templates.EXACT_ANGLE_FIELD else row_iso[2])
    return (compute_angle_difference(row_iso[2], row_mindtct[2]),
            compute_angle_difference(exact_angle_deg, row_mindtct[2]),
            find_type_group(row_mindtct[templates.KIND_FIELD], row_iso[templates.KIND_FIELD]))


def compute_angle_difference(angle_iso_deg, angle_mindtct_deg):
    """The difference in degrees, in [-180, 180)."""
    return (angle_iso_deg - angle_mindtct_deg + 180) % 360 - 180


def find_type_group(type_mindtct, type_iso):
    """The group of a pair by the types that the two extractors give."""
    if type_iso not in templates.ISO_TYPE.values():
        return "iso-extract " + type_iso
    return "same type" if type_iso == type_mindtct else "ending and bifurcation"


def _compute_statistics_by_group(angles, column):
    """The circular statistics of one column of the angle differences, over
    all pairs and by type group."""
    groups = sorted({group for *_, group in angles})
    return dict({"all pairs": compute_circular_statistics([row[column] for row in angles])}, **{
        group: compute_circular_statistics([row[column] for row in angles if row[-1] == group])
        for group in groups})


def compute_circular_statistics(differences_deg):
    """Counts and circular statistics of angle differences in degrees."""
    statistics = {"pairs": len(differences_deg)}
    if not differences_deg:
        return statistics
    angles_deg = np.asarray(differences_deg, float)
    cosine_mean, sine_mean = (np.cos(np.radians(angles_deg)).mean(),
                              np.sin(np.radians(angles_deg)).mean())
    statistics.update({
        "circular_mean_deg": float(np.degrees(np.arctan2(sine_mean, cosine_mean))),
        "resultant_length": float(np.hypot(cosine_mean, sine_mean)),
        "median_deg": float(np.median(angles_deg)),
        "median_abs_deg": float(np.median(np.abs(angles_deg))),
        "within_%d_deg" % WITHIN_DEG: int((np.abs(angles_deg) <= WITHIN_DEG).sum()),
        "at_least_%d_deg" % TURNED_DEG: int((np.abs(angles_deg) >= TURNED_DEG).sum()),
    })
    return statistics


def _apply_gate(median_over_images, median_deg):
    """The gate: the position and the angle of the two extractors agree."""
    has_position_passed = median_over_images is not None and median_over_images <= GATE_MEDIAN_PX
    has_angle_passed = median_deg is not None and abs(median_deg) <= GATE_MEDIAN_DEG
    return {"rule": "the median over images of the per-image median "
                    "nearest distance is at most %d px, and the median "
                    "angle difference of all pairs, with the .xyt angle, "
                    "is at most %d degrees from 0"
                    % (GATE_MEDIAN_PX, GATE_MEDIAN_DEG),
            "position_passed": has_position_passed, "angle_passed": has_angle_passed,
            "passed": has_position_passed and has_angle_passed}
