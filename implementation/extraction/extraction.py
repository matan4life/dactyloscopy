"""Minutia extraction that keeps every template outside the tree.

One run reads every image of one subset with one extractor. It writes the
templates to `$LABDATA/derived/minutiae/<subset>_<extractor>/`. A template is
biometric data, so the tree never holds one.

The extraction is the one `matching` does, but the templates are kept:

- `mindtct` reads a PNG. Its outputs are kept as written, except `.brw`,
  which is the binarised image.
- `iso-extract` reads a binary PGM. Its `.ist` is kept, and `iso_xyt.convert`
  writes a `.xyt` beside it under `matching.CONVERSION_DEFAULT`.

A directory is published whole or not at all. The run writes to
`<out>.partial`. It renames that directory to `<out>` only when the count of
every image equals the count in the reference run under `runs/`. When `<out>`
exists, the run is a reproduction: it compares the new templates with the
kept ones byte for byte and replaces nothing.
"""
import datetime
import hashlib
import json
import logging
import os
import shutil
import subprocess

from PIL import Image

from implementation.common import corpus, matching, pool
from implementation.extraction import iso_xyt

logger = logging.getLogger(__name__)

WORK = os.environ.get("EXTRACT_WORK", "/tmp/extract")
SERIAL_VAR = "EXTRACT_SERIAL"

KEPT = {
    "mindtct": (".dm", ".hcm", ".lcm", ".lfm", ".min", ".qm", ".xyt"),
    "iso-extract": (".ist", ".xyt"),
}
SUMS = "SHA256SUMS"
RECORD = "extraction.json"
MODULES = (
    "implementation/extraction/extraction.py",
    "implementation/common/matching.py",
    "implementation/common/corpus.py",
    "implementation/extraction/iso_xyt.py",
    "implementation/common/manifest_verify.py",
    "implementation/common/pool.py",
)


def output_dir(derived_root, subset_id, extractor):
    """The directory of one subset and one extractor under `derived/`."""
    return os.path.join(derived_root, "minutiae",
                        "%s_%s" % (subset_id.replace("/", "_"), extractor))


# ------------------------------------------------------------ the reference
def extractor_of(res):
    """The extractor a run record names.

    The two mindtct records of 2026-09-22 have no `extractor` key. Their
    `tools` block names the extractor beside the matcher."""
    if res.get("extractor"):
        return res["extractor"]
    others = sorted(set(res.get("tools", {})) - {matching.MATCHER})
    return others[0] if len(others) == 1 else None


def reference(repo_root, subset_id, extractor):
    """The counts of the run under `runs/` for this subset and extractor.

    Returns None when no run matches. Raises when two runs match, or when
    the observation does not digest to what its `results.json` says."""
    runs = os.path.join(repo_root, "runs")
    found = []
    for run_id in sorted(os.listdir(runs)) if os.path.isdir(runs) else []:
        path = os.path.join(runs, run_id, "results.json")
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as fp:
            res = json.load(fp)
        if (res.get("dataset", {}).get("id") == subset_id
                and extractor_of(res) == extractor):
            found.append((run_id, res))
    if not found:
        return None
    if len(found) > 1:
        raise ValueError("%s with %s: %d runs match: %s" % (
            subset_id, extractor, len(found), [r for r, _ in found]))
    run_id, res = found[0]
    obs_path = os.path.join(runs, run_id, res["observation"]["path"])
    got = corpus.sha256_of(obs_path)
    if got != res["observation"]["sha256"]:
        raise ValueError("%s: sha256 %s, results.json says %s"
                         % (obs_path, got, res["observation"]["sha256"]))
    with open(obs_path, encoding="utf-8") as fp:
        obs = json.load(fp)
    return {"run": "runs/" + run_id, "observation_sha256": got,
            "minutia_count": obs["minutia_count"],
            "extractor_refusals": obs.get("extractor_refusals", {})}


def compare_counts(counts, refusals, ref):
    """Every difference between this run and the reference, as text.

    An empty list means the same images, the same count for each image and
    the same refusals."""
    out = []
    want = ref["minutia_count"]
    for name in sorted(set(want) - set(counts)):
        out.append("%s: in the reference, not extracted" % name)
    for name in sorted(set(counts) - set(want)):
        out.append("%s: extracted, not in the reference" % name)
    for name in sorted(set(counts) & set(want)):
        if counts[name] != want[name]:
            out.append("%s: %d minutiae, the reference has %d"
                       % (name, counts[name], want[name]))
    want_ref = {k: int(v) for k, v in ref["extractor_refusals"].items()}
    got_ref = {k: int(v) for k, v in refusals.items()}
    if got_ref != want_ref:
        out.append("refusals %s, the reference has %s"
                   % (sorted(got_ref.items()), sorted(want_ref.items())))
    return out


# --------------------------------------------------------------- the files
def checksum_lines(directory):
    """`sha256sum` lines for every template file in `directory`, by name."""
    names = sorted(n for n in os.listdir(directory) if n not in (SUMS, RECORD))
    return "".join("%s  %s\n" % (corpus.sha256_of(os.path.join(directory, n)),
                                 n) for n in names)


def settle(out, partial, gate_failures):
    """Publish, reject or compare `partial`, and return what happened.

    - `rejected`: a gate failed. `partial` moves to `<out>.rejected`.
    - `published`: `out` did not exist. `partial` becomes `out`.
    - `reproduced`: `out` exists and its templates are byte-identical.
      `partial` is deleted.
    - `differs`: `out` exists and its templates differ. `partial` moves to
      `<out>.differs`. `out` is not touched."""
    def move(dst):
        if os.path.exists(dst):
            shutil.rmtree(dst)
        os.rename(partial, dst)

    if gate_failures:
        move(out + ".rejected")
        return "rejected"
    if not os.path.exists(out):
        os.rename(partial, out)
        return "published"
    with open(os.path.join(out, SUMS), encoding="ascii") as fp:
        kept = fp.read()
    with open(os.path.join(partial, SUMS), encoding="ascii") as fp:
        new = fp.read()
    if kept == new:
        shutil.rmtree(partial)
        return "reproduced"
    move(out + ".differs")
    return "differs"


def provenance(env=None):
    """The code block of the record, read from what the Makefile passes.

    The image has no git, so the host reads the revision and the dirty
    state. A missing value or a dirty tree makes the record provisional."""
    env = os.environ if env is None else env
    rev = env.get("RUN_CODE_REVISION") or None
    dirty_raw = env.get("RUN_TREE_DIRTY")
    dirty = None if dirty_raw in (None, "") else dirty_raw != "0"
    code = {"revision": rev, "dirty": dirty,
            "dirty_files": None if dirty is None else int(dirty_raw),
            "branch": env.get("RUN_BRANCH") or None,
            "image_id": env.get("RUN_IMAGE_ID") or None}
    provisional = rev is None or dirty is None or dirty
    return code, provisional


# ---------------------------------------------------------------- the work
_JOB = {}


def _extract_one(name):
    """One image to its kept templates in `_JOB["dest"]`."""
    stem = os.path.splitext(name)[0]
    wk = pool.scratch(_JOB["work"])
    img = Image.open(os.path.join(_JOB["subset_dir"], name)).convert("L")
    refused, stderr = False, b""
    if _JOB["extractor"] == "mindtct":
        png = os.path.join(wk, "a.png")
        img.save(png)
        run = subprocess.run(["mindtct"] + _JOB["flags"]
                             + [png, os.path.join(wk, "a")],
                             capture_output=True)
        if run.returncode:
            raise RuntimeError("mindtct exited %d on %s: %r"
                               % (run.returncode, name, run.stderr[:200]))
        stderr = run.stderr
        files = {ext: os.path.join(wk, "a" + ext) for ext in KEPT["mindtct"]}
        for ext, src in files.items():
            shutil.copyfile(src, os.path.join(_JOB["dest"], stem + ext))
        with open(files[".xyt"], "rb") as fp:
            count = sum(1 for line in fp.read().splitlines() if line.strip())
    else:
        pgm = os.path.join(wk, "a.pgm")
        img.save(pgm)
        ist = os.path.join(wk, "a.ist")
        run = subprocess.run(["iso-extract"] + _JOB["flags"] + [pgm, ist],
                             capture_output=True)
        stderr = run.stderr
        if run.returncode:
            refused, count = run.returncode, 0
        else:
            with open(ist, "rb") as fp:
                template = fp.read()
            xyt, count = iso_xyt.convert(template, img.size[1],
                                         **_JOB["conversion"])
            shutil.copyfile(ist, os.path.join(_JOB["dest"], stem + ".ist"))
            with open(os.path.join(_JOB["dest"], stem + ".xyt"), "wb") as fp:
                fp.write(xyt)
    for e in os.listdir(wk):
        os.remove(os.path.join(wk, e))
    return {"name": name, "count": count, "refused": refused,
            "stderr": stderr.decode("utf-8", "replace")}


def run(repo_root, subset_id, extractor, derived_root, work=None):
    """Extract one subset with one extractor. Returns the outcome and the
    record; the record is also written beside the templates."""
    if extractor not in KEPT:
        raise ValueError("extractor must be one of %s" % sorted(KEPT))
    work = work or WORK
    os.makedirs(work, exist_ok=True)
    res = matching.resolve(repo_root, subset_id, extractor)
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    digests = matching.check_binaries(res["tools"])
    corpus.verify_images(res)
    names = sorted(res["checksum_list"].pop("expected"))
    logger.info("%s: %d images verified against %s", subset_id, len(names),
                res["checksum_list"]["path"])
    ref = reference(repo_root, subset_id, extractor)

    out = output_dir(derived_root, subset_id, extractor)
    partial = out + ".partial"
    if os.path.exists(partial):
        shutil.rmtree(partial)
    os.makedirs(partial)
    conv = dict(matching.CONVERSION_DEFAULT)
    _JOB.clear()
    _JOB.update({"subset_dir": res["subset_dir"], "extractor": extractor,
                 "flags": list(res["tools"][extractor]["flags"]),
                 "conversion": conv, "dest": partial, "work": work})
    counts, refusals, stderr = {}, {}, {}
    for o in pool.run(names, _extract_one, SERIAL_VAR):
        counts[o["name"]] = o["count"]
        if o["refused"]:
            refusals[o["name"]] = o["refused"]
        if o["stderr"]:
            stderr[o["name"]] = o["stderr"]
    logger.info("  extracted %d images with %s, %d refused", len(counts), extractor, len(refusals))

    failures = compare_counts(counts, refusals, ref) if ref else []
    sums = checksum_lines(partial)
    with open(os.path.join(partial, SUMS), "w", encoding="ascii",
              newline="\n") as fp:
        fp.write(sums)
    code, provisional = provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m))
                       for m in MODULES}
    tool = dict(res["tools"][extractor], sha256_measured=digests[extractor])
    if extractor + " library" in digests:
        tool["library_sha256_measured"] = digests[extractor + " library"]
    record = {
        "record": {"kind": "extraction", "schema": "extraction v1",
                   "created": datetime.date.today().isoformat(),
                   "provisional": provisional},
        "dataset": {"id": subset_id,
                    "manifest": res["corpus_manifest"],
                    "set": res["checksum_list"],
                    "images_used": len(names),
                    "every_image_verified_against_the_list": True},
        "extractor": extractor,
        "tool": tool,
        "tools_manifest": res["tools_manifest"],
        "manifests_verified_before_run": verified,
        "conversion": (dict(conv, module="implementation/extraction/iso_xyt.py")
                       if extractor == "iso-extract" else None),
        "kept_extensions": list(KEPT[extractor]),
        "code": code,
        "seed": None,
        "seed_note": "The extraction draws nothing at random.",
        "counts": {"images": len(counts),
                   "minutiae_total": sum(counts.values()),
                   "refused": len(refusals)},
        "minutia_count": counts,
        "extractor_refusals": refusals,
        "stderr_by_image": stderr,
        "templates": {"checksum_list": SUMS,
                      "sha256": hashlib.sha256(sums.encode("ascii"))
                      .hexdigest(),
                      "files": sums.count("\n")},
        "reference": (None if ref is None else {
            "run": ref["run"], "observation_sha256": ref["observation_sha256"],
            "counts_equal": not failures, "differences": failures}),
    }
    with open(os.path.join(partial, RECORD), "w", encoding="utf-8",
              newline="\n") as fp:
        json.dump(record, fp, indent=1, sort_keys=True)
        fp.write("\n")
    outcome = settle(out, partial, failures)
    return {"outcome": outcome, "out": out, "record": record,
            "failures": failures}
