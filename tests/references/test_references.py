"""Tests for `implementation/references/references.py`. Generated minutiae
only."""
import itertools
from typing import NamedTuple

import numpy as np
import pytest

from implementation.alignment import alignment, prefilter
from implementation.common import declarations, rigid, runfiles, stats
from implementation.descriptor.descriptor_backends import format_canonical_text
from implementation.references import references

TOLERANCES = (7.5, 18.0)
FEATURE_TOLERANCE = 1e-9         # a feature after a rotation and a translation
ROTATION_TOLERANCE_DEG = 1e-6
N_PEAKS = 20
N_DRAWS = 50
BACKENDS = ("rust", "numpy")


class _Change(NamedTuple):
    """What a moved copy loses and gains: its first `n_dropped` minutiae,
    and `n_extra` minutiae drawn from `seed`."""
    n_dropped: int
    n_extra: int
    seed: int


def test_identity_gives_zero_dissimilarity_on_the_diagonal():
    minutiae = _draw_minutiae(1)
    out = references.rank_by_jiang_yau((minutiae, minutiae), (0.3, 0.2))
    dissimilarity_of = {(int(i), int(j)): dissimilarity for i, j, dissimilarity in zip(
        out["anchor_a"], out["anchor_b"], out["delta"])}
    assert all(dissimilarity_of[(i, i)] == 0.0 for i in range(len(minutiae.directions)))
    assert (len(out["delta"]) == len(minutiae.directions) ** 2
            and np.all(np.diff(out["delta"]) >= 0))


def _draw_minutiae(seed, n_minutiae=40):
    random_generator = np.random.default_rng(seed)
    return rigid.Minutiae(random_generator.uniform(0, 300, (n_minutiae, 2)),
                          random_generator.uniform(-180, 180, n_minutiae))


def test_features_do_not_change_under_a_rotation_and_a_translation():
    minutiae_a = _draw_minutiae(2)
    minutiae_b = _move_minutiae(minutiae_a, (33.0, 12.5, -40.0))
    features_a, features_b = (references.compute_jiang_yau_features(minutiae_a),
                              references.compute_jiang_yau_features(minutiae_b))
    assert np.allclose(features_a[:, :2], features_b[:, :2], atol=FEATURE_TOLERANCE)
    assert np.allclose(np.abs(rigid.wrap_angle(features_a[:, 2:] - features_b[:, 2:])),
                       0.0, atol=FEATURE_TOLERANCE)


def _move_minutiae(minutiae, transform):
    """`minutiae` under the transform T."""
    return rigid.Minutiae(rigid.apply_transform(transform, minutiae.positions),
                          rigid.wrap_angle(minutiae.directions + transform[0]))


def test_hough_finds_the_identity_and_a_known_transform_within_one_bin():
    minutiae_a = _draw_minutiae(3)
    b_theta, b_t = TOLERANCES[1], TOLERANCES[0]
    peaks = references.find_hough_peaks((minutiae_a, minutiae_a),
                                        references.HoughSetting(b_theta, b_t, 1))
    assert abs(peaks["phi"][0]) < b_theta and np.hypot(peaks["tx"][0], peaks["ty"][0]) < b_t
    transform = (-25.0, 30.0, 18.0)
    minutiae_b = _make_moved_copy(minutiae_a, transform, _Change(8, 10, 4))
    peaks = references.find_hough_peaks((minutiae_a, minutiae_b),
                                        references.HoughSetting(b_theta, b_t, 1))
    assert abs(rigid.wrap_angle(peaks["phi"][0] - transform[0])) < b_theta
    assert abs(peaks["tx"][0] - transform[1]) < b_t and abs(peaks["ty"][0] - transform[2]) < b_t
    search = references.verify_hypotheses(alignment.Problem(minutiae_a, minutiae_b, *TOLERANCES),
                                          (peaks["phi"], peaks["tx"], peaks["ty"]))
    assert search["n"] == len(minutiae_a.directions) - 8
    assert abs(rigid.wrap_angle(search["T"][0] - transform[0])) < ROTATION_TOLERANCE_DEG


def _make_moved_copy(minutiae, transform, change):
    """`minutiae` under the transform T, without its first minutiae, with
    extra minutiae at random places, as `change` says."""
    moved = _move_minutiae(minutiae, transform)
    extra_minutiae = _draw_minutiae(change.seed, change.n_extra)
    return rigid.Minutiae(
        np.vstack([moved.positions[change.n_dropped:], extra_minutiae.positions]),
        np.concatenate([moved.directions[change.n_dropped:], extra_minutiae.directions]))


@pytest.mark.parametrize("seed", [5, 6, 7])
def test_the_rust_kernels_equal_the_numpy_references(monkeypatch, seed):
    monkeypatch.setattr(alignment, "BACKEND", "numpy")
    minutiae_a = _make_rounded_minutiae(seed)
    minutiae_b = _round_minutiae(_make_moved_copy(minutiae_a, (12.0, 5.0, -7.0),
                                                  _Change(6, 9, seed + 10)))   # rounded: ties
    _assert_same_rankings(minutiae_a, minutiae_b)
    _assert_same_peaks_and_verifications(minutiae_a, minutiae_b)


def _make_rounded_minutiae(seed, n_minutiae=40):
    return _round_minutiae(_draw_minutiae(seed, n_minutiae))


def _round_minutiae(minutiae):
    return rigid.Minutiae(np.round(minutiae.positions), np.round(minutiae.directions))


def _assert_same_rankings(minutiae_a, minutiae_b):
    for angle_weight_factor in references.C_GRID:
        rust_output, numpy_output = (references.rank_by_jiang_yau(
            (minutiae_a, minutiae_b), (1 / 3.54, angle_weight_factor / 6.0), backend=backend)
                                     for backend in BACKENDS)
        assert format_canonical_text(rust_output) == format_canonical_text(numpy_output)


def _assert_same_peaks_and_verifications(minutiae_a, minutiae_b):
    for bin_factor in references.M_GRID:
        hough_arguments = (bin_factor * TOLERANCES[1], bin_factor * TOLERANCES[0], N_PEAKS)
        rust_output, numpy_output = (
            references.find_hough_peaks((minutiae_a, minutiae_b),
                                        references.HoughSetting(*hough_arguments),
                                        backend=backend)
            for backend in BACKENDS)
        assert format_canonical_text(rust_output) == format_canonical_text(numpy_output)
        hypotheses = (rust_output["phi"], rust_output["tx"], rust_output["ty"])
        problem = alignment.Problem(minutiae_a, minutiae_b, *TOLERANCES)
        assert format_canonical_text(references.verify_hypotheses(
            problem, hypotheses, backend="rust")) == format_canonical_text(
                references.verify_hypotheses(problem, hypotheses, backend="numpy"))


def test_pair_hypotheses_in_index_order_give_the_list_search():
    minutiae_a = _make_rounded_minutiae(8)
    minutiae_b = _make_moved_copy(minutiae_a, (7.0, -3.0, 11.0), _Change(4, 6, 9))
    n_minutiae_a, n_minutiae_b = len(minutiae_a.directions), len(minutiae_b.directions)
    i, j = (np.repeat(np.arange(n_minutiae_a), n_minutiae_b),
            np.tile(np.arange(n_minutiae_b), n_minutiae_a))
    pick = np.sort(np.random.default_rng(1).choice(n_minutiae_a * n_minutiae_b, 60, replace=False))
    rotations_deg, translations_px = references.cast_votes(minutiae_a, minutiae_b)
    problem = alignment.Problem(minutiae_a, minutiae_b, *TOLERANCES)
    from_hypotheses = references.verify_hypotheses(
        problem, (rotations_deg[pick], translations_px[pick, 0], translations_px[pick, 1]))
    from_pairs = prefilter.search(problem, (i[pick], j[pick]))
    assert format_canonical_text(from_hypotheses) == format_canonical_text(from_pairs)


def test_small_sets_and_bad_bins():
    minutiae = _make_rounded_minutiae(9, n_minutiae=2)
    assert len(references.rank_by_jiang_yau((minutiae, _make_rounded_minutiae(10)),
                                            (1.0, 1.0))["anchor_a"]) == 0
    with pytest.raises(ValueError, match="bin size"):
        references.find_hough_peaks((_make_rounded_minutiae(9), _make_rounded_minutiae(10)),
                                    references.HoughSetting(0.0, 5.0, 3))
    w_d, w_a = references.compute_weights({"sigma_pos_px": 2.0, "sigma_dir_deg": {"mindtct": 5.0}},
                                          "mindtct", 2.0)
    assert w_d == pytest.approx(1 / (2.0 * 2 ** 0.5)) and w_a == pytest.approx(2 / (5 * 2 ** 0.5))


def test_the_choice_rules_of_step_0():
    from implementation.studies.references import references_run as step0
    # 267 + 264 and 266 + 265: the same share, whose float means differ
    cells = [_make_jiang_yau_cell(0.125, 264, 267), _make_jiang_yau_cell(0.25, 265, 266),
             _make_jiang_yau_cell(0.5, 262, 266), _make_jiang_yau_cell(4.0, 1, 2)]
    out = step0.choose_angle_weight_factor(cells)
    assert out["tied"] == [0.125, 0.25] and out["c"] == 0.25 and out["edge"] is None
    cells = [_make_hough_cell(0.25, 1, (7, 7)), _make_hough_cell(1.0, 1, (6, 6)),
             _make_hough_cell(2.0, 1, (8, 6)), _make_hough_cell(1.0, 5, (10, 10))]
    assert (step0.choose_bin_factor(cells)["m"] == 0.25
            and step0.choose_bin_factor(cells)["edge"] == "lowest")
    cells[1] = _make_hough_cell(1.0, 1, (7, 7))
    assert step0.choose_bin_factor(cells)["m"] == 1.0


def _make_jiang_yau_cell(angle_weight_factor, mindtct_hits, iso_extract_hits):
    return {"c": angle_weight_factor,
            "extractors": {"mindtct": {"hits@20": mindtct_hits, "pairs": 269},
                           "iso-extract": {"hits@20": iso_extract_hits, "pairs": 269}}}


def _make_hough_cell(bin_factor, list_length, successes):
    """`successes` is (mindtct, iso-extract)."""
    mindtct_successes, iso_extract_successes = successes
    return {"m": bin_factor, "K": list_length,
            "extractors": {"mindtct": {"successes": mindtct_successes, "pairs": 10},
                           "iso-extract": {"successes": iso_extract_successes, "pairs": 10}}}


def test_step_1_ranking_tables_on_made_up_rows():
    from implementation.studies.references import references_step1 as step1
    fingers = ["1", "2"]
    draws = stats.draw_fingers(stats.RandomStream(1, 1), fingers, n_draws=N_DRAWS)
    jiang_yau_rows, comparator_rows = _make_ranking_rows(step1.COMPARATORS)
    tables, comparisons = step1.build_ranking_tables(jiang_yau_rows, comparator_rows,
                                                     stats.FingerBootstrap(fingers, draws))
    j2 = [comparison for comparison in comparisons if comparison["name"].startswith("J2")]
    assert all(comparison["mean"] == 1.0 for comparison in j2) and len(comparisons) == 6
    table_of = {(table["method"], table["extractor"]): table for table in tables}
    assert table_of[("A3", "mindtct")]["jiang_yau_minus"]["hit@1"]["mean"] == 1.0


def _make_ranking_rows(comparators):
    """The rank rows of four pairs: Jiang-Yau first, the manuscript at 30,
    every other comparator at 2."""
    jiang_yau_rows, comparator_rows = [], {}
    for pair_index, extractor in itertools.product(range(4), ("mindtct", "iso-extract")):
        head = {"pair": pair_index, "finger": str(1 + pair_index % 2), "extractor": extractor,
                "n_a": 10, "n_b": 10, "G": 3}
        jiang_yau_rows.append(dict(head, rank=1))
        for comparator, _, _ in comparators:
            comparator_rows[(comparator, pair_index, extractor)] = dict(
                head, rank=30 if comparator == "manuscript" else 2)
    return jiang_yau_rows, comparator_rows


def test_step_1_time_comparisons_on_made_up_rows():
    from implementation.studies.references import references_step1 as step1
    rows, times = _make_e4_rows()
    cascade_rows = step1.build_cascade_rows(rows, times)
    k_min = {"mindtct": 15, "iso-extract": 11}
    time_comparisons = step1.compare_times(
        step1.TimedRows(cascade_rows, times), k_min, stats.FingerBootstrap(
            ["1", "2"], stats.draw_fingers(stats.RandomStream(1, 1), ["1", "2"], n_draws=N_DRAWS)))
    j4 = [comparison for comparison in time_comparisons if comparison["name"].startswith("J4")]
    h1 = [comparison for comparison in time_comparisons if comparison["name"].startswith("H1")]
    assert all(comparison["mean"] == 10 - 110
               for comparison in j4) and all(comparison["mean"] == 10 - 100 for comparison in h1)
    predictions = step1.map_directions(step1.list_directions({("x", "mindtct"): "below 0"}))
    assert predictions == {("x", "mindtct"): "below 0"}


def _make_e4_rows():
    """E4 rows and times of two pairs; Jiang-Yau accepts, the manuscript
    falls back."""
    rows, times = [], []
    for pair_index, extractor in itertools.product(range(2), ("mindtct", "iso-extract")):
        pair_head = {"pair": pair_index, "finger": str(1 + pair_index), "extractor": extractor}
        rows.append(dict(pair_head, filter="exhaustive", list="all", n=20, success=True,
                         apart_px=0.1))
        times.append(dict(pair_head, filter="exhaustive", list="all", filter_ns=0,
                          verify_ns=100, total_ns=100))
        for filter_name, label, match_count in (("jiang_yau", "20", 20),
                                                ("manuscript", "20", 2), ("hough", "1", 20)):
            rows.append(dict(pair_head, filter=filter_name, list=label, n=match_count,
                             success=True, apart_px=0.1))
            times.append(dict(pair_head, filter=filter_name, list=label, filter_ns=5,
                              verify_ns=5, total_ns=10))
    return rows, times


def test_step_1_reads_the_committed_choice():
    from implementation.studies.references import references_step1 as step1
    declaration, _ = declarations.read_without_approval(".", step1.DECLARATION)
    assert declaration["methods"]["manuscript_setting"] == [160.0, 9.0, 48.0]
    assert declaration["step1"]["hough_K"] == [1, 5, 10, 20]
    assert runfiles.read_e0_k_min({"result": {"k": 3.0, "alpha": 0.001, "grid": {
        "k=3 alpha=0.001": {"k_min": {"mindtct": 15, "iso-extract": 11}}}}}) == {
        "mindtct": 15, "iso-extract": 11}


@pytest.mark.parametrize("backend", BACKENDS)
def test_stored_features_give_the_jiang_yau_ranking(backend):
    minutiae_a = _make_rounded_minutiae(11)
    minutiae_b = _make_moved_copy(minutiae_a, (9.0, 4.0, -6.0), _Change(5, 7, 12))
    features_pair = [references.compute_jiang_yau_features(minutiae, backend=backend)
                     for minutiae in (minutiae_a, minutiae_b)]
    assert format_canonical_text(features_pair[0]) == format_canonical_text(
        references.compute_jiang_yau_features(minutiae_a, backend="numpy"))
    weights = (1 / 3.54, 0.25 / 6.0)
    assert format_canonical_text(references.rank_jiang_yau_features(
        features_pair, weights, backend=backend)) == format_canonical_text(
        references.rank_by_jiang_yau((minutiae_a, minutiae_b), weights, backend=backend))
    small = _make_rounded_minutiae(13, n_minutiae=2)
    assert references.compute_jiang_yau_features(small, backend=backend).shape == (0, 6)
