"""Where a subset is and what it holds, from its manifest id and nothing else.

A dataset is addressed by its manifest id, `<competition>/<subset>`, never by
a path written in code. This module turns the id into a directory through
`MAN-fvc2002.v1` - `distribution.root` names `$LABDATA` and
`subsets.<id>.path` the directory under it - and into the per-file checksum
list the manifest carries beside it, checked against the digest the manifest
records for the list before a line of it is used. `verify_images()` then
holds a directory to that list, so that an instrument given the directory
can be shown to have read the subset and not a directory that merely has
its name.

Three callers: `matching.resolve()`, which adds the comparison lists and the
tools to what this returns; the command form of every instrument that takes
a subset, which verifies the images before the instrument reads one; and
`corpus_inventory`, which measures every subset the manifest lists.
`REF-014` decision 7 is implemented in `read_field()`: a field whose status
is CONFLICT is never read.
"""
import hashlib
import json
import os

UNREADABLE = ("CONFLICT",)
CHUNK_SHIFT = 20    # a file is digested in chunks of 1 << 20 bytes


def list_subset_ids(repo_root):
    """Every subset id `MAN-fvc2002.v1` lists, in the manifest's order."""
    _, manifest = _read_corpus_manifest(repo_root)
    return list(manifest["subsets"])


def resolve_subset(repo_root, subset_id):
    """The subset's directory and checksum list, from `MAN-fvc2002.v1`.

    Returns the manifest by path and digest and as loaded, the id, the
    corpus root the manifest resolves to, the subset directory under it, and
    the checksum list by path, digest, entry count and the expected digest
    of every file it names. The list is checked against the digest the
    manifest records for it here; the files are checked against the list by
    `verify_images()`."""
    manifest_path, manifest = _read_corpus_manifest(repo_root)
    corpus_root = _resolve_corpus_root(manifest)
    subset_relative_path, _ = read_field(manifest, "subsets", subset_id, "path")
    subset_directory = os.path.join(corpus_root, subset_relative_path)
    checksum_list = _read_checksum_list(repo_root, manifest, subset_id)
    return {
        "corpus_manifest": {"path": "manifests/MAN-fvc2002.v1.json",
                            "sha256": compute_sha256(manifest_path)},
        "manifest": manifest,
        "subset_id": subset_id, "corpus_root": corpus_root, "subset_dir": subset_directory,
        "checksum_list": checksum_list,
    }


def _read_corpus_manifest(repo_root):
    """The path of `MAN-fvc2002.v1` and its content."""
    manifest_path = os.path.join(repo_root, "manifests", "MAN-fvc2002.v1.json")
    return manifest_path, read_json(manifest_path)


def _resolve_corpus_root(manifest):
    root_declared, _ = read_field(manifest, "distribution", "root")
    corpus_root = os.path.expandvars(root_declared)
    if "$" in corpus_root:
        raise ValueError("the corpus root %r did not resolve; LABDATA is not "
                         "set" % root_declared)
    return corpus_root


def _read_checksum_list(repo_root, manifest, subset_id):
    """The checksum list of the subset: its path, digest, entry count and
    the expected digest of each file. Refuses a list that does not digest
    to the sha256 of the manifest."""
    # The set's identity is the digest of its per-file checksum list, which
    # the manifest carries beside the list's path.
    list_relative_path, _ = read_field(manifest, "subsets", subset_id, "checksums")
    list_path = os.path.join(repo_root, list_relative_path)
    list_sha256_declared = manifest["subsets"][subset_id]["checksums"]["sha256"]
    list_sha256 = compute_sha256(list_path)
    if list_sha256 != list_sha256_declared:
        raise ValueError("%s: sha256 %s, manifest says %s"
                         % (list_relative_path, list_sha256, list_sha256_declared))
    expected = _read_expected_digests(list_path)
    return {"path": list_relative_path, "sha256": list_sha256,
            "entries": len(expected), "expected": expected}


def _read_expected_digests(list_path):
    """{file name: sha256} from the lines of a checksum list."""
    expected = {}
    with open(list_path, encoding="ascii") as file:
        for line in file:
            digest, name = line.split()
            expected[name] = digest
    return expected


def verify_images(resolved, names=None):
    """Every named image in the subset directory digests to what the
    checksum list says, or the caller stops.

    `names` is the list of files an instrument will read; with `names` left
    out, every `.tif` in the directory is checked and the directory must
    hold exactly the files the list names, no more and no fewer, which is
    what an instrument that lists the directory itself will read. Returns
    the number of files verified."""
    expected = resolved["checksum_list"]["expected"]
    if names is None:
        names = _list_directory_images(resolved, expected)
    for name in names:
        _verify_image(resolved, expected, name)
    return len(names)


def _list_directory_images(resolved, expected):
    """Every `.tif` of the subset directory, sorted. Refuses a directory
    that lacks a file of the checksum list."""
    names = sorted(file_name for file_name in os.listdir(resolved["subset_dir"])
                   if file_name.lower().endswith(".tif"))
    missing = sorted(set(expected) - set(names))
    if missing:
        raise ValueError("%s: %d files the checksum list names are not "
                         "in the directory, the first %s"
                         % (resolved["subset_id"], len(missing), missing[0]))
    return names


def _verify_image(resolved, expected, name):
    if name not in expected:
        raise ValueError("%s is absent from the checksum list %s"
                         % (name, resolved["checksum_list"]["path"]))
    got = compute_sha256(os.path.join(resolved["subset_dir"], name))
    if got != expected[name]:
        raise ValueError("%s: sha256 %s, the checksum list says %s"
                         % (name, got, expected[name]))


def read_field(manifest, *path):
    """Read a value-and-status field, refusing a CONFLICT.

    `REF-014` decision 7: a field whose status is CONFLICT is never read. A
    run that needs such a field cannot proceed, and says so, rather than
    proceeding on a default."""
    node = manifest
    for key in path:
        node = node[key]
    status = node.get("status")
    if status in UNREADABLE:
        raise ValueError("%s has status %s and may not be read"
                         % ("/".join(path), status))
    return node["value"], status


def compute_sha256(path):
    sha256 = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1 << CHUNK_SHIFT), b""):
            sha256.update(chunk)
    return sha256.hexdigest()


def read_json(path):
    """The content of the JSON file at `path`."""
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def make_pair_head(pair_index, pair_record):
    """The pair, a, b and finger fields of the rows of one pair."""
    return {"pair": pair_index, "a": pair_record["a"], "b": pair_record["b"],
            "finger": parse_finger(pair_record["a"])}


def parse_finger(name):
    return name.split("_")[0]


def parse_impression(name):
    return int(os.path.splitext(name)[0].split("_")[1])
