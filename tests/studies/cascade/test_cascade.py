"""Tests for `implementation/studies/cascade/cascade.py`. Made-up rows and made-up
numbers only."""
import json

import pytest

from implementation.studies.cascade import cascade
from implementation.studies.e1 import e1

EXTRACTORS = ("mindtct", "iso-extract")
PAIRS = [{"a": "1_1.tif", "b": "1_2.tif"}, {"a": "2_1.tif", "b": "2_2.tif"}]


def _runs(n, success, times, labels=("20",)):
    """Two runs on two pairs. n and success: {(filter, pair): value} for
    stage 1; times: (filter_ns, verify_ns, exhaustive_ns)."""
    out = {}
    for run in ("run1", "run2"):
        e4_rows, t_rows = [], []
        for k, p in enumerate(PAIRS):
            for e in EXTRACTORS:
                head = {"pair": str(k), "a": p["a"], "b": p["b"], "finger": p["a"][0],
                        "extractor": e}
                e4_rows.append(dict(head, filter="exhaustive", list="all", n="20",
                                    success="True", apart_px="0.5"))
                t_rows.append(dict(head, filter="exhaustive", list="all", filter_ns="0",
                                   verify_ns=str(times[2]), total_ns=str(times[2])))
                for name, r, filt in cascade.FILTERS:
                    if r != run:
                        continue
                    for label in labels:
                        e4_rows.append(dict(head, filter=filt, list=label,
                                            n=str(n.get((name, k), 20)),
                                            success=str(success.get((name, k), True)),
                                            apart_px="9.0"))
                        t_rows.append(dict(head, filter=filt, list=label,
                                           filter_ns=str(times[0]), verify_ns=str(times[1]),
                                           total_ns=str(times[0] + times[1])))
        out[run] = {"e4": e4_rows, "times": t_rows, "provisional": False}
    return out


def test_the_declaration_parses():
    decl, ref = cascade.read_declaration(".", approved=False)
    assert ref["path"] == cascade.DECLARATION
    assert cascade.k_labels(decl) == ["1", "5", "10", "20", "50", "100", "all"]
    assert set(decl["cascade"]["k_min_DB1_A"]) == set(EXTRACTORS)


def test_k_min_comes_from_the_e0_record_and_must_agree():
    decl = {"cascade": {"k_min_DB1_A": {"mindtct": 15, "iso-extract": 11},
                        "sensitivity_DB1_A": {"alpha 0.01": {"mindtct": 12, "iso-extract": 9}}}}
    rec = {"result": {"k": 3.0, "alpha": 0.001, "grid": {
        "k=3 alpha=0.001": {"k_min": {"mindtct": 15, "iso-extract": 11}},
        "k=3 alpha=0.01": {"k_min": {"mindtct": 12, "iso-extract": 9}}}}}
    levels, main = cascade.k_min_levels(decl, rec, "fvc2002/DB1_A")
    assert main == "alpha 0.001" and levels["alpha 0.01"]["mindtct"] == 12
    rec["result"]["grid"]["k=3 alpha=0.01"]["k_min"]["mindtct"] = 13
    with pytest.raises(ValueError, match="k_min"):
        cascade.k_min_levels(decl, rec, "fvc2002/DB1_A")


def test_a_file_must_digest_to_its_record(tmp_path):
    path = str(tmp_path / "x.csv.gz")
    sha = e1._csv_gz(path, ("a", "b"), [{"a": 1, "b": 2}])
    assert cascade.read_csv(path, sha) == [{"a": "1", "b": "2"}]
    with pytest.raises(ValueError, match="digests"):
        cascade.read_csv(path, "0" * 64)
    assert cascade.file_digests({"result": {"files_sha256": {"e4.csv.gz": "e"}},
                                 "times": {"file_sha256": "t"}}) == ("e", "t")


def test_step_1_lists_what_is_missing_and_checks_the_exhaustive_search():
    runs = _runs({}, {}, (1, 2, 30))
    rows = cascade.assemble(runs, PAIRS, [0, 1], ["20"])
    assert len(rows) == 2 * 2 * len(cascade.FILTERS)
    with pytest.raises(ValueError, match="run1 published K=5 mindtct: 2 pairs"):
        cascade.assemble(runs, PAIRS, [0, 1], ["20", "5"])
    runs["run2"]["e4"][0]["success"] = "False"
    with pytest.raises(ValueError, match="exhaustive success of the two runs differs"):
        cascade.assemble(runs, PAIRS, [0, 1], ["20"])


def test_accept_fall_back_and_the_time_of_a_pair():
    row = {"n": 15, "stage1_success": False, "exhaustive_success": True,
           "filter_ns": 1, "verify_ns": 2, "exhaustive_ns": 30}
    assert cascade.outcome(row, 15) == (True, False, True, 3)
    assert cascade.outcome(row, 16) == (False, True, False, 33)
    assert cascade.about_one_ridge(9.0, 9.0) and not cascade.about_one_ridge(9.0, None)
    assert cascade.about_one_ridge(7.5, 10.0) and not cascade.about_one_ridge(12.5, 10.0)


def test_cells_the_pay_off_and_the_predictions():
    # manuscript: pair 0 is a false accept about one ridge period away; pair 1 falls back
    n = {("manuscript", 0): 20, ("manuscript", 1): 3, ("random", 0): 1, ("random", 1): 1}
    runs = _runs(n, {("manuscript", 0): False}, (1, 2, 30))
    rows = cascade.assemble(runs, PAIRS, [0, 1], ["20"])
    levels = {"alpha 0.001": {e: 15 for e in EXTRACTORS}}
    assert cascade.false_accept_pairs(rows, levels) == [0]
    fingers = ["1", "2"]
    cs = cascade.cells(rows, levels, {0: 9.0}, fingers, e1.draws(1, 1, fingers, B=50))
    c = {(x["filter"], x["extractor"]): x for x in cs}
    m = c[("manuscript", "mindtct")]
    assert m["accepted"] == 0.5 and m["fallback"] == 0.5
    assert m["false_accepts"] == {"count": 1, "share": 0.5}
    assert m["one_ridge"]["count"] == 1 and m["success"]["mean"] == 0.5
    assert m["time_ns"]["mean"] == (3 + 33) / 2.0
    # extra = 3, saving = 30 - 18 = 12: p* = 3 / 15
    assert m["break_even"]["p_star"] == pytest.approx(0.2)
    r = c[("random", "mindtct")]
    assert r["accepted"] == 0.0 and r["break_even"]["p_star"] is None and not r["pays_off"]
    assert c[("baseline", "mindtct")]["pays_off"]
    assert ["baseline", "20"] in cascade.payoff_list(cs, "alpha 0.001")
    p = cascade.predictions(cs, "alpha 0.001")
    assert p["C1"]["holds"] is True and p["C2"]["holds"] is True and p["C3"]["holds"] is True
    # the baseline accepts both pairs at 3 ns: the manuscript cascade is not faster
    assert p["C4"]["holds"] is True
    ex = cascade.exhaustive_cells(rows, fingers, e1.draws(1, 1, fingers, B=50))
    assert [(x["run"], x["extractor"]) for x in ex] == [
        ("run1", "iso-extract"), ("run1", "mindtct"), ("run2", "iso-extract"),
        ("run2", "mindtct")]
    svg = cascade.figure(cs, ex, "alpha 0.001", "test")
    assert svg.startswith("<svg") and "manuscript" in svg and "exhaustive" in svg
    json.dumps({"cells": cs, "p": p}, allow_nan=False)


def test_c3_is_not_tested_without_a_false_accept():
    runs = _runs({}, {}, (1, 2, 30))
    rows = cascade.assemble(runs, PAIRS, [0, 1], ["20"])
    levels = {"alpha 0.001": {e: 15 for e in EXTRACTORS}}
    cs = cascade.cells(rows, levels, {}, ["1", "2"], e1.draws(1, 1, ["1", "2"], B=50))
    p = cascade.predictions(cs, "alpha 0.001")
    assert p["C3"]["holds"] is None and p["C2"]["holds"] is False
