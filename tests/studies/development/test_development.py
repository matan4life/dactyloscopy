"""Tests for `implementation/studies/development/development.py`. Made-up minutiae,
made-up files and made-up numbers only."""
import json
import os

import numpy as np
import pytest

from implementation.common import declarations, rigid, stats
from implementation.studies.development import development
from implementation.studies.e1 import e1

PRM = (160.0, 9.0, 48.0)
VARIANTS = [("square", "from_x_axis"), ("square", "around_centre"),
            ("square", "from_minutia_direction"), ("disk", "from_x_axis"),
            ("disk", "around_centre"), ("disk", "from_minutia_direction")]


def _set(n=40, seed=9):
    rng = np.random.default_rng(seed)
    return rigid.Minutiae(np.round(rng.uniform(0, 200, (n, 2))), np.round(rng.uniform(0, 360, n)))


def test_the_rank_of_the_first_true_anchor_pair():
    assert development._rank(np.array([2, 0, 0]), np.array([1, 5, 1]), [(0, 1)]) == 3
    assert development._rank(np.array([2, 0]), np.array([1, 5]), []) is None
    assert development._rank(np.array([2, 0]), np.array([1, 5]), [(7, 7)]) is None


def _e0_dir(root, name, decl, body):
    d = os.path.join(root, "recs", "gt", name)
    os.makedirs(d)
    rec = {"declaration": {"sha256": decl}, "code": {"revision": "r", "dirty": False},
           "record": {"provisional": False, "created": "d"}}
    with open(os.path.join(d, "record.json"), "w", encoding="utf-8") as fp:
        json.dump(rec, fp)
    for f in development.E0_FILES:
        with open(os.path.join(d, f), "w", encoding="utf-8") as fp:
            fp.write(body)


def test_a0_compares_the_runs_of_one_declaration(tmp_path):
    root = str(tmp_path)
    decl, _ = declarations.read(".", e1.DECLARATION, approved=False)
    for tag in ("fvc2002_DB1_B", "fvc2002_DB1_A"):
        _e0_dir(root, tag, "x", "same")
        _e0_dir(root, tag + ".attempt-1", "x", "same")
        _e0_dir(root, tag + ".attempt-2", "y", "other")
    lev = {"pairs": [{"rotation_deg": 10.0}, {"rotation_deg": -50.0}]}
    out, stops = development.a0(root, decl, lev)
    assert not stops
    assert out["e0_outputs"]["fvc2002/DB1_B"]["same_declaration"] == ["fvc2002_DB1_B.attempt-1"]
    assert out["e0_outputs"]["fvc2002/DB1_A"]["byte_for_byte"]
    assert out["rotation_above_tolerance"]["above"] == 1
    assert out["rotation_above_tolerance"]["share"] == 0.5
    with open(os.path.join(root, "recs", "gt", "fvc2002_DB1_A.attempt-1", "pairs.json"), "w",
              encoding="utf-8") as fp:
        fp.write("changed")
    out, stops = development.a0(root, decl, lev)
    assert not out["e0_outputs"]["fvc2002/DB1_A"]["byte_for_byte"] and len(stops) == 1


def test_one_pair_through_the_genuine_task():
    """b is a by a translation: with or without the oracle, every variant and
    the baseline put a true anchor pair first."""
    a = _set()
    perm = np.random.default_rng(2).permutation(len(a.t))
    T = [0.0, 17.0, -11.0]
    b = rigid.Minutiae(rigid.apply(T, a.p)[perm], a.t[perm])
    copy = {int(s): q for q, s in enumerate(perm)}
    true = [[i, copy[i]] for i in range(len(a.t))]
    images = {"1_1.tif": {"mindtct": {"all": a}, "iso-extract": {"all": a}},
              "1_2.tif": {"mindtct": {"all": b}, "iso-extract": {"all": b}}}
    records = [{"a": "1_1.tif", "b": "1_2.tif", "provenance": "direct", "tercile": 1,
                "transform": T}]
    lists = {"0": {e: {"delta": true} for e in ("mindtct", "iso-extract")}}
    development._JOB.update(records=records, lists=lists, images=images, params=PRM,
                            variants=VARIANTS, threshold=0.3,
                            grid={"sides": [130.0, 160.0], "sigma1": [9.0], "sigma2": [48.0]})
    try:
        out = development._genuine_task(0)
    finally:
        development._JOB.clear()
    assert len(out["rows"]) == 2 * len(VARIANTS) * 2
    assert all(r["rank"] == 1 and r["G"] == r["n_a"] for r in out["rows"])
    assert all(r["max_R"] == 1.0 for r in out["rows"])
    # at small k a wrong pair can tie at score 0: two mutual nearest
    # neighbours share v_1; at k = 8 the true pair comes first
    assert all(r["rank"] is not None and r["G"] == r["n_a"] for r in out["baseline"])
    assert all(r["rank"] == 1 for r in out["baseline"] if r["k"] == 8)
    assert len(out["grid"]) == 2 * 2
    assert development.check_grid(out["grid"], out["rows"], PRM) == 0
    assert all(abs(v) < 1e-9 for v in out["drift"].values())
    assert len(out["place"]) == 4 and all(r["wrong"] > 0 for r in out["place"])


def test_the_tables_take_the_rows_of_the_tasks():
    """Every task and every table on one made-up pair, one impostor pair and
    the rotation copies of one impression; the result is JSON."""
    decl, _ = declarations.read(".", e1.DECLARATION, approved=False)
    a = _set()
    perm = np.random.default_rng(2).permutation(len(a.t))
    T = [5.0, 17.0, -11.0]
    b = rigid.Minutiae(rigid.apply(T, a.p)[perm], ((a.t + 5.0) % 360.0)[perm])
    other = _set(seed=21)
    copy = {int(s): q for q, s in enumerate(perm)}
    true = [[i, copy[i]] for i in range(len(a.t))]
    images = {n: {"mindtct": {"all": m}, "iso-extract": {"all": m}}
              for n, m in (("1_1.tif", a), ("1_2.tif", b), ("2_1.tif", other))}
    records = [{"a": "1_1.tif", "b": "1_2.tif", "provenance": "direct", "tercile": 2,
                "transform": T}]
    lists = {"0": {e: {"delta": true} for e in ("mindtct", "iso-extract")}}
    rotations = development.rotation_copies(images, ["1_1.tif"], decl, PRM[0])
    assert [c["value"] for c in rotations[("1_1.tif", "mindtct")]] == pytest.approx(
        [50.4, 60.0, 72.0, 90.0, 180.0])
    development._JOB.update(records=records, lists=lists, images=images, params=PRM,
                            variants=VARIANTS, threshold=0.3,
                            grid={"sides": [160.0], "sigma1": [9.0], "sigma2": [24.0, 48.0]},
                            impostors=[("1_1.tif", "2_1.tif")], rotations=rotations)
    try:
        g = development._genuine_task(0)
        imp = development._impostor_task(0)
        rot, tops, alls = [], [], []
        for e in ("mindtct", "iso-extract"):
            r, t, x = development._rotation_task(("1_1.tif", e))
            rot += r
            tops += t
            alls += x
    finally:
        development._JOB.clear()
    fingers = ["1"]
    idx = stats.draws(1, 1, fingers, B=50)
    model = [r for r in g["rows"] if not r["oracle"] and (r["region"], r["angle"]) == development.MODEL]
    a2 = development.a2_tables(g["baseline"], model, fingers, idx)
    e_top = {(0, e, o): v for (e, o), v in g["e_top"].items()}
    e_wrong = {(0, e, o): v for (e, o), v in g["e_wrong"].items()}
    result = {"A1": development.a1_tables(g["rows"], VARIANTS, fingers, idx),
              "A2": a2,
              "A3": development.a3_tables(g["rows"], imp, VARIANTS, a2["chosen_k"]),
              "A3b": development.a3_baseline(g["baseline"], imp, a2["chosen_k"]),
              "A4": development.a4_tables(g["grid"], fingers, idx, PRM),
              "A5": development.a5_rotation(rot, tops, alls, fingers, idx),
              "A5r": development.a5_real(g["place"], e_top, e_wrong, fingers, idx)}
    assert json.dumps(result, allow_nan=False)
    assert len(result["A5"]) == 2 * 2 * 5
    assert all("d" in c for c in result["A5"] if c["rotation_deg"] == 180.0)
    assert result["A3"][0]["separation_of_max_R"] == 1.0
    assert result["A1"][0]["main_set"]["with_oracle"]["hit"]["1"]["mean"] == 1.0


def test_the_choice_of_k_takes_the_smaller_on_a_tie():
    idx = stats.draws(1, 1, ["1", "2"], B=50)
    rows, model = [], []
    for pair, f in ((0, "1"), (1, "2")):
        for e in ("mindtct", "iso-extract"):
            head = {"pair": pair, "finger": f, "extractor": e, "n_a": 10, "n_b": 10, "G": 5}
            model.append(dict(head, rank=1))
            for k in range(1, 9):
                rows.append(dict(head, k=k, rank=1 if k in (3, 5) else 30))
    out = development.a2_tables(rows, model, ["1", "2"], idx)
    assert out["chosen_k"] == 3
    assert out["model_minus_baseline"]["mindtct"]["20"]["mean"] == 0.0


def test_the_plateau_of_the_grid():
    idx = stats.draws(1, 1, ["1", "2"], B=50)
    rows = []
    for s2, ranks in ((24.0, (1, 30, 1, 30)), (48.0, (1, 1, 1, 30))):
        for q, (pair, f) in enumerate(((0, "1"), (1, "2"), (2, "1"), (3, "2"))):
            for e in ("mindtct", "iso-extract"):
                rows.append({"pair": pair, "finger": f, "extractor": e, "side_px": 160.0,
                             "sigma1_px": 9.0, "sigma2_deg": s2, "n_a": 10, "n_b": 10,
                             "G": 1, "rank": ranks[q]})
    out = development.a4_tables(rows, ["1", "2"], idx, (160.0, 9.0, 48.0))
    m = out["mindtct"]
    assert m["best"]["sigma2_deg"] == 48.0 and m["best"]["hit20"] == 0.75
    assert m["published"]["hit20"] == 0.75 and m["published_on_plateau"]
