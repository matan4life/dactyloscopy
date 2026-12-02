"""Tests for `implementation/extraction/extraction.py`, on synthetic inputs only.

The images are generated ridge fields. The run records are written by the
tests. No fingerprint and no template from a corpus enters this file.
"""
import hashlib
import json
import os

import pytest
from PIL import Image

from implementation.extraction import extraction as x
from implementation.common import matching
from tests.synthetic import ridges


def _write_run(repo, run_id, subset_id, extractor, counts, refusals=None,
               bad_digest=False):
    d = repo / "runs" / run_id
    d.mkdir(parents=True)
    obs = {"minutia_count": counts}
    if refusals is not None:
        obs["extractor_refusals"] = refusals
    raw = json.dumps(obs).encode()
    (d / "observation.json").write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    res = {"dataset": {"id": subset_id}, "extractor": extractor,
           "observation": {"path": "observation.json",
                           "sha256": "0" * 64 if bad_digest else digest}}
    (d / "results.json").write_text(json.dumps(res))


# ----------------------------------------------------------- the reference
def test_output_dir_names_subset_and_extractor():
    assert x.output_dir("/d", "fvc2002/DB1_A", "mindtct") == os.path.join(
        "/d", "minutiae", "fvc2002_DB1_A_mindtct")


def test_reference_reads_the_matching_run(tmp_path):
    _write_run(tmp_path, "r1", "s/A", "mindtct", {"a.tif": 3})
    _write_run(tmp_path, "r2", "s/A", "iso-extract", {"a.tif": 4}, {})
    ref = x.reference(str(tmp_path), "s/A", "iso-extract")
    assert ref["run"] == "runs/r2"
    assert ref["minutia_count"] == {"a.tif": 4}
    assert x.reference(str(tmp_path), "s/A", "mindtct")[
        "extractor_refusals"] == {}


def test_reference_reads_a_record_without_an_extractor_key(tmp_path):
    _write_run(tmp_path, "r1", "s/A", "mindtct", {"a.tif": 3})
    path = tmp_path / "runs" / "r1" / "results.json"
    res = json.loads(path.read_text())
    del res["extractor"]
    res["tools"] = {"bozorth3": {}, "mindtct": {}}
    path.write_text(json.dumps(res))
    assert x.reference(str(tmp_path), "s/A", "mindtct")["run"] == "runs/r1"
    assert x.reference(str(tmp_path), "s/A", "iso-extract") is None


def test_reference_is_none_without_a_run(tmp_path):
    assert x.reference(str(tmp_path), "s/A", "mindtct") is None
    _write_run(tmp_path, "r1", "s/B", "mindtct", {})
    assert x.reference(str(tmp_path), "s/A", "mindtct") is None


def test_reference_refuses_two_runs(tmp_path):
    _write_run(tmp_path, "r1", "s/A", "mindtct", {})
    _write_run(tmp_path, "r2", "s/A", "mindtct", {})
    with pytest.raises(ValueError, match="2 runs match"):
        x.reference(str(tmp_path), "s/A", "mindtct")


def test_reference_refuses_a_changed_observation(tmp_path):
    _write_run(tmp_path, "r1", "s/A", "mindtct", {}, bad_digest=True)
    with pytest.raises(ValueError, match="results.json says"):
        x.reference(str(tmp_path), "s/A", "mindtct")


def test_compare_counts_finds_every_difference():
    ref = {"minutia_count": {"a": 1, "b": 2, "c": 3},
           "extractor_refusals": {"c": 3}}
    assert x.compare_counts({"a": 1, "b": 2, "c": 3}, {"c": 3}, ref) == []
    diff = x.compare_counts({"a": 1, "b": 5, "d": 0}, {}, ref)
    assert diff == ["c: in the reference, not extracted",
                    "d: extracted, not in the reference",
                    "b: 5 minutiae, the reference has 2",
                    "refusals [], the reference has [('c', 3)]"]


# ---------------------------------------------------------------- the files
def test_checksum_lines_skip_the_sums_and_the_record(tmp_path):
    (tmp_path / "b.xyt").write_bytes(b"1 2 3 4\n")
    (tmp_path / "a.xyt").write_bytes(b"")
    (tmp_path / x.SUMS).write_text("old")
    (tmp_path / x.RECORD).write_text("{}")
    lines = x.checksum_lines(str(tmp_path)).splitlines()
    assert lines == [
        hashlib.sha256(b"").hexdigest() + "  a.xyt",
        hashlib.sha256(b"1 2 3 4\n").hexdigest() + "  b.xyt"]


def _partial(path, sums):
    path.mkdir()
    (path / x.SUMS).write_text(sums)
    return str(path)


def test_settle_publishes_then_reproduces(tmp_path):
    out = str(tmp_path / "out")
    assert x.settle(out, _partial(tmp_path / "p1", "s"), []) == "published"
    assert os.path.isdir(out) and not os.path.exists(tmp_path / "p1")
    assert x.settle(out, _partial(tmp_path / "p2", "s"), []) == "reproduced"
    assert not os.path.exists(tmp_path / "p2")


def test_settle_keeps_the_published_copy_when_bytes_differ(tmp_path):
    out = str(tmp_path / "out")
    x.settle(out, _partial(tmp_path / "p1", "s"), [])
    assert x.settle(out, _partial(tmp_path / "p2", "t"), []) == "differs"
    assert (tmp_path / "out" / x.SUMS).read_text() == "s"
    assert (tmp_path / "out.differs" / x.SUMS).read_text() == "t"


def test_settle_rejects_on_a_failed_gate(tmp_path):
    out = str(tmp_path / "out")
    assert x.settle(out, _partial(tmp_path / "p1", "s"), ["a"]) == "rejected"
    assert not os.path.exists(out)
    assert os.path.isdir(tmp_path / "out.rejected")


def test_provenance_is_provisional_unless_clean_and_known():
    env = {"RUN_CODE_REVISION": "abc", "RUN_TREE_DIRTY": "0",
           "RUN_BRANCH": "main", "RUN_IMAGE_ID": "sha256:1"}
    code, provisional = x.provenance(env)
    assert code["dirty"] is False and not provisional
    assert x.provenance(dict(env, RUN_TREE_DIRTY="7")) == (
        dict(code, dirty=True, dirty_files=7), True)
    assert x.provenance({})[1] is True


# ---------------------------------------------------------------- the tools
@pytest.fixture
def job(tmp_path):
    src, dest, work = tmp_path / "src", tmp_path / "dest", tmp_path / "work"
    for d in (src, dest, work):
        d.mkdir()
    Image.fromarray(ridges(), "L").save(src / "s_1.tif", format="TIFF")
    x._JOB.clear()
    x._JOB.update({"subset_dir": str(src), "dest": str(dest),
                   "work": str(work), "flags": [],
                   "conversion": dict(matching.CONVERSION_DEFAULT)})
    yield dest
    x._JOB.clear()


@pytest.mark.parametrize("extractor", sorted(x.KEPT))
def test_extract_one_keeps_the_templates(job, extractor):
    x._JOB["extractor"] = extractor
    out = x._extract_one("s_1.tif")
    assert out["refused"] is False
    kept = sorted(os.listdir(job))
    assert kept == sorted("s_1" + e for e in x.KEPT[extractor])
    xyt = (job / "s_1.xyt").read_bytes()
    assert out["count"] == sum(1 for ln in xyt.splitlines() if ln.strip())
    first = {n: (job / n).read_bytes() for n in kept}
    x._extract_one("s_1.tif")
    assert {n: (job / n).read_bytes() for n in kept} == first
    assert os.listdir(os.path.join(x._JOB["work"], str(os.getpid()))) == []
