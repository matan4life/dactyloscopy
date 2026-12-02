"""Tests for the true-pair rule of E0 version 4, `ground_truth.true_match`,
on made-up minutiae."""
import numpy as np

from implementation.common import corpus, rigid
from implementation.extraction import templates
from implementation.studies.ground_truth import ground_truth as gt
from tests.synthetic import finger, impression


def test_the_direction_check_and_the_exemption_without_a_type():
    P = np.array([[0.0, 0.0], [30.0, 0.0], [60.0, 0.0]])
    A = rigid.Minutiae(P, np.array([0.0, 0.0, 0.0]))
    B = rigid.Minutiae(P + [1.0, 0.0], np.array([5.0, 180.0, 180.0]))
    ident = (0.0, 0.0, 0.0)
    typed = ["ending", "ending", "ending"]
    got = gt.true_match(ident, A, B, typed, typed, 8.0, 20.0)
    assert got.tolist() == [[0, 0]]
    # the third minutia of b has no type: position only
    got = gt.true_match(ident, A, B, typed, ["ending", "ending", "type 0"], 8.0, 20.0)
    assert got.tolist() == [[0, 0], [2, 2]]


def test_a_wide_direction_tolerance_gives_the_position_rule():
    rng = np.random.default_rng(31)
    m = finger(rng, n=50)
    A, _ = impression(rng, m, (0.0, 0.0, 0.0))
    B, _ = impression(rng, m, (10.0, 5.0, -5.0))
    T = (10.0, 5.0, -5.0)
    kinds_a, kinds_b = ["ending"] * len(A.p), ["bifurcation"] * len(B.p)
    got = gt.true_match(T, A, B, kinds_a, kinds_b, 8.0, 360.0)
    assert got.tolist() == rigid.match(T, A, B, 8.0).tolist()


def test_the_period_bins():
    from implementation.studies.ground_truth import gt_diagnose as gd
    got = gd.period_bins([0.5, 0.75, 1.0, 1.25, 1.8, 2.25, 3.0])
    assert got == {"below 0.75": 1, "0.75 to 1.25": 2, "1.25 to 1.75": 1,
                   "1.75 to 2.25": 1, "above 2.25": 2}


def _pair(a, b, prov, stable_pair=True, stable_imp=True, status="map"):
    return {"a": a, "b": b, "provenance": prov, "stable_pair": stable_pair,
            "stable_impressions": stable_imp, "edge_status": status,
            "main_set": bool(prov) and stable_pair and stable_imp}


def test_the_selection_shows_every_pair_that_leaves():
    from implementation.studies.ground_truth import gt_diagnose as gd
    records = [_pair("1_1", "1_2", "direct"),
               _pair("1_1", "1_3", "map-only", stable_pair=False),
               _pair("1_2", "1_3", "direct", stable_imp=False),
               _pair("1_1", "1_4", "direct", stable_pair=False, stable_imp=False),
               _pair("1_2", "1_4", None, status="weak"),
               _pair("1_3", "1_4", None, stable_pair=False, status="disputed")]
    grid = {"run %d" % i: [{"provenance": r["provenance"] or (i and "direct")}
                           for r in records] for i in range(3)}
    res = {"duplicates_excluded": [],
           "stability": {"unstable_pairs": [
               {"a": r["a"], "b": r["b"], "largest_px": 9.0}
               for r in records if not r["stable_pair"]]}}
    got = gd.selection({"record": {"result": res}, "pairs": records, "grid_pairs": grid})
    assert got["without_a_ground_truth"] == {"count": 2, "by_edge_status": {
        "weak": 1, "disputed": 1}}
    assert got["excluded"] == {"the pair is unstable": 1, "an impression is unstable": 1,
                               "both": 1}
    assert got["with_a_ground_truth"] == 4 and got["main_set"] == 1
    assert got["unstable_pairs"]["count"] == 3
    assert got["unstable_pairs"]["with_a_ground_truth_in_the_main_run"] == 2
    lost = [u for u in got["unstable_pairs"]["rows"] if not u["ground_truth_in_the_main_run"]]
    assert lost[0]["runs_with_a_ground_truth"] == 2


def test_k_min_on_subsets_of_fingers(monkeypatch):
    from implementation.studies.ground_truth import gt_diagnose as gd
    names = ["%d_%d.tif" % (f, i) for f in range(1, 13) for i in (1, 2)]
    images = {n: None for n in names}

    def search_all(images, pairs, tol, keep=0, full=True):
        return {(k, e): {"n": (int(corpus.finger_of(a)) + int(corpus.finger_of(b))) % 7}
                for k, (a, b) in enumerate(pairs) for e in templates.EXTRACTORS}
    monkeypatch.setattr(gt, "search_all", search_all)
    res = {"tolerance": {e: {"position_px": 7.5, "direction_deg": 15.0}
                         for e in templates.EXTRACTORS},
           "alpha": 0.01, "k": 3.0, "grid": {"k=3 alpha=0.01": {"k_min": {}}}}
    data = {"record": {"result": res}}
    got = gd.k_min_spread(images, data, {"random": {"seed": 5}})
    assert got["of"] == 12 and got["fingers"] == 10
    assert got["impostor_pairs_per_draw"] == [45 * 4]
    for e in templates.EXTRACTORS:
        assert sum(got["k_min_by_draw"][e].values()) == gd.SUBSAMPLE_DRAWS
    small = {n: None for n in names if int(corpus.finger_of(n)) <= 10}
    assert gd.k_min_spread(small, data, {"random": {"seed": 5}}) is None
