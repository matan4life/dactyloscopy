"""Tests for `implementation/common/runfiles.py`. Made-up files only."""
import hashlib

import pytest

from implementation.common import runfiles

SHA256_DIGITS = 64    # hexadecimal digits of a sha256


def test_a_file_must_digest_to_its_record(tmp_path):
    path = str(tmp_path / "x.csv.gz")
    sha256 = runfiles.write_gzip_csv(path, ("a", "b"), [{"a": 1, "b": 2}])
    assert runfiles.read_gzip_csv(path, sha256) == [{"a": "1", "b": "2"}]
    with pytest.raises(ValueError, match="digests"):
        runfiles.read_gzip_csv(path, "0" * SHA256_DIGITS)


def test_the_ground_truth_is_read_from_its_run_directory(tmp_path):
    output_dir = tmp_path / "recs" / "gt" / "fvc2002_DB1_B"
    output_dir.mkdir(parents=True)
    assert runfiles.locate_output_dir(str(tmp_path), "gt", "fvc2002/DB1_B") == str(output_dir)
    for name in ("record", "pairs", "true_pairs", "grid_pairs"):
        runfiles.write_json(str(output_dir / (name + ".json")), {"name": name})
    got = runfiles.read_ground_truth(str(tmp_path), "fvc2002/DB1_B")
    assert got["pairs"] == {"name": "pairs"}
    assert (got["record_sha256"]
            == hashlib.sha256((output_dir / "record.json").read_bytes()).hexdigest())


def test_a_crate_names_its_own_sources_and_those_of_its_path_crates():
    sources = runfiles.list_crate_sources("implementation/references/kernel")
    assert sources[:3] == ("implementation/references/kernel/Cargo.toml",
                           "implementation/references/kernel/Cargo.lock",
                           "implementation/references/kernel/src/hough.rs")
    assert "implementation/alignment/kernel_search/src/search.rs" in sources
    assert "implementation/alignment/kernel_search/Cargo.lock" not in sources
    assert sources.count("implementation/common/kernel/src/lib.rs") == 1


def test_a_crate_from_outside_the_tree_is_refused(monkeypatch, tmp_path):
    crate = tmp_path / "crate"
    crate.mkdir()
    (crate / "Cargo.toml").write_text('[dependencies]\nlibc = "0.2"\n', encoding="utf-8")
    monkeypatch.setattr(runfiles, "REPO_ROOT", str(tmp_path))
    with pytest.raises(ValueError, match="from outside the tree"):
        runfiles.list_crate_sources("crate")
