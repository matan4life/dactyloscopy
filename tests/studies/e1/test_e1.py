"""Tests for `implementation/studies/e1/e1.py` and `e1_real.py`. Made-up
minutiae and made-up numbers only."""
import copy
import json
import math

import numpy as np
import pytest

from implementation.common import declarations, rigid, stats
from implementation.descriptor import descriptor
from implementation.studies.e1 import e1, e1_copies, e1_real

PRM = (160.0, 9.0, 48.0)
VARIANTS = [("square", "from_x_axis"), ("square", "around_centre"),
            ("square", "from_minutia_direction"), ("disk", "from_x_axis"),
            ("disk", "around_centre"), ("disk", "from_minutia_direction")]


def _set(n=45, seed=11):
    rng = np.random.default_rng(seed)
    return rigid.Minutiae(np.round(rng.uniform(0, 220, (n, 2))), np.round(rng.uniform(0, 360, n)))


def _decl():
    decl, _ = declarations.read(".", e1.DECLARATION, approved=False)
    decl["levels"] = dict(decl["levels"], joint_rows=[{"rotation_deg": 10.0,
                                                       "overlap_share": 0.8}])
    return decl


def test_the_chance_of_a_random_order():
    assert stats.chance(10, 0, 5) == 0.0
    assert stats.chance(10, 1, 1) == pytest.approx(0.1)
    assert stats.chance(10, 2, 3) == pytest.approx(1 - math.comb(8, 3) / math.comb(10, 3))
    assert stats.chance(10, 2, 10) == 1.0
    assert stats.chance(10, 9, 2) == 1.0


def test_kappa():
    assert e1.kappa(0.0) == pytest.approx(1.0)
    assert e1.kappa(45.0) == pytest.approx(2 / (1 + math.sqrt(2)))
    assert e1.kappa(90.0) == pytest.approx(1.0)
    assert e1.kappa(135.0) == pytest.approx(e1.kappa(45.0))


def test_the_interval_is_by_finger():
    idx = stats.draws(1, 1, ["1", "2"], B=200)
    out = stats.mean_interval([1, 1, 0, 0], [0, 0, 1, 1], 2, idx)
    assert out["mean"] == 0.5 and out["lo"] == 0.0 and out["hi"] == 1.0
    med = stats.median_interval([1, 2, 3, 4], [0, 0, 1, 1], 2, idx)
    assert med["median"] == 2.5 and med["lo"] == 1.5 and med["hi"] == 3.5


def test_the_declaration_needs_the_approval_of_the_owner():
    decl, ref = declarations.read(".", e1.DECLARATION, approved=False)
    assert decl["declaration"]["id"] == "E1-known-transforms" and len(ref["sha256"]) == 64
    if decl["declaration"]["status"] != "approved":
        with pytest.raises(ValueError, match="not 'approved'"):
            declarations.read(".", e1.DECLARATION)


def test_the_levels_must_be_those_of_the_record():
    decl, _ = declarations.read(".", e1.DECLARATION, approved=False)
    lev = decl["levels"]
    record = {"levels": {"sigma_pos_px": lev["sigma_pos_px"], "sigma_dir_deg": lev["sigma_dir_deg"],
                         "u": {e: {"median": v} for e, v in lev["u"].items()},
                         "overlap_share": {"q50": lev["overlap_share_q50"],
                                           "q10": lev["overlap_share_q10"]},
                         "rotation_abs_deg": dict(lev["rotation_abs_deg"])}}
    e1.check_levels(decl, record, lev["record_sha256"])
    with pytest.raises(ValueError, match="digests"):
        e1.check_levels(decl, record, "0" * 64)
    bad = copy.deepcopy(record)
    bad["levels"]["sigma_pos_px"] += 1e-12
    with pytest.raises(ValueError, match="sigma_pos_px"):
        e1.check_levels(decl, bad, lev["record_sha256"])


def test_the_identity_copy_is_found_exactly():
    a = _set()
    perm = np.random.default_rng(3).permutation(len(a.t))
    b = rigid.Minutiae(a.p[perm], a.t[perm])
    for v in VARIANTS:
        da = descriptor.describe(a, v[0], v[1], PRM[0])
        row, trues, _ = e1.measure(a, b, perm, v, PRM, 0.3, da)
        assert row["G"] == row["n_a"] == row["n_b"] and row["rank"] == 1
        assert row["true_exact"] == row["G"] and row["over_bound"] == 0
        assert all(t["correct"] == t["bound"] == t["present"] == row["n_a"] - 1 for t in trues)


def test_one_impression_through_every_condition():
    """The task of one made-up impression under the declared conditions:
    the exact predictions hold, and no count of correct matches exceeds its
    bound."""
    decl = _decl()
    a = _set()
    images = {"1_1": {"mindtct": {"all": a}, "iso-extract": {"all": a}}}
    describe_a, centres = {}, {}
    for e in ("mindtct", "iso-extract"):
        for k, (region, angle) in enumerate(VARIANTS):
            describe_a[("1_1", e, k)] = descriptor.describe(a, region, angle, PRM[0])
        centres[("1_1", e)] = describe_a[("1_1", e, 0)]["centre"]
    copies = e1.draw_copies(images, ["1_1"], decl, centres)
    e1._JOB.update(images=images, copies=copies, params=PRM, variants=VARIANTS, threshold=0.3,
                   describe_a=describe_a)
    try:
        rows, _ = e1._task(("1_1", "mindtct"))
    finally:
        e1._JOB.clear()
    assert len(rows) == decl["repeats"]["per_impression_extractor_variant"] * len(VARIANTS)
    for r in rows:
        r["extractor"] = "mindtct"
    both = rows + [dict(r, extractor="iso-extract") for r in rows]
    idx = stats.draws(1, 1, ["1"], B=50)
    p = e1.predictions(both, decl, ["1"], idx, VARIANTS)
    assert p["P1"]["holds"], p["P1"]
    assert p["P2"]["holds"], p["P2"]
    assert p["P3"]["symmetric"]["holds"] and p["P3"]["disk_not_whole"] == 0
    assert p["P4"]["above_correct_max"] == 0 and p["P4"]["below_bound_ne_present"] == 0
    assert p["P5"]["holds"], p["P5"]
    assert sum(r["over_bound"] for r in rows) == 0
    ident = [r for r in rows if r["condition"] == "identity"]
    assert all(r["rank"] == 1 and r["true_exact"] == r["G"] for r in ident)
    cells = e1.tables(both, ["1"], idx, [1, 20])
    assert {c["condition"] for c in cells} == set(e1_copies.CONDITIONS)
    assert json.dumps(e1.compact(cells))


def test_a_region_of_one_minutia_gives_no_true_anchor_pair():
    a = _set()
    v = ("square", "from_x_axis")
    da = descriptor.describe(a, v[0], v[1], PRM[0])
    k = int(da["region_minutiae"][0])
    b = rigid.Minutiae(a.p[[k]], a.t[[k]])
    row, trues, _ = e1.measure(a, b, np.array([k]), v, PRM, 0.3, da)
    assert row["n_b"] == 1 and not row["anchor_pairs_defined"]
    assert row["G"] == 0 and row["rank"] is None and trues == []


def test_a_list_check_finds_a_real_difference():
    a = _set()
    perm = np.arange(len(a.t))
    v = ("square", "from_x_axis")
    da = descriptor.describe(a, v[0], v[1], PRM[0])
    _, _, ref = e1.measure(a, a, perm, v, PRM, 0.3, da)
    moved = rigid.Minutiae(a.p + np.random.default_rng(0).normal(0, 4.0, a.p.shape), a.t)
    _, _, got = e1.measure(a, moved, perm, v, PRM, 0.3, da)
    assert e1.check_list(ref, got, v[1], PRM, v[0], a, da) == "failed"
    assert e1.check_list(ref, ref, v[1], PRM, v[0], a, da) == "equal"


def test_the_boundary_gap():
    m = rigid.Minutiae(np.array([[80.0, 0.0], [10.0, 10.0]]), np.zeros(2))
    assert e1.boundary_gap(m, [0.0, 0.0], "square", 160.0) == 0.0
    r = 160.0 / math.sqrt(math.pi)
    m = rigid.Minutiae(np.array([[r + 0.5, 0.0]]), np.zeros(1))
    assert e1.boundary_gap(m, [0.0, 0.0], "disk", 160.0) == pytest.approx(0.5)


def test_the_disputed_pairs_of_the_image_test():
    rows = [{"a": "1_1", "b": "1_6", "main_set": True, "near": "neither"},
            {"a": "1_2", "b": "1_6", "main_set": True, "near": "both"},
            {"a": "1_3", "b": "1_6", "main_set": False, "near": "neither"},
            {"a": "1_4", "b": "1_6", "main_set": True, "near": "the image's choice"},
            {"a": "1_5", "b": "1_6", "main_set": True, "near": "no ground truth"}]
    got = e1_real.disputed_pairs({"versus_attempt_3": {"rows": rows}})
    assert got == [("1_1", "1_6"), ("1_5", "1_6")]


def test_true_anchors_and_their_rank():
    true = e1_real.true_anchors([[0, 1], [2, 3], [4, 5]], [0, 2], [1, 5])
    assert true == [(0, 1)]
    out = {"anchor_a": np.array([2, 0, 0]), "anchor_b": np.array([1, 5, 1])}
    assert e1_real.rank_of(out, true) == 3
    assert e1_real.rank_of(out, []) is None


def test_p7_compares_by_finger():
    idx = stats.draws(1, 1, ["1", "2"], B=200)
    real = [{"finger": f, "rank": r} for f, r in (("1", 1), ("1", 50), ("2", 30), ("2", 40))]
    joint = [{"finger": f, "rank": 1} for f in ("1", "1", "2", "2")]
    out = e1_real.p7(real, joint, ["1", "2"], idx)
    assert out["real_hit20"] == 0.25 and out["joint_hit20"] == 1.0
    assert out["difference"] == -0.75 and out["holds"]


def test_the_a3_differences_of_one_impression_with_itself():
    a = _set()
    d = descriptor.describe(a, "disk", "from_minutia_direction", PRM[0])
    true = [(int(i), int(i)) for i in d["region_minutiae"][:5]]
    got = e1_real.a3_differences(d, d, true)
    assert len(got) == 20 and max(got) == 0.0
