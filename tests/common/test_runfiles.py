"""Tests for `implementation/common/runfiles.py`. Made-up files only."""
import hashlib

import pytest

from implementation.common import runfiles


def test_a_file_must_digest_to_its_record(tmp_path):
    path = str(tmp_path / "x.csv.gz")
    sha = runfiles.write_csv_gz(path, ("a", "b"), [{"a": 1, "b": 2}])
    assert runfiles.read_csv_gz(path, sha) == [{"a": "1", "b": "2"}]
    with pytest.raises(ValueError, match="digests"):
        runfiles.read_csv_gz(path, "0" * 64)


def test_the_ground_truth_is_read_from_its_run_directory(tmp_path):
    d = tmp_path / "recs" / "gt" / "fvc2002_DB1_B"
    d.mkdir(parents=True)
    assert runfiles.recs_dir(str(tmp_path), "gt", "fvc2002/DB1_B") == str(d)
    for name in ("record", "pairs", "true_pairs", "grid_pairs"):
        runfiles.write_json(str(d / (name + ".json")), {"name": name})
    got = runfiles.read_ground_truth(str(tmp_path), "fvc2002/DB1_B")
    assert got["pairs"] == {"name": "pairs"}
    assert got["record_sha256"] == hashlib.sha256((d / "record.json").read_bytes()).hexdigest()
