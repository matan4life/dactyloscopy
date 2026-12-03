"""Tests for `implementation/studies/development/development.py`. Made-up minutiae,
made-up files and made-up numbers only."""
import itertools
import json
import os

import numpy as np
import pytest

from implementation.common import declarations, rigid, stats
from implementation.descriptor import filters
from implementation.studies.development import development
from implementation.studies.e1 import e1

PARAMETERS = (160.0, 9.0, 48.0)
VARIANTS = [("square", "from_x_axis"), ("square", "around_centre"),
            ("square", "from_minutia_direction"), ("disk", "from_x_axis"),
            ("disk", "around_centre"), ("disk", "from_minutia_direction")]
EXTRACTORS = ("mindtct", "iso-extract")
N_MINUTIAE = 40
MINUTIAE_SEED = 9
OTHER_MINUTIAE_SEED = 21
PERMUTATION_SEED = 2
FIELD_SIDE_PX = 200
MATCH_RATIO_THRESHOLD = 0.3
N_DRAWS = 50
DRIFT_TOLERANCE_PX = 1e-9


def _make_random_minutiae(n_minutiae=N_MINUTIAE, seed=MINUTIAE_SEED):
    random_generator = np.random.default_rng(seed)
    return rigid.Minutiae(np.round(random_generator.uniform(0, FIELD_SIDE_PX, (n_minutiae, 2))),
                          np.round(random_generator.uniform(0, 360, n_minutiae)))


def _write_e0_output_dir(e0_output_dir, declaration_sha256, body):
    os.makedirs(e0_output_dir)
    record = {"declaration": {"sha256": declaration_sha256}, "code": {
        "revision": "r", "dirty": False}, "record": {"provisional": False, "created": "d"}}
    with open(os.path.join(e0_output_dir, "record.json"), "w", encoding="utf-8") as file:
        json.dump(record, file)
    for file_name in development.E0_FILES:
        with open(os.path.join(e0_output_dir, file_name), "w", encoding="utf-8") as file:
            file.write(body)


def test_a0_compares_the_runs_of_one_declaration(tmp_path):
    root = str(tmp_path)
    declaration, _ = declarations.read_without_approval(".", e1.DECLARATION)
    for subset_tag in ("fvc2002_DB1_B", "fvc2002_DB1_A"):
        e0_output_dir = os.path.join(root, "recs", "gt", subset_tag)
        _write_e0_output_dir(e0_output_dir, "x", "same")
        _write_e0_output_dir(e0_output_dir + ".attempt-1", "x", "same")
        _write_e0_output_dir(e0_output_dir + ".attempt-2", "y", "other")
    levels_record = {"pairs": [{"rotation_deg": 10.0}, {"rotation_deg": -50.0}]}
    out, stops = development.answer_a0(root, declaration, levels_record)
    assert not stops
    assert out["e0_outputs"]["fvc2002/DB1_B"]["same_declaration"] == ["fvc2002_DB1_B.attempt-1"]
    assert out["e0_outputs"]["fvc2002/DB1_A"]["byte_for_byte"]
    assert out["rotation_above_tolerance"]["above"] == 1
    assert out["rotation_above_tolerance"]["share"] == 0.5
    with open(os.path.join(root, "recs", "gt", "fvc2002_DB1_A.attempt-1", "pairs.json"), "w",
              encoding="utf-8") as file:
        file.write("changed")
    out, stops = development.answer_a0(root, declaration, levels_record)
    assert not out["e0_outputs"]["fvc2002/DB1_A"]["byte_for_byte"] and len(stops) == 1


def _make_moved_pair(transform, rotation_deg):
    """Minutiae a, and b = a moved by `transform` and shuffled, with
    directions turned by `rotation_deg`; the true pairs at tau = delta."""
    minutiae_a = _make_random_minutiae()
    permutation = np.random.default_rng(PERMUTATION_SEED).permutation(
        len(minutiae_a.directions))
    minutiae_b = rigid.Minutiae(
        rigid.apply_transform(transform, minutiae_a.positions)[permutation],
        ((minutiae_a.directions + rotation_deg) % 360.0)[permutation])
    copy_of = {int(i): j for j, i in enumerate(permutation)}
    delta_pairs = [[i, copy_of[i]] for i in range(len(minutiae_a.directions))]
    true_pairs = {"0": {extractor: {"delta": delta_pairs} for extractor in EXTRACTORS}}
    return minutiae_a, minutiae_b, true_pairs


def _make_images(minutiae_by_name):
    return {name: {extractor: {"all": minutiae} for extractor in EXTRACTORS}
            for name, minutiae in minutiae_by_name}


def test_one_pair_through_the_genuine_task():
    """b is a by a translation: with or without the oracle, every variant and
    the baseline put a true anchor pair first."""
    transform = [0.0, 17.0, -11.0]
    minutiae_a, minutiae_b, true_pairs = _make_moved_pair(transform, 0.0)
    records = [{"a": "1_1.tif", "b": "1_2.tif", "provenance": "direct", "tercile": 1,
                "transform": transform}]
    development._JOB.update(
        records=records, lists=true_pairs, params=PARAMETERS, variants=VARIANTS,
        images=_make_images((("1_1.tif", minutiae_a), ("1_2.tif", minutiae_b))),
        threshold=MATCH_RATIO_THRESHOLD,
        grid={"sides": [130.0, 160.0], "sigma1": [9.0], "sigma2": [48.0]})
    try:
        out = development._measure_genuine_pair(0)
    finally:
        development._JOB.clear()
    _assert_a_true_anchor_pair_first(out)
    assert len(out["grid"]) == 2 * 2
    assert development.check_grid(out["grid"], out["rows"], PARAMETERS) == 0
    assert all(abs(drift_px) < DRIFT_TOLERANCE_PX for drift_px in out["drift"].values())
    assert len(out["place"]) == 4 and all(row["wrong"] > 0 for row in out["place"])


def _assert_a_true_anchor_pair_first(out):
    assert len(out["rows"]) == 2 * len(VARIANTS) * 2
    assert all(row["rank"] == 1 and row["G"] == row["n_a"] for row in out["rows"])
    assert all(row["max_R"] == 1.0 for row in out["rows"])
    # at small k a wrong pair can tie at score 0: two mutual nearest
    # neighbours share v_1; at k = 8 the true pair comes first
    assert all(row["rank"] is not None and row["G"] == row["n_a"] for row in out["baseline"])
    assert all(row["rank"] == 1 for row in out["baseline"] if row["k"] == 8)


def test_the_tables_take_the_rows_of_the_tasks():
    """Every task and every table on one made-up pair, one impostor pair and
    the rotation copies of one impression; the result is JSON."""
    measurements = _run_every_task()
    genuine = measurements.genuine
    bootstrap = _draw_one_finger_bootstrap()
    model_rows = [row for row in genuine.rows
                  if not row["oracle"] and (row["region"], row["angle"]) == filters.MODEL]
    a2 = development.build_a2_tables(genuine.base_rows, model_rows, bootstrap)
    result = {
        "A1": development.build_a1_tables(genuine.rows, VARIANTS, bootstrap), "A2": a2,
        "A3": development.build_a3_tables(genuine.rows, measurements.impostor_rows, VARIANTS),
        "A3b": development.build_a3_baseline(genuine.base_rows, measurements.impostor_rows,
                                             a2["chosen_k"]),
        "A4": development.build_a4_tables(genuine.grid_rows, bootstrap, PARAMETERS),
        "A5": development.build_a5_rotation(measurements.rotation, bootstrap),
        "A5r": development.build_a5_real(genuine, bootstrap)}
    assert json.dumps(result, allow_nan=False)
    assert len(result["A5"]) == 2 * 2 * 5
    assert all("d" in cell for cell in result["A5"]
               if cell["rotation_deg"] == development.RECIPROCAL_ROTATION_DEG)
    assert result["A3"][0]["separation_of_max_R"] == 1.0
    assert result["A1"][0]["main_set"]["with_oracle"]["hit"]["1"]["mean"] == 1.0


def _draw_one_finger_bootstrap():
    return stats.FingerBootstrap(
        ["1"], stats.draw_fingers(stats.RandomStream(1, 1), ["1"], n_draws=N_DRAWS))


def _run_every_task():
    """The genuine task of one made-up pair, the impostor task of one pair
    and the rotation tasks of one impression."""
    declaration, _ = declarations.read_without_approval(".", e1.DECLARATION)
    transform = [5.0, 17.0, -11.0]
    minutiae_a, minutiae_b, true_pairs = _make_moved_pair(transform, 5.0)
    images = _make_images((("1_1.tif", minutiae_a), ("1_2.tif", minutiae_b),
                           ("2_1.tif", _make_random_minutiae(seed=OTHER_MINUTIAE_SEED))))
    rotations = development.draw_rotation_copies(images, declaration, PARAMETERS[0])
    assert ([rotation_copy["value"] for rotation_copy in rotations[("1_1.tif", "mindtct")]]
            == pytest.approx([50.4, 60.0, 72.0, 90.0, 180.0]))
    records = [{"a": "1_1.tif", "b": "1_2.tif", "provenance": "direct", "tercile": 2,
                "transform": transform}]
    development._JOB.update(records=records, lists=true_pairs, images=images, params=PARAMETERS,
                            variants=VARIANTS, threshold=MATCH_RATIO_THRESHOLD,
                            grid={"sides": [160.0], "sigma1": [9.0], "sigma2": [24.0, 48.0]},
                            impostors=[("1_1.tif", "2_1.tif")], rotations=rotations)
    try:
        return _run_the_tasks_in_this_process()
    finally:
        development._JOB.clear()


def _run_the_tasks_in_this_process():
    genuine = development.GenuineOutputs([0], [], [], [], [], [], {}, {})
    development.collect_genuine_output(genuine, 0, development._measure_genuine_pair(0))
    rotation = development.RotationOutputs([], [], [])
    for extractor in EXTRACTORS:
        task_rows, task_top_errors, task_all_errors = (
            development._run_rotation_task(("1_1.tif", extractor)))
        rotation.rows.extend(task_rows)
        rotation.top_errors.extend(task_top_errors)
        rotation.all_errors.extend(task_all_errors)
    return development.Measurements(genuine, [("1_1.tif", "2_1.tif")],
                                    development._measure_impostor_pair(0), rotation)


def test_the_choice_of_k_takes_the_smaller_on_a_tie():
    draws = stats.draw_fingers(stats.RandomStream(1, 1), ["1", "2"], n_draws=N_DRAWS)
    rows, model_rows = [], []
    for (pair_index, finger), extractor in itertools.product(((0, "1"), (1, "2")), EXTRACTORS):
        head = {"pair": pair_index, "finger": finger, "extractor": extractor, "n_a": 10,
                "n_b": 10, "G": 5}
        model_rows.append(dict(head, rank=1))
        rows.extend(dict(head, k=baseline_k, rank=1 if baseline_k in (3, 5) else 30)
                    for baseline_k in range(1, 9))
    out = development.build_a2_tables(rows, model_rows,
                                      stats.FingerBootstrap(["1", "2"], draws))
    assert out["chosen_k"] == 3
    assert out["model_minus_baseline"]["mindtct"]["20"]["mean"] == 0.0


def test_the_plateau_of_the_grid():
    draws = stats.draw_fingers(stats.RandomStream(1, 1), ["1", "2"], n_draws=N_DRAWS)
    rows = []
    for (sigma2_deg, ranks), (position, (pair_index, finger)), extractor in itertools.product(
            ((24.0, (1, 30, 1, 30)), (48.0, (1, 1, 1, 30))),
            enumerate(((0, "1"), (1, "2"), (2, "1"), (3, "2"))), EXTRACTORS):
        rows.append({"pair": pair_index, "finger": finger, "extractor": extractor,
                     "side_px": 160.0, "sigma1_px": 9.0, "sigma2_deg": sigma2_deg,
                     "n_a": 10, "n_b": 10, "G": 1, "rank": ranks[position]})
    out = development.build_a4_tables(rows, stats.FingerBootstrap(["1", "2"], draws),
                                      (160.0, 9.0, 48.0))
    mindtct_cells = out["mindtct"]
    assert mindtct_cells["best"]["sigma2_deg"] == 48.0 and mindtct_cells["best"]["hit20"] == 0.75
    assert mindtct_cells["published"]["hit20"] == 0.75 and mindtct_cells["published_on_plateau"]
