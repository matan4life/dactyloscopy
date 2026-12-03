"""Tests for the true-pair rule of E0 version 4, `ground_truth.find_true_matches`,
on made-up minutiae."""
import numpy as np

from implementation.common import corpus, rigid
from implementation.extraction import templates
from implementation.studies.ground_truth import ground_truth
from tests.synthetic import Capture, MasterShape, make_impression_minutiae, make_master_minutiae

SEED = 31
N_MASTER_MINUTIAE = 50
TAU_PX = 8.0
DIRECTION_TOLERANCE_DEG = 20.0
WIDE_DIRECTION_TOLERANCE_DEG = 360.0
FAKE_COUNT_MODULUS = 7       # the made-up impostor counts are (finger a + finger b) mod this
N_FINGERS = 12               # more than gt_diagnose.SUBSAMPLE_FINGERS


def test_the_direction_check_and_the_exemption_without_a_type():
    positions = np.array([[0.0, 0.0], [30.0, 0.0], [60.0, 0.0]])
    minutiae_a = rigid.Minutiae(positions, np.array([0.0, 0.0, 0.0]))
    minutiae_b = rigid.Minutiae(positions + [1.0, 0.0], np.array([5.0, 180.0, 180.0]))
    rule = ground_truth.TruePairRule((0.0, 0.0, 0.0), TAU_PX, DIRECTION_TOLERANCE_DEG)
    typed_kinds = ["ending", "ending", "ending"]
    matches = ground_truth.find_true_matches(
        rule, ground_truth.TypedMinutiae(minutiae_a, typed_kinds),
        ground_truth.TypedMinutiae(minutiae_b, typed_kinds))
    assert matches.tolist() == [[0, 0]]
    # the third minutia of b has no type: position only
    matches = ground_truth.find_true_matches(
        rule, ground_truth.TypedMinutiae(minutiae_a, typed_kinds),
        ground_truth.TypedMinutiae(minutiae_b, ["ending", "ending", "type 0"]))
    assert matches.tolist() == [[0, 0], [2, 2]]


def test_a_wide_direction_tolerance_gives_the_position_rule():
    random_generator = np.random.default_rng(SEED)
    master = make_master_minutiae(random_generator, MasterShape(n_minutiae=N_MASTER_MINUTIAE))
    minutiae_a, _ = make_impression_minutiae(random_generator, master, Capture((0.0, 0.0, 0.0)))
    minutiae_b, _ = make_impression_minutiae(random_generator, master, Capture((10.0, 5.0, -5.0)))
    transform = (10.0, 5.0, -5.0)
    matches = ground_truth.find_true_matches(
        ground_truth.TruePairRule(transform, TAU_PX, WIDE_DIRECTION_TOLERANCE_DEG),
        ground_truth.TypedMinutiae(minutiae_a, ["ending"] * len(minutiae_a.positions)),
        ground_truth.TypedMinutiae(minutiae_b, ["bifurcation"] * len(minutiae_b.positions)))
    assert (matches.tolist()
            == rigid.match_by_position(transform, (minutiae_a, minutiae_b), TAU_PX).tolist())


def test_the_period_bins():
    from implementation.studies.ground_truth import gt_diagnose
    bins = gt_diagnose.count_period_bins([0.5, 0.75, 1.0, 1.25, 1.8, 2.25, 3.0])
    assert bins == {"below 0.75": 1, "0.75 to 1.25": 2, "1.25 to 1.75": 1,
                    "1.75 to 2.25": 1, "above 2.25": 2}


def _build_pair_record(pair, provenance, status="map"):
    """A pair record whose pair and impressions are stable."""
    return {"a": pair[0], "b": pair[1], "provenance": provenance, "stable_pair": True,
            "stable_impressions": True, "edge_status": status, "main_set": bool(provenance)}


def _mark_unstable(pair_record, fields):
    """The pair record with the stability fields `fields` False, and its main set again."""
    pair_record.update({field: False for field in fields})
    pair_record["main_set"] = (bool(pair_record["provenance"]) and pair_record["stable_pair"]
                               and pair_record["stable_impressions"])
    return pair_record


def test_the_selection_shows_every_pair_that_leaves():
    from implementation.studies.ground_truth import gt_diagnose
    selected = gt_diagnose.summarise_selection(_build_selection_run())
    assert selected["without_a_ground_truth"] == {"count": 2, "by_edge_status": {
        "weak": 1, "disputed": 1}}
    assert selected["excluded"] == {"the pair is unstable": 1, "an impression is unstable": 1,
                                    "both": 1}
    assert selected["with_a_ground_truth"] == 4 and selected["main_set"] == 1
    assert selected["unstable_pairs"]["count"] == 3
    assert selected["unstable_pairs"]["with_a_ground_truth_in_the_main_run"] == 2
    lost = [unstable_pair for unstable_pair in selected["unstable_pairs"]["rows"]
            if not unstable_pair["ground_truth_in_the_main_run"]]
    assert lost[0]["runs_with_a_ground_truth"] == 2


def _build_selection_run():
    """Six pairs that leave the main set for each reason, in three runs."""
    pair_records = [
        _build_pair_record(("1_1", "1_2"), "direct"),
        _mark_unstable(_build_pair_record(("1_1", "1_3"), "map-only"), ["stable_pair"]),
        _mark_unstable(_build_pair_record(("1_2", "1_3"), "direct"), ["stable_impressions"]),
        _mark_unstable(_build_pair_record(("1_1", "1_4"), "direct"),
                       ["stable_pair", "stable_impressions"]),
        _build_pair_record(("1_2", "1_4"), None, status="weak"),
        _mark_unstable(_build_pair_record(("1_3", "1_4"), None, status="disputed"),
                       ["stable_pair"])]
    grid_pairs = {"run %d" % run_number: [{"provenance": pair_record["provenance"] or (
        run_number and "direct")} for pair_record in pair_records] for run_number in range(3)}
    result = {"duplicates_excluded": [], "stability": {"unstable_pairs": [{
        "a": pair_record["a"], "b": pair_record["b"],
        "largest_px": 9.0} for pair_record in pair_records if not pair_record["stable_pair"]]}}
    return {"record": {"result": result}, "pairs": pair_records, "grid_pairs": grid_pairs}


def _count_all(images, pairs, tolerances):
    """Made-up impostor counts: (finger a + finger b) mod FAKE_COUNT_MODULUS."""
    return {(pair_index, extractor): {
        "n": (int(corpus.parse_finger(name_a))
              + int(corpus.parse_finger(name_b))) % FAKE_COUNT_MODULUS}
            for pair_index, (name_a, name_b) in enumerate(pairs)
            for extractor in templates.EXTRACTORS}


def test_k_min_on_subsets_of_fingers(monkeypatch):
    from implementation.studies.ground_truth import gt_diagnose
    names = ["%d_%d.tif" % (finger_number, impression_number)
             for finger_number in range(1, N_FINGERS + 1)
             for impression_number in (1, 2)]
    images = {name: None for name in names}
    monkeypatch.setattr(ground_truth, "count_all", _count_all)
    result = {"tolerance": {extractor: {"position_px": 7.5, "direction_deg": 15.0}
                            for extractor in templates.EXTRACTORS},
              "alpha": 0.01, "k": 3.0, "grid": {"k=3 alpha=0.01": {"k_min": {}}}}
    loaded_run = {"record": {"result": result}}
    spread = gt_diagnose.measure_k_min_spread(images, loaded_run, {"random": {"seed": 5}})
    assert spread["of"] == 12 and spread["fingers"] == 10
    assert spread["impostor_pairs_per_draw"] == [45 * 4]
    for extractor in templates.EXTRACTORS:
        assert sum(spread["k_min_by_draw"][extractor].values()) == gt_diagnose.SUBSAMPLE_DRAWS
    small_images = {name: None for name in names if int(corpus.parse_finger(name)) <= 10}
    assert gt_diagnose.measure_k_min_spread(small_images, loaded_run,
                                            {"random": {"seed": 5}}) is None
