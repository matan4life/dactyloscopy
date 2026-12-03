"""Tests for `implementation/studies/e2e3/tuning.py` and `e2e3.py`. Made-up
minutiae and made-up numbers only."""
import math

import numpy as np

from implementation.common import declarations, rigid, stats
from implementation.descriptor import descriptor, filters
from implementation.studies.e2e3 import e2e3, tuning

STEP0 = {"square_side_px": [160.0, 190.0, "all"], "sigma1_factors": [0.5, 1.0, 2.0],
         "sigma2_deg": [24.0, 48.0]}
N_MINUTIAE = 40
N_SPREAD_MINUTIAE = 30    # minutiae spread over a 400 px square


def test_the_declaration_parses_and_names_its_sources():
    declaration, declaration_file = declarations.read_without_approval(
        ".", e2e3.DECLARATION)
    assert declaration_file["path"] == e2e3.DECLARATION and len(declaration_file["sha256"]) == 64
    for name in tuning.SOURCES:
        assert len(declaration["sources"][name + "_sha256"]) == 64
    assert declaration["step0"]["square_side_px"][-1] == "all"


def test_a_side_of_all_holds_every_minutia():
    random_generator = np.random.default_rng(3)
    minutiae = rigid.Minutiae(np.round(random_generator.uniform(0, 400, (N_SPREAD_MINUTIAE, 2))),
                              np.round(random_generator.uniform(0, 360, N_SPREAD_MINUTIAE)))
    description = descriptor.describe(minutiae, *filters.MODEL,
                                      e2e3.convert_to_kernel_side_px("all"))
    assert len(description["region_minutiae"]) == N_SPREAD_MINUTIAE
    assert (e2e3.convert_to_kernel_side_px(160.0) == 160.0
            and math.isinf(e2e3.convert_to_kernel_side_px("all")))


def test_the_settings_keep_the_declared_order():
    setting_list = tuning.list_variant_settings(STEP0, 2.0)
    assert len(setting_list) == 3 * 3 * 2
    assert (setting_list[0] == (160.0, 0.5, 1.0, 24.0)
            and setting_list[1] == (160.0, 0.5, 1.0, 48.0))
    assert setting_list[-1] == ("all", 2.0, 4.0, 48.0)


def test_the_choice_takes_the_first_of_a_tie_and_names_its_edges():
    cells = [{"k": 0, "hit20_mean_of_extractors": 0.5},
             {"k": 1, "hit20_mean_of_extractors": 0.7},
             {"k": 2, "hit20_mean_of_extractors": 0.7}]
    assert e2e3.find_first_best(cells)["k"] == 1
    edges = tuning.find_edges(STEP0, ("all", 1.0, 2.0, 24.0))
    assert [(edge["dimension"], edge["edge"]) for edge in edges] == [("square_side_px", "highest"),
                                                         ("sigma2_deg", "lowest")]
    assert tuning.find_edges(STEP0, (190.0, 1.0, 2.0, 30.0)) == []


def test_one_pair_through_the_task_and_the_tables():
    """b is a by a translation: every setting puts a true anchor pair first."""
    setting_list = tuning.list_variant_settings(STEP0, 2.0)
    tuning._JOB.update(records=[{"a": "1_1.tif", "b": "1_2.tif"}], images=_make_translated_pair(),
                       lists={"0": {extractor: {"delta": _list_true_pairs()}
                                    for extractor in ("mindtct", "iso-extract")}},
                       sides=STEP0["square_side_px"], settings=setting_list)
    try:
        rows = tuning._measure_grid_pair(0)
    finally:
        tuning._JOB.clear()
    assert len(rows) == 2 * len(setting_list)
    assert all(row["rank"] == 1 for row in rows)
    assert all(row["n_a"] == N_MINUTIAE for row in rows if row["side_px"] == "all")
    draws = stats.draw_fingers(stats.RandomStream(1, 1), ["1"], n_draws=50)
    cells = tuning.compute_grid_cells(rows, setting_list, stats.FingerBootstrap(["1"], draws))
    assert all(cell["hit20_mean_of_extractors"] == 1.0 for cell in cells)
    assert e2e3.find_first_best(cells)["side_px"] == 160.0


def _make_translated_pair():
    """Impression a, and b: a moved by a translation and permuted."""
    random_generator = np.random.default_rng(5)
    minutiae_a = rigid.Minutiae(np.round(random_generator.uniform(0, 200, (N_MINUTIAE, 2))),
                                np.round(random_generator.uniform(0, 360, N_MINUTIAE)))
    permutation = _permute_minutiae()
    minutiae_b = rigid.Minutiae(
        rigid.apply_transform([0.0, 17.0, -11.0], minutiae_a.positions)[permutation],
        minutiae_a.directions[permutation])
    return {"1_1.tif": {"mindtct": {"all": minutiae_a}, "iso-extract": {"all": minutiae_a}},
            "1_2.tif": {"mindtct": {"all": minutiae_b}, "iso-extract": {"all": minutiae_b}}}


def _permute_minutiae():
    return np.random.default_rng(2).permutation(N_MINUTIAE)


def _list_true_pairs():
    index_in_b = {int(i): j for j, i in enumerate(_permute_minutiae())}
    return [[i, index_in_b[i]] for i in range(N_MINUTIAE)]


def test_the_check_against_part_a():
    rows = [{"pair": 0, "extractor": "mindtct", "side_px": 160.0, "sigma1_px": 3.5,
             "sigma2_deg": 48.0, "n_a": 10, "n_b": 11, "G": 4, "rank": 2},
            {"pair": 0, "extractor": "mindtct", "side_px": "all", "sigma1_px": 3.5,
             "sigma2_deg": 48.0, "n_a": 30, "n_b": 31, "G": 9, "rank": 1},
            {"pair": 0, "extractor": "mindtct", "side_px": 250.0, "sigma1_px": 3.5,
             "sigma2_deg": 48.0, "n_a": 20, "n_b": 21, "G": 7, "rank": 1}]
    grid = [{"pair": "0", "extractor": "mindtct", "side_px": "160.0", "sigma1_px": "3.5",
             "sigma2_deg": "48.0", "n_a": "10", "n_b": "11", "G": "4", "rank": "2"}]
    assert tuning.check_part_a(rows, grid) == (1, 1, 0)
    grid[0]["rank"] = ""
    assert tuning.check_part_a(rows, grid) == (1, 1, 1)
