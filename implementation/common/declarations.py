"""A declaration in `experiments/` and the records that its [sources] name.

A run refuses a declaration that the owner has not approved, unless the run
only checks the code, and a source that does not digest to the sha256 of
[sources].
"""
import hashlib
import json
import os
import tomllib

from implementation.common import corpus


def read(repo_root, path, approved=True):
    """The declaration at `path` and its sha256. Refuses a declaration that
    the owner has not approved, unless `approved` is False."""
    with open(os.path.join(repo_root, path), "rb") as fp:
        raw = fp.read()
    decl = tomllib.loads(raw.decode("utf-8"))
    if approved and decl["declaration"]["status"] != "approved":
        raise ValueError("%s: status is %r, not 'approved'"
                         % (path, decl["declaration"]["status"]))
    return decl, {"path": path, "sha256": hashlib.sha256(raw).hexdigest()}


def source_path(repo_root, derived_root, path):
    """A path of [sources]: under LABDATA when it starts with derived/, else
    in the repository."""
    head, _, rest = path.partition("/")
    if head == "derived":
        return os.path.join(derived_root, rest)
    return os.path.join(repo_root, path)


def check_sources(decl, repo_root, derived_root, names):
    """Each named source must digest to the sha256 of [sources]. Returns
    {name: sha256}."""
    src = decl["sources"]
    out = {}
    for name in names:
        path = source_path(repo_root, derived_root, src[name])
        got = corpus.sha256_of(path)
        if got != src[name + "_sha256"]:
            raise ValueError("%s: %s digests to %s, the declaration says %s"
                             % (name, src[name], got, src[name + "_sha256"]))
        out[name] = got
    return out


def read_source(decl, repo_root, derived_root, name):
    with open(source_path(repo_root, derived_root, decl["sources"][name]),
              encoding="utf-8") as fp:
        return json.load(fp)
