"""Tests for `implementation/common/declarations.py`. Made-up files only."""
import hashlib
import json

import pytest

from implementation.common import declarations


def _write(root, status):
    path = root / "experiments" / "X.toml"
    path.parent.mkdir(exist_ok=True)
    path.write_text('[declaration]\nstatus = "%s"\n' % status, encoding="utf-8")
    return "experiments/X.toml", hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_declaration_that_is_not_approved_stops_the_run(tmp_path):
    path, sha = _write(tmp_path, "draft")
    with pytest.raises(ValueError, match="not 'approved'"):
        declarations.read(str(tmp_path), path)
    decl, ref = declarations.read(str(tmp_path), path, approved=False)
    assert decl["declaration"]["status"] == "draft"
    assert ref == {"path": path, "sha256": sha}


def test_a_source_must_digest_to_its_sha256(tmp_path):
    derived = tmp_path / "derived"
    derived.mkdir()
    (derived / "r.json").write_text(json.dumps({"a": 1}), encoding="utf-8")
    sha = hashlib.sha256((derived / "r.json").read_bytes()).hexdigest()
    decl = {"sources": {"r": "derived/r.json", "r_sha256": sha}}
    assert declarations.check_sources(decl, str(tmp_path), str(derived), ["r"]) == {"r": sha}
    assert declarations.read_source(decl, str(tmp_path), str(derived), "r") == {"a": 1}
    decl["sources"]["r_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="digests"):
        declarations.check_sources(decl, str(tmp_path), str(derived), ["r"])
