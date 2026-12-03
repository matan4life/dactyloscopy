"""Tests for `implementation/common/declarations.py`. Made-up files only."""
import hashlib
import json

import pytest

from implementation.common import declarations

SHA256_DIGITS = 64    # hexadecimal digits of a sha256


def test_a_declaration_that_is_not_approved_stops_the_run(tmp_path):
    path, sha256 = _write(tmp_path, "draft")
    with pytest.raises(ValueError, match="not 'approved'"):
        declarations.read(str(tmp_path), path)
    declaration, declaration_file = declarations.read_without_approval(str(tmp_path), path)
    assert declaration["declaration"]["status"] == "draft"
    assert declaration_file == {"path": path, "sha256": sha256}


def test_a_source_must_digest_to_its_sha256(tmp_path):
    derived = tmp_path / "derived"
    derived.mkdir()
    (derived / "r.json").write_text(json.dumps({"a": 1}), encoding="utf-8")
    sha256 = hashlib.sha256((derived / "r.json").read_bytes()).hexdigest()
    declaration = {"sources": {"r": "derived/r.json", "r_sha256": sha256}}
    roots = declarations.Roots(str(tmp_path), str(derived))
    assert declarations.check_sources(declaration, roots, ["r"]) == {"r": sha256}
    assert declarations.read_source(declaration, roots, "r") == {"a": 1}
    declaration["sources"]["r_sha256"] = "0" * SHA256_DIGITS
    with pytest.raises(ValueError, match="digests"):
        declarations.check_sources(declaration, roots, ["r"])


def _write(root, status):
    path = root / "experiments" / "X.toml"
    path.parent.mkdir(exist_ok=True)
    path.write_text('[declaration]\nstatus = "%s"\n' % status, encoding="utf-8")
    return "experiments/X.toml", hashlib.sha256(path.read_bytes()).hexdigest()
