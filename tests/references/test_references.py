"""Tests for `implementation/references/references.py`. Generated minutiae
only."""
import numpy as np
import pytest

from implementation.alignment import alignment, prefilter
from implementation.common import declarations, rigid
from implementation.references import references
from implementation.descriptor.descriptor_backends import _canon

TOL = (7.5, 18.0)


def _set(seed, n=40, rounded=True):
    rng = np.random.default_rng(seed)
    p = rng.uniform(0, 300, (n, 2))
    t = rng.uniform(-180, 180, n)
    if rounded:
        p, t = np.round(p), np.round(t)
    return rigid.Minutiae(p, t)


def _moved(m, T, drop=0, extra=0, seed=0):
    """`m` under the transform T, without its first `drop` minutiae, with
    `extra` minutiae at random places."""
    p = rigid.apply(T, m.p)
    t = rigid.wrap(m.t + T[0])
    out = rigid.Minutiae(p[drop:], t[drop:])
    if extra:
        x = _set(seed, extra, rounded=False)
        out = rigid.Minutiae(np.vstack([out.p, x.p]), np.concatenate([out.t, x.t]))
    return out


def test_identity_gives_zero_dissimilarity_on_the_diagonal():
    a = _set(1, rounded=False)
    out = references.jy_rank(a, a, 0.3, 0.2)
    d = {(int(i), int(j)): v for i, j, v in zip(out["anchor_a"], out["anchor_b"], out["delta"])}
    assert all(d[(k, k)] == 0.0 for k in range(len(a.t)))
    assert len(out["delta"]) == len(a.t) ** 2 and np.all(np.diff(out["delta"]) >= 0)


def test_features_do_not_change_under_a_rotation_and_a_translation():
    a = _set(2, rounded=False)
    b = _moved(a, (33.0, 12.5, -40.0))
    fa, fb = references.jy_features(a), references.jy_features(b)
    assert np.allclose(fa[:, :2], fb[:, :2], atol=1e-9)
    assert np.allclose(np.abs(rigid.wrap(fa[:, 2:] - fb[:, 2:])), 0.0, atol=1e-9)


def test_hough_finds_the_identity_and_a_known_transform_within_one_bin():
    a = _set(3, rounded=False)
    b_theta, b_t = TOL[1], TOL[0]
    top = references.hough(a, a, b_theta, b_t, 1)
    assert abs(top["phi"][0]) < b_theta and np.hypot(top["tx"][0], top["ty"][0]) < b_t
    T = (-25.0, 30.0, 18.0)
    b = _moved(a, T, drop=8, extra=10, seed=4)
    top = references.hough(a, b, b_theta, b_t, 1)
    assert abs(rigid.wrap(top["phi"][0] - T[0])) < b_theta
    assert abs(top["tx"][0] - T[1]) < b_t and abs(top["ty"][0] - T[2]) < b_t
    out = references.hyp_search(a, b, *TOL, top["phi"], top["tx"], top["ty"])
    assert out["n"] == len(a.t) - 8
    assert abs(rigid.wrap(out["T"][0] - T[0])) < 1e-6


@pytest.mark.parametrize("seed", [5, 6, 7])
def test_the_rust_kernels_equal_the_numpy_references(monkeypatch, seed):
    monkeypatch.setattr(alignment, "BACKEND", "numpy")
    a = _set(seed)
    b = _moved(a, (12.0, 5.0, -7.0), drop=6, extra=9, seed=seed + 10)
    b = rigid.Minutiae(np.round(b.p), np.round(b.t))   # rounded: ties
    for c in references.C_GRID:
        one, two = (references.jy_rank(a, b, 1 / 3.54, c / 6.0, backend=x)
                    for x in ("rust", "numpy"))
        assert _canon(one) == _canon(two)
    for m in references.M_GRID:
        args = (m * TOL[1], m * TOL[0], 20)
        one, two = (references.hough(a, b, *args, backend=x) for x in ("rust", "numpy"))
        assert _canon(one) == _canon(two)
        hyp = (one["phi"], one["tx"], one["ty"])
        assert _canon(references.hyp_search(a, b, *TOL, *hyp, backend="rust")) == _canon(
            references.hyp_search(a, b, *TOL, *hyp, backend="numpy"))


def test_pair_hypotheses_in_index_order_give_the_list_search():
    a = _set(8)
    b = _moved(a, (7.0, -3.0, 11.0), drop=4, extra=6, seed=9)
    n1, n2 = len(a.t), len(b.t)
    ii, jj = np.repeat(np.arange(n1), n2), np.tile(np.arange(n2), n1)
    pick = np.sort(np.random.default_rng(1).choice(n1 * n2, 60, replace=False))
    phi0, t0 = references.votes(a, b)
    one = references.hyp_search(a, b, *TOL, phi0[pick], t0[pick, 0], t0[pick, 1])
    two = prefilter.search(a, b, *TOL, ii[pick], jj[pick])
    assert _canon(one) == _canon(two)


def test_small_sets_and_bad_bins():
    a = _set(9, n=2)
    assert len(references.jy_rank(a, _set(10), 1.0, 1.0)["anchor_a"]) == 0
    with pytest.raises(ValueError, match="bin size"):
        references.hough(_set(9), _set(10), 0.0, 5.0, 3)
    w_d, w_a = references.weights({"sigma_pos_px": 2.0, "sigma_dir_deg": {"mindtct": 5.0}},
                                  "mindtct", 2.0)
    assert w_d == pytest.approx(1 / (2.0 * 2 ** 0.5)) and w_a == pytest.approx(2 / (5 * 2 ** 0.5))


def test_the_choice_rules_of_step_0():
    from implementation.studies.references import references_run as rr

    def jy(c, m, i):
        return {"c": c, "extractors": {"mindtct": {"hits@20": m, "pairs": 269},
                                       "iso-extract": {"hits@20": i, "pairs": 269}}}
    # 267 + 264 and 266 + 265: the same share, whose float means differ
    cells = [jy(0.125, 264, 267), jy(0.25, 265, 266), jy(0.5, 262, 266), jy(4.0, 1, 2)]
    out = rr.choose_c(cells)
    assert out["tied"] == [0.125, 0.25] and out["c"] == 0.25 and out["edge"] is None

    def hg(m, K, a, b):
        return {"m": m, "K": K, "extractors": {"mindtct": {"successes": a, "pairs": 10},
                                               "iso-extract": {"successes": b, "pairs": 10}}}
    cells = [hg(0.25, 1, 7, 7), hg(1.0, 1, 6, 6), hg(2.0, 1, 8, 6), hg(1.0, 5, 10, 10)]
    assert rr.choose_m(cells)["m"] == 0.25 and rr.choose_m(cells)["edge"] == "lowest"
    cells[1] = hg(1.0, 1, 7, 7)
    assert rr.choose_m(cells)["m"] == 1.0


def test_step_1_tables_on_made_up_rows():
    from implementation.studies.e1 import e1
    from implementation.studies.references import references_step1 as s1
    fingers = ["1", "2"]
    idx = e1.draws(1, 1, fingers, B=50)
    jy, comp = [], {}
    for k in range(4):
        for e in ("mindtct", "iso-extract"):
            head = {"pair": k, "finger": str(1 + k % 2), "extractor": e, "n_a": 10, "n_b": 10,
                    "G": 3}
            jy.append(dict(head, rank=1))
            for n, _, _ in s1.COMPARATORS:
                comp[(n, k, e)] = dict(head, rank=30 if n == "manuscript" else 2)
    tables, comps = s1.ranking_tables(jy, comp, fingers, idx)
    j2 = [c for c in comps if c["name"].startswith("J2")]
    assert all(c["mean"] == 1.0 for c in j2) and len(comps) == 6
    t = {(x["method"], x["extractor"]): x for x in tables}
    assert t[("A3", "mindtct")]["jiang_yau_minus"]["hit@1"]["mean"] == 1.0
    # E4 rows and times of two pairs; Jiang-Yau accepts, the manuscript falls back
    rows, times = [], []
    for k in range(2):
        for e in ("mindtct", "iso-extract"):
            h = {"pair": k, "finger": str(1 + k), "extractor": e}
            rows.append(dict(h, filter="exhaustive", list="all", n=20, success=True,
                             apart_px=0.1))
            times.append(dict(h, filter="exhaustive", list="all", filter_ns=0, verify_ns=100,
                              total_ns=100))
            for f, label, n in (("jiang_yau", "20", 20), ("manuscript", "20", 2),
                                ("hough", "1", 20)):
                rows.append(dict(h, filter=f, list=label, n=n, success=True, apart_px=0.1))
                times.append(dict(h, filter=f, list=label, filter_ns=5, verify_ns=5,
                                  total_ns=10))
    crows = s1.cascade_rows(rows, times)
    kmin = {"mindtct": 15, "iso-extract": 11}
    tc = s1.time_comparisons(crows, times, kmin, ["1", "2"], e1.draws(1, 1, ["1", "2"], B=50))
    j4 = [c for c in tc if c["name"].startswith("J4")]
    h1 = [c for c in tc if c["name"].startswith("H1")]
    assert all(c["mean"] == 10 - 110 for c in j4) and all(c["mean"] == 10 - 100 for c in h1)
    preds = s1._unkeyed(s1._keyed({("x", "mindtct"): "below 0"}))
    assert preds == {("x", "mindtct"): "below 0"}


def test_step_1_reads_the_committed_choice():
    from implementation.studies.references import references_step1 as s1
    decl, _ = declarations.read(".", s1.DECLARATION, approved=False)
    assert decl["methods"]["manuscript_setting"] == [160.0, 9.0, 48.0]
    assert decl["step1"]["hough_K"] == [1, 5, 10, 20]
    assert s1.k_min({"result": {"k": 3.0, "alpha": 0.001, "grid": {
        "k=3 alpha=0.001": {"k_min": {"mindtct": 15, "iso-extract": 11}}}}}) == {
        "mindtct": 15, "iso-extract": 11}
