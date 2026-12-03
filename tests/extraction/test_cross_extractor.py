"""Tests for `implementation/extraction/cross_extractor.py`, on synthetic inputs
only. The tests make up the minutiae, or extract them from a generated ridge
field. No fingerprint and no template from a corpus enters this file.
"""
import hashlib
import json
import os

import numpy as np
import pytest
from PIL import Image

from implementation.extraction import cross_extractor, templates
from implementation.common import matching
from implementation.extraction import extraction, iso_xyt
from tests.synthetic import draw_ridges

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SUBSET = "s/A"
WIDTH, HEIGHT = 200, 160
HEADER_BYTES = 28
WIDTH_OFFSET = 14
HEIGHT_OFFSET = 16
WORD_BYTES = 2
COUNT_OFFSET = 27
TYPE_SHIFT_BITS = 14
ISO_QUALITY = 60
RIDGE_IMAGE_PX = 384         # the side of the image of tests.synthetic.draw_ridges
N_TOP_POINTS = 12
FLIP_MIN_PX = 100            # a flip of y moves the nearest minutia at least this far


def _build_iso_template(minutiae, width=WIDTH, height=HEIGHT):
    """Template bytes in the layout that `iso_xyt.read_ist` reads.
    `minutiae`: (x, y, angle byte, quality, type code), image frame."""
    header = bytearray(HEADER_BYTES)
    header[WIDTH_OFFSET:WIDTH_OFFSET + WORD_BYTES] = width.to_bytes(WORD_BYTES, "big")
    header[HEIGHT_OFFSET:HEIGHT_OFFSET + WORD_BYTES] = height.to_bytes(WORD_BYTES, "big")
    header[COUNT_OFFSET] = len(minutiae)
    return bytes(header) + b"".join(
        ((type_code << TYPE_SHIFT_BITS) | x).to_bytes(WORD_BYTES, "big")
        + y.to_bytes(WORD_BYTES, "big")
        + bytes([angle_byte, quality]) for x, y, angle_byte, quality, type_code in minutiae)


def _write_mindtct(directory, stem, minutiae):
    """`minutiae`: (x, y, theta of the .xyt, RIG or BIF), image frame."""
    directory.mkdir(parents=True, exist_ok=True)
    lines = ["Image (w,h) %d %d" % (WIDTH, HEIGHT), "",
             "%d Minutiae Detected" % len(minutiae), ""]
    lines += ["%4d : %4d, %4d :  0 :  0.500 :%s : DIS :  1 :  5,  6;"
              % (index, x, y, kind) for index, (x, y, _, kind) in enumerate(minutiae)]
    (directory / (stem + ".min")).write_text("\n".join(lines) + "\n")
    (directory / (stem + ".xyt")).write_text("".join(
        "%d %d %d 50\n" % (x, HEIGHT - y, angle_deg) for x, y, angle_deg, _ in minutiae))


def _write_iso(directory, stem, minutiae):
    """`minutiae`: (x, y, angle byte, type code), image frame."""
    directory.mkdir(parents=True, exist_ok=True)
    template = _build_iso_template(
        [(x, y, angle_byte, ISO_QUALITY, type_code) for x, y, angle_byte, type_code in minutiae])
    (directory / (stem + ".ist")).write_bytes(template)
    xyt, _ = iso_xyt.convert(template, HEIGHT, **matching.CONVERSION_DEFAULT)
    (directory / (stem + ".xyt")).write_bytes(xyt)


def _write_extraction_directories(derived, mindtct_rows_by_stem, iso_rows_by_stem):
    """Two kept extraction directories, with checksum lists and records."""
    listed = hashlib.sha256(b"a checksum list").hexdigest()
    for extractor, write_templates, minutiae in (("mindtct", _write_mindtct, mindtct_rows_by_stem),
                                                 ("iso-extract", _write_iso, iso_rows_by_stem)):
        directory = derived / "minutiae" / ("s_A_" + extractor)
        for stem, rows in minutiae.items():
            write_templates(directory, stem, rows)
        sums = extraction.compute_checksum_lines(str(directory))
        (directory / extraction.SUMS).write_text(sums)
        record = {"record": {"provisional": True},
                  "dataset": {"id": SUBSET, "set": {"sha256": listed}},
                  "extractor": extractor, "code": {"revision": None},
                  "templates": {"sha256": hashlib.sha256(sums.encode()).hexdigest()},
                  "minutia_count": {stem + ".tif": len(rows) for stem, rows in minutiae.items()},
                  "extractor_refusals": {}}
        (directory / extraction.RECORD).write_text(json.dumps(record))


# -------------------------------------------------------------- the readers
def test_readers_agree_with_their_xyt(tmp_path):
    _write_mindtct(tmp_path / "m", "s", [(10, 20, 90, "RIG"), (30, 40, 180, "BIF")])
    _write_iso(tmp_path / "i", "s", [(11, 21, 0, 1), (31, 41, 128, 2), (50, 60, 64, 0)])
    rows, size = templates.read_mindtct(str(tmp_path / "m"), "s")
    assert size == (WIDTH, HEIGHT)
    assert rows == [(10, HEIGHT - 20, 90, "ending"), (30, HEIGHT - 40, 180, "bifurcation")]
    rows, size = templates.read_iso(str(tmp_path / "i"), "s")
    assert size == (WIDTH, HEIGHT)
    assert rows == [(11, HEIGHT - 21, 180, "ending", 180.0),
                    (31, HEIGHT - 41, 0, "bifurcation", 0.0),
                    (50, HEIGHT - 60, 270, "type 0", 270.0)]
    _write_iso(tmp_path / "j", "s", [(11, 21, 3, 1)])
    assert templates.read_iso(str(tmp_path / "j"), "s")[0] == [
        (11, HEIGHT - 21, 184, "ending", 3 * 360 / 256 + 180)]


def test_readers_refuse_a_disagreeing_xyt(tmp_path):
    _write_mindtct(tmp_path / "m", "s", [(10, 20, 90, "RIG")])
    (tmp_path / "m" / "s.xyt").write_text("10 %d 90 50\n" % (HEIGHT - 21))
    with pytest.raises(ValueError, match="disagree"):
        templates.read_mindtct(str(tmp_path / "m"), "s")
    _write_iso(tmp_path / "i", "s", [(11, 21, 0, 1)])
    (tmp_path / "i" / "s.xyt").write_text("12 %d 180 60\n" % (HEIGHT - 21))
    with pytest.raises(ValueError, match="disagree"):
        templates.read_iso(str(tmp_path / "i"), "s")
    (tmp_path / "i" / "s.xyt").write_text("")
    with pytest.raises(ValueError, match="1 minutiae in .ist, 0 rows"):
        templates.read_iso(str(tmp_path / "i"), "s")


def test_readers_take_the_real_tool_outputs(tmp_path):
    counts = _extract_with_both_tools(tmp_path)
    rows_mindtct, size_mindtct = templates.read_mindtct(str(tmp_path / "mindtct"), "s_1")
    rows_iso, size_iso = templates.read_iso(str(tmp_path / "iso-extract"), "s_1")
    assert size_mindtct == size_iso == (RIDGE_IMAGE_PX, RIDGE_IMAGE_PX)
    assert counts["mindtct"] > 0 and counts["iso-extract"] > 0
    assert (len(rows_mindtct), len(rows_iso)) == (counts["mindtct"], counts["iso-extract"])
    assert {kind for *_, kind in rows_mindtct} <= {"ending", "bifurcation"}


def _extract_with_both_tools(directory):
    """Extract a generated ridge field with both tools into `directory`.
    Returns the count of each tool."""
    source = directory / "src"
    source.mkdir()
    Image.fromarray(draw_ridges(), "L").save(source / "s_1.tif", format="TIFF")
    counts = {}
    try:
        for extractor in templates.EXTRACTORS:
            (directory / extractor).mkdir()
            (directory / ("work-" + extractor)).mkdir()
            extraction._JOB.clear()
            extraction._JOB.update({
                "subset_dir": str(source), "dest": str(directory / extractor),
                "work": str(directory / ("work-" + extractor)), "flags": [],
                "conversion": dict(matching.CONVERSION_DEFAULT),
                "extractor": extractor})
            counts[extractor] = extraction._extract_one("s_1.tif")["count"]
    finally:
        extraction._JOB.clear()
    return counts


# ------------------------------------------------------------- the measures
def test_nearest_and_mutual_pairs():
    points_a = np.array([(0, 0), (10, 0)], float)
    points_b = np.array([(1, 0), (2, 0), (30, 0)], float)
    j, distances_px = cross_extractor.find_nearest(points_a, points_b)
    assert list(j) == [0, 1] and list(distances_px) == [1.0, 8.0]
    assert cross_extractor.find_mutual_pairs(points_a, points_b) == [(0, 0, 1.0)]
    j, _ = cross_extractor.find_nearest(np.array([(0, 0)], float),
                                        np.array([(1, 0), (-1, 0)], float))
    assert list(j) == [0]
    assert cross_extractor.find_mutual_pairs(points_a, np.zeros((0, 2))) == []


def test_angle_difference_and_circular_statistics():
    assert cross_extractor.compute_angle_difference(10, 350) == 20
    assert cross_extractor.compute_angle_difference(350, 10) == -20
    assert cross_extractor.compute_angle_difference(0, 180) == -180
    statistics = cross_extractor.compute_circular_statistics([0, 10, -10, 170, -175])
    assert (statistics["pairs"], statistics["within_15_deg"],
            statistics["at_least_165_deg"]) == (5, 3, 2)
    assert (statistics["median_deg"], statistics["median_abs_deg"]) == (0.0, 10.0)
    statistics = cross_extractor.compute_circular_statistics([5, 5])
    assert statistics["resultant_length"] == pytest.approx(1.0)
    assert statistics["circular_mean_deg"] == pytest.approx(5.0)
    assert cross_extractor.compute_circular_statistics([]) == {"pairs": 0}


def test_type_group():
    assert cross_extractor.find_type_group("ending", "ending") == "same type"
    assert cross_extractor.find_type_group("ending", "bifurcation") == "ending and bifurcation"
    assert cross_extractor.find_type_group("bifurcation", "type 0") == "iso-extract type 0"


def _build_rows(points, angle_deg=90, kind="ending"):
    return [(x, y, angle_deg, kind) for x, y in points]


def test_compare_image_sees_a_flip_of_y():
    points = [(7 * index + 5, 150 - 3 * (index % 5)) for index in range(20)]
    near, _ = cross_extractor.compare_image(_build_rows(points),
                                            _build_rows([(x + 1, y) for x, y in points]))
    assert near["median_nearest_px"] == 1.0
    assert near["mutual_pairs_by_radius_px"]["1"] == 20
    far, _ = cross_extractor.compare_image(_build_rows(points),
                                           _build_rows([(x, HEIGHT - y) for x, y in points]))
    assert far["median_nearest_px"] > FLIP_MIN_PX
    assert far["mutual_pairs_by_radius_px"]["15"] == 0


def test_compare_image_sees_a_half_turn_with_the_type():
    points = [(7 * index + 5, 100) for index in range(20)]
    rows_iso = [(x, y, 92 if index % 2 else 272, "ending" if index % 2 else "bifurcation")
                for index, (x, y) in enumerate(points)]
    _, angles = cross_extractor.compare_image(_build_rows(points), rows_iso)
    assert [xyt_difference for xyt_difference, _, group in angles
            if group == "same type"] == [2] * 10
    assert [xyt_difference for xyt_difference, _, group in angles
            if group == "ending and bifurcation"] == [-178] * 10
    exact = [row + (row[2] + 0.5,) for row in rows_iso]
    _, angles = cross_extractor.compare_image(_build_rows(points), exact)
    assert [exact_difference for _, exact_difference, group in angles
            if group == "same type"] == [2.5] * 10


# ------------------------------------------------------------------ the run
def _build_top_points(n_points=N_TOP_POINTS):
    """Points in the top rows of the image, so a flip of y moves them far."""
    return [(7 * index + 5, 10 + (index % 3)) for index in range(n_points)]


def test_run_publishes_reproduces_and_keeps_a_different_result_apart(tmp_path):
    derived = tmp_path / "derived"
    _write_extraction_directories(derived,
                                  {"s_1": [(x, y, 90, "RIG") for x, y in _build_top_points()]},
                                  {"s_1": [(x + 1, y, 192, 1) for x, y in _build_top_points()]})
    compared = cross_extractor.run(REPO_ROOT, SUBSET, str(derived))
    assert compared["outcome"] == "published"
    result = compared["record"]["result"]
    assert result["gate"]["passed"] and result["median_nearest_px"]["median_over_images"] == 1.0
    assert result["angle_difference"]["same type"]["within_15_deg"] == N_TOP_POINTS
    assert compared["record"]["record"]["provisional"] is True
    assert cross_extractor.run(REPO_ROOT, SUBSET, str(derived))["outcome"] == "reproduced"

    path = cross_extractor.build_record_path(str(derived), SUBSET)
    _change_kept_result(path)
    assert cross_extractor.run(REPO_ROOT, SUBSET, str(derived))["outcome"] == "differs"
    assert os.path.isfile(path + ".differs")
    with open(path) as file:
        assert json.load(file)["result"]["images"] == 0


def _change_kept_result(path):
    """Set the image count of the kept record to 0."""
    with open(path) as file:
        kept = json.load(file)
    kept["result"]["images"] = 0
    with open(path, "w") as file:
        json.dump(kept, file)


def test_run_fails_the_gate_on_a_flip_of_y(tmp_path):
    derived = tmp_path / "derived"
    _write_extraction_directories(
        derived, {"s_1": [(x, y, 90, "RIG") for x, y in _build_top_points()]},
        {"s_1": [(x, HEIGHT - y, 192, 1) for x, y in _build_top_points()]})
    gate = cross_extractor.run(REPO_ROOT, SUBSET, str(derived))["record"]["result"]["gate"]
    # No pair lies within the angle radius, so the angle cannot pass either.
    assert (gate["position_passed"], gate["angle_passed"], gate["passed"]) == (
        False, False, False)


def test_run_fails_the_gate_on_a_turned_angle(tmp_path):
    derived = tmp_path / "derived"
    # byte 213 is 299.53 degrees, 119.53 after the half turn: 30 from 90
    _write_extraction_directories(derived,
                                  {"s_1": [(x, y, 90, "RIG") for x, y in _build_top_points()]},
                                  {"s_1": [(x, y, 213, 1) for x, y in _build_top_points()]})
    gate = cross_extractor.run(REPO_ROOT, SUBSET, str(derived))["record"]["result"]["gate"]
    assert (gate["position_passed"], gate["angle_passed"], gate["passed"]) == (
        True, False, False)


def test_run_refuses_a_changed_template(tmp_path):
    derived = tmp_path / "derived"
    _write_extraction_directories(derived,
                                  {"s_1": [(x, y, 90, "RIG") for x, y in _build_top_points()]},
                                  {"s_1": [(x, y, 192, 1) for x, y in _build_top_points()]})
    with open(derived / "minutiae" / "s_A_iso-extract" / "s_1.xyt", "ab") as file:
        file.write(b"1 1 1 1\n")
    with pytest.raises(ValueError, match="differ from"):
        cross_extractor.run(REPO_ROOT, SUBSET, str(derived))
