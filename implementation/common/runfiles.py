"""The files of a run: write a JSON file and a csv.gz table, read a csv.gz
table back, settle a new run directory against the kept one, and name the
CPU of the machine.
"""
import csv
import gzip
import hashlib
import io
import json
import os
import shutil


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
