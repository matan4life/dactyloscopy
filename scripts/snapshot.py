"""A snapshot of the derived data, to check that a refactor changes no
result (docs/experiments.md).

Usage: python3 scripts/snapshot.py take <name>
       python3 scripts/snapshot.py compare <name-a> <name-b>

`take` walks $LABDATA/derived, except `snapshots/`, and writes
`snapshots/<name>.json`: for each `record.json` the sha256 of its `result`
block (or, when it has none, of the record without the keys that name the
code, the machine and the time), and for every other file the sha256 of its
bytes. `compare` lists what was added, removed or changed between two
snapshots; it exits 1 when anything differs. It also compares the run
directories that `make rerun-all` moved into the sessions of the same names:
the `result` block of each `results.json`, or the record without its run id,
revision and code hashes.

Run it through `make snapshot NAME=...` and `make snapshot-compare A=... B=...`.
"""
import hashlib
import json
import os
import re
import sys

VOLATILE = ("code", "created", "wall_seconds", "times", "manifests_verified_before_run",
            "record", "read_from", "declaration_note", "workers", "elapsed_seconds")
RUN_VOLATILE = VOLATILE + ("run_id", "code_revision", "dirty", "sources", "sources_sha256",
                           "kernels", "descriptor_kernel", "prefilter_kernel",
                           "references_kernel")
RUN_NAME = re.compile(r"^(\d+)-\d{8}-(.+)-[0-9a-f]{7,40}$")


def _canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def record_digest(path, volatile=VOLATILE):
    with open(path, encoding="utf-8") as fp:
        rec = json.load(fp)
    if isinstance(rec, dict) and "result" in rec:
        return "result", hashlib.sha256(_canon(rec["result"]).encode()).hexdigest()
    body = {k: v for k, v in rec.items() if k not in volatile} if isinstance(rec, dict) else rec
    return "record", hashlib.sha256(_canon(body).encode()).hexdigest()


def file_digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for block in iter(lambda: fp.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def take(derived, name):
    out = {}
    for root, dirs, files in os.walk(derived):
        rel = os.path.relpath(root, derived)
        if rel == "snapshots" or rel.startswith("snapshots" + os.sep):
            dirs[:] = []
            continue
        dirs.sort()
        for f in sorted(files):
            path = os.path.join(root, f)
            key = os.path.relpath(path, derived).replace(os.sep, "/")
            if f == "record.json":
                kind, digest = record_digest(path)
            else:
                kind, digest = "file", file_digest(path)
            out[key] = {"kind": kind, "sha256": digest}
    d = os.path.join(derived, "snapshots")
    os.makedirs(d, exist_ok=True)
    target = os.path.join(d, name + ".json")
    if os.path.exists(target):
        raise SystemExit("%s exists; take the snapshot under another name" % target)
    with open(target, "w", encoding="utf-8", newline="\n") as fp:
        json.dump(out, fp, indent=0, sort_keys=True)
        fp.write("\n")
    print("%d entries: %s" % (len(out), target))


def list_run_digests(derived, session):
    """The digest of each file in the run directories of the session, keyed
    by the run name without its date and revision."""
    runs = os.path.join(derived, "snapshots", session, "runs")
    digests = {}
    if not os.path.isdir(runs):
        return digests
    for name in sorted(os.listdir(runs)):
        digests.update(digest_run(os.path.join(runs, name), strip_run_name(name)))
    return digests


def strip_run_name(name):
    """`17-20261202-fvc2002_DB1_B-E1-b1d2a3a` -> `17-fvc2002_DB1_B-E1`."""
    match = RUN_NAME.match(name)
    return name if match is None else "%s-%s" % match.groups()


def digest_run(run_dir, run_name):
    digests = {}
    for root, dirs, files in os.walk(run_dir):
        dirs.sort()
        for f in sorted(files):
            path = os.path.join(root, f)
            rel = os.path.relpath(path, run_dir).replace(os.sep, "/")
            digests["session/runs/%s/%s" % (run_name, rel)] = digest_run_file(path)
    return digests


def digest_run_file(path):
    if os.path.basename(path) == "results.json":
        kind, digest = record_digest(path, RUN_VOLATILE)
    else:
        kind, digest = "file", file_digest(path)
    return {"kind": kind, "sha256": digest}


def compare(derived, a, b):
    with open(os.path.join(derived, "snapshots", a + ".json"), encoding="utf-8") as fp:
        A = json.load(fp)
    with open(os.path.join(derived, "snapshots", b + ".json"), encoding="utf-8") as fp:
        B = json.load(fp)
    A.update(list_run_digests(derived, a))
    B.update(list_run_digests(derived, b))
    added = sorted(set(B) - set(A))
    removed = sorted(set(A) - set(B))
    changed = sorted(k for k in set(A) & set(B) if A[k] != B[k])
    for title, keys in (("added", added), ("removed", removed), ("changed", changed)):
        print("%s: %d" % (title, len(keys)))
        for k in keys:
            print("  " + k)
    return 1 if added or removed or changed else 0


def main(argv):
    labdata = os.environ.get("LABDATA")
    if not labdata:
        print("LABDATA is not set.")
        return 2
    derived = os.path.join(labdata, "derived")
    if len(argv) == 3 and argv[1] == "take":
        take(derived, argv[2])
        return 0
    if len(argv) == 4 and argv[1] == "compare":
        return compare(derived, argv[2], argv[3])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
