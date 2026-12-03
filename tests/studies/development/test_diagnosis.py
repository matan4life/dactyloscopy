"""Tests for `implementation/studies/development/diagnosis.py`. Made-up minutiae and
made-up numbers only."""
import itertools

import numpy as np
import pytest

from implementation.common import rigid, stats
from implementation.descriptor import descriptor, perturb, trial
from implementation.studies.development import diagnosis

PARAMETERS = (160.0, 9.0, 48.0)
N_MINUTIAE = 45
MINUTIAE_SEED = 11
PERMUTATION_SEED = 4
FIELD_SIDE_PX = 220
MATCH_RATIO_THRESHOLD = 0.3
N_DRAWS = 200
VARIANTS = [("square", "from_x_axis"), ("square", "around_centre"),
            ("square", "from_minutia_direction")]


def _make_random_minutiae(n_minutiae=N_MINUTIAE, seed=MINUTIAE_SEED):
    random_generator = np.random.default_rng(seed)
    return rigid.Minutiae(np.round(random_generator.uniform(0, FIELD_SIDE_PX, (n_minutiae, 2))),
                          np.round(random_generator.uniform(0, 360, n_minutiae)))


def _rotate_minutiae(minutiae, rotation_deg, seed=PERMUTATION_SEED):
    """The copy of `minutiae` turned by `rotation_deg` about their centre and
    shuffled."""
    centre = descriptor.describe(minutiae, "square", "from_x_axis", PARAMETERS[0])["centre"]
    permutation = np.random.default_rng(seed).permutation(len(minutiae.directions))
    rotated = rigid.Minutiae(perturb.rotate(minutiae.positions, centre, rotation_deg)[permutation],
                             ((minutiae.directions + rotation_deg) % 360.0)[permutation])
    return diagnosis.RotationCopy(minutiae, rotated, permutation)


def test_the_overlap_of_two_random_lists():
    assert diagnosis.compute_random_overlap(100, 20) == pytest.approx(4.0)
    assert diagnosis.compute_random_overlap(10, 20) == pytest.approx(10.0)
    assert diagnosis.compute_random_overlap(0, 20) == 0.0


def test_a_rotation_trial_gives_the_counts_of_e1():
    minutiae = _make_random_minutiae()
    description_a = descriptor.describe(minutiae, "square", "from_x_axis", PARAMETERS[0])
    for rotation_deg in (60.0, 180.0):
        rotation_copy = _rotate_minutiae(minutiae, rotation_deg)
        run_trial = (diagnosis.run_reciprocal_rotation_trial if rotation_deg == 180.0
                     else diagnosis.run_rotation_trial)
        row, top_errors, all_errors = run_trial(rotation_copy, "square", PARAMETERS)
        want, _, _ = trial.measure(
            trial.TrialSetting(minutiae, description_a, ("square", "from_x_axis"), PARAMETERS),
            perturb.Copy(rotation_copy.minutiae_b, rotation_copy.source),
            trial.TrialOptions(MATCH_RATIO_THRESHOLD))
        assert (row["n_a"], row["n_b"], row["G"], row["rank"]) == (
            want["n_a"], want["n_b"], want["G"], want["rank"])
        assert row["N"] == row["n_a"] * row["n_b"] == len(all_errors) and len(
            top_errors) == diagnosis.TOP
        assert row["G_inner"] + row["G_outer"] == row["G"]
        assert 0 <= row["overlap"] <= diagnosis.TOP


def test_the_reciprocal_pair_at_180_degrees_scores_0():
    rotation_copy = _rotate_minutiae(_make_random_minutiae(), 180.0)
    row, _, _ = diagnosis.run_reciprocal_rotation_trial(rotation_copy, "square", PARAMETERS)
    counts = row["reciprocal"]
    assert counts["wrong_top"] >= counts["applicable"] >= counts["contains"] > 0
    assert counts["contains_score_zero"] == counts["contains"]
    assert counts["contains_score_max"] <= trial.EPSILON


def test_the_slope_and_its_interval():
    draws = stats.draw_fingers(stats.RandomStream(1, 1), ["1", "2"], n_draws=N_DRAWS)
    x = np.array([0.0, 1.0, 2.0, 3.0, 0.0, 2.0])
    rows = [{"finger": finger} for finger in ("1", "1", "1", "1", "2", "2")]
    slope_fit = diagnosis.estimate_slope((x, 2.0 * x + 1.0), rows,
                                         stats.FingerBootstrap(["1", "2"], draws))
    assert slope_fit["slope"] == pytest.approx(2.0)
    assert slope_fit["lo"] == pytest.approx(2.0) and slope_fit["hi"] == pytest.approx(2.0)


def _make_trials():
    """Two fingers, crop, joint and missing, three variants, each copy with
    its oracle twin: the oracle and finger 1 rank 1, finger 2 without the
    oracle ranks 3."""
    trials = []
    for finger, (condition, level), (region, angle), is_oracle in itertools.product(
            ("1", "2"), (("crop", "1"), ("joint", "0"), ("missing", "0")), VARIANTS,
            (False, True)):
        trials.append(
            {"impression": finger + "_1", "finger": finger, "extractor": "mindtct",
             "condition": condition, "level": level, "repeat": "0", "region": region,
             "angle": angle, "oracle": is_oracle, "rank": 1 if is_oracle
             or finger == "1" else 3, "centre_shift_px": "0" if is_oracle else "12.5"})
    return trials


def test_a6_pairs_each_copy_with_its_oracle_twin():
    trials = _make_trials()
    draws = stats.draw_fingers(stats.RandomStream(1, 1), ["1", "2"], n_draws=N_DRAWS)
    out = diagnosis.build_a6(trials, VARIANTS, stats.FingerBootstrap(["1", "2"], draws))
    cell = out["hit1_crop_joint"][0]
    assert cell["hit1"]["mean"] == 0.5 and cell["hit1_oracle"]["mean"] == 1.0
    assert cell["gain"]["mean"] == 0.5
    filled_bins = [bin_cell for bin_cell in out["by_shift"] if bin_cell["copies"]]
    assert all(bin_cell["from_px"] == 10.0 and bin_cell["copies"] == 6 for bin_cell in filled_bins)
    with pytest.raises(ValueError, match="twin"):
        trial.pair_oracle_rows(trials[:-1], ("missing",))
