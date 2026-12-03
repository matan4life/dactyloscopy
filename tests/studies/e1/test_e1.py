"""Tests for `implementation/studies/e1/e1.py` and `e1_real.py`. Made-up
minutiae and made-up numbers only."""
import copy
import json
import math

import numpy as np
import pytest

from implementation.common import declarations, rigid, stats
from implementation.descriptor import perturb, trial, truth
from implementation.studies.e1 import e1, e1_real

PARAMETERS = (160.0, 9.0, 48.0)
VARIANTS = [("square", "from_x_axis"), ("square", "around_centre"),
            ("square", "from_minutia_direction"), ("disk", "from_x_axis"),
            ("disk", "around_centre"), ("disk", "from_minutia_direction")]
N_MINUTIAE = 45
MINUTIAE_SEED = 11
FIELD_SIDE_PX = 220
MATCH_RATIO_THRESHOLD = 0.3
N_DRAWS = 50
N_DRAWS_FOR_P7 = 200
SHA256_HEX_LENGTH = 64
LEVEL_CHANGE = 1e-12          # any change of a level, however small, is refused


def _make_random_minutiae(n_minutiae=N_MINUTIAE, seed=MINUTIAE_SEED):
    random_generator = np.random.default_rng(seed)
    return rigid.Minutiae(np.round(random_generator.uniform(0, FIELD_SIDE_PX, (n_minutiae, 2))),
                          np.round(random_generator.uniform(0, 360, n_minutiae)))


def _read_declaration():
    declaration, _ = declarations.read_without_approval(".", e1.DECLARATION)
    declaration["levels"] = dict(declaration["levels"],
                                 joint_rows=[{"rotation_deg": 10.0, "overlap_share": 0.8}])
    return declaration


def test_kappa():
    assert e1.compute_kappa(0.0) == pytest.approx(1.0)
    assert e1.compute_kappa(45.0) == pytest.approx(2 / (1 + math.sqrt(2)))
    assert e1.compute_kappa(90.0) == pytest.approx(1.0)
    assert e1.compute_kappa(135.0) == pytest.approx(e1.compute_kappa(45.0))


def test_the_declaration_needs_the_approval_of_the_owner():
    declaration, declaration_file = declarations.read_without_approval(
        ".", e1.DECLARATION)
    assert (declaration["declaration"]["id"] == "E1-known-transforms"
            and len(declaration_file["sha256"]) == SHA256_HEX_LENGTH)
    if declaration["declaration"]["status"] != "approved":
        with pytest.raises(ValueError, match="not 'approved'"):
            declarations.read(".", e1.DECLARATION)


def test_the_levels_must_be_those_of_the_record():
    declaration, _ = declarations.read_without_approval(".", e1.DECLARATION)
    declared_levels = declaration["levels"]
    record = {"levels": {
        "sigma_pos_px": declared_levels["sigma_pos_px"],
        "sigma_dir_deg": declared_levels["sigma_dir_deg"],
        "u": {extractor: {"median": value} for extractor, value in declared_levels["u"].items()},
        "overlap_share": {"q50": declared_levels["overlap_share_q50"],
                          "q10": declared_levels["overlap_share_q10"]},
        "rotation_abs_deg": dict(declared_levels["rotation_abs_deg"])}}
    trial.check_levels(declaration, record, declared_levels["record_sha256"])
    with pytest.raises(ValueError, match="digests"):
        trial.check_levels(declaration, record, "0" * SHA256_HEX_LENGTH)
    bad = copy.deepcopy(record)
    bad["levels"]["sigma_pos_px"] += LEVEL_CHANGE
    with pytest.raises(ValueError, match="sigma_pos_px"):
        trial.check_levels(declaration, bad, declared_levels["record_sha256"])


def test_one_impression_through_every_condition():
    """The task of one made-up impression under the declared conditions:
    the exact predictions hold, and no count of correct matches exceeds its
    bound."""
    declaration = _read_declaration()
    rows = _run_one_impression(declaration)
    assert len(rows) == declaration["repeats"]["per_impression_extractor_variant"] * len(VARIANTS)
    both = rows + [dict(row, extractor="iso-extract") for row in rows]
    bootstrap = stats.FingerBootstrap(
        ["1"], stats.draw_fingers(stats.RandomStream(1, 1), ["1"], n_draws=N_DRAWS))
    _assert_the_exact_predictions(e1.check_predictions(both, declaration, bootstrap))
    assert sum(row["over_bound"] for row in rows) == 0
    identity_rows = [row for row in rows if row["condition"] == "identity"]
    assert all(row["rank"] == 1 and row["true_exact"] == row["G"] for row in identity_rows)
    cells = e1.build_tables(both, bootstrap, [1, e1.HIT_RANK_CUTOFF])
    assert {cell["condition"] for cell in cells} == set(perturb.CONDITIONS)
    assert json.dumps(e1.compact_cells(cells))


def _run_one_impression(declaration):
    """The trials of one made-up impression with mindtct."""
    minutiae = _make_random_minutiae()
    images = {"1_1": {"mindtct": {"all": minutiae}, "iso-extract": {"all": minutiae}}}
    descriptions_a, centres = trial.describe_impressions(images, VARIANTS, PARAMETERS[0])
    trial.JOB.update(images=images, copies=e1.draw_copies(images, declaration, centres),
                     params=PARAMETERS, variants=VARIANTS, threshold=MATCH_RATIO_THRESHOLD,
                     describe_a=descriptions_a)
    try:
        rows, _ = trial.run_trials(("1_1", "mindtct"))
    finally:
        trial.JOB.clear()
    return rows


def _assert_the_exact_predictions(checked_predictions):
    assert checked_predictions["P1"]["holds"], checked_predictions["P1"]
    assert checked_predictions["P2"]["holds"], checked_predictions["P2"]
    assert (checked_predictions["P3"]["symmetric"]["holds"]
            and checked_predictions["P3"]["disk_not_whole"] == 0)
    assert (checked_predictions["P4"]["above_correct_max"] == 0
            and checked_predictions["P4"]["below_bound_ne_present"] == 0)
    assert checked_predictions["P5"]["holds"], checked_predictions["P5"]


def test_the_disputed_pairs_of_the_image_test():
    rows = [{"a": "1_1", "b": "1_6", "main_set": True, "near": "neither"},
            {"a": "1_2", "b": "1_6", "main_set": True, "near": "both"},
            {"a": "1_3", "b": "1_6", "main_set": False, "near": "neither"},
            {"a": "1_4", "b": "1_6", "main_set": True, "near": "the image's choice"},
            {"a": "1_5", "b": "1_6", "main_set": True, "near": "no ground truth"}]
    got = e1_real.find_disputed_pairs({"versus_attempt_3": {"rows": rows}})
    assert got == [("1_1", "1_6"), ("1_5", "1_6")]


def test_true_anchors_and_their_rank():
    true_anchor_pairs = truth.find_true_anchor_pairs([[0, 1], [2, 3], [4, 5]], [0, 2], [1, 5])
    assert true_anchor_pairs == [(0, 1)]
    comparison = {"anchor_a": np.array([2, 0, 0]), "anchor_b": np.array([1, 5, 1])}
    assert e1_real.find_true_anchor_rank(comparison, true_anchor_pairs) == 3
    assert e1_real.find_true_anchor_rank(comparison, []) is None


def test_p7_compares_by_finger():
    draws = stats.draw_fingers(stats.RandomStream(1, 1), ["1", "2"], n_draws=N_DRAWS_FOR_P7)
    real_rows = [{"finger": finger, "rank": rank}
                 for finger, rank in (("1", 1), ("1", 50), ("2", 30), ("2", 40))]
    joint_rows = [{"finger": finger, "rank": 1} for finger in ("1", "1", "2", "2")]
    p7_cell = e1_real.compute_p7(real_rows, joint_rows, stats.FingerBootstrap(["1", "2"], draws))
    assert p7_cell["real_hit20"] == 0.25 and p7_cell["joint_hit20"] == 1.0
    assert p7_cell["difference"] == -0.75 and p7_cell["holds"]
