"""Tests for the candidate lists of `implementation/alignment/prefilter.py` and the
success of `implementation/alignment/transforms.py`. Made-up minutiae only."""
import numpy as np

from implementation.alignment import prefilter, transforms
from implementation.common import declarations, rigid
from implementation.descriptor import filters
from implementation.extraction import templates
from implementation.studies.e2e3 import e2e3

PUBLISHED = (160.0, 9.0, 48.0)


def _image(m, kinds):
    return {"height": 400, "fg": np.ones((50, 50), bool),
            "mindtct": {"all": m, "align": m, "kind": kinds},
            "iso-extract": {"all": m, "align": rigid.subset(m, np.array(
                [k in templates.TYPED for k in kinds])), "kind": kinds}}


def _pair(seed=6, n=40):
    rng = np.random.default_rng(seed)
    a = rigid.Minutiae(np.round(rng.uniform(100, 300, (n, 2))), np.round(rng.uniform(0, 360, n)))
    perm = np.random.default_rng(2).permutation(n)
    T = (0.0, 17.0, -11.0)
    b = rigid.Minutiae(rigid.apply(T, a.p)[perm], a.t[perm])
    return a, b, perm, T


def test_the_alignment_map_skips_minutiae_without_a_type():
    a, _, _, _ = _pair(n=5)
    kinds = ["ending", "other", "bifurcation", "other", "ending"]
    images = {"x": _image(a, kinds)}
    assert prefilter.align_map(images, "x", "iso-extract").tolist() == [0, -1, 1, -1, 2]
    assert prefilter.align_map(images, "x", "mindtct").tolist() == [0, 1, 2, 3, 4]


def test_a_skipped_candidate_keeps_its_place_in_k():
    m = np.array([0, -1, 1, 2])
    ci, cj, skipped = prefilter.candidates([1, 0, 2, 3], [0, 0, 0, 0], 2, m, np.array([0]))
    assert ci.tolist() == [0] and cj.tolist() == [0] and skipped == 1
    ci, _, skipped = prefilter.candidates([1, 0, 2, 3], [0, 0, 0, 0], None, m, np.array([0]))
    assert ci.tolist() == [0, 1, 2] and skipped == 1
    assert prefilter.k_values({"K": [1, 20, "all"]}) == [1, 20, None]


def test_the_lists_of_one_ranking_and_the_success():
    a, b, perm, T = _pair()
    kinds = ["ending"] * len(a.t)
    images = {"a": _image(a, kinds), "b": _image(b, kinds)}
    ctx = {"published": PUBLISHED, "transform": T}
    rk = filters.ranked("published", a, b, ctx)
    ma, mb = prefilter.align_map(images, "a", "mindtct"), prefilter.align_map(images, "b",
                                                                              "mindtct")
    lists = prefilter.lists_of(rk, [1, 5, None], 0.3, ma, mb)
    assert [x[0] for x in lists] == ["1", "5", "all", "threshold"]
    assert [len(x[1]) for x in lists[:3]] == [1, 5, len(rk["anchor_a"])]
    out = prefilter.search(a, b, 7.5, 18.0, lists[0][1], lists[0][2])
    ok, d = transforms.success(images, "a", "b", out["T"], T, 7.5)
    assert ok and d < 1e-6
    assert transforms.success(images, "a", "b", None, T, 7.5) == (False, None)
    assert transforms.success(images, "a", "b", (0.0, 40.0, 0.0), T, 7.5)[0] is False


def test_the_gate_tolerances_must_be_those_of_the_declaration():
    decl, _ = declarations.read(".", e2e3.DECLARATION, approved=False)
    want = decl["e4"]["tolerance_DB1_B"]
    rec = {"result": {"tolerance": {e: {"position_px": want[e][0], "direction_deg": want[e][1]}
                                    for e in ("mindtct", "iso-extract")}}}
    assert prefilter.gate_tolerances(decl, rec,
                                     "tolerance_DB1_B")["mindtct"] == tuple(want["mindtct"])
    rec["result"]["tolerance"]["mindtct"]["position_px"] = 8.0
    try:
        prefilter.gate_tolerances(decl, rec, "tolerance_DB1_B")
    except ValueError:
        pass
    else:
        raise AssertionError("a different tolerance must stop")
