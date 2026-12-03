"""E4 of `experiments/E2E3-DB1A.toml`: the descriptor as a pre-filter for
the rigid alignment of E0, and step 0b, its gate on fvc2002/DB1_B.

A filter ranks the anchor pairs of the regions of two impressions. Its
first K anchor pairs are the candidates of `prefilter.search`, the E0
search restricted to a list. The kept transform succeeds when
`transforms.measure_apart`, the E0 stability measure, puts it at most the E0
position tolerance from the ground-truth transform.

Indices: a filter gives indices into the full list of an impression (`all`);
the search takes indices into the E0 alignment set (`align`): for mindtct
every minutia, for iso-extract the minutiae with a type. A candidate with a
minutia outside the alignment set gives no hypothesis; it keeps its place
in K and is counted.

Step 0b: on the main-set pairs of fvc2002/DB1_B, the exhaustive list must
give the E0 best transform bit for bit and its match count. Otherwise stop.
"""
import logging
import time
from typing import NamedTuple

import numpy as np

from implementation.alignment import alignment, prefilter
from implementation.common import declarations, runfiles
from implementation.extraction import extraction, templates
from implementation.studies.e2e3 import e2e3

logger = logging.getLogger(__name__)

MODULE = "implementation/studies/e2e3/e4.py"
MODULES = ("implementation/alignment/alignment.py", "implementation/alignment/prefilter.py",
           "implementation/studies/e2e3/e2e3.py", MODULE)
GATE_SUBSET = "fvc2002/DB1_B"
GATE_SERIAL_VARIABLE = "E4_GATE_SERIAL"
GATE_SOURCES = ("e0_record_DB1_B",)
_JOB = {}


class GateInputs(NamedTuple):
    """What step 0b reads. `paths`: (repo_root, derived_root)."""
    paths: tuple
    declaration_file: dict
    sources: dict
    loaded_subset: dict
    tolerances: dict


# ------------------------------------------------------------ step 0b
def run_gate(repo_root, derived_root):
    """Step 0b on fvc2002/DB1_B: (outcome, output_dir, record, tracked path)."""
    started = time.time()
    inputs = _read_gate_inputs(repo_root, derived_root)
    rows = _search_main_set(inputs)
    return _write_outputs(inputs, _build_result(inputs, rows), started)


def _read_gate_inputs(repo_root, derived_root):
    declaration, declaration_file = declarations.read(repo_root, e2e3.DECLARATION)
    if declaration["step0b"]["subset"] != GATE_SUBSET:
        raise ValueError("step 0b runs on %s" % GATE_SUBSET)
    roots = declarations.Roots(repo_root, derived_root)
    sources = declarations.check_sources(declaration, roots, GATE_SOURCES)
    loaded_subset = templates.load_subset(roots, GATE_SUBSET, declaration)
    tolerances = prefilter.check_gate_tolerances(declaration, loaded_subset["e0"]["record"],
                                                 "tolerance_DB1_B")
    return GateInputs((repo_root, derived_root), declaration_file, sources, loaded_subset,
                      tolerances)


def _search_main_set(inputs):
    """The exhaustive list of every main-set pair, both extractors."""
    loaded_subset = inputs.loaded_subset
    _JOB.clear()
    _JOB.update(records=loaded_subset["e0"]["pairs"], images=loaded_subset["images"],
                tol=inputs.tolerances)
    try:
        logger.info("%d main-set pairs, both extractors, the exhaustive list",
                    len(loaded_subset["main"]))
        return e2e3.collect_task_rows(loaded_subset["main"], _check_gate_pair,
                                      GATE_SERIAL_VARIABLE)
    finally:
        _JOB.clear()


def _check_gate_pair(pair_index):
    pair_record = _JOB["records"][pair_index]
    out = []
    for extractor in templates.EXTRACTORS:
        alignment_minutiae_a = _JOB["images"][pair_record["a"]][extractor]["align"]
        alignment_minutiae_b = _JOB["images"][pair_record["b"]][extractor]["align"]
        candidate_i, candidate_j = prefilter.list_every_minutia_pair(
            len(alignment_minutiae_a.directions), len(alignment_minutiae_b.directions))
        got = prefilter.search(
            alignment.Problem(alignment_minutiae_a, alignment_minutiae_b, *_JOB["tol"][extractor]),
            (candidate_i, candidate_j))
        want = pair_record["per_extractor"][extractor]
        out.append({"pair": pair_index, "a": pair_record["a"], "b": pair_record["b"],
                    "extractor": extractor, "hypotheses": got["hypotheses"], "n": got["n"],
                    "n_star": want["n_star"], "same_transform": bool(is_same_transform(got, want)),
                    "same_n": got["n"] == want["n_star"]})
    return out


def is_same_transform(got, want):
    """Whether the search kept the E0 best transform, bit for bit."""
    return (got["T"] is not None and want["best_transform"] is not None
            and np.array_equal(np.array(got["T"], np.float64).view(np.uint64),
                               np.array(want["best_transform"], np.float64).view(np.uint64)))


def _build_result(inputs, rows):
    differ = [row for row in rows if not (row["same_transform"] and row["same_n"])]
    stops = (["step 0b: %d of %d searches differ from E0" % (len(differ), len(rows))]
             if differ else [])
    return {"pairs": len(inputs.loaded_subset["main"]), "searches": len(rows),
            "same_transform": sum(row["same_transform"] for row in rows),
            "same_n": sum(row["same_n"] for row in rows),
            "differ": [{field: row[field] for field in (
                "a", "b", "extractor", "n", "n_star")} for row in differ],
            "hypotheses": int(sum(row["hypotheses"] for row in rows)),
            "tolerances": {extractor: list(extractor_tolerances)
                           for extractor, extractor_tolerances in inputs.tolerances.items()},
            "stops": stops}


def _write_outputs(inputs, result, started):
    """Write the record and the tracked record."""
    repo_root, derived_root = inputs.paths
    code, is_provisional = extraction.read_provenance()
    code["modules"] = runfiles.hash_modules(repo_root, MODULES)
    code["prefilter_kernel"] = prefilter.collect_kernel_provenance()
    code["serial_var"] = GATE_SERIAL_VARIABLE
    is_provisional = is_provisional or e2e3.is_subset_provisional(inputs.loaded_subset)
    output = runfiles.open_output(derived_root, "e4-gate", GATE_SUBSET)
    record = dict(e2e3.start_record("E2E3 step 0b", is_provisional, inputs.loaded_subset),
                  declaration=inputs.declaration_file, code=code, sources_sha256=inputs.sources,
                  result=result, wall_seconds=time.time() - started)
    outcome = runfiles.settle_record(output, record)
    tracked = write_tracked(repo_root, record, len(inputs.loaded_subset["main"]))
    logger.info("%s: %s", outcome, output.output_dir)
    return outcome, output.output_dir, record, tracked


def write_tracked(repo_root, record, n_genuine):
    tracked = dict(
        e2e3.start_tracked_record(GATE_SUBSET, "e4-gate", record),
        protocol_id="E2E3-DB1A step 0b: the E4 search against the E0 search",
        statistics="counts of equal searches; no metric", seed=None, n_genuine=n_genuine,
        n_impostor=0, prefilter_kernel=record["code"]["prefilter_kernel"],
        result=record["result"])
    return runfiles.write_tracked(repo_root, tracked)
