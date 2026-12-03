"""Tests for `implementation/descriptor/trial.py`. Made-up minutiae and
made-up numbers only."""
import math

import numpy as np
import pytest

from implementation.common import rigid
from implementation.descriptor import descriptor, perturb, trial

SQUARE_SIDE_PX = 160.0
PARAMETERS = (SQUARE_SIDE_PX, 9.0, 48.0)
VARIANTS = [("square", "from_x_axis"), ("square", "around_centre"),
            ("square", "from_minutia_direction"), ("disk", "from_x_axis"),
            ("disk", "around_centre"), ("disk", "from_minutia_direction")]
MATCH_RATIO_THRESHOLD = 0.3


def test_the_identity_copy_is_found_exactly():
    minutiae_a = _make_random_minutiae()
    permutation = np.random.default_rng(3).permutation(len(minutiae_a.directions))
    minutiae_b = rigid.Minutiae(minutiae_a.positions[permutation],
                                minutiae_a.directions[permutation])
    for variant in VARIANTS:
        description_a = descriptor.describe(minutiae_a, variant[0], variant[1], PARAMETERS[0])
        row, true_rows, _ = trial.measure(
            trial.TrialSetting(minutiae_a, description_a, variant, PARAMETERS),
            perturb.Copy(minutiae_b, permutation), trial.TrialOptions(MATCH_RATIO_THRESHOLD))
        assert row["G"] == row["n_a"] == row["n_b"] and row["rank"] == 1
        assert row["true_exact"] == row["G"] and row["over_bound"] == 0
        assert all(
            true_row["correct"] == true_row["bound"] == true_row["present"] == row["n_a"] - 1
            for true_row in true_rows)


def _make_random_minutiae(n_minutiae=45, seed=11):
    random_generator = np.random.default_rng(seed)
    return rigid.Minutiae(np.round(random_generator.uniform(0, 220, (n_minutiae, 2))),
                          np.round(random_generator.uniform(0, 360, n_minutiae)))


def test_a_region_of_one_minutia_gives_no_true_anchor_pair():
    minutiae_a = _make_random_minutiae()
    variant = ("square", "from_x_axis")
    description_a = descriptor.describe(minutiae_a, variant[0], variant[1], PARAMETERS[0])
    i = int(description_a["region_minutiae"][0])
    minutiae_b = rigid.Minutiae(minutiae_a.positions[[i]], minutiae_a.directions[[i]])
    row, true_rows, _ = trial.measure(
        trial.TrialSetting(minutiae_a, description_a, variant, PARAMETERS),
        perturb.Copy(minutiae_b, np.array([i])), trial.TrialOptions(MATCH_RATIO_THRESHOLD))
    assert row["n_b"] == 1 and not row["anchor_pairs_defined"]
    assert row["G"] == 0 and row["rank"] is None and true_rows == []


def test_a_list_check_finds_a_real_difference():
    minutiae_a = _make_random_minutiae()
    permutation = np.arange(len(minutiae_a.directions))
    variant = ("square", "from_x_axis")
    description_a = descriptor.describe(minutiae_a, variant[0], variant[1], PARAMETERS[0])
    setting = trial.TrialSetting(minutiae_a, description_a, variant, PARAMETERS)
    _, _, identity_lists = trial.measure(setting, perturb.Copy(minutiae_a, permutation),
                                         trial.TrialOptions(MATCH_RATIO_THRESHOLD))
    moved_copy = rigid.Minutiae(minutiae_a.positions + np.random.default_rng(0).normal(
        0, 4.0, minutiae_a.positions.shape), minutiae_a.directions)
    _, _, copy_lists = trial.measure(setting, perturb.Copy(moved_copy, permutation),
                                     trial.TrialOptions(MATCH_RATIO_THRESHOLD))
    assert trial.check_list(identity_lists, copy_lists, setting) == "failed"
    assert trial.check_list(identity_lists, identity_lists, setting) == "equal"


def test_the_boundary_gap():
    minutiae = rigid.Minutiae(np.array([[80.0, 0.0], [10.0, 10.0]]), np.zeros(2))
    assert trial.measure_boundary_gap((minutiae, [0.0, 0.0]), "square", SQUARE_SIDE_PX) == 0.0
    disk_radius_px = SQUARE_SIDE_PX / math.sqrt(math.pi)
    minutiae = rigid.Minutiae(np.array([[disk_radius_px + 0.5, 0.0]]), np.zeros(1))
    assert trial.measure_boundary_gap((minutiae, [0.0, 0.0]), "disk",
                                      SQUARE_SIDE_PX) == pytest.approx(0.5)
