"""Tests for `implementation/studies/development/descriptor_pilot.py`. Made-up numbers
only."""
import pytest

from implementation.studies.development import descriptor_pilot


def test_the_loads_are_those_of_the_briefs():
    loads = {name: load["comparisons"] for name, load in descriptor_pilot.LOADS.items()}
    assert loads == {"E1": 182748, "tuning": 309888, "fvc2002/DB1_A": 90120}
    assert descriptor_pilot.STOP_HOURS == 12.0


def test_the_estimate_scales_the_mean_time():
    out = descriptor_pilot.extrapolate(0.036, 0.0036,
                                       {"x": {"comparisons": 1000, "source": "made up"}})
    assert out["x"]["hours_one_thread"] == pytest.approx(0.01)
    assert out["x"]["hours_all_threads"] == pytest.approx(0.001)
    assert out["x"]["comparisons"] == 1000 and out["x"]["source"] == "made up"


def test_the_summary():
    summary = descriptor_pilot.summarise([1.0, 2.0, 3.0, 4.0, 5.0])
    assert summary == {"n": 5, "median": 3.0, "p25": 2.0, "p75": 4.0, "mean": 3.0, "max": 5.0}
    assert descriptor_pilot.summarise([]) == {"n": 0}


def test_the_pool_check_compares_values_not_types():
    rows = [{"region_minutiae": [20, 22], "anchor_pairs": 440},
            {"region_minutiae": [1, 30], "anchor_pairs": 0}]
    assert descriptor_pilot.has_same_counts([([20, 22], 440), ((1, 30), 0)], rows)
    assert not descriptor_pilot.has_same_counts([([20, 22], 440), ([1, 31], 0)], rows)
    assert not descriptor_pilot.has_same_counts([([20, 22], 440)], rows)


def test_the_pilot_runs_on_db1_b_only(tmp_path):
    with pytest.raises(ValueError, match="DB1_B only"):
        descriptor_pilot.run(str(tmp_path), "fvc2002/DB1_A", str(tmp_path))
