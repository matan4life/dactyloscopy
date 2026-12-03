"""Tests for the drift study, `implementation/studies/drift/`. Made-up
minutiae and made-up maps only."""
import gzip
import hashlib
import itertools
import math
import tomllib

import numpy as np
import pytest

from implementation.common import rigid, runfiles, stats
from implementation.descriptor import descriptor
from implementation.studies.drift import (drift, drift_checks, drift_collapse, drift_decompose,
                                          drift_extracts, drift_step1, drift_verdicts)

N_MINUTIAE = 30
N_MANY_MINUTIAE = 40
MIN_POSITION_PX = 40
MAX_POSITION_PX = 260
IMAGE_HEIGHT_PX = 304
N_BLOCKS = 38             # rows and columns of 8 px blocks of the image
N_QUALITY_LEVELS = 5
N_EMPTY_ROWS = 4          # block rows of quality 0 at the top
ROTATION_DEG = 10.0
S_D_PX = 3.54
TOLERANCE = 1e-12
SQUARED_DRIFT_TOLERANCE = 1e-18
N_DRAWS = 50
N_FEW_DRAWS = 20
N_A = 25                  # the region of a in the margin examples
MARGIN_TRUE_PAIRS = 12
P_TRUE = 0.98
P_RAND = 0.52
FINGERS = ["1", "2"]
IDENTITY_TRANSFORM = (0.0, 0.0, 0.0)


def test_foreground_centres_weigh_by_quality():
    image, quality = _make_image()
    centroid, weighted_centroid, points, mean_quality = (
        drift.compute_foreground_centres(image, quality))
    assert np.allclose(centroid, points.mean(0))
    weights = quality[quality >= 1].astype(float)
    assert (np.allclose(weighted_centroid, (points * weights[:, None]).sum(0) / weights.sum())
            and mean_quality == weights.mean())


def test_the_terms_of_a_moved_copy():
    minutiae_a = _make_minutiae(1)
    transform = (ROTATION_DEG, 15.0, -8.0)
    minutiae_b = rigid.Minutiae(rigid.apply_transform(transform, minutiae_a.positions),
                                rigid.wrap_angle(minutiae_a.directions + transform[0]))
    image, quality = _make_image()
    foreground = drift.compute_foreground_centres(image, quality)
    out = drift.compute_terms(drift.TermImage(minutiae_a, image, foreground),
                              drift.TermImage(minutiae_b, image, foreground), transform)
    assert out["D2"] < SQUARED_DRIFT_TOLERANCE
    assert np.isclose(out["sampling"],
                      2 * np.trace(np.cov(minutiae_a.positions.T)) / len(minutiae_a.directions))
    assert np.isclose(out["pred"], out["G2"] + out["sampling"])
    assert out["n_a_minus_n_b"] == 0 and np.isclose(out["rotation_deg"], ROTATION_DEG)


def test_one_comparison_of_a_copy_with_and_without_a_shift():
    minutiae = _make_minutiae(2, n_minutiae=N_MANY_MINUTIAE)
    compared_pair = drift.ComparedPair(minutiae, minutiae, _list_identity_pairs(minutiae))
    setting = drift.SETTINGS[0]
    resolved_setting = drift.resolve_setting(setting, S_D_PX)
    row, centre_a = drift.compare_one(compared_pair, resolved_setting, None)
    assert row["rank"] == 1 and row["G"] == row["n_a"] == row["true_a"]
    assert row["ptrue_inside"] == row["ptrue_total"] == row["G"] * (row["G"] - 1)
    far, _ = drift.compare_one(compared_pair, resolved_setting,
                               np.asarray(centre_a) + np.array([80.0, 0.0]))
    assert far["G"] < row["G"] and far["true_a"] == row["true_a"]
    assert (drift.compute_window(drift.SETTINGS[3], 2.0) == 0.7
            and drift.compute_window(setting, 2.0) == 9.0)


def test_p_true_counts_without_true_pairs():
    minutiae = _make_minutiae(3)
    setting = drift.SETTINGS[0]
    description = descriptor.describe(minutiae, setting.region, setting.angle,
                                      setting.square_side_px)
    described_pair = drift.DescribedPair(description, description, [],
                                         drift.compute_window(setting, S_D_PX),
                                         setting.angle_tolerance_deg)
    assert drift.count_true_neighbour_pairs(described_pair) == (0, 0)


def test_the_extracts_by_direction_and_by_natural_bin():
    rows, terms = _make_extract_rows()
    out = drift_extracts.extract_by_direction(rows, _make_bootstrap(N_DRAWS))
    cell = {(by_direction_cell["extractor"], by_direction_cell["d"],
             by_direction_cell["directions"]): by_direction_cell for by_direction_cell in out}
    assert cell[("mindtct", 40.0, "axes")]["G_over_true_a"]["mean"] == 0.8
    assert cell[("mindtct", 40.0, "diagonals")]["G_over_true_a"]["mean"] == 0.6
    assert abs(cell[("mindtct", 40.0, "all eight")]["G_over_true_a"]["mean"] - 0.7) < TOLERANCE
    natural_bins = drift_extracts.extract_natural_bins(rows, terms)[0]["bins"]
    first = [bin_cell for bin_cell in natural_bins if bin_cell["pairs"]][0]
    assert first["true_a_mean"] == 10.0 and first["overlap_share_mean"] == 0.5


def test_the_margin():
    random_match_probability = drift_decompose.compute_random_match_probability(P_RAND)
    assert abs(random_match_probability - (1 - math.exp(-P_RAND))) < 1e-15
    margin_value = drift_collapse.compute_margin(
        _make_margin_parameters(MARGIN_TRUE_PAIRS, P_TRUE, P_RAND))
    assert abs(margin_value - (MARGIN_TRUE_PAIRS - 1) * (P_TRUE - random_match_probability)
               / math.sqrt((N_A - 1) * random_match_probability
                           * (1 - random_match_probability))) < TOLERANCE
    assert (drift_collapse.compute_margin(_make_margin_parameters(0, None, 0.5)) is None
            and drift_collapse.compute_margin(_make_margin_parameters(1, None, 0.5)) == 0.0)
    assert drift_collapse.compute_margin(_make_margin_parameters(5, 0.9, 0.0)) == math.inf
    assert (drift_collapse.compute_normal_quantile(1) is None
            and abs(drift_collapse.compute_normal_quantile(2) - 0.0) < TOLERANCE)


def test_the_collapse_bins():
    rows = [{"M": margin_value, "hit1": is_hit} for margin_value, is_hit in (
        [(0.25, False)] * 40 + [(0.75, False)] * 30 + [(0.75, True)] * 10 + [(1.25, True)] * 40)]
    bins = drift_collapse.compute_bins(rows, "M", drift_collapse.MARGIN_EDGES)
    got = {bin_cell["centre"]: bin_cell["hit1"] for bin_cell in bins if bin_cell["comparisons"]}
    assert got == {0.25: 0.0, 0.75: 0.25, 1.25: 1.0}
    # 0.25 at 0.75 and 1.0 at 1.25: 0.5 is reached a third of the way
    assert abs(drift_collapse.find_half_point(bins) - (0.75 + 0.5 / 3)) < TOLERANCE


def test_the_decomposition_distributions():
    binomial = drift_decompose.compute_binomial_pmf(10, 0.3)
    assert (abs(binomial.sum() - 1.0) < TOLERANCE
            and abs((np.arange(11) * binomial).sum() - 3.0) < TOLERANCE)
    assert np.allclose(drift_decompose.cap(np.array([0.1, 0.2, 0.3, 0.4]), 1), [0.1, 0.9])
    pmf, cdf = drift_decompose.compute_max_distribution(np.array([0.5, 0.5]), 2)
    assert np.allclose(pmf, [0.25, 0.75]) and cdf[-1] == 1.0
    assert drift_decompose.compute_p_lo_and_p_hi(np.array([0.0, 1.0]),
                                                 np.array([1.0])) == (1.0, 1.0)
    assert drift_decompose.compute_p_lo_and_p_hi(np.array([1.0]), np.array([1.0])) == (0.0, 1.0)


def test_the_decomposition_of_one_comparison():
    comparison = {"pair": "0", "finger": "1", "extractor": "mindtct", "setting": "S1",
                  "natural": "False", "d": "0.0", "psi": "0.0", "n_a": "5", "n_b": "5", "G": "3",
                  "rank": "1", "R_true": "0.5", "R_wrong": "0.0", "ptrue_inside": "6",
                  "ptrue_total": "6", "prand_mean": "0.0"}
    out = drift_decompose.build_decomposition_row(comparison)
    assert out["mt_obs"] == 2 and out["mw_obs"] == 0 and out["mt_mean"] == 2.0
    assert out["mw_mean"] == 0.0 and out["P_lo"] == out["P_hi"] == 1.0 and out["hit1"]
    comparison.update(G="0", R_true="")
    out = drift_decompose.build_decomposition_row(comparison)
    assert out["P_lo"] is None and out["mt_mean"] is None and out["mw_mean"] == 0.0


def test_the_extended_recording_of_one_comparison():
    minutiae = _make_minutiae(5, n_minutiae=N_MANY_MINUTIAE)
    ground_truth_pairs = _list_identity_pairs(minutiae)
    resolved_setting = drift.resolve_setting(drift.SETTINGS[2], S_D_PX)
    row, _ = drift.compare_one(
        drift.ComparedPair(minutiae, minutiae, ground_truth_pairs, IDENTITY_TRANSFORM),
        resolved_setting, None)
    assert set(drift.EXTENDED_FIELDS) <= set(row)
    assert abs(row["share_true_mean"] - row["ptrue_inside"] / row["ptrue_total"]) < TOLERANCE
    assert row["eps_wrong_px"] > 0 and 0.0 <= row["eps_wrong_pct"] <= 1.0
    assert row["m_wrong_mean"] >= 0 and row["m_wrong_var"] >= 0
    old, _ = drift.compare_one(drift.ComparedPair(minutiae, minutiae, ground_truth_pairs),
                               resolved_setting, None)
    assert {field: old[field] for field in drift.CONTROL_FIELDS if field in old} == {
        field: row[field] for field in drift.CONTROL_FIELDS if field in old}
    rows = [dict(row, pair=0, finger="1", extractor="mindtct", setting="S3", natural=True,
                 d=None, psi=None, drift_px=0.0)]
    assert len(runfiles.compute_csv_sha256(drift.CONTROL_FIELDS, rows)) == 64


def test_the_step_1b_measures():
    pmf, cdf = np.array([0.25, 0.5, 0.25]), np.array([0.25, 0.75, 1.0])
    assert (drift_step1.compute_mid_probability_integral_transform(pmf, cdf, 0) == 0.125
            and drift_step1.compute_mid_probability_integral_transform(pmf, cdf, 1) == 0.5)
    comparison = {"G": "4", "share_true_mean": "0.5", "share_true_var": "0.25",
                  "m_wrong_mean": "2.0", "prand_mean": str(-np.log(0.5)), "n_a": "5"}
    assert abs(drift_step1.compute_overdispersion(comparison) - 0.25 / (0.25 / 3)) < TOLERANCE
    assert abs(drift_step1.compute_shortfall(comparison) - (1 - 2.0 / (4 * 0.5))) < TOLERANCE
    comparison.update(G="2")
    assert drift_step1.compute_overdispersion(comparison) is None


def test_the_step_1c_measures():
    first = _make_first_rows()
    ranges = {(cell["setting"], cell["d"]): cell["range"]
              for cell in drift_step1.compute_direction_range(first)
              if cell["extractor"] == "mindtct"}
    assert abs(ranges[("S1", 60.0)] - 0.2) < TOLERANCE and ranges[("S2", 60.0)] == 0.0
    differences = drift_step1.compute_disk_minus_square(first)
    assert all(cell["S2_minus_S1"] == 1.0 for cell in differences)


def test_the_step_1d_record():
    row, plain = _compare_recording_true_pairs()
    true_anchor_a, true_anchor_b, shares, abs_delta_deg = row["_tp"]
    assert (len(true_anchor_a) == len(true_anchor_b) == len(shares) == len(abs_delta_deg)
            == row["G"])
    assert np.all(abs_delta_deg == 0.0) and abs(shares.mean() - row["share_true_mean"]) < TOLERANCE
    assert "_tp" not in plain


def test_the_step_1d_file(tmp_path):
    row, _ = _compare_recording_true_pairs()
    head = {"pair": 0, "extractor": "mindtct", "setting": "S5", "natural": True, "d": None,
            "psi": None}
    path = str(tmp_path / "tp.csv.gz")
    sha256 = drift.write_true_pairs(path, [(head, row["_tp"])])
    with gzip.open(path, "rb") as gzip_file:
        raw = gzip_file.read()
    assert hashlib.sha256(raw).hexdigest() == sha256
    lines = raw.decode("utf-8").splitlines()
    assert lines[0] == ",".join(drift.TRUE_PAIR_FIELDS) and len(lines) == 1 + row["G"]
    assert lines[1].startswith("0,mindtct,S5,True,,,")


def test_part_2_on_db1_a_needs_the_signed_declaration():
    with pytest.raises(ValueError, match="only before the signed declaration"):
        drift.run_controlled(".", "/nowhere", subset_id="fvc2002/DB1_A")


def test_the_overlap_formulas():
    assert [round(drift_checks.compute_kappa_square_mean(d_px), 3)
            for d_px in (20, 40, 80)] == [0.853, 0.714, 0.459]
    assert round(drift_checks.compute_kappa_disk(80.0),
                 3) == 0.455 and drift_checks.compute_kappa_disk(0.0) == 1.0
    assert drift_checks.compute_kappa_square(40.0, 0.0) == 0.75


def test_the_checks():
    rows = _make_check_rows()
    p14_cell = [cell for cell in drift_checks.compute_p14(rows)
                if cell["extractor"] == "mindtct" and cell["d"] == 80.0][0]
    assert p14_cell["S5_highest"] and p14_cell["S1_S2_lowest"]
    p12_cell = [cell for cell in drift_checks.compute_p12(rows)
                if cell["setting"] == "S1" and cell["extractor"] == "mindtct"][0]
    assert p12_cell["spearman_drift_m_a"] < 0 and p12_cell["bins"][0]["pairs"] == 2


def test_the_declaration_of_part_2_parses_and_guards_the_run():
    with open(drift.DECLARATION_7B, "rb") as toml_file:
        declaration = tomllib.load(toml_file)
    predictions = declaration["predictions"]
    assert [prediction for prediction in predictions if prediction.startswith("P")
            and predictions[prediction]["status"] == "withdrawn"] == ["P3", "P9", "P10"]
    assert sum(1 for prediction in predictions if prediction.startswith("P")
               and predictions[prediction]["status"] == "active") == 15
    if declaration["declaration"]["status"] != "approved":
        with pytest.raises(ValueError, match="not 'approved'"):
            drift.run_part2(".", "/nowhere", drift.CONTROLLED)


def test_the_model_of_the_verdicts():
    comparison = {"pair": "0", "finger": "1", "extractor": "mindtct", "setting": "S1",
                  "natural": "False", "d": "0.0", "psi": "0.0", "n_a": "12", "n_b": "11", "G": "6",
                  "rank": "1", "R_true": "0.5", "R_wrong": "0.3", "ptrue_inside": "20",
                  "ptrue_total": "30", "prand_mean": "0.4"}
    decomposition = drift_decompose.build_decomposition_row(comparison)
    parameters = drift_decompose.ModelParameters(6, 12, 11, 20 / 30, 1 - math.exp(-0.4))
    assert (drift_decompose.compute_model_p_lo_and_p_hi(parameters)
            == (decomposition["P_lo"], decomposition["P_hi"]))
    assert drift_decompose.compute_model_p_lo_and_p_hi(
        parameters._replace(n_true_pairs=0, p_true=None)) == (None, None)


def test_the_bins_of_the_verdicts():
    edges = np.array([-np.inf, 0.0, 1.0, np.inf])
    bin_indices = drift_verdicts._find_bins(np.array([-5.0, 0.5, 1.0, np.inf, np.nan]), edges)
    assert list(bin_indices) == [0, 1, 2, 2, -1]


def test_p18_of_the_verdicts():
    true_pair_rows = [{"extractor": extractor, "setting": setting,
                       "abs_delta_deg": str(abs_delta_deg), "share": str(share)} for extractor in (
                           "mindtct", "iso-extract") for setting, sign in (("S1", 0), ("S5", -1))
                      for abs_delta_deg, share in ((1.0, 0.9), (2.0, 0.8 if sign else 0.95),
                                                   (3.0, 0.5), (4.0, 0.7))]
    out = drift_verdicts.judge_p18(true_pair_rows)
    assert out["cells"][0]["rho"]["S5"]["spearman"] < 0 and out["held"]


def test_the_per_pair_interval_of_the_verdicts():
    values = np.array([1.0, 3.0, 5.0, np.nan])
    interval = drift_verdicts.compute_per_pair_interval(
        drift_verdicts.Sample(values, np.array([0, 0, 1, 1]), np.array([0, 0, 1, 1])),
        _make_bootstrap(N_FEW_DRAWS))
    assert interval["mean"] == 3.5 and interval["n"] == 2


def _make_image():
    random_generator = np.random.default_rng(0)
    quality = random_generator.integers(0, N_QUALITY_LEVELS, (N_BLOCKS, N_BLOCKS))
    quality[:N_EMPTY_ROWS] = 0
    return {"height": IMAGE_HEIGHT_PX, "fg": quality >= 1}, quality


def _make_extract_rows():
    """Made-up recorded comparisons and terms of S1: four pairs, 8 true
    pairs of 10 along the axes and 6 along the diagonals."""
    rows, terms = [], []
    for pair_index, extractor in itertools.product(range(4), ("mindtct", "iso-extract")):
        terms.append({"pair": str(pair_index), "extractor": extractor,
                      "overlap_share": str(0.5 + 0.1 * pair_index)})
        head = {"pair": str(pair_index), "finger": str(1 + pair_index % 2),
                "extractor": extractor, "setting": "S1", "true_a": "10", "rank": "1"}
        rows.append(
            dict(head, natural="True", d="", psi="", G="9", drift_px=str(20.0 * pair_index)))
        rows.extend(dict(head, natural="False", d=str(d_px), psi=str(psi_deg),
                         G=str(8 if psi_deg % 90 == 0 else 6), drift_px=str(d_px))
                    for d_px, psi_deg in itertools.product(drift_extracts.D_PX, drift.PSI_DEG))
    return rows, terms


def _make_bootstrap(n_draws):
    return stats.FingerBootstrap(
        FINGERS, stats.draw_fingers(stats.RandomStream(1, 1), FINGERS, n_draws=n_draws))


def _make_margin_parameters(n_true_pairs, p_true, p_rand):
    return drift_decompose.ModelParameters(
        n_true_pairs, N_A, N_A, p_true, drift_decompose.compute_random_match_probability(p_rand))


def _make_first_rows():
    """Made-up controlled comparisons of S1 and S2: S1 finds 8 of 10 true
    pairs along the axes and 6 along the diagonals, S2 7 everywhere; S2
    ranks first."""
    first = [{"setting": setting, "extractor": "mindtct", "natural": "False", "d": str(d_px),
              "psi": str(psi_deg), "true_a": "10", "G": str(n_true_pairs),
              "rank": "1" if setting == "S2" else "2"}
             for psi_deg in drift.PSI_DEG
             for setting, n_true_pairs in (("S1", 6 if psi_deg % 90 else 8), ("S2", 7))
             for d_px in drift.D_PX]
    return first + [dict(row, extractor="iso-extract") for row in first]


def _compare_recording_true_pairs():
    """A comparison of S5 of a copy with itself, with the columns of Step 1d,
    and the same comparison without them."""
    minutiae = _make_minutiae(6, n_minutiae=N_MANY_MINUTIAE)
    compared_pair = drift.ComparedPair(minutiae, minutiae, _list_identity_pairs(minutiae),
                                       IDENTITY_TRANSFORM)
    resolved_setting = drift.resolve_setting(drift.SETTINGS[4], S_D_PX)
    row, _ = drift.compare_one_recording_true_pairs(compared_pair, resolved_setting, None)
    plain, _ = drift.compare_one(compared_pair, resolved_setting, None)
    return row, plain


def _make_minutiae(seed, n_minutiae=N_MINUTIAE):
    random_generator = np.random.default_rng(seed)
    return rigid.Minutiae(
        random_generator.uniform(MIN_POSITION_PX, MAX_POSITION_PX, (n_minutiae, 2)),
        random_generator.uniform(0, 360, n_minutiae))


def _list_identity_pairs(minutiae):
    return [(i, i) for i in range(len(minutiae.directions))]


def _make_check_rows():
    """Made-up comparisons of four pairs: S5 ranks first at d = 60 and 80,
    S1 and S2 the lowest; on the natural drift, the true pairs of a's region
    fall as the drift grows."""
    rows = []
    for index, (setting, rank) in itertools.product(range(4), (
            ("S1", "3"), ("S2", "2"), ("S3", "1"), ("S4", "1"), ("S5", "1"))):
        rows.extend({"setting": setting, "extractor": "mindtct", "natural": "False",
                     "d": str(d_px), "rank": "1" if (setting == "S5" or index == 0) else rank}
                    for d_px in drift_checks.P14_D_PX)
        rows.append({"setting": setting, "extractor": "mindtct", "natural": "True", "d": "",
                     "drift_px": str(55.0 + 10 * index), "true_a": str(12 - 2 * index),
                     "G": str(6 - index), "rank": "1"})
    return rows + [dict(row, extractor="iso-extract") for row in rows]
