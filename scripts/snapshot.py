"""A snapshot of the derived data, to check that a refactor changes no
result (docs/experiments.md).

Usage: python3 scripts/snapshot.py take <name>
       python3 scripts/snapshot.py compare <name-a> <name-b>

`take` walks $LABDATA/derived, except `snapshots/`, and writes
`snapshots/<name>.json`: for each `record.json` the sha256 of its `result`
block (or, when it has none, of the record without the keys that name the
code, the machine and the time), and for every other file the sha256 of its
bytes. `compare` lists what was added, removed or changed between two
snapshots; it exits 1 when anything differs.

Run it through `make snapshot NAME=...` and `make snapshot-compare A=... B=...`.
"""
import hashlib
import json
import os
import sys

VOLATILE = ("code", "created", "wall_seconds", "times", "manifests_verified_before_run",
            "record", "read_from", "declaration_note", "workers", "elapsed_seconds")


def _canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def record_digest(path):
    with open(path, encoding="utf-8") as fp:
        rec = json.load(fp)
    if isinstance(rec, dict) and "result" in rec:
        return "result", hashlib.sha256(_canon(rec["result"]).encode()).hexdigest()
    body = {k: v for k, v in rec.items() if k not in VOLATILE} if isinstance(rec, dict) else rec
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


def compare(derived, a, b):
    with open(os.path.join(derived, "snapshots", a + ".json"), encoding="utf-8") as fp:
        A = json.load(fp)
    with open(os.path.join(derived, "snapshots", b + ".json"), encoding="utf-8") as fp:
        B = json.load(fp)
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
