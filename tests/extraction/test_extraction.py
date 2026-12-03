"""Tests for `implementation/extraction/extraction.py`, on synthetic inputs only.

The images are generated ridge fields. The run records are written by the
tests. No fingerprint and no template from a corpus enters this file.
"""
import hashlib
import json
import os
from typing import NamedTuple

import pytest
from PIL import Image

from implementation.extraction import extraction
from implementation.common import matching
from tests.synthetic import draw_ridges

SHA256_HEX_CHARACTERS = 64


class _Run(NamedTuple):
    """A run under runs/: its id, its subset and its extractor."""
    run_id: str
    subset_id: str
    extractor: str


def _write_run(repo_root, run, observation):
    """A run whose record gives the sha256 of its observation."""
    raw = _write_observation(repo_root, run, observation)
    _write_results(repo_root, run, hashlib.sha256(raw).hexdigest())


def _write_run_with_bad_digest(repo_root, run, observation):
    """A run whose record gives another sha256 than that of its observation."""
    _write_observation(repo_root, run, observation)
    _write_results(repo_root, run, "0" * SHA256_HEX_CHARACTERS)


def _write_observation(repo_root, run, observation):
    run_directory = repo_root / "runs" / run.run_id
    run_directory.mkdir(parents=True)
    raw = json.dumps(observation).encode()
    (run_directory / "observation.json").write_bytes(raw)
    return raw


def _write_results(repo_root, run, observation_sha256):
    record = {"dataset": {"id": run.subset_id}, "extractor": run.extractor,
              "observation": {"path": "observation.json", "sha256": observation_sha256}}
    (repo_root / "runs" / run.run_id / "results.json").write_text(json.dumps(record))


# ----------------------------------------------------------- the reference
def test_output_dir_names_subset_and_extractor():
    assert extraction.locate_output_dir("/d", "fvc2002/DB1_A", "mindtct") == os.path.join(
        "/d", "minutiae", "fvc2002_DB1_A_mindtct")


def test_reference_reads_the_matching_run(tmp_path):
    _write_run(tmp_path, _Run("r1", "s/A", "mindtct"), {"minutia_count": {"a.tif": 3}})
    _write_run(tmp_path, _Run("r2", "s/A", "iso-extract"),
               {"minutia_count": {"a.tif": 4}, "extractor_refusals": {}})
    reference_run = extraction.find_reference_run(str(tmp_path), "s/A", "iso-extract")
    assert reference_run["run"] == "runs/r2"
    assert reference_run["minutia_count"] == {"a.tif": 4}
    assert extraction.find_reference_run(str(tmp_path), "s/A", "mindtct")[
        "extractor_refusals"] == {}


def test_reference_reads_a_record_without_an_extractor_key(tmp_path):
    _write_run(tmp_path, _Run("r1", "s/A", "mindtct"), {"minutia_count": {"a.tif": 3}})
    path = tmp_path / "runs" / "r1" / "results.json"
    record = json.loads(path.read_text())
    del record["extractor"]
    record["tools"] = {"bozorth3": {}, "mindtct": {}}
    path.write_text(json.dumps(record))
    assert extraction.find_reference_run(str(tmp_path), "s/A", "mindtct")["run"] == "runs/r1"
    assert extraction.find_reference_run(str(tmp_path), "s/A", "iso-extract") is None


def test_reference_is_none_without_a_run(tmp_path):
    assert extraction.find_reference_run(str(tmp_path), "s/A", "mindtct") is None
    _write_run(tmp_path, _Run("r1", "s/B", "mindtct"), {"minutia_count": {}})
    assert extraction.find_reference_run(str(tmp_path), "s/A", "mindtct") is None


def test_reference_refuses_two_runs(tmp_path):
    _write_run(tmp_path, _Run("r1", "s/A", "mindtct"), {"minutia_count": {}})
    _write_run(tmp_path, _Run("r2", "s/A", "mindtct"), {"minutia_count": {}})
    with pytest.raises(ValueError, match="2 runs match"):
        extraction.find_reference_run(str(tmp_path), "s/A", "mindtct")


def test_reference_refuses_a_changed_observation(tmp_path):
    _write_run_with_bad_digest(tmp_path, _Run("r1", "s/A", "mindtct"), {"minutia_count": {}})
    with pytest.raises(ValueError, match="results.json says"):
        extraction.find_reference_run(str(tmp_path), "s/A", "mindtct")


def test_compare_counts_finds_every_difference():
    reference_run = {"minutia_count": {"a": 1, "b": 2, "c": 3},
                     "extractor_refusals": {"c": 3}}
    assert extraction.compare_counts({"a": 1, "b": 2, "c": 3}, {"c": 3}, reference_run) == []
    differences = extraction.compare_counts({"a": 1, "b": 5, "d": 0}, {}, reference_run)
    assert differences == ["c: in the reference, not extracted",
                           "d: extracted, not in the reference",
                           "b: 5 minutiae, the reference has 2",
                           "refusals [], the reference has [('c', 3)]"]


# ---------------------------------------------------------------- the files
def test_checksum_lines_skip_the_sums_and_the_record(tmp_path):
    (tmp_path / "b.xyt").write_bytes(b"1 2 3 4\n")
    (tmp_path / "a.xyt").write_bytes(b"")
    (tmp_path / extraction.SUMS).write_text("old")
    (tmp_path / extraction.RECORD).write_text("{}")
    lines = extraction.compute_checksum_lines(str(tmp_path)).splitlines()
    assert lines == [
        hashlib.sha256(b"").hexdigest() + "  a.xyt",
        hashlib.sha256(b"1 2 3 4\n").hexdigest() + "  b.xyt"]


def _write_partial(path, sums):
    path.mkdir()
    (path / extraction.SUMS).write_text(sums)
    return str(path)


def test_settle_publishes_then_reproduces(tmp_path):
    output_dir = str(tmp_path / "out")
    assert extraction.settle(output_dir, _write_partial(tmp_path / "p1", "s"), []) == "published"
    assert os.path.isdir(output_dir) and not os.path.exists(tmp_path / "p1")
    assert extraction.settle(output_dir, _write_partial(tmp_path / "p2", "s"), []) == "reproduced"
    assert not os.path.exists(tmp_path / "p2")


def test_settle_keeps_the_published_copy_when_bytes_differ(tmp_path):
    output_dir = str(tmp_path / "out")
    extraction.settle(output_dir, _write_partial(tmp_path / "p1", "s"), [])
    assert extraction.settle(output_dir, _write_partial(tmp_path / "p2", "t"), []) == "differs"
    assert (tmp_path / "out" / extraction.SUMS).read_text() == "s"
    assert (tmp_path / "out.differs" / extraction.SUMS).read_text() == "t"


def test_settle_rejects_on_a_failed_gate(tmp_path):
    output_dir = str(tmp_path / "out")
    assert extraction.settle(output_dir, _write_partial(tmp_path / "p1", "s"), ["a"]) == "rejected"
    assert not os.path.exists(output_dir)
    assert os.path.isdir(tmp_path / "out.rejected")


def test_provenance_is_provisional_unless_clean_and_known():
    environment = {"RUN_CODE_REVISION": "abc", "RUN_TREE_DIRTY": "0",
                   "RUN_BRANCH": "main", "RUN_IMAGE_ID": "sha256:1"}
    code, is_provisional = extraction.read_provenance(environment)
    assert code["dirty"] is False and not is_provisional
    assert extraction.read_provenance(dict(environment, RUN_TREE_DIRTY="7")) == (
        dict(code, dirty=True, dirty_files=7), True)
    assert extraction.read_provenance({})[1] is True


# ---------------------------------------------------------------- the tools
@pytest.fixture
def job(tmp_path):
    source, destination, work = tmp_path / "src", tmp_path / "dest", tmp_path / "work"
    for directory in (source, destination, work):
        directory.mkdir()
    Image.fromarray(draw_ridges(), "L").save(source / "s_1.tif", format="TIFF")
    extraction._JOB.clear()
    extraction._JOB.update({"subset_dir": str(source), "dest": str(destination),
                            "work": str(work), "flags": [],
                            "conversion": dict(matching.CONVERSION_DEFAULT)})
    yield destination
    extraction._JOB.clear()


@pytest.mark.parametrize("extractor", sorted(extraction.KEPT))
def test_extract_one_keeps_the_templates(job, extractor):
    extraction._JOB["extractor"] = extractor
    extracted = extraction._extract_one("s_1.tif")
    assert extracted["refused"] is False
    kept = sorted(os.listdir(job))
    assert kept == sorted("s_1" + extension for extension in extraction.KEPT[extractor])
    xyt = (job / "s_1.xyt").read_bytes()
    assert extracted["count"] == sum(1 for line in xyt.splitlines() if line.strip())
    first = {name: (job / name).read_bytes() for name in kept}
    extraction._extract_one("s_1.tif")
    assert {name: (job / name).read_bytes() for name in kept} == first
    assert os.listdir(os.path.join(extraction._JOB["work"], str(os.getpid()))) == []
