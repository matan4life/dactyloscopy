"""Tests for `implementation/studies/e2e3/tolerance_area.py`. Made-up minutiae and
made-up numbers only."""
import numpy as np

from implementation.common import rigid
from implementation.descriptor import descriptor
from implementation.studies.e2e3 import tolerance_area


def test_a_copy_keeps_its_partner_and_tiny_windows_keep_nothing_else():
    rng = np.random.default_rng(4)
    a = rigid.Minutiae(np.round(rng.uniform(0, 300, (30, 2))), np.round(rng.uniform(0, 360, 30)))
    da = descriptor.describe(a, "square", "from_x_axis", float("inf"))
    C = tolerance_area.candidate_counts(da, da, 1e-6, 1e-6)
    # the identity: each neighbour k of i finds exactly its own copy
    assert np.allclose(np.diag(C), 1.0)
    wide = tolerance_area.candidate_counts(da, da, 1e6, 180.0)
    assert np.allclose(wide, 29.0)   # every other minutia of b


def test_the_table_takes_the_best_sigma1_of_each_sigma2():
    cs = [{"sigma1_px": s1, "sigma2_deg": s2, "product": s1 * s2, "hit20_mean": h, "se": 0.01,
           "hit20": {}}
          for s1, s2, h in ((1.0, 12.0, 0.5), (2.0, 12.0, 0.7), (1.0, 48.0, 0.8),
                            (2.0, 48.0, 0.6), (1.0, 180.0, 0.4), (2.0, 180.0, 0.4))]
    t = tolerance_area.table(cs)
    assert [(r["sigma2_deg"], r["best_sigma1_px"]) for r in t["by_sigma2"]] == [
        (12.0, 2.0), (48.0, 1.0), (180.0, 1.0)]
    assert t["best"]["product"] == 48.0
    assert t["best_products_below_180"]["ratio"] == 2.0
    assert [p[:2] for p in t["plateau"]] == [[1.0, 48.0]]
