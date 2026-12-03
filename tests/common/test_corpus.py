"""A subset from its manifest id, held to the checksum list it carries.

`corpus.resolve_subset()` turns `<competition>/<subset>` into a directory through a
manifest and `corpus.verify_images()` holds that directory to the per-file
checksum list the manifest names by digest. What could be wrong: a list
that is not the one the manifest digests; a file that is not the one the
list digests; a file the list names that is not there; a file that is there
and not in the list; a field whose status forbids reading it.

Every manifest, list and file below is written by the test into a temporary
directory. The files are a few bytes of text with an image's extension: no
image, no minutia, nothing from a corpus.
"""

import hashlib
import json
import os

import pytest

from implementation.common import corpus

SUBSET = "fvc2002/DB1_T"
SHA256_DIGITS = 64    # hexadecimal digits of a sha256
FILES = {"a_1.tif": b"first", "a_2.tif": b"second", "b_1.tif": b"third"}
LIST_RELATIVE_PATH = "manifests/checksums/fvc2002/DB1_T.sha256"


def test_subset_resolves_the_directory_and_the_list(tmp_path):
    repo_root, subset_directory = make_fake_tree(str(tmp_path))
    resolved = corpus.resolve_subset(repo_root, SUBSET)
    assert resolved["subset_id"] == SUBSET
    assert os.path.samefile(resolved["subset_dir"], subset_directory)
    assert resolved["checksum_list"]["entries"] == len(FILES)
    assert resolved["checksum_list"]["expected"]["a_2.tif"] == _compute_sha256(b"second")
    assert resolved["corpus_manifest"]["path"] == "manifests/MAN-fvc2002.v1.json"


def test_subset_refuses_a_list_the_manifest_does_not_digest(tmp_path):
    repo_root, _ = make_fake_tree(str(tmp_path), list_digest="0" * SHA256_DIGITS)
    with pytest.raises(ValueError, match="manifest says"):
        corpus.resolve_subset(repo_root, SUBSET)


def test_subset_refuses_a_conflict_field(tmp_path):
    repo_root, _ = make_fake_tree(str(tmp_path), root_status="CONFLICT")
    with pytest.raises(ValueError, match="CONFLICT"):
        corpus.resolve_subset(repo_root, SUBSET)


def test_verify_images_passes_the_directory_the_list_describes(tmp_path):
    repo_root, _ = make_fake_tree(str(tmp_path))
    resolved = corpus.resolve_subset(repo_root, SUBSET)
    assert corpus.verify_images(resolved) == len(FILES)
    assert corpus.verify_images(resolved, ["b_1.tif"]) == 1


def test_verify_images_catches_a_changed_byte(tmp_path):
    repo_root, subset_directory = make_fake_tree(str(tmp_path))
    with open(os.path.join(subset_directory, "a_2.tif"), "wb") as file:
        file.write(b"secona")
    resolved = corpus.resolve_subset(repo_root, SUBSET)
    with pytest.raises(ValueError, match="a_2.tif: sha256"):
        corpus.verify_images(resolved)


def test_verify_images_catches_a_missing_file(tmp_path):
    repo_root, subset_directory = make_fake_tree(str(tmp_path))
    os.remove(os.path.join(subset_directory, "b_1.tif"))
    resolved = corpus.resolve_subset(repo_root, SUBSET)
    with pytest.raises(ValueError, match="not in the directory"):
        corpus.verify_images(resolved)


def test_verify_images_catches_a_file_the_list_does_not_name(tmp_path):
    repo_root, subset_directory = make_fake_tree(str(tmp_path))
    with open(os.path.join(subset_directory, "c_1.tif"), "wb") as file:
        file.write(b"stray")
    resolved = corpus.resolve_subset(repo_root, SUBSET)
    with pytest.raises(ValueError, match="absent from the checksum list"):
        corpus.verify_images(resolved)
    with pytest.raises(ValueError, match="absent from the checksum list"):
        corpus.verify_images(resolved, ["c_1.tif"])


def make_fake_tree(root, list_digest=None, root_status="VERIFIED"):
    """A repository root with one manifest and one list, and a corpus root
    with one subset holding `FILES`."""
    repo_root = os.path.join(root, "repo")
    subset_directory = os.path.join(root, "corpus", "Dbs", "Db1_t")
    os.makedirs(os.path.join(repo_root, "manifests", "checksums", "fvc2002"))
    os.makedirs(subset_directory)
    digest = _write_checksum_list(repo_root, _write_files(subset_directory))
    manifest = {
        "distribution": {"root": {"value": os.path.join(root, "corpus"),
                                  "status": root_status}},
        "subsets": {SUBSET: {
            "path": {"value": "Dbs/Db1_t", "status": "VERIFIED"},
            "checksums": {"value": LIST_RELATIVE_PATH, "status": "VERIFIED",
                          "sha256": list_digest or digest}}},
    }
    with open(os.path.join(repo_root, "manifests", "MAN-fvc2002.v1.json"), "w",
              encoding="utf-8") as file:
        json.dump(manifest, file)
    return repo_root, subset_directory


def _write_files(subset_directory):
    """Write `FILES` into the subset directory; return the lines of their checksum list."""
    lines = []
    for name in sorted(FILES):
        with open(os.path.join(subset_directory, name), "wb") as file:
            file.write(FILES[name])
        lines.append("%s  %s\n" % (_compute_sha256(FILES[name]), name))
    return lines


def _write_checksum_list(repo_root, lines):
    """Write the checksum list; return its sha256."""
    with open(os.path.join(repo_root, LIST_RELATIVE_PATH), "w", encoding="ascii") as file:
        file.write("".join(lines))
    with open(os.path.join(repo_root, LIST_RELATIVE_PATH), "rb") as file:
        return _compute_sha256(file.read())


def _compute_sha256(content):
    return hashlib.sha256(content).hexdigest()
