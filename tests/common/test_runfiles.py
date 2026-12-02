"""Tests for `implementation/common/runfiles.py`. Made-up rows only."""
import pytest

from implementation.common import runfiles


def test_a_file_must_digest_to_its_record(tmp_path):
    path = str(tmp_path / "x.csv.gz")
    sha = runfiles.write_csv_gz(path, ("a", "b"), [{"a": 1, "b": 2}])
    assert runfiles.read_csv_gz(path, sha) == [{"a": "1", "b": "2"}]
    with pytest.raises(ValueError, match="digests"):
        runfiles.read_csv_gz(path, "0" * 64)
