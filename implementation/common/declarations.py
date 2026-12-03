"""A declaration in `experiments/` and the records that its [sources] name.

A run refuses a declaration that the owner has not approved, unless the run
only checks the code, and a source that does not digest to the sha256 of
[sources].
"""
import hashlib
import os
import tomllib
from typing import NamedTuple

from implementation.common import corpus


class Roots(NamedTuple):
    """The repository root and the derived-data root that a path of
    [sources] resolves against."""
    repo_root: str
    derived_root: str


def read(repo_root, path):
    """The declaration at `path` and its sha256. Refuses a declaration that
    the owner has not approved."""
    declaration, declaration_file = read_without_approval(repo_root, path)
    if declaration["declaration"]["status"] != "approved":
        raise ValueError("%s: status is %r, not 'approved'"
                         % (path, declaration["declaration"]["status"]))
    return declaration, declaration_file


def read_without_approval(repo_root, path):
    """The declaration at `path` and its sha256, whatever its status: for a
    run that only checks the code."""
    with open(os.path.join(repo_root, path), "rb") as file:
        raw = file.read()
    declaration = tomllib.loads(raw.decode("utf-8"))
    return declaration, {"path": path, "sha256": hashlib.sha256(raw).hexdigest()}


def check_sources(declaration, roots, names):
    """Each named source must digest to the sha256 of [sources], its path
    resolved against the Roots `roots`. Returns {name: sha256}."""
    sources = declaration["sources"]
    out = {}
    for name in names:
        path = resolve_source_path(roots, sources[name])
        got = corpus.compute_sha256(path)
        if got != sources[name + "_sha256"]:
            raise ValueError("%s: %s digests to %s, the declaration says %s"
                             % (name, sources[name], got, sources[name + "_sha256"]))
        out[name] = got
    return out


def read_source(declaration, roots, name):
    """The content of the JSON source `name` of [sources], its path resolved
    against the Roots `roots`."""
    return corpus.read_json(resolve_source_path(roots, declaration["sources"][name]))


def resolve_source_path(roots, path):
    """A path of [sources]: under LABDATA when it starts with derived/, else
    in the repository."""
    head, _, rest = path.partition("/")
    if head == "derived":
        return os.path.join(roots.derived_root, rest)
    return os.path.join(roots.repo_root, path)
