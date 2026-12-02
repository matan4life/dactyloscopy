"""Step 0 of `experiments/E2E3-DB1A.toml` on fvc2002/DB1_B: the extended grid
of (square, from_x_axis) and the tuned setting.

For each main-set pair, extractor and setting (square side, sigma1, sigma2)
the row keeps n_a, n_b, G and the rank of the first true anchor pair, as
Part A A4 does. The rule of [step0] takes the setting with the highest
hit@20, mean of the two extractors; a tie takes the first setting in the
declared order. A setting on an edge of the grid is still taken, and the
record names the edge.

The settings that Part A A4 also ran must give its rows again; a difference
is a stop. Nothing here reads fvc2002/DB1_A.

Outputs: `derived/recs/tuning/<subset>/` and
`runs/<date>-<subset>-tuning-<rev7>/results.json`.
"""
import csv
import datetime
import gzip
import hashlib
import os
import time

import numpy as np

from implementation.common import corpus, declarations, pool, runfiles
from implementation.descriptor import descriptor
from implementation.extraction import extraction
from implementation.studies.development import development, diagnosis
from implementation.studies.e1 import e1
from implementation.studies.e2e3 import e2e3
from implementation.studies.ground_truth import ground_truth as gt

MODULE = "implementation/studies/e2e3/tuning.py"
MODULES = (
    "implementation/descriptor/descriptor.py",
    "implementation/studies/development/development.py",
    "implementation/studies/e2e3/e2e3.py",
    MODULE,
)
SUBSET = "fvc2002/DB1_B"
SERIAL_VAR = "TUNING_SERIAL"
SOURCES = ("development_record", "levels_record", "e0_record_DB1_B")
FIELDS = ("pair", "a", "b", "finger", "extractor", "side_px", "sigma1_factor", "sigma1_px",
          "sigma2_deg", "n_a", "n_b", "G", "rank")
_JOB = {}


def settings(step0, sd):
    """The settings in the declared order: side, then sigma1, then sigma2."""
    return [(side, f, f * sd, float(s2)) for side in step0["square_side_px"]
            for f in step0["sigma1_factors"] for s2 in step0["sigma2_deg"]]


def edges(step0, setting):
    """The dimensions in which `setting` lies on an edge of the grid."""
    side, f, _, s2 = setting
    out = []
    for name, values, v in (("square_side_px", step0["square_side_px"], side),
                            ("sigma1_factor", step0["sigma1_factors"], f),
                            ("sigma2_deg", step0["sigma2_deg"], s2)):
        if v in (values[0], values[-1]):
            out.append({"dimension": name, "value": v,
                        "edge": "lowest" if v == values[0] else "highest"})
    return out


def choose(cells):
    """The first cell, in the given order, with the highest mean hit@20."""
    best = max(c["hit20_mean_of_extractors"] for c in cells)
    return [c for c in cells if c["hit20_mean_of_extractors"] == best][0]


def _task(k):
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    head = {"pair": k, "a": a, "b": b, "finger": gt.finger_of(a)}
    rows = []
    for e in gt.EXTRACTORS:
        A, B = _JOB["images"][a][e]["all"], _JOB["images"][b][e]["all"]
        lst = _JOB["lists"][str(k)][e]["delta"]
        for side in _JOB["sides"]:
            s = e2e3.side_value(side)
            da = descriptor.describe(A, *e2e3.MODEL, s)
            db = descriptor.describe(B, *e2e3.MODEL, s)
            true = development._true(lst, da, db)
            for side_, f, s1, s2 in _JOB["settings"]:
                if side_ != side:
                    continue
                out = descriptor.compare(A, B, *e2e3.MODEL, s, s1, s2)
                rows.append(dict(head, extractor=e, side_px=side, sigma1_factor=f,
                                 sigma1_px=s1, sigma2_deg=s2,
                                 n_a=len(da["region_minutiae"]), n_b=len(db["region_minutiae"]),
                                 G=len(true),
                                 rank=development._rank(out["anchor_a"], out["anchor_b"], true)))
    return rows


def tables(rows, setting_list, fingers, idx):
    """hit@20 of each setting for each extractor and their mean, with the
    bootstrap intervals and chance."""
    by = {}
    for r in rows:
        by.setdefault((r["side_px"], r["sigma1_factor"], r["sigma2_deg"]), []).append(r)
    fid = {f: q for q, f in enumerate(fingers)}
    cells = []
    for side, f, s1, s2 in setting_list:
        rs = by[(side, f, s2)]
        parts = [sorted([r for r in rs if r["extractor"] == e], key=lambda r: r["pair"])
                 for e in gt.EXTRACTORS]
        if [r["pair"] for r in parts[0]] != [r["pair"] for r in parts[1]]:
            raise ValueError("the extractors do not cover the same pairs")
        cell = {"side_px": side, "sigma1_factor": f, "sigma1_px": s1, "sigma2_deg": s2}
        for e, p in zip(gt.EXTRACTORS, parts):
            fi = [fid[r["finger"]] for r in p]
            cell[e] = {"hit20": e1.mean_interval(e1.hits(p, 20), fi, len(fingers), idx),
                       "chance20": float(e1.chances(p, 20).mean()),
                       "share_G0": float(np.mean([r["G"] == 0 for r in p]))}
        h = np.mean([e1.hits(p, 20) for p in parts], axis=0)
        fi = [fid[r["finger"]] for r in parts[0]]
        cell["hit20_mean_of_extractors"] = float(h.mean())
        boot = diagnosis.boot_means(h, fi, len(fingers), idx)
        cell["hit20_mean_interval"] = {"lo": float(np.percentile(boot, 2.5)),
                                       "hi": float(np.percentile(boot, 97.5))}
        cells.append(cell)
    return cells


def _read_csv_gz(path):
    with gzip.open(path, "rb") as fp:
        data = fp.read()
    rows = list(csv.DictReader(data.decode("utf-8").splitlines()))
    return rows, hashlib.sha256(data).hexdigest()


def check_part_a(rows, grid_rows):
    """The settings that Part A A4 also ran: the same n_a, n_b, G and rank.
    Returns (settings compared, rows compared, rows that differ)."""
    def key(side, s1, s2):
        return (float(side), float(s1), float(s2))
    want = {}
    for r in grid_rows:
        want[(key(r["side_px"], r["sigma1_px"], r["sigma2_deg"]), int(r["pair"]),
              r["extractor"])] = (int(r["n_a"]), int(r["n_b"]), int(r["G"]),
                                  int(r["rank"]) if r["rank"] else None)
    have = {k[0] for k in want}
    common = set()
    compared = differ = 0
    for r in rows:
        if r["side_px"] == "all":
            continue
        s = key(r["side_px"], r["sigma1_px"], r["sigma2_deg"])
        if s not in have:
            continue
        common.add(s)
        compared += 1
        if want.get((s, r["pair"], r["extractor"])) != (r["n_a"], r["n_b"], r["G"], r["rank"]):
            differ += 1
    return len(common), compared, differ


def run(repo_root, derived_root, log=print):
    started = time.time()
    decl, decl_ref = declarations.read(repo_root, e2e3.DECLARATION)
    step0 = decl["step0"]
    if step0["subset"] != SUBSET:
        raise ValueError("step 0 runs on %s, not %s" % (SUBSET, step0["subset"]))
    sources = declarations.check_sources(decl, repo_root, derived_root, SOURCES)
    lev = declarations.read_source(decl, repo_root, derived_root, "levels_record")
    dev = declarations.read_source(decl, repo_root, derived_root, "development_record")
    data = e2e3.load_subset(repo_root, derived_root, SUBSET, decl, log)
    e0, fingers = data["e0"], data["fingers"]
    sd = e2e3.s_d(lev)
    setting_list = settings(step0, sd)
    idx = e1.draws(decl["statistics"]["seed"], decl["statistics"]["streams"]["bootstrap"],
                   fingers)
    main = data["main"]
    _JOB.clear()
    _JOB.update(records=e0["pairs"], lists=e0["true_pairs"], images=data["images"],
                sides=list(step0["square_side_px"]), settings=setting_list)
    rows = []
    try:
        log("%d main-set pairs x %d settings" % (len(main), len(setting_list)))
        for out in pool.run(main, _task, SERIAL_VAR):
            rows.extend(out)
    finally:
        _JOB.clear()

    log("checks")
    stops = []
    dev_dir = declarations.source_path(repo_root, derived_root,
                                       os.path.dirname(decl["sources"]["development_record"]))
    grid_rows, grid_sha = _read_csv_gz(os.path.join(dev_dir, "grid.csv.gz"))
    if grid_sha != dev["result"]["files_sha256"]["grid.csv.gz"]:
        stops.append("the grid of Part A is not the file its record names")
    n_set, n_rows, n_diff = check_part_a(rows, grid_rows)
    checks = {"part_a_settings": n_set, "part_a_rows": n_rows, "part_a_rows_differ": n_diff}
    if not n_set or n_diff:
        stops.append("Part A grid: %d settings, %d of %d rows differ" % (n_set, n_diff, n_rows))

    log("statistics")
    cells = tables(rows, setting_list, fingers, idx)
    chosen = choose(cells)
    key = (chosen["side_px"], chosen["sigma1_factor"], chosen["sigma1_px"], chosen["sigma2_deg"])
    result = {"pairs": len(main), "settings": len(setting_list), "cells": cells,
              "chosen": {"square_side_px": chosen["side_px"],
                         "sigma1_factor": chosen["sigma1_factor"],
                         "sigma1_px": chosen["sigma1_px"], "sigma2_deg": chosen["sigma2_deg"],
                         "hit20_mean_of_extractors": chosen["hit20_mean_of_extractors"],
                         "ties": sum(1 for c in cells if c["hit20_mean_of_extractors"]
                                     == chosen["hit20_mean_of_extractors"]),
                         "edges": edges(step0, key)},
               "s_d_px": sd, "checks": checks, "stops": stops}

    code, provisional = extraction.provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in MODULES}
    code["descriptor_kernel"] = descriptor.info()
    code["serial_var"] = SERIAL_VAR
    provisional = (provisional or lev["record"]["provisional"] or dev["record"]["provisional"]
                   or e0["record"]["record"]["provisional"]
                   or any(i["extraction_provisional"] for i in data["inputs"].values()))
    tag = SUBSET.replace("/", "_")
    out = os.path.join(derived_root, "recs", "tuning", tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    result["files_sha256"] = {"grid.csv.gz": runfiles.write_csv_gz(os.path.join(partial,
                                                                                "grid.csv.gz"),
                                                                   FIELDS, rows)}
    record = {"record": {"kind": "E2E3 step 0", "created": datetime.date.today().isoformat(),
                         "provisional": provisional},
              "declaration": decl_ref, "dataset": data["dataset"],
              "manifests_verified_before_run": data["verified"], "inputs": data["inputs"],
              "code": code, "sources_sha256": sources, "seed": decl["statistics"]["seed"],
              "step0": dict(step0), "result": result, "wall_seconds": time.time() - started}
    runfiles.write_json(os.path.join(partial, "record.json"), record)
    outcome = runfiles.settle(out, partial)
    tracked = write_tracked(repo_root, record, len(main))
    log("%s: %s" % (outcome, out))
    return outcome, out, record, tracked


def run_id(revision):
    return "%s-%s-tuning-%s" % (datetime.date.today().strftime("%Y%m%d"),
                                SUBSET.replace("/", "_"), revision[:7])


def write_tracked(repo_root, record, n_genuine):
    code = record["code"]
    rid = run_id(code["revision"])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    tracked = {"run_id": rid, "dataset_id": SUBSET, "set": record["dataset"]["set"],
               "protocol_id": "E2E3-DB1A step 0: the extended grid and the tuned setting",
               "declaration": record["declaration"], "metric_id": None,
               "statistics": "hit@20 and chance as [statistics] of the declaration defines "
                             "them; not a registered metric",
               "code_revision": code["revision"], "dirty": code["dirty"],
               "provisional": record["record"]["provisional"], "seed": record["seed"],
               "n_genuine": n_genuine, "n_impostor": 0, "tools": record["inputs"],
               "descriptor_kernel": code["descriptor_kernel"],
               "manifests_verified_before_run": record["manifests_verified_before_run"],
               "sources_sha256": record["sources_sha256"], "step0": record["step0"],
               "result": record["result"], "wall_seconds": record["wall_seconds"]}
    if os.path.exists(path):
        return path + " (kept; not replaced)"
    os.makedirs(d, exist_ok=True)
    runfiles.write_json(path, tracked)
    return path
