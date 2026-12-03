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
import dataclasses
import os
from typing import NamedTuple

import numpy as np
from PIL import Image

from implementation.alignment import pixels, transforms
from implementation.common import declarations, runfiles
from implementation.common import corpus, matching, rigid
from implementation.extraction import templates
from implementation.studies.ground_truth import ground_truth
from implementation.studies.ground_truth import gt_audit

BINS_PX = (0.0, 10.0, 20.0, 30.0)       # px: bins of the second-neighbour distance
CONVENTIONS = {"period_band_cycles_per_px": list(pixels.PERIOD_BAND),
               "period_step_cycles_per_px": pixels.PERIOD_STEP,
               "ring_width_of_ridge_frequency": pixels.RING_WIDTH,
               "patch_side_periods": pixels.PATCH_PERIODS,
               "patch_inside_share_min": pixels.PATCH_INSIDE,
               "zone_pixels_min": pixels.ZONE_MIN_PIXELS,
               "second_neighbour_bins_px": list(BINS_PX),
               "separation": "auc@1 as MAN-metrics.v1 defines it, used as a statistic"}
PILOT_MODULES = ("implementation/studies/ground_truth/gt_pilot.py",
                 "implementation/studies/ground_truth/gt_audit.py")


class _PilotInputs(NamedTuple):
    """What the pilot reads: the outputs of the E0 run and the images."""
    subset_id: str
    declaration_file: dict
    ground_truth_directory: str
    pair_records: list
    true_pair_lists: dict
    ground_truth_record: dict
    names: list
    images: dict
    gray: dict              # the gray image of each name, as float64


@dataclasses.dataclass
class _Measured:
    """The rows of the pairs, the pairs skipped and the patch correlations."""
    per_pair: list
    skipped: int
    patches: dict           # by extractor: {"true": [...], "second": {bin: [...]}}


class _PatchPair(NamedTuple):
    """One pair under its transform, for the patches of one extractor."""
    pixel_pair: pixels.Pair
    moved_positions_a: np.ndarray
    positions_b: np.ndarray


def run(repo_root, subset_id, derived_root):
    """Run the image pilot of one subset. Returns the output directory and
    the record."""
    inputs = _load(repo_root, subset_id, derived_root)
    measured = _measure_pairs(inputs)
    impostor_ncc = _measure_impostors(inputs)
    record = _build_record(repo_root, inputs, _build_result(measured, impostor_ncc))
    output_dir = runfiles.locate_output_dir(derived_root, "pilot", subset_id)
    os.makedirs(output_dir, exist_ok=True)
    runfiles.write_json(os.path.join(output_dir, "pilot.json"), record)
    runfiles.write_json(os.path.join(output_dir, "pairs.json"), measured.per_pair)
    return output_dir, record


def _load(repo_root, subset_id, derived_root):
    """The declaration, the outputs of the E0 run, and the templates and the
    gray images of the subset."""
    _, declaration_file = declarations.read(repo_root, ground_truth.DECLARATION)
    ground_truth_directory = runfiles.locate_output_dir(derived_root, "gt", subset_id)
    pair_records = ground_truth.read_output(ground_truth_directory, "pairs.json")
    true_pair_lists = ground_truth.read_output(ground_truth_directory, "true_pairs.json")
    ground_truth_record = ground_truth.read_output(ground_truth_directory, "record.json")
    subset_dir, names, directories = gt_audit.locate_images(repo_root, subset_id, derived_root)
    images = templates.load_images(directories, names)
    gray = {name: np.asarray(Image.open(os.path.join(subset_dir, name)).convert("L"),
                             np.float64) for name in names}
    return _PilotInputs(subset_id, declaration_file, ground_truth_directory, pair_records,
                        true_pair_lists, ground_truth_record, names, images, gray)


def _measure_pairs(inputs):
    """The correlations of each pair with a ground truth, and the patches
    around its true pairs."""
    measured = _Measured([], 0, {extractor: {"true": [], "second": {}}
                                 for extractor in templates.EXTRACTORS})
    for pair_index, pair_record in enumerate(inputs.pair_records):
        if pair_record["provenance"]:
            _measure_pair(inputs, pair_index, measured)
    return measured


def _measure_pair(inputs, pair_index, measured):
    """The correlation of one pair under its transform and under the
    transform shifted by one period, and its patches, into `measured`. A
    pair with too small a zone is skipped."""
    pair_record = inputs.pair_records[pair_index]
    pixel_pair = pixels.Pair(
        inputs.gray, transforms.ImagePair(inputs.images, pair_record["a"], pair_record["b"]),
        pair_record["transform"])
    if not pixel_pair.ok:
        measured.skipped += 1
        return
    measured.per_pair.append(_correlate_pair(pair_record, pixel_pair))
    for extractor in templates.EXTRACTORS:
        minutiae_a, minutiae_b = (inputs.images[pair_record["a"]][extractor]["all"],
                                  inputs.images[pair_record["b"]][extractor]["all"])
        moved_positions_a = (rigid.apply_transform(pixel_pair.T, minutiae_a.positions)
                             if len(minutiae_a.positions) else np.zeros((0, 2)))
        patch_pair = _PatchPair(pixel_pair, moved_positions_a, minutiae_b.positions)
        for match in inputs.true_pair_lists[str(pair_index)][extractor]["delta"]:
            _cut_match_patches(patch_pair, match, measured.patches[extractor])


def _correlate_pair(pair_record, pixel_pair):
    """The row of one pair: its period, its zone and its two correlations."""
    return {"a": pair_record["a"], "b": pair_record["b"],
            "provenance": pair_record["provenance"], "period_px": pixel_pair.period,
            "zone_pixels": int(pixel_pair.zone.sum()), "ncc": pixel_pair.compute_correlation(),
            "ncc_shifted": pixel_pair.compute_correlation(pixel_pair.shift_by_one_period())}


def _cut_match_patches(patch_pair, match, extractor_patches):
    """The patch correlations of one true pair (i, j): with j, and with the
    nearest other minutia of b, binned by its distance."""
    i, j = match
    pixel_pair, moved_positions_a, positions_b = patch_pair
    own_patch = pixel_pair.cut_moved_patch(moved_positions_a[i])
    extractor_patches["true"].append(_compute_patch_ncc(
        own_patch, pixel_pair.cut_b_patch(positions_b[j])))
    distances_px = np.hypot(*(positions_b - moved_positions_a[i]).T)
    other_j = [candidate_j for candidate_j in np.argsort(distances_px, kind="stable")
               if candidate_j != j]
    if not other_j:
        return
    second_j = int(other_j[0])
    bin_key = str(max(bin_px for bin_px in BINS_PX if bin_px <= distances_px[second_j]))
    extractor_patches["second"].setdefault(bin_key, []).append(_compute_patch_ncc(
        own_patch, pixel_pair.cut_b_patch(positions_b[second_j])))


def _compute_patch_ncc(patch_a, patch_b):
    if patch_a is None or patch_b is None:
        return None
    return pixels.compute_ncc(patch_a, patch_b, np.ones(patch_a.shape, bool))


def _measure_impostors(inputs):
    """The correlation of each impostor pair under its best mindtct
    hypothesis at the tolerances of the run."""
    impostors = ground_truth.list_impostor_pairs(inputs.names)
    impostor_searches = ground_truth.search_all(
        inputs.images, impostors,
        ground_truth.read_tolerances(inputs.ground_truth_record["result"]["tolerance"]))
    impostor_ncc = []
    for pair_index, (name_a, name_b) in enumerate(impostors):
        transform = impostor_searches[(pair_index, "mindtct")]["T"]
        if transform is None:
            continue
        pixel_pair = pixels.Pair(inputs.gray,
                                 transforms.ImagePair(inputs.images, name_a, name_b), transform)
        if pixel_pair.ok:
            impostor_ncc.append(pixel_pair.compute_correlation())
    return impostor_ncc


def _build_result(measured, impostor_ncc):
    """The result block of the pilot."""
    ground_truth_ncc = [row["ncc"] for row in measured.per_pair]
    shifted_ncc = [row["ncc_shifted"] for row in measured.per_pair]
    return {
        "pairs": len(measured.per_pair), "pairs_skipped_small_zone": measured.skipped,
        "impostor_pairs": len(impostor_ncc),
        "ncc": {"ground truth": ground_truth.describe_distribution(ground_truth_ncc),
                "one-period shift": ground_truth.describe_distribution(shifted_ncc),
                "impostors": ground_truth.describe_distribution(impostor_ncc)},
        "ground_truth_above_its_shift": sum(
            1 for ground_truth_value, shifted_value in zip(ground_truth_ncc, shifted_ncc)
            if ground_truth_value is not None and shifted_value is not None
            and ground_truth_value > shifted_value), "separation": {
                "ground truth vs one-period shift": _measure_separation(
                    ground_truth_ncc, shifted_ncc),
                "ground truth vs impostors": _measure_separation(ground_truth_ncc, impostor_ncc)},
        "patches": {extractor: _describe_patches(measured.patches[extractor])
                    for extractor in templates.EXTRACTORS},
        "period_px": ground_truth.describe_distribution(
            [row["period_px"] for row in measured.per_pair]),}


def _describe_patches(extractor_patches):
    """The patch correlations of one extractor: true pairs, second
    neighbours by bin, and the separation of the two by bin."""
    second = sorted(extractor_patches["second"].items(), key=lambda item: float(item[0]))
    return {"true": ground_truth.describe_distribution(extractor_patches["true"]),
            "second neighbour": {bin_key: ground_truth.describe_distribution(values)
                                 for bin_key, values in second},
            "separation by second-neighbour distance": {
                bin_key: _measure_separation(extractor_patches["true"], values)
                for bin_key, values in second}}


def _measure_separation(positives, negatives):
    """The counts and auc@1 of two sets of correlations, without None."""
    positives = [value for value in positives if value is not None]
    negatives = [value for value in negatives if value is not None]
    if not positives or not negatives:
        return {"positives": len(positives), "negatives": len(negatives)}
    return {"positives": len(positives), "negatives": len(negatives),
            "auc": float(matching.compute_auc_at_1(positives, negatives))}


def _build_record(repo_root, inputs, result):
    """The record of the pilot."""
    code, is_provisional = ground_truth.describe_code(repo_root,
                                                      ground_truth.MODULES + PILOT_MODULES)
    return {
        "record": {"kind": "image pilot", "schema": "E0 pilot v1",
                   "provisional": (is_provisional
                                   or inputs.ground_truth_record["record"]["provisional"])},
        "declaration": inputs.declaration_file, "dataset": {"id": inputs.subset_id},
        "ground_truth_record_sha256": corpus.compute_sha256(
            os.path.join(inputs.ground_truth_directory, "record.json")),
        "conventions": CONVENTIONS, "code": code, "result": result}
