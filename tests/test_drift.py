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
