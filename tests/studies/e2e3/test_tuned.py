"""Tests for `implementation/studies/e2e3/tuned.py`. Made-up minutiae and made-up
numbers only."""
import json

import numpy as np
import pytest

from implementation.alignment import cascades, prefilter
from implementation.common import declarations, stats
from implementation.studies.e2e3 import tuned
from tests.studies.e2e3.test_e2e3 import VARIANTS, _world

STEP0 = {"square_side_px": [160.0, "all"], "sigma1_factors": [0.5, 1.0],
         "sigma2_deg": [24.0, 180.0], "baseline_k": [2, 6]}


def test_the_declaration_parses():
    decl, ref = declarations.read(".", tuned.DECLARATION, approved=False)
    assert ref["path"] == tuned.DECLARATION
    assert decl["step0"]["square_side_px"][-1] == "all"
    assert set(decl["e4"]["tolerance_DB1_A"]) == {"mindtct", "iso-extract"}


def test_the_grid_the_choice_and_the_edges():
    images, records, lists = _world()
    vset = tuned.variant_settings(STEP0, 2.0)
    bset = tuned.baseline_settings(STEP0)
    assert len(vset) == 8 and vset[-1] == ("all", 1.0, 2.0, 180.0)
    assert bset == [(160.0, 2), (160.0, 6), ("all", 2), ("all", 6)]
    tuned._JOB.update(records=records, lists=lists, images=images, variants=VARIANTS,
                      step0=STEP0, variant_settings=vset, baseline_settings=bset)
    try:
        rows = tuned._grid_task(0) + tuned._grid_task(1)
    finally:
        tuned._JOB.clear()
    assert len(rows) == 2 * 2 * (6 * 8 + 4)
    idx = stats.draws(1, 1, ["1", "2"], B=50)
    order = [(s, f, s2) for s, f, _, s2 in vset]
    cells = tuned.grid_cells(rows, tuned.MODEL, order, ["1", "2"], idx)
    best = tuned.first_best(cells)
    assert best["setting"] == [160.0, 0.5, 24.0]
    edges = tuned.edges_of(STEP0, tuned.MODEL, tuple(best["setting"]))
    assert [x["edge"] for x in edges] == ["lowest", "lowest", "lowest"]
    cells = tuned.grid_cells(rows, "baseline", bset, ["1", "2"], idx)
    assert tuned.first_best(cells)["setting"][0] in (160.0, "all")


def test_the_arms_at_chosen_settings_and_the_predictions():
    images, records, lists = _world()
    S = {"s_d": 2.0, "baseline": ("all", 6)}
    for region, angle in VARIANTS:
        S[tuned.method_of(region, angle)] = (160.0, 1.0, 48.0)
    pre = {"side_px": 160.0, "K": 20, "sigma1_factor": 1.0, "sigma2_deg": 48.0}
    specs = tuned.filter_specs(S, pre)
    assert set(specs) == set(tuned.E4_FILTERS)
    tuned._JOB.update(records=records, lists=lists, images=images, variants=VARIANTS,
                      settings=S, impostors=[("1_1.tif", "2_1.tif")],
                      tol={"mindtct": (7.5, 18.0), "iso-extract": (7.5, 12.8)},
                      k_list=[1, 20, None], seed=1, e4_stream=2, specs=specs)
    try:
        gen = [tuned._genuine_task(k) for k in (0, 1)]
        imp = tuned._impostor_task(0)
        e4_rows = tuned._e4_task(0) + tuned._e4_task(1)
        times = tuned.timing([0, 1], specs, lambda name: tuned._labels([1, 20, None]),
                             lambda s: None)
    finally:
        tuned._JOB.clear()
    rows = [r for g in gen for r in g["rows"]]
    assert len(rows) == 2 * 2 * 3 * (12 + 2)
    assert all(r["rank"] == 1 for r in rows if r["method"] == tuned.MODEL and not r["oracle"]
               and r["tau"] == "delta")
    assert len(imp) == 2 * 7
    cells, by = cascades.success_cells(e4_rows, ["1", "2"], stats.draws(1, 1, ["1", "2"], B=50))
    assert cells[("exhaustive", "all", "mindtct")]["success"]["mean"] == 1.0
    med = tuned.medians(times)
    p = tuned.pays_off(cells, med, "prefilter", "20")
    assert set(p["by_extractor"]) == {"mindtct", "iso-extract"}
    json.dumps({"p": p, "cells": {str(k): v for k, v in cells.items()}}, allow_nan=False)


def test_the_direction_rule_and_the_check():
    comps_b = [{"name": "x", "extractor": "mindtct", "holm": False, "mean": 0.1, "lo": 0.05,
                "hi": 0.2},
               {"name": "x", "extractor": "iso-extract", "holm": False, "mean": 0.0,
                "lo": -0.1, "hi": 0.1},
               {"name": "y", "extractor": "mindtct", "holm": True, "rejected": True,
                "mean": -0.1, "lo": -0.2, "hi": -0.05},
               {"name": "y", "extractor": "iso-extract", "holm": True, "rejected": False,
                "mean": -0.1, "lo": -0.2, "hi": -0.05}]
    preds = stats.predictions_from(comps_b)
    assert preds[("x", "mindtct")] == "above 0"
    assert preds[("x", "iso-extract")] == "no prediction"
    assert preds[("y", "mindtct")] == "below 0"
    comps_a = [dict(c) for c in comps_b]
    comps_a[0].update(lo=-0.01)
    out = stats.check_predictions(preds, comps_a)
    assert out["x"]["holds"] is False and out["x"]["extractors"]["iso-extract"]["holds"] is None
    # under Holm: holds only when Holm rejects with the predicted sign
    assert out["y"]["extractors"]["mindtct"]["holds"] is True
    assert out["y"]["extractors"]["iso-extract"]["holds"] is False
    assert out["y"]["holds"] is False


def test_step_1_needs_the_committed_record_of_step_0(tmp_path):
    d = tmp_path / "runs" / "20261202-fvc2002_DB1_B-tuned-abcdefg"
    d.mkdir(parents=True)
    ref = {"path": "x", "sha256": "s"}
    (d / "results.json").write_text(json.dumps({"declaration": ref, "provisional": False}))
    path, rec = tuned.committed_step0(str(tmp_path), ref, {"dirty": False}, True)
    assert rec["declaration"] == ref
    with pytest.raises(ValueError, match="not clean"):
        tuned.committed_step0(str(tmp_path), ref, {"dirty": True}, True)
    assert prefilter.k_label(None) == "all" and np.isfinite(1.0)


def test_the_prefilter_choice_takes_the_best_of_the_faster():
    def cell(v):
        return {"success": {"mean": v}}

    def t(v):
        return {"total_ns": {"median": v}}
    s_cells, s_med = {}, {}
    for e in ("mindtct", "iso-extract"):
        s_med[("exhaustive", "all", e)] = t(100.0)
        for side, succ, ns in ((160.0, (0.8, 0.9), (10.0, 50.0)),
                               ("all", (0.95, 0.99), (200.0, 300.0))):
            s_cells[("side %s" % side, "20", e)] = cell(succ[0])
            s_cells[("side %s" % side, "all", e)] = cell(succ[1])
            s_med[("side %s" % side, "20", e)] = t(ns[0])
            s_med[("side %s" % side, "all", e)] = t(ns[1])
    per_side = {160.0: {"setting": [160.0, 0.5, 48.0]}, "all": {"setting": ["all", 0.5, 48.0]}}
    pre, options = tuned.choose_prefilter(s_cells, s_med, [160.0, "all"], [20, None], per_side)
    # side all is slower than the exhaustive search; at 160 px, K = all is the best faster one
    assert pre["side_px"] == 160.0 and pre["K"] is None and pre["sigma1_factor"] == 0.5
    assert [o["faster"] for o in options] == [True, True, False, False]
