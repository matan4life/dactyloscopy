"""Tests for `implementation/studies/e2e3/tuning.py` and `e2e3.py`. Made-up
minutiae and made-up numbers only."""
import math

import numpy as np

from implementation.common import declarations, rigid
from implementation.descriptor import descriptor
from implementation.studies.e1 import e1
from implementation.studies.e2e3 import e2e3, tuning

STEP0 = {"square_side_px": [160.0, 190.0, "all"], "sigma1_factors": [0.5, 1.0, 2.0],
         "sigma2_deg": [24.0, 48.0]}


def test_the_declaration_parses_and_names_its_sources():
    decl, ref = declarations.read(".", e2e3.DECLARATION, approved=False)
    assert ref["path"] == e2e3.DECLARATION and len(ref["sha256"]) == 64
    for name in tuning.SOURCES:
        assert len(decl["sources"][name + "_sha256"]) == 64
    assert decl["step0"]["square_side_px"][-1] == "all"


def test_a_side_of_all_holds_every_minutia():
    rng = np.random.default_rng(3)
    m = rigid.Minutiae(np.round(rng.uniform(0, 400, (30, 2))), np.round(rng.uniform(0, 360, 30)))
    d = descriptor.describe(m, *e2e3.MODEL, e2e3.side_value("all"))
    assert len(d["region_minutiae"]) == 30
    assert e2e3.side_value(160.0) == 160.0 and math.isinf(e2e3.side_value("all"))


def test_the_settings_keep_the_declared_order():
    s = tuning.settings(STEP0, 2.0)
    assert len(s) == 3 * 3 * 2
    assert s[0] == (160.0, 0.5, 1.0, 24.0) and s[1] == (160.0, 0.5, 1.0, 48.0)
    assert s[-1] == ("all", 2.0, 4.0, 48.0)


def test_the_choice_takes_the_first_of_a_tie_and_names_its_edges():
    cells = [{"k": 0, "hit20_mean_of_extractors": 0.5},
             {"k": 1, "hit20_mean_of_extractors": 0.7},
             {"k": 2, "hit20_mean_of_extractors": 0.7}]
    assert tuning.choose(cells)["k"] == 1
    e = tuning.edges(STEP0, ("all", 1.0, 2.0, 24.0))
    assert [(x["dimension"], x["edge"]) for x in e] == [("square_side_px", "highest"),
                                                         ("sigma2_deg", "lowest")]
    assert tuning.edges(STEP0, (190.0, 1.0, 2.0, 30.0)) == []


def test_one_pair_through_the_task_and_the_tables():
    """b is a by a translation: every setting puts a true anchor pair first."""
    rng = np.random.default_rng(5)
    a = rigid.Minutiae(np.round(rng.uniform(0, 200, (40, 2))), np.round(rng.uniform(0, 360, 40)))
    perm = np.random.default_rng(2).permutation(40)
    T = [0.0, 17.0, -11.0]
    b = rigid.Minutiae(rigid.apply(T, a.p)[perm], a.t[perm])
    copy = {int(s): q for q, s in enumerate(perm)}
    true = [[i, copy[i]] for i in range(40)]
    images = {"1_1.tif": {"mindtct": {"all": a}, "iso-extract": {"all": a}},
              "1_2.tif": {"mindtct": {"all": b}, "iso-extract": {"all": b}}}
    setting_list = tuning.settings(STEP0, 2.0)
    tuning._JOB.update(records=[{"a": "1_1.tif", "b": "1_2.tif"}],
                       lists={"0": {e: {"delta": true} for e in ("mindtct", "iso-extract")}},
                       images=images, sides=STEP0["square_side_px"], settings=setting_list)
    try:
        rows = tuning._task(0)
    finally:
        tuning._JOB.clear()
    assert len(rows) == 2 * len(setting_list)
    assert all(r["rank"] == 1 for r in rows)
    assert all(r["n_a"] == 40 for r in rows if r["side_px"] == "all")
    idx = e1.draws(1, 1, ["1"], B=50)
    cells = tuning.tables(rows, setting_list, ["1"], idx)
    assert all(c["hit20_mean_of_extractors"] == 1.0 for c in cells)
    assert tuning.choose(cells)["side_px"] == 160.0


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
