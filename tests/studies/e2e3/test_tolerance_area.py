"""Tests for `implementation/studies/e2e3/tolerance_area.py`. Made-up minutiae and
made-up numbers only."""

from implementation.studies.e2e3 import tolerance_area


def test_the_table_takes_the_best_sigma1_of_each_sigma2():
    cells = [{"sigma1_px": sigma1_px, "sigma2_deg": sigma2_deg, "product": sigma1_px * sigma2_deg,
              "hit20_mean": hit20_mean, "se": 0.01, "hit20": {}}
             for sigma1_px, sigma2_deg, hit20_mean in (
                 (1.0, 12.0, 0.5), (2.0, 12.0, 0.7), (1.0, 48.0, 0.8), (2.0, 48.0, 0.6),
                 (1.0, 180.0, 0.4), (2.0, 180.0, 0.4))]
    grid_table = tolerance_area.build_grid_table(cells)
    assert [(row["sigma2_deg"], row["best_sigma1_px"]) for row in grid_table["by_sigma2"]] == [
        (12.0, 2.0), (48.0, 1.0), (180.0, 1.0)]
    assert grid_table["best"]["product"] == 48.0
    assert grid_table["best_products_below_180"]["ratio"] == 2.0
    assert [plateau_cell[:2] for plateau_cell in grid_table["plateau"]] == [[1.0, 48.0]]
