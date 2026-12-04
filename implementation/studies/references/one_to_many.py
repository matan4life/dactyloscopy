"""The break-even share p* of the cascades of Brief RECS-8 in 1:N: an
analysis after the result (post hoc) of the DB1_A run of MCC. It reads only
the recorded files of that run. Nothing reads the images of fvc2002/DB1_A,
and nothing is predicted.

p* is the share of genuine comparisons above which the cascade saves time
(`cascades.build_cells`). In the record the filter time of a pair builds the
features of both impressions: the mode 1:1. In 1:N the features of the
gallery are stored. Each mode takes the filter time of one comparison from
`times.split` of the run:

- one_to_one: the recorded filter time;
- one_to_many: the features of the query, impression a, and the ranking of
  the pair from the features;
- one_to_many_shared_query: the ranking of the pair alone, the limit of a
  large gallery, where the query features are built once per search.

The verification and the exhaustive search keep their recorded times; the
rule of the cascade stays that of `experiments/CASCADE-DB1A.toml`. The mode
1:1 must give the cascade cells of the record, or the analysis stops.

Outputs: `derived/recs/references-mcc-one-to-many/fvc2002_DB1_A/` and
`runs/<date>-fvc2002_DB1_A-references-mcc-one-to-many-<rev7>/results.json`.
"""
import datetime
import logging
import os
import time
from typing import NamedTuple

from implementation.alignment import cascades
from implementation.common import corpus, declarations, runfiles, stats
from implementation.extraction import extraction
from implementation.studies.references import references_mcc, references_step1

logger = logging.getLogger(__name__)

SOURCE_RUN = "runs/20261204-fvc2002_DB1_A-references-mcc-1b0277d/results.json"
SUBSET = "fvc2002/DB1_A"
OUTPUT_KIND = "references-mcc-one-to-many"
MODULES = ("implementation/studies/references/one_to_many.py",
           "implementation/studies/references/references_step1.py",
           "implementation/alignment/cascades.py")
# the mode -> whether the filter time of a comparison holds the features of the query
QUERY_FEATURES = {"one_to_many": True, "one_to_many_shared_query": False}
MODES = ("one_to_one",) + tuple(QUERY_FEATURES)
MODE_TEXT = {
    "one_to_one": "the recorded filter time: the features of a and of b, and the pair",
    "one_to_many": "the features of the query, impression a, and the ranking of the pair",
    "one_to_many_shared_query": "the ranking of the pair alone: the query features once per "
                                "search, a large gallery"}
BREAK_EVEN_KEYS = ("speed_up", "time_ns", "exhaustive_ns", "break_even")
PROTOCOL = "REFERENCES-MCC-DB1A, the break-even share in 1:N, after the result (post hoc)"
STATISTICS = ("p* and the speed-up of the cascade as cascades.build_cells defines them; "
              "not a registered metric")


class Source(NamedTuple):
    """The run that the analysis reads: its record and its {path, sha256},
    and its E4, times and split rows."""
    record: dict
    run_file: dict
    rows: list
    times: list
    split: list


# ------------------------------------------------------------ run
def run(repo_root, derived_root):
    """p* of each filter, K and extractor in each mode."""
    started = time.time()
    source = read_source(repo_root, derived_root)
    declaration, declaration_file = declarations.read(repo_root, references_mcc.DECLARATION)
    setting = cascades.CascadeSetting({}, stats.draw_bootstrap(
        stats.read_bootstrap_stream(declaration["statistics"]),
        list_fingers(repo_root, source.record["set"])))
    cells = {mode: build_mode_cells(source, mode, setting) for mode in MODES}
    if cells["one_to_one"] != source.record["times"]["cascade"]:
        raise ValueError("the 1:1 cells differ from the cascade cells of %s" % SOURCE_RUN)
    result = {"label": "the break-even share p* in 1:N; an analysis after the result, post hoc; "
                       "no prediction",
              "source": source.run_file, "modes": MODE_TEXT,
              "one_to_one_reproduced": True, "cells": list_break_even(cells)}
    return _publish(declarations.Roots(repo_root, derived_root),
                    (source, declaration_file, declaration), (result, started))


def read_source(repo_root, derived_root):
    """The Source: the committed run record, and its E4, times and split
    rows, each checked against the sha256 that the record names."""
    path = os.path.join(repo_root, SOURCE_RUN)
    record = corpus.read_json(path)
    if record["provisional"] or record["dirty"]:
        raise ValueError("%s is provisional or from a dirty tree" % SOURCE_RUN)
    directory = runfiles.locate_output_dir(derived_root, references_mcc.OUTPUT_KIND, SUBSET)
    files_sha256 = dict(record["result"]["files_sha256"], **record["times"]["files_sha256"])
    tables = {name: runfiles.read_gzip_csv(os.path.join(directory, name), files_sha256[name])
              for name in ("e4.csv.gz", "times.csv.gz", "split.csv.gz")}
    return Source(record, {"path": SOURCE_RUN, "sha256": corpus.compute_sha256(path)},
                  [read_e4_row(row) for row in tables["e4.csv.gz"]],
                  [read_time_row(row) for row in tables["times.csv.gz"]],
                  [read_split_row(row) for row in tables["split.csv.gz"]])


def list_fingers(repo_root, recorded_set):
    """The fingers of the subset, in the order of `templates.load_subset`,
    from its checksum list, which must digest to the recorded sha256."""
    path = os.path.join(repo_root, recorded_set["path"])
    if corpus.compute_sha256(path) != recorded_set["sha256"]:
        raise ValueError("%s does not digest to the recorded sha256" % recorded_set["path"])
    return sorted({corpus.parse_finger(name) for name in corpus.read_expected_digests(path)},
                  key=int)


# ------------------------------------------------------------ the rows of the files
def read_e4_row(row):
    """An E4 row of e4.csv.gz with the types of the run."""
    return {"pair": int(row["pair"]), "a": row["a"], "b": row["b"], "finger": row["finger"],
            "extractor": row["extractor"], "filter": row["filter"], "list": row["list"],
            "candidates": int(row["candidates"]), "skipped": int(row["skipped"]),
            "n": int(row["n"]), "success": row["success"] == "True",
            "apart_px": None if row["apart_px"] == "" else float(row["apart_px"])}


def read_time_row(row):
    return {"pair": int(row["pair"]), "extractor": row["extractor"], "filter": row["filter"],
            "list": row["list"], **{key: int(row[key])
                                    for key in ("filter_ns", "verify_ns", "total_ns")}}


def read_split_row(row):
    return {"pair": int(row["pair"]), "extractor": row["extractor"], "method": row["method"],
            **{part: None if row[part] == "" else int(row[part])
               for part in references_mcc.SPLIT_PARTS}}


# ------------------------------------------------------------ the modes
def build_mode_cells(source, mode, setting):
    """The cascade cells of `source` with the filter times of `mode`, as
    the run builds them."""
    stage_rows = references_step1.build_cascade_rows(
        source.rows, make_mode_times(source.times, source.split, mode))
    k_min = source.record["result"]["settings"]["k_min"]
    return cascades.build_cells(stage_rows, {"main": k_min}, setting)


def make_mode_times(times, split_rows, mode):
    """The times rows with the filter time of `mode` where the split times
    hold the filter; the exhaustive rows and the verification times stay."""
    if mode == "one_to_one":
        return times
    split_of = {(row["pair"], row["extractor"], row["method"]): row for row in split_rows}
    keys = [(timing["pair"], timing["extractor"], timing["filter"]) for timing in times]
    return [_replace_filter_time(timing, split_of[key], mode) if key in split_of else timing
            for timing, key in zip(times, keys)]


def _replace_filter_time(timing, parts, mode):
    filter_ns = parts["pairs_ns"] + (parts["features_a_ns"] if QUERY_FEATURES[mode] else 0)
    return dict(timing, filter_ns=filter_ns, total_ns=filter_ns + timing["verify_ns"])


def list_break_even(cells):
    """For each filter, K and extractor: the speed-up, the times and the
    break-even share of each mode."""
    keyed = {mode: {(cell["filter"], cell["list"], cell["extractor"]): cell
                    for cell in mode_cells} for mode, mode_cells in cells.items()}
    return [dict({"filter": key[0], "list": key[1], "extractor": key[2]},
                 **{mode: {name: keyed[mode][key][name] for name in BREAK_EVEN_KEYS}
                    for mode in MODES})
            for key in sorted(keyed["one_to_one"])]


# ------------------------------------------------------------ records
def _publish(roots, read, outcome):
    """Write the record and the tracked record under the
    declarations.Roots `roots`. `read` is (source, declaration file,
    declaration), `outcome` (result, start time)."""
    (repo_root, derived_root), (source, declaration_file, declaration) = roots, read
    result, started = outcome
    code, is_provisional = extraction.read_provenance()
    code["modules"] = runfiles.hash_modules(repo_root, MODULES)
    record = {"record": {"kind": "MCC, the break-even share in 1:N, post hoc",
                         "created": datetime.date.today().isoformat(),
                         "provisional": bool(is_provisional)},
              "declaration": declaration_file, "dataset": {"set": source.record["set"]},
              "code": code, "source_run": source.run_file, "result": result,
              "wall_seconds": time.time() - started}
    output = runfiles.open_output(derived_root, OUTPUT_KIND, SUBSET)
    return runfiles.publish(repo_root, output, runfiles.RunRecords(
        record, _make_tracked(source, record, declaration)))


def _make_tracked(source, record, declaration):
    return {"dataset_id": SUBSET, "set": source.record["set"], "protocol_id": PROTOCOL,
            "declaration": record["declaration"], "metric_id": None, "statistics": STATISTICS,
            "code_revision": record["code"]["revision"], "dirty": record["code"]["dirty"],
            "provisional": record["record"]["provisional"],
            "seed": declaration["statistics"]["seed"], "n_genuine": source.record["n_genuine"],
            "n_impostor": 0, "tools": source.record["tools"], "source_run": source.run_file,
            "result": record["result"], "wall_seconds": record["wall_seconds"]}
