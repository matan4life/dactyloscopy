"""The files of a run: where a run keeps them, write a JSON file and a
csv.gz table, read a csv.gz table back, settle a new run directory against
the kept one, read the kept ground truth, and name the CPU of the machine.
"""
import csv
import gzip
import hashlib
import io
import json
import os
import shutil

from implementation.common import corpus


def recs_dir(derived_root, kind, subset_id):
    """The directory of the run of one kind on one subset under `derived/`."""
    return os.path.join(derived_root, "recs", kind, subset_id.replace("/", "_"))


def write_json(path, obj):
    with open(path, "w", encoding="utf-8", newline="\n") as fp:
        json.dump(obj, fp, indent=1, sort_keys=True)
        fp.write("\n")


def write_csv_gz(path, fields, rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k) for k in fields})
    data = buf.getvalue().encode("utf-8")
    with open(path, "wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as fp:
            fp.write(data)
    return hashlib.sha256(data).hexdigest()


def settle(out, partial):
    """`published`, `reproduced` (the kept result is the same) or `differs`
    (the new files go to `<out>.differs`)."""
    if not os.path.exists(out):
        os.rename(partial, out)
        return "published"
    with open(os.path.join(out, "record.json"), encoding="utf-8") as a, \
            open(os.path.join(partial, "record.json"), encoding="utf-8") as b:
        same = json.load(a)["result"] == json.load(b)["result"]
    if same:
        shutil.rmtree(partial)
        return "reproduced"
    if os.path.exists(out + ".differs"):
        shutil.rmtree(out + ".differs")
    os.rename(partial, out + ".differs")
    return "differs"


def read_csv_gz(path, sha256):
    """The rows of a csv.gz whose content digests to `sha256`."""
    with gzip.open(path, "rb") as fp:
        raw = fp.read()
    got = hashlib.sha256(raw).hexdigest()
    if got != sha256:
        raise ValueError("%s: the content digests to %s, its record says %s"
                         % (path, got, sha256))
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))


def cpu_model():
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as fp:
            for ln in fp:
                if ln.startswith("model name"):
                    return ln.split(":", 1)[1].strip()
    except OSError:
        pass
    return None


def read_ground_truth(derived_root, subset_id):
    """The kept outputs of the E0 run on one subset: `record`, `pairs`,
    `true_pairs` and `grid_pairs`, and the sha256 of the record."""
    d = recs_dir(derived_root, "gt", subset_id)
    out = {}
    for name in ("record", "pairs", "true_pairs", "grid_pairs"):
        with open(os.path.join(d, name + ".json"), encoding="utf-8") as fp:
            out[name] = json.load(fp)
    out["record_sha256"] = corpus.sha256_of(os.path.join(d, "record.json"))
    return out
