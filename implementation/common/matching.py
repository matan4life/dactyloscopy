"""One matching run of the baseline pair: `mindtct` templates, `bozorth3`
scores, over the comparison lists the corpus distribution ships.

This is the instrument of `quality/INV-017`, which asks what a run record must
carry for its headline number to be re-derived from the record alone. The way
to find out is to make a run, write down everything, and then see what a
reader who has only the record can and cannot do with it; `run_record.py`
does the second half. This module does the first: it turns one subset of the
corpus into a score vector and two metrics, and returns them with every
input that went into them.

Nothing here is a protocol decision. The pairs are the organisers' own
`.MFR` and `.MFA` index files, found under the distribution's `Dbs` directory
and each verified against the digest `MAN-fvc2002.v1` records for it before
a line is read; the tools are invoked exactly as `MAN-tools.v2`
freezes them; and the metric definitions are the ones `MAN-metrics.v1`
registers, by id and version, read from the manifest at run time and
compared with the text this module implements - a difference stops the run,
so the code and the registration cannot drift apart silently. The text
travels with the number.

Imported, never invoked as a command, as `REF-013` decision 3 requires; the
command form is `scripts/run_matching.py`, which imports and calls.

`measure(repo_root, request, work)` returns, for a MatchingRequest (the
subset, the extractor and the conversion), the observation and the metrics.
The extractor is `mindtct`, whose `.xyt` goes to `bozorth3` as written, or
`iso-extract`, whose ISO template is turned into a `.xyt` by `iso_xyt` under
the conversion parameters given, which the record carries (`INV-018`). Every
template stays inside this run: `.xyt` files are written to scratch and
deleted, and what comes back is file names, labels, integer scores and a
minutia count per image, never a position.
"""
import logging
import os
import subprocess
from typing import NamedTuple

import numpy as np
from PIL import Image

from implementation.common import corpus, manifest_verify, pool
from implementation.extraction import iso_xyt

logger = logging.getLogger(__name__)

WORK = os.environ.get("INV017_WORK", "/tmp/inv017")

# The two metrics this module implements, as text. MAN-metrics.v1 registers
# each by id and version with the same text; metric_definitions() reads the
# manifest and refuses to proceed if the registered text is not this text, so
# the code below is the definition a reader can check the number against.
# Where an equal-error rate can be read more than one way, the choice is
# stated in the text rather than made silently, and INV-017 F-4 reports
# whether each choice moves the number.
METRICS = {
    "eer@1": (
        "Threshold sweep over the distinct scores observed, and one threshold "
        "above the largest, with a pair accepted when its score is at least "
        "the threshold. FMR(t) is the fraction of impostor pairs accepted and "
        "FNMR(t) the fraction of genuine pairs rejected. The operating "
        "threshold is the one that minimises |FMR(t) - FNMR(t)|; on a tie the "
        "smallest threshold is taken. EER = (FMR(t) + FNMR(t)) / 2 at that "
        "threshold, stored as a fraction."),
    "auc@1": (
        "Exact Mann-Whitney U with average ranks for ties: every genuine and "
        "impostor score is ranked together, tied scores sharing the mean of "
        "the ranks they span, U = R_genuine - n_genuine (n_genuine + 1) / 2, "
        "and AUC = U / (n_genuine n_impostor). Equal to the probability that "
        "a genuine score exceeds an impostor score, counting a tie as one "
        "half. Stored as a fraction."),
}
EXTRACTORS = ("mindtct", "iso-extract")
MATCHER = "bozorth3"
CONVERSION_DEFAULT = {"turn_deg": 180, "quantise": None, "quality": "keep",
                      "sense": 1}
N_PATHS_SHOWN = 5        # failed manifest fields named in the message
PAIRWISE_CHUNK = 256     # genuine scores compared with every impostor score at once
TIE_WEIGHT = 0.5         # a tie counts one half
OVERFLOW_SCORE = 4000    # the bozorth3 score on internal overflow, as MAN-tools.v2 records
OBSERVATION_NOTE = ("One row per line of the index files, in their order: "
                    "probe, gallery, list, bozorth3 score. minutia_count is "
                    "the number of minutiae in each template, carried "
                    "because bozorth3 returns 0 both below its minminutiae "
                    "floor and on an empty template, and a zero is otherwise "
                    "indistinguishable from a non-match. stderr_by_row is "
                    "whatever bozorth3 wrote to its error stream, by row, "
                    "for the rows where it wrote anything; "
                    "overflow_sentinel_rows lists rows whose score is the "
                    "4000 the tool returns on overflow. extractor_refusals "
                    "names each image the extractor returned an error code "
                    "for, with the code; its template is empty and every "
                    "pair it is in scores 0.")
_JOB = {}


class MatchingRequest(NamedTuple):
    """What a matching run measures: the subset, the extractor, and the
    conversion parameters of iso-extract that differ from the default."""
    subset_id: str
    extractor: str = "mindtct"
    conversion: dict = None


class MatchingRun(NamedTuple):
    """What `resolve` returns for the run, its extractor and its conversion
    parameters."""
    resolved: dict
    extractor: str
    conversion: dict


class IndexPairs(NamedTuple):
    """The pairs of the two index files and every image they name, sorted."""
    genuine: list
    impostor: list
    names: list


class Extraction(NamedTuple):
    """By image: the minutia count, the .xyt bytes and the refusal code."""
    minutia_counts: dict
    xyt: dict
    refusals: dict


class ScoredPairs(NamedTuple):
    """The score of each pair, in index order, and the stderr of bozorth3 by row."""
    scores: list
    stderr_by_row: dict


class Measurement(NamedTuple):
    """What `measure` collects before it composes its output."""
    verified: dict
    metrics: dict
    digests: dict
    pairs: IndexPairs
    extraction: Extraction
    scored: ScoredPairs


class Scores(NamedTuple):
    """The genuine and the impostor scores of one list of pairs."""
    genuine: np.ndarray
    impostor: np.ndarray


# ------------------------------------------------------------------ the run
def measure(repo_root, request, work_directory=None):
    """The whole run on the subset of the MatchingRequest `request`. Returns
    a dict with the resolution, the observation and the metrics;
    `run_record.py` composes the record.

    The conversion of the request applies to iso-extract only and defaults
    to the relation INV-011 and INV-012 measured: the half turn, the ISO grid
    kept, the quality byte kept. Every key is recorded."""
    _use_work_directory(work_directory)
    conversion_parameters = dict(CONVERSION_DEFAULT, **(request.conversion or {}))
    matching_run = MatchingRun(resolve(repo_root, request.subset_id, request.extractor),
                               request.extractor, conversion_parameters)
    verified = _verify_manifests_and_log(repo_root, matching_run.resolved)
    metrics = read_metric_definitions(repo_root)
    digests = check_binaries(matching_run.resolved["tools"])
    pairs = _read_index_pairs(matching_run.resolved)
    _verify_pair_images(matching_run.resolved, pairs.names)
    extraction = _extract_templates(matching_run, pairs.names)
    scored = _score_pairs(pairs, extraction.xyt)
    return _compose_measurement(
        matching_run, Measurement(verified, metrics, digests, pairs, extraction, scored))


def _use_work_directory(work_directory):
    """Make `work_directory`, when given, the scratch root of the run, and
    create the scratch root."""
    global WORK
    if work_directory:
        WORK = work_directory
    os.makedirs(WORK, exist_ok=True)


def _verify_manifests_and_log(repo_root, resolved):
    verified = verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(resolved["subset_dir"])))
    logger.info("  manifests verified: %s", ", ".join(
        "%s %d/%d" % (manifest_name.replace(".json", ""), summary["checked"], summary["total"])
        for manifest_name, summary in verified.items()))
    return verified


def _read_index_pairs(resolved):
    genuine = read_index(resolved["index"]["MFR"]["path"])
    impostor = read_index(resolved["index"]["MFA"]["path"])
    names = sorted({name for pair in genuine + impostor for name in pair})
    logger.info("%s: %d genuine and %d impostor pairs over %d images", resolved["subset_id"],
                len(genuine), len(impostor), len(names))
    return IndexPairs(genuine, impostor, names)


def _verify_pair_images(resolved, names):
    """Verify the images of the pairs, then drop the expected digests from
    the resolution."""
    corpus.verify_images(resolved, names)
    resolved["checksum_list"].pop("expected")
    logger.info("  %d images verified against %s", len(names), resolved["checksum_list"]["path"])


def _extract_templates(matching_run, names):
    _prepare_job(matching_run)
    extraction = Extraction({}, {}, {})
    for extracted in pool.run(names, _extract_image, "INV017_SERIAL"):
        extraction.minutia_counts[extracted["name"]] = extracted["count"]
        extraction.xyt[extracted["name"]] = extracted["xyt"]
        if extracted["refused"]:
            extraction.refusals[extracted["name"]] = extracted["refused"]
    logger.info("  extracted %d templates with %s, %d refused", len(extraction.xyt),
                matching_run.extractor, len(extraction.refusals))
    return extraction


def _prepare_job(matching_run):
    """Give the workers the subset, the extractor and the tool flags."""
    resolved = matching_run.resolved
    _JOB.clear()
    _JOB.update({"subset_dir": resolved["subset_dir"], "extractor": matching_run.extractor,
                 "extractor_flags": list(resolved["tools"][matching_run.extractor]["flags"]),
                 "bozorth3_flags": list(resolved["tools"][MATCHER]["flags"]),
                 "conversion": matching_run.conversion})


def _extract_image(name):
    """One image to one .xyt, by the extractor the run names.

    mindtct: a PNG in, no flags, its .xyt taken as written. iso-extract: a
    binary PGM in, no flags, its ISO template turned into a .xyt by
    iso_xyt.convert under the run's conversion parameters; the count is
    the template's. Returns the count and the .xyt bytes; the .xyt is kept
    only in the run's own scratch, never returned to a caller outside it."""
    image_path = os.path.join(_JOB["subset_dir"], name)
    scratch_directory = pool.make_scratch_directory(WORK)
    image = Image.open(image_path).convert("L")
    if _JOB["extractor"] == "mindtct":
        xyt, n_minutiae, refused = _extract_with_mindtct(image, scratch_directory)
    else:
        xyt, n_minutiae, refused = _extract_with_iso_extract(image, scratch_directory)
    _empty_directory(scratch_directory)
    return {"name": name, "count": n_minutiae, "xyt": xyt, "refused": refused}


def _extract_with_mindtct(image, scratch_directory):
    """(.xyt bytes, minutia count, False)."""
    png_path = os.path.join(scratch_directory, "a.png")
    image.save(png_path)
    subprocess.run(["mindtct"] + _JOB["extractor_flags"]
                   + [png_path, os.path.join(scratch_directory, "a")], check=True,
                   capture_output=True)
    with open(os.path.join(scratch_directory, "a.xyt"), "rb") as file:
        xyt = file.read()
    return xyt, sum(1 for line in xyt.splitlines() if line.strip()), False


def _extract_with_iso_extract(image, scratch_directory):
    """(.xyt bytes, minutia count, False), or an empty .xyt and the code of
    the refusal."""
    pgm_path = os.path.join(scratch_directory, "a.pgm")
    image.save(pgm_path)
    process = subprocess.run(["iso-extract"] + _JOB["extractor_flags"]
                             + [pgm_path, os.path.join(scratch_directory, "a.ist")],
                             capture_output=True)
    if process.returncode:
        # the library refused the image (INV-011 F-3 saw code 3 on a
        # synthetic half-field); an empty .xyt scores 0 with bozorth3,
        # and the record carries the refusal so the zero can be read
        return b"", 0, process.returncode
    with open(os.path.join(scratch_directory, "a.ist"), "rb") as file:
        template = file.read()
    xyt, n_minutiae = iso_xyt.convert(template, image.size[1], **_JOB["conversion"])
    return xyt, n_minutiae, False


def _empty_directory(directory):
    for entry in os.listdir(directory):
        os.remove(os.path.join(directory, entry))


def _score_pairs(pairs, xyt):
    _JOB["xyt"] = xyt
    scored = list(pool.run(pairs.genuine + pairs.impostor, _score_pair, "INV017_SERIAL"))
    scores = [score for score, _ in scored]
    stderr = {row_index: error for row_index, (_, error) in enumerate(scored) if error}
    logger.info("  scored %d pairs, %d with output on stderr", len(scores), len(stderr))
    del _JOB["xyt"]
    return ScoredPairs(scores, stderr)


def _score_pair(task):
    """bozorth3 on one pair, probe first, as the index file orders them.

    Both streams are kept. `MAN-tools.v2` records that on internal overflow
    the tool prints a score of 4000 - inside the range a real score occupies -
    and says so only on its error stream, so a run that reads stdout alone
    cannot tell an overflow from a very strong match."""
    name_a, name_b = task
    scratch_directory = pool.make_scratch_directory(WORK)
    path_a, path_b = (os.path.join(scratch_directory, "a.xyt"),
                      os.path.join(scratch_directory, "b.xyt"))
    with open(path_a, "wb") as file:
        file.write(_JOB["xyt"][name_a])
    with open(path_b, "wb") as file:
        file.write(_JOB["xyt"][name_b])
    process = subprocess.run(["bozorth3"] + _JOB["bozorth3_flags"] + [path_a, path_b],
                             check=True, capture_output=True, text=True)
    os.remove(path_a)
    os.remove(path_b)
    return int(process.stdout.strip()), process.stderr.strip()


def _compose_measurement(matching_run, measured):
    pairs = measured.pairs
    scores = Scores(measured.scored.scores[:len(pairs.genuine)],
                    measured.scored.scores[len(pairs.genuine):])
    return {
        "resolution": {key: value for key, value in matching_run.resolved.items()
                       if key != "subset_dir"},
        "extractor": matching_run.extractor, "matcher": MATCHER,
        "conversion": _describe_conversion(matching_run),
        "manifests_verified": measured.verified,
        "binaries_measured": measured.digests,
        "observation": _build_observation(measured, scores),
        "metrics_manifest": {"path": measured.metrics["path"],
                             "sha256": measured.metrics["sha256"]},
        "metrics": _compute_metrics(measured.metrics, scores),
        "eer_readings": compute_eer_variants(scores.genuine, scores.impostor),
        "n_genuine": len(pairs.genuine), "n_impostor": len(pairs.impostor),
        "n_images": len(pairs.names),
        "seed": None,
        "seed_note": "No random number is drawn anywhere in this run.",
    }


def _describe_conversion(matching_run):
    """The conversion parameters and the module that applies them; None for
    mindtct."""
    if matching_run.extractor != "iso-extract":
        return None
    return dict(matching_run.conversion, module="implementation/extraction/iso_xyt.py")


def _build_observation(measured, scores):
    pairs = measured.pairs
    rows = ([[name_a, name_b, "genuine", score]
             for (name_a, name_b), score in zip(pairs.genuine, scores.genuine)]
            + [[name_a, name_b, "impostor",
                score] for (name_a, name_b), score in zip(pairs.impostor, scores.impostor)])
    return {
        "pairs": rows,
        "minutia_count": measured.extraction.minutia_counts,
        "extractor_refusals": measured.extraction.refusals,
        "stderr_by_row": measured.scored.stderr_by_row,
        "overflow_sentinel_rows": [row_index
                                   for row_index, score in enumerate(measured.scored.scores)
                                   if score == OVERFLOW_SCORE],
        "note": OBSERVATION_NOTE,
    }


def _compute_metrics(metrics, scores):
    eer, operating_point = compute_eer_at_1(scores.genuine, scores.impostor)
    return {
        "eer@1": dict(metrics["metrics"]["eer@1"], value=eer, at=operating_point),
        "auc@1": dict(metrics["metrics"]["auc@1"],
                      value=compute_auc_at_1(scores.genuine, scores.impostor)),
    }


# ------------------------------------------------------------ the manifests
def resolve(repo_root, subset_id, extractor="mindtct"):
    """Everything the run needs to locate, read from the manifests.

    The dataset is addressed by its manifest id and nothing else: the corpus
    root comes from `MAN-fvc2002.v1`'s `distribution.root`, which names
    `$LABDATA`, and the subset's directory from its `path` field. The two
    index files are found by the letter of the subset among the manifest's
    `index_files`, and each is verified against the sha256 the manifest
    carries before a single line of it is used."""
    resolved = corpus.resolve_subset(repo_root, subset_id)
    index_files = _find_index_files(resolved, subset_id)
    tools_manifest_path = os.path.join(repo_root, "manifests", "MAN-tools.v2.json")
    tools = corpus.read_json(tools_manifest_path)
    if extractor not in EXTRACTORS:
        raise ValueError("extractor must be one of %s" % (EXTRACTORS,))
    identities = {tool: _read_tool_identity(tools, tool) for tool in (extractor, MATCHER)}
    return {
        "corpus_manifest": resolved["corpus_manifest"],
        "tools_manifest": {"path": "manifests/MAN-tools.v2.json",
                           "sha256": corpus.compute_sha256(tools_manifest_path)},
        "subset_id": subset_id, "subset_dir": resolved["subset_dir"],
        "checksum_list": resolved["checksum_list"],
        "index": index_files, "tools": identities, "extractor": extractor,
        "matcher": MATCHER,
    }


def _find_index_files(resolved, subset_id):
    """The .MFR and the .MFA index file of the subset, each checked against
    its sha256 in the manifest."""
    letter = subset_id.rsplit("_", 1)[-1]          # DB1_B -> B
    index_files = {}
    for name in resolved["manifest"]["index_files"]:
        if _is_index_of(name, letter):
            kind = name.rsplit(".", 1)[1]              # MFR or MFA
            index_files[kind] = _read_index_file(resolved, name)
    if set(index_files) != {"MFR", "MFA"}:
        raise ValueError("subset %s: expected one .MFR and one .MFA index, "
                         "found %s" % (subset_id, sorted(index_files)))
    return index_files


def _is_index_of(name, letter):
    """True for an index file of the subset letter: index_<letter>.<kind>."""
    if not name.startswith("index_"):
        return False
    stem = name[len("index_"):].split(".")[0]  # index_B.MFR -> B
    return stem.upper() == letter.upper()


def _read_index_file(resolved, name):
    declared, status = corpus.read_field(resolved["manifest"], "index_files",
                                         name, "sha256")
    path = os.path.join(resolved["corpus_root"], "Dbs", name)
    got = corpus.compute_sha256(path)
    if got != declared:
        raise ValueError("%s: sha256 %s, manifest says %s"
                         % (name, got, declared))
    return {"name": name, "path": path, "sha256": got, "status": status}


def _read_tool_identity(tools, tool):
    """The command, the flags and the binaries of `tool`, with the sha256
    that MAN-tools.v2 gives each binary."""
    command, _ = corpus.read_field(tools, "tools", tool, "invocation", "command")
    flags, _ = corpus.read_field(tools, "tools", tool, "invocation", "flags")
    if tool == "iso-extract":
        # the caller this repository owns, and the library it drives;
        # MAN-tools.v2 gives the tool an identity over both digests
        return {"command": command, "flags": flags,
                "binary": _read_binary_field(tools, tool, "caller_path"),
                "sha256_manifest": _read_binary_field(tools, tool, "caller_sha256"),
                "library": _read_binary_field(tools, tool, "library_path"),
                "library_sha256_manifest": _read_binary_field(tools, tool, "library_sha256")}
    return {"command": command, "flags": flags,
            "binary": _read_binary_field(tools, tool, "path"),
            "sha256_manifest": _read_binary_field(tools, tool, "sha256")}


def _read_binary_field(tools, tool, key):
    value, _ = corpus.read_field(tools, "tools", tool, "binary", key)
    return value


def read_index(path):
    """The pairs an index file names, in file order. Every line is two names
    and a CRLF (`INV-005` F-7); nothing is reordered or de-duplicated, so a
    self-comparison the organisers' list contains stays in."""
    with open(path, encoding="ascii", newline="") as file:
        return [_parse_index_line(path, line) for line in file]


def _parse_index_line(path, line):
    parts = line.rstrip("\r\n").split()
    if len(parts) != 2:
        raise ValueError("%s: a line with %d fields: %r"
                         % (path, len(parts), line))
    return parts[0], parts[1]


def verify_manifests_first(repo_root, corpus_root):
    """`REF-014` decision 5: a run that produces numbers verifies its
    dataset and tool manifests first, and does not start if verification
    fails. The metrics manifest is verified with them. Returns the summary
    per manifest; raises on any failed or refused check."""
    report = {}
    for name in ("MAN-fvc2002.v1.json", "MAN-tools.v2.json",
                 "MAN-metrics.v1.json"):
        report[name] = _verify_manifest(repo_root, corpus_root, name)
    return report


def _verify_manifest(repo_root, corpus_root, name):
    """The summary of the manifest `name`; raises on a failed or refused field."""
    path = os.path.join(repo_root, "manifests", name)
    fields = manifest_verify.verify(path, repo_root, image_root="/",
                                    corpus_root=corpus_root)
    summary = manifest_verify.summarise(fields)
    if summary["failed"] or summary["refused"]:
        failed_paths = [field.path for field in fields if field.refused or
                        (field.checked and not field.ok)]
        raise ValueError("%s: %d failed, %d refused: %s" % (
            name, summary["failed"], summary["refused"], failed_paths[:N_PATHS_SHOWN]))
    return {key: summary[key] for key in ("total", "checked", "failed", "refused")}


def read_metric_definitions(repo_root):
    """The registered metrics, from MAN-metrics.v1, checked against the text
    this module implements.

    A run record names its metrics by id and version and copies the
    registered definition beside each value. The registration is the
    manifest's; the implementation is this module's; and the only way to
    know they agree is to compare the text, which happens here on every run.
    A manifest whose text differs from METRICS is a manifest this module does
    not implement, and the run stops rather than compute one thing under the
    name of another."""
    manifest_path = os.path.join(repo_root, "manifests", "MAN-metrics.v1.json")
    manifest = corpus.read_json(manifest_path)
    out = {name: _read_registered_metric(manifest, name, text) for name, text in METRICS.items()}
    return {"path": "manifests/MAN-metrics.v1.json",
            "sha256": corpus.compute_sha256(manifest_path),
            "metrics": out}


def _read_registered_metric(manifest, name, text):
    """The id, version and definition of the metric `name`; refuses a
    definition that is not `text`."""
    registered, _ = corpus.read_field(manifest, "metrics", name, "definition")
    if registered != text:
        raise ValueError("MAN-metrics.v1 registers %s with a definition "
                         "this module does not implement" % name)
    metric_id, _ = corpus.read_field(manifest, "metrics", name, "id")
    version, _ = corpus.read_field(manifest, "metrics", name, "version")
    return {"id": metric_id, "version": version, "definition": registered}


# ---------------------------------------------------------------- the tools
def check_binaries(identities):
    """The binary in this image is the binary the manifest names, or the run
    stops: a score from a different bozorth3 is not this repository's
    number. Returns the digests actually measured."""
    measured = {}
    for tool, identity in identities.items():
        measured[tool] = _measure_binary(tool, identity["binary"], identity["sha256_manifest"])
        if "library" in identity:
            measured[tool + " library"] = _measure_binary(
                tool, identity["library"], identity["library_sha256_manifest"])
    return measured


def _measure_binary(tool, path, sha256_manifest):
    """The sha256 of the binary at `path`; refuses one that is not `sha256_manifest`."""
    got = corpus.compute_sha256(path)
    if got != sha256_manifest:
        raise ValueError("%s at %s has sha256 %s; MAN-tools.v2 says %s"
                         % (tool, path, got, sha256_manifest))
    return got


# -------------------------------------------------------------- the metrics
def compute_eer_at_1(genuine, impostor):
    """`eer@1`, as METRICS["eer@1"] states it. Returns the EER and the
    threshold it was taken at, both needed to check the number."""
    scores = Scores(np.asarray(genuine, dtype=np.int64), np.asarray(impostor, dtype=np.int64))
    thresholds = np.unique(np.concatenate([scores.genuine, scores.impostor]))
    thresholds = np.append(thresholds, thresholds[-1] + 1)
    best = None
    for threshold in thresholds:
        reading = _read_threshold(_compute_rates_at_or_above, scores, threshold)
        # Strict less-than: on a tie the earlier, smaller threshold stays.
        if best is None or reading[0] < best[0]:
            best = reading
    _, threshold, fmr, fnmr = best
    return (fmr + fnmr) / 2.0, {"threshold": threshold, "fmr": fmr, "fnmr": fnmr}


def compute_eer_variants(genuine, impostor):
    """Every reading an equal-error rate admits, computed side by side, so
    that INV-017 can say whether the choices METRICS["eer@1"] makes change
    the number on this data.

    The open choices: whether a pair at the threshold is accepted (>= or >),
    whether the sweep includes a threshold that rejects everything, and, on a
    tie in the gap |FMR - FNMR|, whether the smallest or the largest threshold
    is taken. Each combination is returned under a name; the reading
    METRICS["eer@1"] states is `>=, with reject-all, smallest`."""
    scores = Scores(np.asarray(genuine, dtype=np.int64), np.asarray(impostor, dtype=np.int64))
    observed = np.unique(np.concatenate([scores.genuine, scores.impostor]))
    out = {}
    for accept, compute_rates in ((">=", _compute_rates_at_or_above),
                                  (">", _compute_rates_above)):
        for extra in ("with reject-all", "observed only"):
            thresholds = (observed if extra == "observed only"
                          else np.append(observed, observed[-1] + 1))
            readings = [_read_threshold(compute_rates, scores, threshold)
                        for threshold in thresholds]
            out.update(_pick_tied_readings("%s, %s" % (accept, extra), readings))
    return out


def _read_threshold(compute_rates, scores, threshold):
    """(|FMR - FNMR|, threshold, FMR, FNMR) at one threshold."""
    fmr, fnmr = compute_rates(scores, threshold)
    return abs(fmr - fnmr), int(threshold), fmr, fnmr


def _compute_rates_at_or_above(scores, threshold):
    """FMR and FNMR when a pair at the threshold is accepted."""
    fmr = float((scores.impostor >= threshold).sum()) / len(scores.impostor)
    fnmr = float((scores.genuine < threshold).sum()) / len(scores.genuine)
    return fmr, fnmr


def _compute_rates_above(scores, threshold):
    """FMR and FNMR when a pair at the threshold is rejected."""
    fmr = float((scores.impostor > threshold).sum()) / len(scores.impostor)
    fnmr = float((scores.genuine <= threshold).sum()) / len(scores.genuine)
    return fmr, fnmr


def _pick_tied_readings(name, readings):
    """The EER at the smallest and at the largest threshold of the least gap,
    under `<name>, smallest` and `<name>, largest`."""
    gap = min(reading[0] for reading in readings)
    tied = [reading for reading in readings if reading[0] == gap]
    out = {}
    for rule, pick in (("smallest", tied[0]), ("largest", tied[-1])):
        _, threshold, fmr, fnmr = pick
        out["%s, %s" % (name, rule)] = {
            "eer": (fmr + fnmr) / 2.0, "threshold": threshold,
            "fmr": fmr, "fnmr": fnmr, "n_tied": len(tied)}
    return out


def compute_auc_at_1(genuine, impostor):
    """`auc@1`, as METRICS["auc@1"] states it: exact, by average ranks."""
    genuine_scores = np.asarray(genuine, dtype=np.float64)
    impostor_scores = np.asarray(impostor, dtype=np.float64)
    ranks = _rank_with_ties(np.concatenate([genuine_scores, impostor_scores]))
    rank_sum_genuine = float(ranks[:len(genuine_scores)].sum())
    n_genuine, n_impostor = len(genuine_scores), len(impostor_scores)
    u_statistic = rank_sum_genuine - n_genuine * (n_genuine + 1) / 2.0
    return u_statistic / (n_genuine * n_impostor)


def _rank_with_ties(all_scores):
    """Ranks from 1 in merge-sort order; tied scores share the mean of their ranks."""
    order = np.argsort(all_scores, kind="mergesort")
    ranks = np.empty(len(all_scores), dtype=np.float64)
    sorted_scores = all_scores[order]
    start = 0
    while start < len(sorted_scores):
        end = _find_last_tie(sorted_scores, start)
        # ranks are 1-based; a run of ties from k to j shares their mean
        ranks[order[start:end + 1]] = (start + 1 + end + 1) / 2.0
        start = end + 1
    return ranks


def _find_last_tie(sorted_scores, start):
    """The last position of the run of scores equal to the one at `start`."""
    end = start
    while end + 1 < len(sorted_scores) and sorted_scores[end + 1] == sorted_scores[start]:
        end += 1
    return end


def compute_auc_pairwise(genuine, impostor):
    """The same quantity by direct enumeration, for the check in INV-017
    that the rank form and the definition's probability agree."""
    genuine_scores = np.asarray(genuine, dtype=np.int64)
    impostor_scores = np.asarray(impostor, dtype=np.int64)
    total = 0.0
    for start in range(0, len(genuine_scores), PAIRWISE_CHUNK):
        genuine_chunk = genuine_scores[start:start + PAIRWISE_CHUNK][:, None]
        total += (float((genuine_chunk > impostor_scores[None, :]).sum())
                  + TIE_WEIGHT * float((genuine_chunk == impostor_scores[None, :]).sum()))
    return total / (len(genuine_scores) * len(impostor_scores))
