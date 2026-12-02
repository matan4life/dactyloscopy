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

from implementation.extraction import cross_extractor as cx, templates
from implementation.common import matching
from implementation.extraction import extraction, iso_xyt
from tests.synthetic import ridges

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SUBSET = "s/A"
W, H = 200, 160


def _ist(minutiae, width=W, height=H):
    """Template bytes in the layout that `iso_xyt.read_ist` reads.
    `minutiae`: (x, y, angle byte, quality, type code), image frame."""
    head = bytearray(28)
    head[14:16] = width.to_bytes(2, "big")
    head[16:18] = height.to_bytes(2, "big")
    head[27] = len(minutiae)
    return bytes(head) + b"".join(
        ((t << 14) | x).to_bytes(2, "big") + y.to_bytes(2, "big")
        + bytes([a, q]) for x, y, a, q, t in minutiae)


def _write_mindtct(d, stem, minutiae):
    """`minutiae`: (x, y, theta of the .xyt, RIG or BIF), image frame."""
    d.mkdir(parents=True, exist_ok=True)
    lines = ["Image (w,h) %d %d" % (W, H), "",
             "%d Minutiae Detected" % len(minutiae), ""]
    lines += ["%4d : %4d, %4d :  0 :  0.500 :%s : DIS :  1 :  5,  6;"
              % (k, x, y, kind) for k, (x, y, _t, kind) in enumerate(minutiae)]
    (d / (stem + ".min")).write_text("\n".join(lines) + "\n")
    (d / (stem + ".xyt")).write_text("".join(
        "%d %d %d 50\n" % (x, H - y, t) for x, y, t, _k in minutiae))


def _write_iso(d, stem, minutiae):
    """`minutiae`: (x, y, angle byte, type code), image frame."""
    d.mkdir(parents=True, exist_ok=True)
    ist = _ist([(x, y, a, 60, t) for x, y, a, t in minutiae])
    (d / (stem + ".ist")).write_bytes(ist)
    xyt, _ = iso_xyt.convert(ist, H, **matching.CONVERSION_DEFAULT)
    (d / (stem + ".xyt")).write_bytes(xyt)


def _extraction_dirs(derived, mind, iso):
    """Two kept extraction directories, with checksum lists and records."""
    listed = hashlib.sha256(b"a checksum list").hexdigest()
    for e, writer, minutiae in (("mindtct", _write_mindtct, mind),
                                ("iso-extract", _write_iso, iso)):
        d = derived / "minutiae" / ("s_A_" + e)
        for stem, rows in minutiae.items():
            writer(d, stem, rows)
        sums = extraction.checksum_lines(str(d))
        (d / extraction.SUMS).write_text(sums)
        rec = {"record": {"provisional": True},
               "dataset": {"id": SUBSET, "set": {"sha256": listed}},
               "extractor": e, "code": {"revision": None},
               "templates": {"sha256": hashlib.sha256(sums.encode()).hexdigest()},
               "minutia_count": {s + ".tif": len(r) for s, r in minutiae.items()},
               "extractor_refusals": {}}
        (d / extraction.RECORD).write_text(json.dumps(rec))


# -------------------------------------------------------------- the readers
def test_readers_agree_with_their_xyt(tmp_path):
    _write_mindtct(tmp_path / "m", "s", [(10, 20, 90, "RIG"), (30, 40, 180, "BIF")])
    _write_iso(tmp_path / "i", "s", [(11, 21, 0, 1), (31, 41, 128, 2), (50, 60, 64, 0)])
    rows, size = templates.read_mindtct(str(tmp_path / "m"), "s")
    assert size == (W, H)
    assert rows == [(10, H - 20, 90, "ending"), (30, H - 40, 180, "bifurcation")]
    rows, size = templates.read_iso(str(tmp_path / "i"), "s")
    assert size == (W, H)
    assert rows == [(11, H - 21, 180, "ending", 180.0),
                    (31, H - 41, 0, "bifurcation", 0.0),
                    (50, H - 60, 270, "type 0", 270.0)]
    _write_iso(tmp_path / "j", "s", [(11, 21, 3, 1)])
    assert templates.read_iso(str(tmp_path / "j"), "s")[0] == [
        (11, H - 21, 184, "ending", 3 * 360 / 256 + 180)]


def test_readers_refuse_a_disagreeing_xyt(tmp_path):
    _write_mindtct(tmp_path / "m", "s", [(10, 20, 90, "RIG")])
    (tmp_path / "m" / "s.xyt").write_text("10 %d 90 50\n" % (H - 21))
    with pytest.raises(ValueError, match="disagree"):
        templates.read_mindtct(str(tmp_path / "m"), "s")
    _write_iso(tmp_path / "i", "s", [(11, 21, 0, 1)])
    (tmp_path / "i" / "s.xyt").write_text("12 %d 180 60\n" % (H - 21))
    with pytest.raises(ValueError, match="disagree"):
        templates.read_iso(str(tmp_path / "i"), "s")
    (tmp_path / "i" / "s.xyt").write_text("")
    with pytest.raises(ValueError, match="1 minutiae in .ist, 0 rows"):
        templates.read_iso(str(tmp_path / "i"), "s")


def test_readers_take_the_real_tool_outputs(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    Image.fromarray(ridges(), "L").save(src / "s_1.tif", format="TIFF")
    counts = {}
    try:
        for e in templates.EXTRACTORS:
            (tmp_path / e).mkdir()
            (tmp_path / ("work-" + e)).mkdir()
            extraction._JOB.clear()
            extraction._JOB.update({
                "subset_dir": str(src), "dest": str(tmp_path / e),
                "work": str(tmp_path / ("work-" + e)), "flags": [],
                "conversion": dict(matching.CONVERSION_DEFAULT),
                "extractor": e})
            counts[e] = extraction._extract_one("s_1.tif")["count"]
    finally:
        extraction._JOB.clear()
    rows_m, size_m = templates.read_mindtct(str(tmp_path / "mindtct"), "s_1")
    rows_i, size_i = templates.read_iso(str(tmp_path / "iso-extract"), "s_1")
    assert size_m == size_i == (384, 384)
    assert counts["mindtct"] > 0 and counts["iso-extract"] > 0
    assert (len(rows_m), len(rows_i)) == (counts["mindtct"], counts["iso-extract"])
    assert {k for *_, k in rows_m} <= {"ending", "bifurcation"}


# ------------------------------------------------------------- the measures
def test_nearest_and_mutual_pairs():
    a = np.array([(0, 0), (10, 0)], float)
    b = np.array([(1, 0), (2, 0), (30, 0)], float)
    j, d = cx.nearest(a, b)
    assert list(j) == [0, 1] and list(d) == [1.0, 8.0]
    assert cx.mutual(a, b) == [(0, 0, 1.0)]
    j, _ = cx.nearest(np.array([(0, 0)], float),
                      np.array([(1, 0), (-1, 0)], float))
    assert list(j) == [0]
    assert cx.mutual(a, np.zeros((0, 2))) == []


def test_angle_difference_and_circular_statistics():
    assert cx.angle_diff(10, 350) == 20
    assert cx.angle_diff(350, 10) == -20
    assert cx.angle_diff(0, 180) == -180
    s = cx.circular([0, 10, -10, 170, -175])
    assert (s["pairs"], s["within_15_deg"], s["at_least_165_deg"]) == (5, 3, 2)
    assert (s["median_deg"], s["median_abs_deg"]) == (0.0, 10.0)
    s = cx.circular([5, 5])
    assert s["resultant_length"] == pytest.approx(1.0)
    assert s["circular_mean_deg"] == pytest.approx(5.0)
    assert cx.circular([]) == {"pairs": 0}


def test_type_group():
    assert cx.type_group("ending", "ending") == "same type"
    assert cx.type_group("ending", "bifurcation") == "ending and bifurcation"
    assert cx.type_group("bifurcation", "type 0") == "iso-extract type 0"


def _rows(points, theta=90, kind="ending"):
    return [(x, y, theta, kind) for x, y in points]


def test_compare_image_sees_a_flip_of_y():
    pts = [(7 * i + 5, 150 - 3 * (i % 5)) for i in range(20)]
    near, _ = cx.compare_image(_rows(pts), _rows([(x + 1, y) for x, y in pts]))
    assert near["median_nearest_px"] == 1.0
    assert near["mutual_pairs_by_radius_px"]["1"] == 20
    far, _ = cx.compare_image(_rows(pts), _rows([(x, H - y) for x, y in pts]))
    assert far["median_nearest_px"] > 100
    assert far["mutual_pairs_by_radius_px"]["15"] == 0


def test_compare_image_sees_a_half_turn_with_the_type():
    pts = [(7 * i + 5, 100) for i in range(20)]
    rows_i = [(x, y, 92 if k % 2 else 272, "ending" if k % 2 else "bifurcation")
              for k, (x, y) in enumerate(pts)]
    _, angles = cx.compare_image(_rows(pts), rows_i)
    assert [d for d, _e, g in angles if g == "same type"] == [2] * 10
    assert [d for d, _e, g in angles if g == "ending and bifurcation"] == [-178] * 10
    exact = [r + (r[2] + 0.5,) for r in rows_i]
    _, angles = cx.compare_image(_rows(pts), exact)
    assert [e for _d, e, g in angles if g == "same type"] == [2.5] * 10


# ------------------------------------------------------------------ the run
def _top(n=12):
    """Points in the top rows of the image, so a flip of y moves them far."""
    return [(7 * i + 5, 10 + (i % 3)) for i in range(n)]


def test_run_publishes_reproduces_and_keeps_a_different_result_apart(tmp_path):
    derived = tmp_path / "derived"
    _extraction_dirs(derived, {"s_1": [(x, y, 90, "RIG") for x, y in _top()]},
                     {"s_1": [(x + 1, y, 192, 1) for x, y in _top()]})
    res = cx.run(REPO, SUBSET, str(derived))
    assert res["outcome"] == "published"
    r = res["record"]["result"]
    assert r["gate"]["passed"] and r["median_nearest_px"]["median_over_images"] == 1.0
    assert r["angle_difference"]["same type"]["within_15_deg"] == 12
    assert res["record"]["record"]["provisional"] is True
    assert cx.run(REPO, SUBSET, str(derived))["outcome"] == "reproduced"

    path = cx.record_path(str(derived), SUBSET)
    with open(path) as fp:
        kept = json.load(fp)
    kept["result"]["images"] = 0
    with open(path, "w") as fp:
        json.dump(kept, fp)
    assert cx.run(REPO, SUBSET, str(derived))["outcome"] == "differs"
    assert os.path.isfile(path + ".differs")
    with open(path) as fp:
        assert json.load(fp)["result"]["images"] == 0


def test_run_fails_the_gate_on_a_flip_of_y(tmp_path):
    derived = tmp_path / "derived"
    _extraction_dirs(derived, {"s_1": [(x, y, 90, "RIG") for x, y in _top()]},
                     {"s_1": [(x, H - y, 192, 1) for x, y in _top()]})
    gate = cx.run(REPO, SUBSET, str(derived))["record"]["result"]["gate"]
    # No pair lies within the angle radius, so the angle cannot pass either.
    assert (gate["position_passed"], gate["angle_passed"], gate["passed"]) == (
        False, False, False)


def test_run_fails_the_gate_on_a_turned_angle(tmp_path):
    derived = tmp_path / "derived"
    # byte 213 is 299.53 degrees, 119.53 after the half turn: 30 from 90
    _extraction_dirs(derived, {"s_1": [(x, y, 90, "RIG") for x, y in _top()]},
                     {"s_1": [(x, y, 213, 1) for x, y in _top()]})
    gate = cx.run(REPO, SUBSET, str(derived))["record"]["result"]["gate"]
    assert (gate["position_passed"], gate["angle_passed"], gate["passed"]) == (
        True, False, False)


def test_run_refuses_a_changed_template(tmp_path):
    derived = tmp_path / "derived"
    _extraction_dirs(derived, {"s_1": [(x, y, 90, "RIG") for x, y in _top()]},
                     {"s_1": [(x, y, 192, 1) for x, y in _top()]})
    with open(derived / "minutiae" / "s_A_iso-extract" / "s_1.xyt", "ab") as fp:
        fp.write(b"1 1 1 1\n")
    with pytest.raises(ValueError, match="differ from"):
        cx.run(REPO, SUBSET, str(derived))
