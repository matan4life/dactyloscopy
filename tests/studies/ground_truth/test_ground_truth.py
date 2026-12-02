"""Tests for `implementation/studies/ground_truth/ground_truth.py`, on made-up fingers.

Two fingers, eight impressions each, with known poses, crops, noise,
dropped and spurious minutiae. Each impression has two "extractors": two
independent noisy draws of the same minutiae. The tests are those of Brief
RECS-1b, version 4, plus the helpers.
"""
import copy
import os

import numpy as np
import pytest

from implementation.alignment import alignment
from implementation.common import corpus, declarations, rigid
from implementation.extraction import templates
from implementation.studies.ground_truth import ground_truth as gt
from tests.synthetic import finger, impression

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
CROP = 300
PROBE = np.array([[x, y] for x in (50.0, 150.0, 250.0) for y in (50.0, 150.0, 250.0)])


@pytest.fixture(scope="module")
def world():
    rng = np.random.default_rng(11)
    images, poses, master_index = {}, {}, {}
    for f in (1, 2):
        master = finger(rng, n=60, size=400)
        for k in range(1, 9):
            psi = float(rng.uniform(-30, 30))
            t = np.array([150.0, 150.0]) + rng.uniform(-30, 30, 2) \
                - rigid.rot(psi) @ np.array([200.0, 200.0])
            name = "%d_%d.tif" % (f, k)
            poses[name] = (psi, float(t[0]), float(t[1]))
            img = {"height": CROP, "fg": np.ones((-(-CROP // 8),) * 2, bool)}
            for e in templates.EXTRACTORS:
                m, idx = impression(rng, master, poses[name], crop=CROP)
                img[e] = {"all": m, "align": m}
                master_index[(name, e)] = (f, idx)
            images[name] = img
    names = sorted(images)
    pairs = [(a, b) for k, a in enumerate(names) for b in names[k + 1:]
             if corpus.finger_of(a) == corpus.finger_of(b)]
    impostors = [(a, b) for k, a in enumerate(names) for b in names[k + 1:]
                 if corpus.finger_of(a) != corpus.finger_of(b)]
    decl = declarations.read(REPO, gt.DECLARATION, approved=False)[0]
    result, records, lists = gt.build(images, pairs, impostors, decl,
                                      decl["random"]["seed"], log=lambda s: None)
    return {"images": images, "poses": poses, "index": master_index,
            "pairs": pairs, "impostors": impostors, "decl": decl,
            "result": result, "records": records, "lists": lists}


def truth(w, a, b):
    return rigid.compose(w["poses"][b], rigid.inverse(w["poses"][a]))


def test_the_widths_are_measured_and_the_grid_runs(world):
    r = world["result"]
    w = r["measuring_pass"]["widths"]
    # each impression moves a point by N(0, 1) px per axis and a direction by
    # N(0, 4) deg, so a residual has sigma sqrt(2) px and 4 sqrt(2) deg
    assert w["position_sigma_px"] == pytest.approx(np.sqrt(2), rel=0.1)
    for e in templates.EXTRACTORS:
        assert w["direction"][e]["sigma_deg"] == pytest.approx(4 * np.sqrt(2), rel=0.15)
        assert r["tolerance"][e]["position_px"] == pytest.approx(3 * w["position_sigma_px"])
        assert r["tolerance"][e]["direction_deg"] == pytest.approx(
            3 * w["direction"][e]["sigma_deg"])
    assert r["k"] == 3.0 and r["alpha"] == 0.001
    assert len(r["grid"]) == 9 and "k=3 alpha=0.001" in r["grid"]
    st, ev = r["stability"], r["evaluation"]
    assert st["limit_px"] == r["tolerance"]["mindtct"]["position_px"]
    assert st["stable_pairs"] > 40 and st["stable_impressions"] > 12
    assert ev["main_set"] == sum(ev["tercile_sizes"]) > 40
    assert ev["main_set"] == sum(r_["main_set"] for r_ in world["records"])
    assert all(r_["tercile"] in (1, 2, 3) for r_ in world["records"] if r_["main_set"])
    for e in templates.EXTRACTORS:
        rep = r["residuals_report"][e]
        assert rep["within_tolerance"] + rep["beyond_tolerance"] == rep["pairs"]


def test_the_stability_classifies_pairs_and_impressions():
    P = rigid.Minutiae(np.array([[10.0, 10.0], [50.0, 50.0]]), np.zeros(2))
    fg = np.ones((13, 13), bool)
    images = {n: {"height": 100, "fg": fg, "mindtct": {"all": P}, "iso-extract": {"all": P}}
              for n in ("x_1", "x_2", "x_3")}

    def rec(a, b, dx, mdx):
        return {"a": a, "b": b, "provenance": "direct",
                "transform": (0.0, dx, 0.0), "map_transform": (0.0, mdx, 0.0)}

    runs = {"main": [rec("x_1", "x_2", 0, 0), rec("x_1", "x_3", 0, 0), rec("x_2", "x_3", 0, 0)],
            "r1": [rec("x_1", "x_2", 1, 9), rec("x_1", "x_3", 1, 9), rec("x_2", "x_3", 0, 0)],
            "r2": [rec("x_1", "x_2", 9, 0), rec("x_1", "x_3", 0, 0), rec("x_2", "x_3", 0, 0)]}
    pairs, imps = gt.stability(images, runs, "main", 5.0)
    assert [pairs[k]["stable"] for k in range(3)] == [False, True, True]
    assert pairs[0]["largest_px"] == 9.0 and pairs[0]["runs"] == ["main", "r2"]
    # x_1 moves by 9 px on the map in r1: both its pairs move
    assert imps["x_1"]["stable"] is False and imps["x_1"]["why"] == "its position moves"
    assert imps["x_1"]["runs"] == ["main", "r1"]
    assert imps["x_3"]["stable"] is True
    # a run without a ground truth is coverage, not instability
    runs["r3"] = [dict(r, provenance=None, map_transform=None) for r in runs["main"]]
    pairs, imps = gt.stability(images, runs, "main", 5.0)
    assert pairs[1]["stable"] and pairs[1]["runs_with_a_ground_truth"] == 3
    assert imps["x_3"]["stable"] and imps["x_3"]["runs_on_the_map"] == 3


def test_the_poses_are_recovered(world):
    recs = world["records"]
    assert len(recs) == 56 and all(r["provenance"] for r in recs)
    assert sum(r["provenance"] == "direct" for r in recs) >= 50
    for r in recs:
        d = rigid.displacement(tuple(r["transform"]), truth(world, r["a"], r["b"]), PROBE)
        assert np.median(d) < 2.0, (r["a"], r["b"], r["provenance"])


def test_the_true_pairs_are_true(world):
    s = world["result"]["summary"]
    for e in templates.EXTRACTORS:
        right = total = 0
        for k, r in enumerate(world["records"]):
            _, ia = world["index"][(r["a"], e)]
            _, ib = world["index"][(r["b"], e)]
            for i, j in world["lists"][k][e]["delta"]:
                total += 1
                right += ia[i] >= 0 and ia[i] == ib[j]
        assert total > 500 and right / total > 0.97
        # the chance pairs of another finger bound the false share from above
        assert 1 - right / total <= s["contamination"][e]["delta"]["share"] < 0.15
        cell = s["transitivity_at_delta"][e]["all direct"]
        assert cell["chains"] > 0 and cell["errors"] <= 0.02 * cell["chains"]


def _pass_two(world):
    tol = {e: (v["position_px"], v["direction_deg"])
           for e, v in world["result"]["tolerance"].items()}
    gen = gt.search_all(world["images"], world["pairs"], tol, keep=alignment.KEEP)
    return tol, gen


def test_a_planted_wrong_edge_is_caught_by_the_map(world):
    tol, gen = _pass_two(world)
    kmin = world["result"]["summary"]["k_min"]
    k0 = world["pairs"].index(("1_2.tif", "1_5.tif"))
    bad = rigid.compose((40.0, 30.0, 0.0), truth(world, "1_2.tif", "1_5.tif"))
    gen = copy.deepcopy(gen)
    for e in templates.EXTRACTORS:
        gen[(k0, e)].update(T=bad, n=50, n2=0, candidates=[])
    recs, _, _ = gt.evaluate(world["images"], world["pairs"], gen, kmin, tol,
                             world["decl"], 1)
    assert recs[k0]["provenance"] == "map-only"
    assert recs[k0]["reason"] in ("disputed", "disagrees with the map")
    d = rigid.displacement(tuple(recs[k0]["transform"]),
                           truth(world, "1_2.tif", "1_5.tif"), PROBE)
    assert np.median(d) < 2.0
    near = [k for k, (a, b) in enumerate(world["pairs"])
            if k != k0 and {a, b} & {"1_2.tif", "1_5.tif"}
            and world["records"][k]["provenance"] == "direct"]
    assert len(near) >= 10
    assert all(recs[k]["provenance"] == "direct" for k in near)


def test_a_planted_second_alignment_is_ambiguous_and_the_map_resolves_it(world):
    tol, gen = _pass_two(world)
    kmin = world["result"]["summary"]["k_min"]
    k1 = world["pairs"].index(("1_3.tif", "1_7.tif"))
    gen = copy.deepcopy(gen)
    for e in templates.EXTRACTORS:
        g = gen[(k1, e)]
        right = {"T": g["T"], "n": g["n"], "exclusive": g["n"],
                 "matches": g["matches"]}
        g.update(T=rigid.compose((60.0, 0.0, 0.0), g["T"]), n=g["n"] + 5,
                 n2=g["n"], matches=[], candidates=[right])
        assert alignment.edge_class(g["n"], g["n2"], kmin[e]) == "ambiguous"
    recs, _, _ = gt.evaluate(world["images"], world["pairs"], gen, kmin, tol,
                             world["decl"], 1)
    assert recs[k1]["edge_status"] == "map (resolved)"
    assert recs[k1]["provenance"] == "direct"
    d = rigid.displacement(tuple(recs[k1]["transform"]),
                           truth(world, "1_3.tif", "1_7.tif"), PROBE)
    assert np.median(d) < 2.0


def test_the_foreground_reads_the_xyt_frame():
    img = {"height": 16, "fg": np.array([[True, False], [False, False]])}
    # the top-left block of the image: x in [0, 8), y_xyt in (8, 16]
    assert templates.in_foreground(img, [[1, 15], [1, 9], [1, 7], [9, 15], [-1, 15]]).tolist() \
        == [True, True, False, False, False]
    assert templates.foreground_points(img).tolist() == [[4.0, 12.0]]


def test_the_declaration_must_be_approved(tmp_path):
    (tmp_path / "experiments").mkdir()
    text = open(os.path.join(REPO, gt.DECLARATION), encoding="utf-8").read()
    line = [ln for ln in text.splitlines() if ln.startswith("status = ")][0]
    for status, ok in (("draft", False), ("approved", True)):
        (tmp_path / gt.DECLARATION).write_text(
            text.replace(line, 'status = "%s"' % status), encoding="utf-8")
        if ok:
            decl, ref = declarations.read(str(tmp_path), gt.DECLARATION)
            assert decl["declaration"]["status"] == "approved"
            assert len(ref["sha256"]) == 64
        else:
            with pytest.raises(ValueError, match="not 'approved'"):
                declarations.read(str(tmp_path), gt.DECLARATION)


def test_the_parallel_evaluation_equals_the_serial_one(world, monkeypatch):
    tol, gen = _pass_two(world)
    kmin = world["result"]["summary"]["k_min"]
    args = (world["images"], world["pairs"], gen, kmin, tol, world["decl"], 1)
    parallel = gt.evaluate(*args)
    monkeypatch.setenv(gt.SERIAL_VAR, "1")
    serial = gt.evaluate(*args)
    assert parallel == serial


def test_an_impression_on_wrong_edges_only_leaves_the_map(world):
    tol, gen = _pass_two(world)
    kmin = world["result"]["summary"]["k_min"]
    gen = copy.deepcopy(gen)
    rng = np.random.default_rng(5)
    for k, (a, b) in enumerate(world["pairs"]):
        if "1_4.tif" in (a, b):
            # one wrong transform for both extractors, so no contradiction:
            # only the check of each edge can catch it
            bad = rigid.compose((float(rng.uniform(30, 60)),
                                 *map(float, rng.uniform(20, 40, 2))), truth(world, a, b))
            for e in templates.EXTRACTORS:
                gen[(k, e)].update(T=bad, n=50, n2=0, candidates=[])
    recs, _, _ = gt.evaluate(world["images"], world["pairs"], gen, kmin, tol,
                             world["decl"], 1)
    mine = [r for r in recs if "1_4.tif" in (r["a"], r["b"])]
    assert len(mine) == 7
    assert all(r["provenance"] is None for r in mine)
    assert sum(r["edge_status"] == "disputed" for r in mine) >= 6
    others = [r for r in recs if "1_4.tif" not in (r["a"], r["b"])
              and corpus.finger_of(r["a"]) == "1"]
    assert all(r["provenance"] for r in others)
