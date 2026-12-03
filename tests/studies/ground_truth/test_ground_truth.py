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
from implementation.studies.ground_truth import ground_truth
from tests.synthetic import Capture, MasterShape, make_impression_minutiae, make_master_minutiae

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
CROP_PX = 300
PROBE = np.array([[x, y] for x in (50.0, 150.0, 250.0) for y in (50.0, 150.0, 250.0)])
SEED = 11
N_MASTER_MINUTIAE = 60
MASTER_PX = 400
MASTER_CENTRE_PX = 200.0     # lands near the centre of the crop
CROP_CENTRE_PX = 150.0
POSE_ROTATION_DEG = 30       # a pose turns by at most this
POSE_SHIFT_PX = 30           # and moves the centre by at most this on each axis
RECOVERED_MAX_PX = 2.0       # the median displacement of a recovered transform
N_IMPRESSIONS = 8
LIMIT_PX = 5.0               # the stability limit of the made-up runs


@pytest.fixture(scope="module")
def world():
    random_generator = np.random.default_rng(SEED)
    images, poses, master_index = {}, {}, {}
    for finger_number in (1, 2):
        master = make_master_minutiae(random_generator,
                                      MasterShape(n_minutiae=N_MASTER_MINUTIAE, size_px=MASTER_PX))
        for impression_number in range(1, N_IMPRESSIONS + 1):
            name = "%d_%d.tif" % (finger_number, impression_number)
            poses[name] = _draw_pose(random_generator)
            images[name], master_indices = _make_impression(random_generator, master, poses[name])
            master_index.update({(name, extractor): (finger_number, master_indices[extractor])
                                 for extractor in templates.EXTRACTORS})
    names = sorted(images)
    pairs, impostors = _list_genuine_pairs(names), ground_truth.list_impostor_pairs(names)
    declaration = declarations.read_without_approval(REPO_ROOT, ground_truth.DECLARATION)[0]
    result, pair_records, true_pair_lists = ground_truth.build(
        ground_truth.Subset(images, pairs, impostors), declaration, declaration["random"]["seed"])
    return {"images": images, "poses": poses, "index": master_index,
            "pairs": pairs, "impostors": impostors, "decl": declaration,
            "result": result, "records": pair_records, "lists": true_pair_lists}


def _list_genuine_pairs(names):
    """Every pair of images of one finger, in name order."""
    return [(name_a, name_b) for index, name_a in enumerate(names) for name_b in names[index + 1:]
            if corpus.parse_finger(name_a) == corpus.parse_finger(name_b)]


def _draw_pose(random_generator):
    """A pose that keeps the master centre near the centre of the crop."""
    rotation_deg = float(random_generator.uniform(-POSE_ROTATION_DEG, POSE_ROTATION_DEG))
    translation_px = (np.array([CROP_CENTRE_PX, CROP_CENTRE_PX])
                      + random_generator.uniform(-POSE_SHIFT_PX, POSE_SHIFT_PX, 2)
                      - rigid.build_rotation_matrix(rotation_deg)
                      @ np.array([MASTER_CENTRE_PX, MASTER_CENTRE_PX]))
    return (rotation_deg, float(translation_px[0]), float(translation_px[1]))


def _make_impression(random_generator, master, pose):
    """The image of one impression, with one draw of its minutiae for each
    extractor, and the master index of each minutia of each draw."""
    image = {"height": CROP_PX, "fg": np.ones((-(-CROP_PX // templates.BLOCK_PX),) * 2, bool)}
    master_indices = {}
    for extractor in templates.EXTRACTORS:
        minutiae, master_indices[extractor] = make_impression_minutiae(
            random_generator, master, Capture(pose, crop_px=CROP_PX))
        image[extractor] = {"all": minutiae, "align": minutiae}
    return image, master_indices


def compute_true_transform(world, name_a, name_b):
    return rigid.compose_transforms(world["poses"][name_b],
                                    rigid.invert_transform(world["poses"][name_a]))


def test_the_widths_are_measured(world):
    result = world["result"]
    widths = result["measuring_pass"]["widths"]
    # each impression moves a point by N(0, 1) px per axis and a direction by
    # N(0, 4) deg, so a residual has sigma sqrt(2) px and 4 sqrt(2) deg
    assert widths["position_sigma_px"] == pytest.approx(np.sqrt(2), rel=0.1)
    for extractor in templates.EXTRACTORS:
        assert (widths["direction"][extractor]["sigma_deg"]
                == pytest.approx(4 * np.sqrt(2), rel=0.15))
        assert (result["tolerance"][extractor]["position_px"]
                == pytest.approx(3 * widths["position_sigma_px"]))
        assert result["tolerance"][extractor]["direction_deg"] == pytest.approx(
            3 * widths["direction"][extractor]["sigma_deg"])


def test_the_grid_runs(world):
    result = world["result"]
    assert result["k"] == 3.0 and result["alpha"] == 0.001
    assert len(result["grid"]) == 9 and "k=3 alpha=0.001" in result["grid"]
    stability, evaluation = result["stability"], result["evaluation"]
    assert stability["limit_px"] == result["tolerance"]["mindtct"]["position_px"]
    assert stability["stable_pairs"] > 40 and stability["stable_impressions"] > 12
    assert evaluation["main_set"] == sum(evaluation["tercile_sizes"]) > 40
    assert evaluation["main_set"] == sum(pair_record["main_set"]
                                         for pair_record in world["records"])
    assert all(pair_record["tercile"] in (1, 2, 3) for pair_record in world["records"]
               if pair_record["main_set"])
    for extractor in templates.EXTRACTORS:
        report = result["residuals_report"][extractor]
        assert report["within_tolerance"] + report["beyond_tolerance"] == report["pairs"]


def test_the_stability_classifies_pairs_and_impressions():
    images, runs = _build_stability_runs()
    pairs, impressions = ground_truth.measure_stability(images, ground_truth.Grid(runs, "main"),
                                                        LIMIT_PX)
    assert [pairs[pair_index]["stable"] for pair_index in range(3)] == [False, True, True]
    assert pairs[0]["largest_px"] == 9.0 and pairs[0]["runs"] == ["main", "r2"]
    # x_1 moves by 9 px on the map in r1: both its pairs move
    assert (impressions["x_1"]["stable"] is False
            and impressions["x_1"]["why"] == "its position moves")
    assert impressions["x_1"]["runs"] == ["main", "r1"]
    assert impressions["x_3"]["stable"] is True


def test_a_run_without_a_ground_truth_is_coverage_not_instability():
    images, runs = _build_stability_runs()
    runs["r3"] = [dict(pair_record, provenance=None, map_transform=None)
                  for pair_record in runs["main"]]
    pairs, impressions = ground_truth.measure_stability(images, ground_truth.Grid(runs, "main"),
                                                        LIMIT_PX)
    assert pairs[1]["stable"] and pairs[1]["runs_with_a_ground_truth"] == 3
    assert impressions["x_3"]["stable"] and impressions["x_3"]["runs_on_the_map"] == 3


def _build_stability_runs():
    """Three images and three runs of their three pairs: in r1 x_1 moves on
    the map, in r2 the transform of x_1 x_2 moves."""
    minutiae = rigid.Minutiae(np.array([[10.0, 10.0], [50.0, 50.0]]), np.zeros(2))
    is_foreground = np.ones((13, 13), bool)
    images = {name: {"height": 100, "fg": is_foreground, "mindtct": {"all": minutiae},
                     "iso-extract": {"all": minutiae}} for name in ("x_1", "x_2", "x_3")}
    shifts_px = {"main": ((0, 0), (0, 0), (0, 0)), "r1": ((1, 9), (1, 9), (0, 0)),
                 "r2": ((9, 0), (0, 0), (0, 0))}
    runs = {key: [_build_fake_pair_record(pair, shift_px)
                  for pair, shift_px in zip((("x_1", "x_2"), ("x_1", "x_3"), ("x_2", "x_3")),
                                            run_shifts_px)]
            for key, run_shifts_px in shifts_px.items()}
    return images, runs


def _build_fake_pair_record(pair, shifts_px):
    """A direct pair whose transform and map transform shift along x."""
    shift_px, map_shift_px = shifts_px
    return {"a": pair[0], "b": pair[1], "provenance": "direct",
            "transform": (0.0, shift_px, 0.0), "map_transform": (0.0, map_shift_px, 0.0)}


def test_the_poses_are_recovered(world):
    pair_records = world["records"]
    assert len(pair_records) == 56 and all(pair_record["provenance"]
                                           for pair_record in pair_records)
    assert sum(pair_record["provenance"] == "direct" for pair_record in pair_records) >= 50
    for pair_record in pair_records:
        displacements_px = rigid.measure_displacement(
            tuple(pair_record["transform"]),
            compute_true_transform(world, pair_record["a"], pair_record["b"]), PROBE)
        assert (np.median(displacements_px)
                < RECOVERED_MAX_PX), (pair_record["a"], pair_record["b"],
                                      pair_record["provenance"])


def test_the_true_pairs_are_true(world):
    summary = world["result"]["summary"]
    for extractor in templates.EXTRACTORS:
        right, total = _count_right_pairs(world, extractor)
        assert total > 500 and right / total > 0.97
        # the chance pairs of another finger bound the false share from above
        assert 1 - right / total <= summary["contamination"][extractor]["delta"]["share"] < 0.15
        cell = summary["transitivity_at_delta"][extractor]["all direct"]
        assert cell["chains"] > 0 and cell["errors"] <= 0.02 * cell["chains"]


def _count_right_pairs(world, extractor):
    """The true pairs at delta of one extractor that pair a master minutia
    with itself, and all of them."""
    right = total = 0
    for pair_index, pair_record in enumerate(world["records"]):
        _, master_indices_a = world["index"][(pair_record["a"], extractor)]
        _, master_indices_b = world["index"][(pair_record["b"], extractor)]
        for i, j in world["lists"][pair_index][extractor]["delta"]:
            total += 1
            right += master_indices_a[i] >= 0 and master_indices_a[i] == master_indices_b[j]
    return right, total


def _run_pass_two(world):
    tolerances = ground_truth.read_tolerances(world["result"]["tolerance"])
    genuine_searches = ground_truth.search_all_with_candidates(
        world["images"], world["pairs"], tolerances)
    return tolerances, genuine_searches


def _evaluate(world, genuine_searches, tolerances):
    """Steps 3 to 9 of the world under the searches, at the k_min of its main run."""
    evaluation = ground_truth.Evaluation(world["images"], world["pairs"], genuine_searches,
                                         world["result"]["summary"]["k_min"], tolerances)
    return ground_truth.evaluate(evaluation, world["decl"], 1)


def test_a_planted_wrong_edge_is_caught_by_the_map(world):
    tolerances, genuine_searches = _run_pass_two(world)
    planted_index = world["pairs"].index(("1_2.tif", "1_5.tif"))
    wrong_transform = rigid.compose_transforms((40.0, 30.0, 0.0),
                                               compute_true_transform(world, "1_2.tif", "1_5.tif"))
    genuine_searches = copy.deepcopy(genuine_searches)
    for extractor in templates.EXTRACTORS:
        genuine_searches[(planted_index, extractor)].update(
            T=wrong_transform, n=50, n2=0, candidates=[])
    pair_records, _, _ = _evaluate(world, genuine_searches, tolerances)
    assert pair_records[planted_index]["provenance"] == "map-only"
    assert pair_records[planted_index]["reason"] in ("disputed", "disagrees with the map")
    displacements_px = rigid.measure_displacement(
        tuple(pair_records[planted_index]["transform"]),
        compute_true_transform(world, "1_2.tif", "1_5.tif"), PROBE)
    assert np.median(displacements_px) < RECOVERED_MAX_PX
    neighbours = _list_direct_neighbours(world, planted_index)
    assert len(neighbours) >= 10
    assert all(pair_records[pair_index]["provenance"] == "direct" for pair_index in neighbours)


def _list_direct_neighbours(world, planted_index):
    """The other direct pairs of the main run that share an image with the planted pair."""
    planted_names = set(world["pairs"][planted_index])
    return [pair_index for pair_index, (name_a, name_b) in enumerate(world["pairs"])
            if pair_index != planted_index and {name_a, name_b} & planted_names
            and world["records"][pair_index]["provenance"] == "direct"]


def test_a_planted_second_alignment_is_ambiguous_and_the_map_resolves_it(world):
    tolerances, genuine_searches = _run_pass_two(world)
    k_min = world["result"]["summary"]["k_min"]
    planted_index = world["pairs"].index(("1_3.tif", "1_7.tif"))
    genuine_searches = copy.deepcopy(genuine_searches)
    for extractor in templates.EXTRACTORS:
        search = genuine_searches[(planted_index, extractor)]
        right_hypothesis = {"T": search["T"], "n": search["n"], "exclusive": search["n"],
                            "matches": search["matches"]}
        search.update(T=rigid.compose_transforms((60.0, 0.0, 0.0), search["T"]), n=search["n"] + 5,
                      n2=search["n"], matches=[], candidates=[right_hypothesis])
        assert alignment.classify_edge(search["n"], search["n2"], k_min[extractor]) == "ambiguous"
    pair_records, _, _ = _evaluate(world, genuine_searches, tolerances)
    assert pair_records[planted_index]["edge_status"] == "map (resolved)"
    assert pair_records[planted_index]["provenance"] == "direct"
    displacements_px = rigid.measure_displacement(
        tuple(pair_records[planted_index]["transform"]),
        compute_true_transform(world, "1_3.tif", "1_7.tif"), PROBE)
    assert np.median(displacements_px) < RECOVERED_MAX_PX


def test_a_draft_declaration_is_refused(tmp_path):
    _write_declaration(tmp_path, "draft")
    with pytest.raises(ValueError, match="not 'approved'"):
        declarations.read(str(tmp_path), ground_truth.DECLARATION)


def test_an_approved_declaration_is_read(tmp_path):
    _write_declaration(tmp_path, "approved")
    declaration, declaration_file = declarations.read(str(tmp_path), ground_truth.DECLARATION)
    assert declaration["declaration"]["status"] == "approved"
    assert len(declaration_file["sha256"]) == 64


def _write_declaration(directory, status):
    """The declaration of E0 with another status, under `directory`."""
    (directory / "experiments").mkdir()
    text = open(os.path.join(REPO_ROOT, ground_truth.DECLARATION), encoding="utf-8").read()
    line = [text_line for text_line in text.splitlines() if text_line.startswith("status = ")][0]
    (directory / ground_truth.DECLARATION).write_text(
        text.replace(line, 'status = "%s"' % status), encoding="utf-8")


def test_the_parallel_evaluation_equals_the_serial_one(world, monkeypatch):
    tolerances, genuine_searches = _run_pass_two(world)
    parallel = _evaluate(world, genuine_searches, tolerances)
    monkeypatch.setenv(ground_truth.SERIAL_VARIABLE, "1")
    serial = _evaluate(world, genuine_searches, tolerances)
    assert parallel == serial


def test_an_impression_on_wrong_edges_only_leaves_the_map(world):
    tolerances, genuine_searches = _run_pass_two(world)
    genuine_searches = copy.deepcopy(genuine_searches)
    _plant_wrong_impression(world, genuine_searches, "1_4.tif")
    pair_records, _, _ = _evaluate(world, genuine_searches, tolerances)
    own_pairs = [pair_record for pair_record in pair_records
                 if "1_4.tif" in (pair_record["a"], pair_record["b"])]
    assert len(own_pairs) == 7
    assert all(pair_record["provenance"] is None for pair_record in own_pairs)
    assert sum(pair_record["edge_status"] == "disputed" for pair_record in own_pairs) >= 6
    other_pairs = [pair_record for pair_record in pair_records if "1_4.tif" not in (
        pair_record["a"], pair_record["b"]) and corpus.parse_finger(pair_record["a"]) == "1"]
    assert all(pair_record["provenance"] for pair_record in other_pairs)


def _plant_wrong_impression(world, genuine_searches, name):
    """Give every pair of the impression `name` one wrong transform for both
    extractors, so that no extractor contradicts it: only the check of each
    edge can catch it."""
    random_generator = np.random.default_rng(5)
    for pair_index, pair in enumerate(world["pairs"]):
        if name not in pair:
            continue
        wrong_transform = rigid.compose_transforms(
            (float(random_generator.uniform(30, 60)),
             *map(float, random_generator.uniform(20, 40, 2))),
            compute_true_transform(world, *pair))
        for extractor in templates.EXTRACTORS:
            genuine_searches[(pair_index, extractor)].update(
                T=wrong_transform, n=50, n2=0, candidates=[])
