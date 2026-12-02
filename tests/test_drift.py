"""Tests for `implementation/library/drift.py`. Made-up minutiae and
made-up maps only."""
import numpy as np

from implementation.library import descriptor, drift, rigid


def _set(seed, n=30):
    rng = np.random.default_rng(seed)
    return rigid.Minutiae(rng.uniform(40, 260, (n, 2)), rng.uniform(0, 360, n))


def _image(height=304, cols=38, rows=38, seed=0):
    rng = np.random.default_rng(seed)
    q = rng.integers(0, 5, (rows, cols))
    q[:4] = 0
    return {"height": height, "fg": q >= 1}, q


def test_foreground_centres_weigh_by_quality():
    img, q = _image()
    g, gq, pts, mean_q = drift.foreground_centres(img, q)
    assert np.allclose(g, pts.mean(0))
    w = q[q >= 1].astype(float)
    assert np.allclose(gq, (pts * w[:, None]).sum(0) / w.sum()) and mean_q == w.mean()


def test_the_terms_of_a_moved_copy():
    a = _set(1)
    T = (10.0, 15.0, -8.0)
    b = rigid.Minutiae(rigid.apply(T, a.p), rigid.wrap(a.t + T[0]))
    img, q = _image()
    fa = drift.foreground_centres(img, q)
    out = drift.terms(a, b, T, fa, fa, img, img)
    assert out["D2"] < 1e-18
    assert np.isclose(out["sampling"], 2 * np.trace(np.cov(a.p.T)) / len(a.t))
    assert np.isclose(out["pred"], out["G2"] + out["sampling"])
    assert out["n_a_minus_n_b"] == 0 and np.isclose(out["rotation_deg"], 10.0)


def test_one_comparison_of_a_copy_with_and_without_a_shift():
    a = _set(2, n=40)
    lst = [(i, i) for i in range(len(a.t))]
    s = drift.SETTINGS[0]
    row, ca = drift.compare_one(a, a, s, 3.54, lst, None)
    assert row["rank"] == 1 and row["G"] == row["n_a"] == row["true_a"]
    assert row["ptrue_inside"] == row["ptrue_total"] == row["G"] * (row["G"] - 1)
    far, _ = drift.compare_one(a, a, s, 3.54, lst, np.asarray(ca) + np.array([80.0, 0.0]))
    assert far["G"] < row["G"] and far["true_a"] == row["true_a"]
    assert drift.window(drift.SETTINGS[3], 2.0) == 0.7 and drift.window(s, 2.0) == 9.0


def test_p_true_counts_without_true_pairs():
    a = _set(3)
    da = descriptor.describe(a, "square", "from_x_axis", 160.0)
    assert drift.p_true_counts(da, da, [], 9.0, 48.0) == (0, 0)


def test_the_extracts_by_direction_and_by_natural_bin():
    from implementation.library import drift_extracts as dx, e1
    rows, terms = [], []
    for k in range(4):
        for e in ("mindtct", "iso-extract"):
            terms.append({"pair": str(k), "extractor": e, "overlap_share": str(0.5 + 0.1 * k)})
            head = {"pair": str(k), "finger": str(1 + k % 2), "extractor": e, "setting": "S1",
                    "true_a": "10", "rank": "1"}
            rows.append(dict(head, natural="True", d="", psi="", G="9", drift_px=str(20.0 * k)))
            for d in dx.D:
                for psi in drift.PSI:
                    g = 8 if psi % 90 == 0 else 6
                    rows.append(dict(head, natural="False", d=str(d), psi=str(psi), G=str(g),
                                     drift_px=str(d)))
    out = dx.by_direction(rows, ["1", "2"], e1.draws(1, 1, ["1", "2"], B=50))
    cell = {(c["extractor"], c["d"], c["directions"]): c for c in out}
    assert cell[("mindtct", 40.0, "axes")]["G_over_true_a"]["mean"] == 0.8
    assert cell[("mindtct", 40.0, "diagonals")]["G_over_true_a"]["mean"] == 0.6
    assert abs(cell[("mindtct", 40.0, "all eight")]["G_over_true_a"]["mean"] - 0.7) < 1e-12
    nb = dx.natural_bins(rows, terms)[0]["bins"]
    first = [b for b in nb if b["pairs"]][0]
    assert first["true_a_mean"] == 10.0 and first["overlap_share_mean"] == 0.5


def test_the_margin_and_the_collapse_bins():
    import math
    from implementation.library import drift_collapse as dc
    q, M = dc.margin(12, 25, 0.98, 0.52)
    assert abs(q - (1 - math.exp(-0.52))) < 1e-15
    assert abs(M - 11 * (0.98 - q) / math.sqrt(24 * q * (1 - q))) < 1e-12
    assert dc.margin(0, 25, None, 0.5)[1] is None and dc.margin(1, 25, None, 0.5)[1] == 0.0
    assert dc.margin(5, 25, 0.9, 0.0)[1] == math.inf
    assert dc.z_of(1) is None and abs(dc.z_of(2) - 0.0) < 1e-12
    rows = [{"M": m, "hit1": h} for m, h in ([(0.25, False)] * 40 + [(0.75, False)] * 30
                                             + [(0.75, True)] * 10 + [(1.25, True)] * 40)]
    b = dc.binned(rows, "M", dc.M_EDGES)
    got = {x["centre"]: x["hit1"] for x in b if x["comparisons"]}
    assert got == {0.25: 0.0, 0.75: 0.25, 1.25: 1.0}
    # 0.25 at 0.75 and 1.0 at 1.25: 0.5 is reached a third of the way
    assert abs(dc.half_point(b) - (0.75 + 0.5 / 3)) < 1e-12


def test_the_decomposition_distributions_and_one_comparison():
    from implementation.library import drift_decompose as dd
    b = dd.binom(10, 0.3)
    assert abs(b.sum() - 1.0) < 1e-12 and abs((np.arange(11) * b).sum() - 3.0) < 1e-12
    assert np.allclose(dd.cap(np.array([0.1, 0.2, 0.3, 0.4]), 1), [0.1, 0.9])
    pm, F = dd.max_of(np.array([0.5, 0.5]), 2)
    assert np.allclose(pm, [0.25, 0.75]) and F[-1] == 1.0
    assert dd.p_pair(np.array([0.0, 1.0]), np.array([1.0])) == (1.0, 1.0)
    assert dd.p_pair(np.array([1.0]), np.array([1.0])) == (0.0, 1.0)
    r = {"pair": "0", "finger": "1", "extractor": "mindtct", "setting": "S1",
         "natural": "False", "d": "0.0", "psi": "0.0", "n_a": "5", "n_b": "5", "G": "3",
         "rank": "1", "R_true": "0.5", "R_wrong": "0.0", "ptrue_inside": "6",
         "ptrue_total": "6", "prand_mean": "0.0"}
    out = dd.one(r)
    assert out["mt_obs"] == 2 and out["mw_obs"] == 0 and out["mt_mean"] == 2.0
    assert out["mw_mean"] == 0.0 and out["P_lo"] == out["P_hi"] == 1.0 and out["hit1"]
    r.update(G="0", R_true="")
    out = dd.one(r)
    assert out["P_lo"] is None and out["mt_mean"] is None and out["mw_mean"] == 0.0


def test_the_extended_recording_of_one_comparison():
    a = _set(5, n=40)
    T = (0.0, 0.0, 0.0)
    lst = [(i, i) for i in range(len(a.t))]
    row, _ = drift.compare_one(a, a, drift.SETTINGS[2], 3.54, lst, None, T)
    assert set(drift.EXT_FIELDS) <= set(row)
    assert abs(row["share_true_mean"] - row["ptrue_inside"] / row["ptrue_total"]) < 1e-12
    assert row["eps_wrong_px"] > 0 and 0.0 <= row["eps_wrong_pct"] <= 1.0
    assert row["m_wrong_mean"] >= 0 and row["m_wrong_var"] >= 0
    old, _ = drift.compare_one(a, a, drift.SETTINGS[2], 3.54, lst, None)
    assert {k: old[k] for k in drift.CONTROL_FIELDS if k in old} == {
        k: row[k] for k in drift.CONTROL_FIELDS if k in old}
    rows = [dict(row, pair=0, finger="1", extractor="mindtct", setting="S3", natural=True,
                 d=None, psi=None, drift_px=0.0)]
    assert len(drift._csv_sha(drift.CONTROL_FIELDS, rows)) == 64


def test_the_step_1_measures():
    from implementation.library import drift_step1 as s1
    pm, F = np.array([0.25, 0.5, 0.25]), np.array([0.25, 0.75, 1.0])
    assert s1.pit(pm, F, 0) == 0.125 and s1.pit(pm, F, 1) == 0.5
    r = {"G": "4", "share_true_mean": "0.5", "share_true_var": "0.25", "m_wrong_mean": "2.0",
         "prand_mean": str(-np.log(0.5)), "n_a": "5"}
    assert abs(s1.overdispersion(r) - 0.25 / (0.25 / 3)) < 1e-12
    assert abs(s1.shortfall(r) - (1 - 2.0 / (4 * 0.5))) < 1e-12
    r.update(G="2")
    assert s1.overdispersion(r) is None
    first = []
    for psi in drift.PSI:
        for s, g in (("S1", 6 if psi % 90 else 8), ("S2", 7)):
            for d in drift.D_GRID:
                first.append({"setting": s, "extractor": "mindtct", "natural": "False",
                              "d": str(d), "psi": str(psi), "true_a": "10", "G": str(g),
                              "rank": "1" if s == "S2" else "2"})
    first += [dict(x, extractor="iso-extract") for x in first]
    rng = {(x["setting"], x["d"]): x["range"] for x in s1.direction_range(first)
           if x["extractor"] == "mindtct"}
    assert abs(rng[("S1", 60.0)] - 0.2) < 1e-12 and rng[("S2", 60.0)] == 0.0
    dm = s1.disk_minus_square(first)
    assert all(x["S2_minus_S1"] == 1.0 for x in dm)
