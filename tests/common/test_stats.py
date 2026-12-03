"""Tests for `implementation/common/stats.py`. Made-up numbers only."""
import math

import numpy as np
import pytest

from implementation.common import stats

N_DRAWS = 200


def test_average_ranks_and_spearman():
    assert stats.compute_average_ranks([3, 1, 3, 2]).tolist() == [3.5, 1.0, 3.5, 2.0]
    assert stats.compute_spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert stats.compute_spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert stats.compute_spearman([1, 1, 1], [1, 2, 3]) is None
    assert stats.compute_spearman([1], [1]) is None

def test_the_chance_of_a_random_order():
    assert stats.compute_chance(10, 0, 5) == 0.0
    assert stats.compute_chance(10, 1, 1) == pytest.approx(0.1)
    assert stats.compute_chance(10, 2, 3) == pytest.approx(1 - math.comb(8, 3) / math.comb(10, 3))
    assert stats.compute_chance(10, 2, 10) == 1.0
    assert stats.compute_chance(10, 9, 2) == 1.0

def test_the_interval_is_by_finger():
    draws = stats.draw_fingers(stats.RandomStream(1, 1), ["1", "2"], n_draws=N_DRAWS)
    bootstrap = stats.FingerBootstrap(["1", "2"], draws)
    out = stats.compute_mean_interval([1, 1, 0, 0], [0, 0, 1, 1], bootstrap)
    assert out["mean"] == 0.5 and out["lo"] == 0.0 and out["hi"] == 1.0
    median = stats.compute_median_interval([1, 2, 3, 4], [0, 0, 1, 1], bootstrap)
    assert median["median"] == 2.5 and median["lo"] == 1.5 and median["hi"] == 3.5

def test_holm_mcnemar_and_the_p_value():
    assert stats.apply_holm([0.01, 0.04, 0.03]) == [True, False, False]
    assert stats.apply_holm([0.01, 0.02, 0.03]) == [True, True, True]
    out = stats.compute_mcnemar([1, 1, 1, 0, 0], [0, 0, 1, 1, 0])
    assert (out["x_only"], out["y_only"]) == (2, 1)
    assert out["p"] == pytest.approx(1.0)
    assert stats.compute_mcnemar([1] * 10, [0] * 10)["p"] == pytest.approx(2.0 / 2 ** 10)
    assert stats.compute_p_value(0.2, np.array([0.1, 0.3, -0.1, 0.2])) == pytest.approx(0.5)
    assert stats.compute_p_value(0.0, np.array([0.1])) == 1.0
