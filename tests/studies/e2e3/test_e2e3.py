"""Tests for `implementation/common/e2e3_stats.py` and `e2e3_run.py`.
Made-up minutiae and made-up numbers only."""
import json
import math

import numpy as np
import pytest

from implementation.common import matching, rigid
from implementation.studies.e1 import e1
from implementation.studies.e2e3 import e2e3_run, e4
from implementation.common import e2e3_stats as st

PUBLISHED = (160.0, 9.0, 48.0)
VARIANTS = [("square", "from_x_axis"), ("square", "around_centre"),
            ("square", "from_minutia_direction"), ("disk", "from_x_axis"),
            ("disk", "around_centre"), ("disk", "from_minutia_direction")]


# ------------------------------------------------------------ statistics
def test_the_weighted_auc_with_unit_weights_is_auc_at_1():
    rng = np.random.default_rng(1)
    g = np.round(rng.normal(1.0, 1.0, 40), 1)
    i = np.round(rng.normal(0.0, 1.0, 70), 1)
    w = st.weighted_auc(g, i, np.ones(40), np.ones(70))
    assert w == pytest.approx(matching.auc_at_1(list(g), list(i)), abs=1e-12)
    # a weight of 2 is the score counted twice
    w2 = st.weighted_auc(g, i, np.r_[2.0, np.ones(39)], np.ones(70))
    assert w2 == pytest.approx(matching.auc_at_1(list(np.r_[g[0], g]), list(i)), abs=1e-12)


def test_an_impostor_pair_weighs_the_product_of_its_fingers():
    idx = np.array([[0, 0, 1], [2, 2, 2]])
    m = st.multiplicities(idx, 3)
    assert m.tolist() == [[2, 1, 0], [0, 0, 3]]
    boot = st.auc_boot([1.0, 2.0], [0, 1], [0.5, 3.0], [(0, 1), (1, 2)], idx, 3)
    # draw 0: genuine weights 2, 1; impostors weigh 2 and 0
    assert boot[0] == pytest.approx(1.0)
    # draw 1: no genuine finger is drawn
    assert boot[1] is None or math.isnan(boot[1])


def test_holm_mcnemar_and_the_p_value():
    assert st.holm([0.01, 0.04, 0.03]) == [True, False, False]
    assert st.holm([0.01, 0.02, 0.03]) == [True, True, True]
    out = st.mcnemar([1, 1, 1, 0, 0], [0, 0, 1, 1, 0])
    assert (out["x_only"], out["y_only"]) == (2, 1)
    assert out["p"] == pytest.approx(1.0)
    assert st.mcnemar([1] * 10, [0] * 10)["p"] == pytest.approx(2.0 / 2 ** 10)
    assert st.p_value(0.2, np.array([0.1, 0.3, -0.1, 0.2])) == pytest.approx(0.5)
    assert st.p_value(0.0, np.array([0.1])) == 1.0


# ------------------------------------------------------------ the run
def _image(m):
    kinds = ["ending"] * (len(m.t) - 2) + ["other"] * 2
    typed = np.array([k != "other" for k in kinds])
    return {"height": 400, "fg": np.ones((50, 50), bool),
            "mindtct": {"all": m, "align": m, "kind": kinds},
            "iso-extract": {"all": m, "align": rigid.subset(m, typed), "kind": kinds}}


def _world():
    """Two fingers, one genuine pair each, and one impostor pair."""
    images, records, lists = {}, [], {}
    for f in ("1", "2"):
        rng = np.random.default_rng(int(f) + 10)
        n = 40
        a = rigid.Minutiae(np.round(rng.uniform(100, 300, (n, 2))),
                           np.round(rng.uniform(0, 360, n)))
        perm = np.random.default_rng(int(f)).permutation(n)
        T = (4.0, 13.0, -7.0)
        b = rigid.Minutiae(rigid.apply(T, a.p)[perm], (a.t + 4.0)[perm])
        copy = {int(s): q for q, s in enumerate(perm)}
        true = [[i, copy[i]] for i in range(n)]
        images["%s_1.tif" % f], images["%s_2.tif" % f] = _image(a), _image(b)
        records.append({"a": "%s_1.tif" % f, "b": "%s_2.tif" % f, "main_set": True,
                        "provenance": "direct", "tercile": int(f), "transform": list(T)})
        lists[str(len(records) - 1)] = {e: {"delta": true, "5": true, "12": true}
                                        for e in ("mindtct", "iso-extract")}
    return images, records, lists


def _job(images, records, lists):
    e2e3_run._JOB.update(records=records, lists=lists, images=images, variants=VARIANTS,
                         published=PUBLISHED, tuned=(220.0, 3.5, 48.0), threshold=0.3,
                         baseline_k=6, impostors=[("1_1.tif", "2_1.tif")],
                         tol={"mindtct": (7.5, 18.0), "iso-extract": (7.5, 12.8)},
                         k_list=[1, 5, 20, None], seed=1, e4_stream=2)


def _trials():
    out = []
    for f in ("1", "2"):
        for cond, level in (("crop", 0), ("crop", 1), ("joint", 0)):
            for region, angle in VARIANTS:
                for e in ("mindtct", "iso-extract"):
                    for oracle in (False, True):
                        good = oracle or (angle != "around_centre" and f == "1")
                        out.append({"impression": f + "_1.tif", "finger": f, "extractor": e,
                                    "condition": cond, "level": level, "repeat": 0,
                                    "oracle": oracle, "region": region, "angle": angle,
                                    "rank": 1 if good else 4, "centre_shift_px": 0.0})
    return out


def test_the_tasks_and_the_tables_of_step_1():
    images, records, lists = _world()
    _job(images, records, lists)
    try:
        gen = [e2e3_run._genuine_task(k) for k in (0, 1)]
        imp = e2e3_run._impostor_task(0)
        e4_rows = e2e3_run._e4_task(0) + e2e3_run._e4_task(1)
        times = []
        for k in (0, 1):
            e2e3_run._timed_pair(k, times)
    finally:
        e2e3_run._JOB.clear()
    rows = [r for g in gen for r in g["rows"]]
    # 6 variants x 2 centres + baseline x 2 + place x 2 + tuned, x 3 tau, x 2 extractors
    assert len(rows) == 2 * 2 * 3 * (12 + 2 + 2 + 1)
    model = [r for r in rows if r["method"] == "square, from_x_axis" and r["tau"] == "delta"]
    assert all(r["rank"] == 1 for r in model)
    assert all(r["rank"] == 1 for r in rows if r["method"] == "place")
    assert len(imp) == 2 * 7
    fingers = ["1", "2"]
    idx = e1.draws(1, 1, fingers, B=60)
    place = [p for g in gen for p in g["place"]]
    e_top = {(k, e, o): v for k, g in enumerate(gen) for (e, o), v in g["e_top"].items()}
    e_wrong = {(k, e, o): v for k, g in enumerate(gen) for (e, o), v in g["e_wrong"].items()}
    res = {"genuine": e2e3_run.genuine_tables(rows, fingers, idx),
           "oracle_gain": e2e3_run.gains(rows, [e2e3_run.method_of(*v) for v in VARIANTS]
                                         + ["baseline", "place"], fingers, idx),
           "versus": {"model_minus_baseline": e2e3_run.versus(
                          rows, "square, from_x_axis", False, "baseline", False, fingers, idx),
                      "tuned_minus_published": e2e3_run.versus(
                          rows, "tuned", False, "square, from_x_axis", False, fingers, idx)},
           "mcnemar_p2": {}, "holm": {"hit20": e2e3_run.holm_family(rows, VARIANTS, 20,
                                                                   fingers, idx),
                                      "hit1": e2e3_run.holm_family(rows, VARIANTS, 1,
                                                                  fingers, idx)},
           "impostors": e2e3_run.impostor_tables(rows, imp * 1, VARIANTS, fingers, idx),
           "mechanism_1": e2e3_run.mechanism_tables(place, e_top, e_wrong, fingers, idx),
           "synthetic": e2e3_run.synthetic_tables(_trials(), VARIANTS, fingers, idx)}
    cells, by = e2e3_run.e4_tables(e4_rows, fingers, idx)
    res["e4"] = {"cells": cells, "versus": {
        "published_minus_random": e2e3_run.e4_versus(by, "published", "random", "20", fingers,
                                                     idx),
        "published_minus_baseline": e2e3_run.e4_versus(by, "published", "baseline", "20",
                                                       fingers, idx),
        "oracle_minus_published": e2e3_run.e4_versus(by, "oracle", "published", "20", fingers,
                                                     idx)}}
    res["predictions"] = e2e3_run.predictions(res, VARIANTS)
    timing = e2e3_run.time_tables(times, cells, [1, 5, 20, None])
    assert json.dumps({"result": res, "times": timing}, allow_nan=False)
    ex = [r for r in e4_rows if r["filter"] == "exhaustive"]
    assert len(ex) == 4 and all(r["success"] for r in ex)
    assert all(r["success"] for r in e4_rows if r["filter"] == "published")
    assert {p["K"] for p in timing["payoff"]} <= {"1", "5", "20", "all", "none"}
    assert res["predictions"]["P10"]["raises"] is False
    assert len(res["predictions"]) == 14


def test_step_1_needs_the_committed_records_of_steps_0_and_0b(tmp_path):
    runs = tmp_path / "runs"
    d = runs / "20261202-fvc2002_DB1_B-tuning-abcdefg"
    d.mkdir(parents=True)
    ref = {"path": "x", "sha256": "s"}
    rec = {"declaration": ref, "provisional": False, "result": {"stops": [], "chosen": {}}}
    (d / "results.json").write_text(json.dumps(rec))
    path, got = e2e3_run.committed(str(tmp_path), ref, "tuning", {"dirty": False}, True)
    assert got["result"]["chosen"] == {}
    with pytest.raises(ValueError, match="not clean"):
        e2e3_run.committed(str(tmp_path), ref, "tuning", {"dirty": True}, True)
    with pytest.raises(ValueError, match="one record"):
        e2e3_run.committed(str(tmp_path), {"sha256": "other"}, "tuning", {"dirty": False}, True)
    assert e4.FILTERS[0] == "published"
