"""Experiment declarations, their cells, and the status of each cell.

A declaration is a TOML file in `experiments/`. It names a procedure, the
values that stay fixed and the values that vary. This module reads and
checks the declarations and expands each one into cells. It resolves each
value of a cell to content through the manifests. It matches the records
under `runs/` to the cells by that content, computes the family digest and
gives each cell a status.

This module is engineering. It computes no number that a claim cites.
`docs/experiments.md` is its design note. The host loads declarations
without numpy, so `matching` and `run_record` are imported inside the
functions that need them.
"""
import datetime
import hashlib
import json
import os
import re
import tomllib

from implementation.library import corpus

# The vocabulary of a declaration. A key outside these lists is refused.
VOCABULARY = ("dataset", "protocol", "matcher", "extractor", "metrics")
TOP_KEYS = ("id", "question", "procedure", "declared", "declared_after_runs",
            "declared_note", "fixed", "vary")
REQUIRED = ("id", "question", "procedure", "declared", "fixed", "vary")
PROCEDURES = ("matching",)
# "organisers-lists" is the pair of index files that MAN-fvc2002.v1 records
# for the letter of the subset. matching.resolve() finds them by the same
# rule.
PROTOCOLS = ("organisers-lists",)

ID_FORM = re.compile(r"^EXP-[0-9]{3}$")
VALUE_FORM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@/-]*$")


def _sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical(obj):
    """JSON with sorted keys and no spaces: the input of a digest."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


# ------------------------------------------------------------ declarations
def _refuse(name, text):
    raise ValueError("%s: %s" % (name, text))


def _check_value(name, key, value):
    if not isinstance(value, str) or not VALUE_FORM.match(value):
        _refuse(name, "%s: %r is not a value this vocabulary accepts"
                % (key, value))


def _check_list(name, key, values):
    if not isinstance(values, list) or not values:
        _refuse(name, "%s must be a list that is not empty" % key)
    for value in values:
        _check_value(name, key, value)
    if len(set(values)) != len(values):
        _refuse(name, "%s names a value twice" % key)


def parse(data, name):
    """Check one declaration, given as bytes. Return it as a dict.

    Raise ValueError for an unknown key, a missing key, a key that is both
    fixed and varied, a key of the vocabulary that the declaration omits,
    or a value of the wrong type."""
    try:
        decl = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        _refuse(name, "not a TOML file: %s" % exc)
    unknown = sorted(set(decl) - set(TOP_KEYS))
    if unknown:
        _refuse(name, "unknown key %s" % ", ".join(unknown))
    missing = [k for k in REQUIRED if k not in decl]
    if missing:
        _refuse(name, "missing key %s" % ", ".join(missing))
    if not isinstance(decl["id"], str) or not ID_FORM.match(decl["id"]):
        _refuse(name, "id must have the form EXP-nnn")
    if not name.startswith(decl["id"] + "-") or not name.endswith(".toml"):
        _refuse(name, "the file name must be <id>-<slug>.toml")
    if decl["procedure"] not in PROCEDURES:
        _refuse(name, "unknown procedure %r" % decl["procedure"])
    for key in ("question", "declared_note"):
        if key in decl and not isinstance(decl[key], str):
            _refuse(name, "%s must be text" % key)
    declared = decl["declared"]
    if (not isinstance(declared, datetime.date)
            or isinstance(declared, datetime.datetime)):
        _refuse(name, "declared must be a date")
    if not isinstance(decl.get("declared_after_runs", False), bool):
        _refuse(name, "declared_after_runs must be true or false")
    for section in ("fixed", "vary"):
        if not isinstance(decl[section], dict):
            _refuse(name, "[%s] must be a table" % section)
        unknown = sorted(set(decl[section]) - set(VOCABULARY))
        if unknown:
            _refuse(name, "unknown key %s in [%s]"
                    % (", ".join(unknown), section))
    both = sorted(set(decl["fixed"]) & set(decl["vary"]))
    if both:
        _refuse(name, "%s is both fixed and varied" % ", ".join(both))
    absent = [k for k in VOCABULARY
              if k not in decl["fixed"] and k not in decl["vary"]]
    if absent:
        _refuse(name, "the declaration does not give %s" % ", ".join(absent))
    if not decl["vary"]:
        _refuse(name, "[vary] is empty, so there is nothing to compare")
    for key, value in decl["fixed"].items():
        if key == "metrics":
            _check_list(name, key, value)
        else:
            _check_value(name, key, value)
    for key, values in decl["vary"].items():
        if key == "metrics":
            _refuse(name, "metrics cannot vary: one run computes every "
                          "metric it names")
        _check_list(name, key, values)
    decl = dict(decl)
    decl["declared"] = declared.isoformat()
    decl["declared_after_runs"] = decl.get("declared_after_runs", False)
    decl["path"] = "experiments/" + name
    decl["sha256"] = hashlib.sha256(data).hexdigest()
    return decl


def load_all(repo_root):
    """Every declaration in `experiments/`, checked, in the order of id."""
    base = os.path.join(repo_root, "experiments")
    decls = []
    for name in sorted(os.listdir(base)):
        if not name.endswith(".toml"):
            continue
        with open(os.path.join(base, name), "rb") as fp:
            decls.append(parse(fp.read(), name))
    ids = [d["id"] for d in decls]
    twice = sorted({i for i in ids if ids.count(i) > 1})
    if twice:
        raise ValueError("more than one declaration has the id %s"
                         % ", ".join(twice))
    return sorted(decls, key=lambda d: d["id"])


def find(repo_root, exp_id):
    """The declaration with this id. Raise ValueError if there is none."""
    for decl in load_all(repo_root):
        if decl["id"] == exp_id:
            return decl
    raise ValueError("no declaration in experiments/ has the id %r" % exp_id)


def expand(decl):
    """The cells of a declaration, one for each combination of the varied
    values. The first varied key changes slowest. Each cell has every key
    of the vocabulary."""
    combos = [{}]
    for key, values in decl["vary"].items():
        combos = [dict(c, **{key: v}) for c in combos for v in values]
    return [dict({k: (list(v) if isinstance(v, list) else v)
                  for k, v in decl["fixed"].items()}, **combo)
            for combo in combos]


def cell_id(decl, cell):
    """The name of a cell: each varied key as key=value, joined by commas.
    A slash in a value becomes an underscore."""
    return ",".join("%s=%s" % (k, cell[k].replace("/", "_"))
                    for k in decl["vary"])


# ------------------------------------------------------------- resolution
def _manifest(repo_root, name):
    with open(os.path.join(repo_root, "manifests", name),
              encoding="utf-8") as fp:
        return json.load(fp)


def _organisers_lists(corpus_man, subset_id):
    letter = subset_id.rsplit("_", 1)[-1]
    found = {}
    for name in corpus_man["index_files"]:
        if not name.startswith("index_"):
            continue
        if name[len("index_"):].split(".")[0].upper() != letter.upper():
            continue
        sha, _ = corpus.read_field(corpus_man, "index_files", name, "sha256")
        found[name.rsplit(".", 1)[1]] = sha
    if set(found) != {"MFR", "MFA"}:
        raise ValueError("%s: MAN-fvc2002.v1 has no .MFR and .MFA index "
                         "for this subset" % subset_id)
    return {"genuine_sha256": found["MFR"], "impostor_sha256": found["MFA"]}


def _tool(tools_man, name):
    flags, _ = corpus.read_field(tools_man, "tools", name, "invocation",
                                 "flags")
    if "caller_sha256" in tools_man["tools"][name]["binary"]:
        sha, _ = corpus.read_field(tools_man, "tools", name, "binary",
                                   "caller_sha256")
        lib, _ = corpus.read_field(tools_man, "tools", name, "binary",
                                   "library_sha256")
        return {"binary_sha256": sha, "library_sha256": lib,
                "flags": list(flags)}
    sha, _ = corpus.read_field(tools_man, "tools", name, "binary", "sha256")
    return {"binary_sha256": sha, "flags": list(flags)}


def resolve(repo_root, cell):
    """The content of each value of a cell, read from the manifests.

    Raise ValueError for a value that the matching procedure cannot run.
    The content is what a record of the cell must carry: digests, flags,
    the conversion and the metric definitions."""
    from implementation.library import iso_xyt, matching

    corpus_man = _manifest(repo_root, "MAN-fvc2002.v1.json")
    tools_man = _manifest(repo_root, "MAN-tools.v2.json")
    subset_id = cell["dataset"]
    if subset_id not in corpus_man["subsets"]:
        raise ValueError("dataset %r is not a subset of MAN-fvc2002.v1"
                         % subset_id)
    list_rel, _ = corpus.read_field(corpus_man, "subsets", subset_id,
                                    "checksums")
    declared = corpus_man["subsets"][subset_id]["checksums"]["sha256"]
    got = corpus.sha256_of(os.path.join(repo_root, list_rel))
    if got != declared:
        raise ValueError("%s: sha256 %s, the manifest says %s"
                         % (list_rel, got, declared))
    if cell["protocol"] not in PROTOCOLS:
        raise ValueError("protocol %r is not one of %s"
                         % (cell["protocol"], PROTOCOLS))
    if cell["matcher"] != matching.MATCHER:
        raise ValueError("matcher %r: the matching procedure runs %s only"
                         % (cell["matcher"], matching.MATCHER))
    if cell["extractor"] not in matching.EXTRACTORS:
        raise ValueError("extractor %r is not one of %s"
                         % (cell["extractor"], matching.EXTRACTORS))
    extractor = _tool(tools_man, cell["extractor"])
    if cell["extractor"] == "iso-extract":
        # matching.measure() applies this conversion and records it
        module = os.path.relpath(iso_xyt.__file__, repo_root)
        extractor["conversion"] = dict(matching.CONVERSION_DEFAULT,
                                       module=module.replace(os.sep, "/"))
    defs = matching.metric_definitions(repo_root)["metrics"]
    metrics = {}
    for name in cell["metrics"]:
        if name not in defs:
            raise ValueError("metric %r is not one that matching computes"
                             % name)
        metrics[name] = {"version": defs[name]["version"],
                         "definition_sha256":
                             _sha256_text(defs[name]["definition"])}
    return {
        "dataset": {"checksum_list_sha256": got},
        "protocol": _organisers_lists(corpus_man, subset_id),
        "matcher": _tool(tools_man, cell["matcher"]),
        "extractor": extractor,
        "metrics": metrics,
    }


def family(decl, resolved):
    """The family digest: sha256 over the content of the fixed keys. It
    groups runs for display only; M-2 stays open (docs/experiments.md)."""
    payload = {k: resolved[k] for k in sorted(decl["fixed"])}
    return _sha256_text(canonical(payload))


# ---------------------------------------------------------------- records
def describe(record):
    """The content of each key of the vocabulary in one record.

    A record of the second composition names its extractor and matcher. A
    record of the first composition does not, so read both from `tools`:
    the matcher is the tool that matching.MATCHER names, and the extractor
    is the other tool. Raise ValueError if `tools` does not give one of
    each."""
    from implementation.library import matching

    tools = record["tools"]
    named = ("extractor" in record, "matcher" in record)
    if all(named):
        extractor, matcher = record["extractor"], record["matcher"]
        composition = "named"
    elif not any(named):
        names = sorted(tools)
        matchers = [n for n in names if n == matching.MATCHER]
        extractors = [n for n in names if n in matching.EXTRACTORS]
        if len(names) != 2 or len(matchers) != 1 or len(extractors) != 1:
            raise ValueError("the record has no extractor field, and its "
                             "tools %s do not give one extractor and one "
                             "matcher" % names)
        extractor, matcher = extractors[0], matchers[0]
        composition = "from tools"
    else:
        raise ValueError("the record names one of extractor and matcher "
                         "and not the other")

    def tool(name):
        t = tools[name]
        out = {"binary_sha256": t["sha256_measured"],
               "flags": list(t["flags"])}
        if "library_sha256_measured" in t:
            out["library_sha256"] = t["library_sha256_measured"]
        return out

    ext = tool(extractor)
    if record.get("conversion") is not None:
        ext["conversion"] = record["conversion"]
    proto = record["protocol"]
    return {
        "composition": composition,
        "names": {"dataset": record["dataset"]["id"], "extractor": extractor,
                  "matcher": matcher, "metrics": sorted(record["metrics"])},
        "content": {
            "dataset": {"checksum_list_sha256":
                        record["dataset"]["set"]["sha256"]},
            "protocol": {"genuine_sha256": proto["genuine"]["sha256"],
                         "impostor_sha256": proto["impostor"]["sha256"]},
            "matcher": tool(matcher),
            "extractor": ext,
            "metrics": {m: {"version": v["version"],
                            "definition_sha256":
                                _sha256_text(v["definition"])}
                        for m, v in record["metrics"].items()},
        },
    }


def matches(described, resolved):
    """True when a record carries the content of every value of a cell.
    The record may carry more metrics than the cell names."""
    content = described["content"]
    for key in ("dataset", "protocol", "matcher", "extractor"):
        if content[key] != resolved[key]:
            return False
    return all(content["metrics"].get(m) == c
               for m, c in resolved["metrics"].items())


def read_record(record_dir):
    """A record directory: its results.json as parsed, and as bytes."""
    with open(os.path.join(record_dir, "results.json"), "rb") as fp:
        data = fp.read()
    return json.loads(data), data


def records(repo_root):
    """Every record under `runs/`, by id, with its description and the
    sha256 of its results.json."""
    base = os.path.join(repo_root, "runs")
    out = {}
    for rid in sorted(os.listdir(base)):
        rdir = os.path.join(base, rid)
        if not os.path.isfile(os.path.join(rdir, "results.json")):
            continue
        rec, data = read_record(rdir)
        out[rid] = {"id": rid, "dir": rdir, "record": rec,
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "created": rec["record"]["created"],
                    "described": describe(rec)}
    return out


def _json_file(path):
    with open(path, encoding="utf-8") as fp:
        return json.load(fp)


def agreement(first_dir, other_dir, metric_names):
    """Whether two record directories hold the same pairs, the same scores,
    the same minutia counts and the same metric values, as doubles."""
    a = _json_file(os.path.join(first_dir, "observation.json"))
    b = _json_file(os.path.join(other_dir, "observation.json"))
    ra, _ = read_record(first_dir)
    rb, _ = read_record(other_dir)
    return {
        "pairs_equal": [r[:3] for r in a["pairs"]] == [r[:3] for r in b["pairs"]],
        "scores_equal": [r[3] for r in a["pairs"]] == [r[3] for r in b["pairs"]],
        "minutia_counts_equal": a["minutia_count"] == b["minutia_count"],
        "observation_sha256_equal":
            ra["observation"]["sha256"] == rb["observation"]["sha256"],
        "metrics_equal": {m: ra["metrics"][m]["value"]
                          == rb["metrics"][m]["value"] for m in metric_names},
    }


def agrees(report):
    return (report["pairs_equal"] and report["scores_equal"]
            and report["minutia_counts_equal"]
            and report["observation_sha256_equal"]
            and all(report["metrics_equal"].values()))


def rederives_equal(report):
    """True when every check of run_record.rederive() holds."""
    return (report["observation_sha256_matches"]
            and report["n_genuine_matches"] and report["n_impostor_matches"]
            and report["eer@1"]["equal"] and report["eer@1"]["threshold_equal"]
            and report["auc@1"]["equal"]
            and report["auc@1"]["pairwise_equals_rank_form"]
            and report["definitions_present"])


# ----------------------------------------------------------------- status
STATES = ("ok", "broken", "missing")


def cell_status(record_rows):
    """`broken` if a record does not re-derive equal, `ok` if a record
    exists, `missing` if none does."""
    if any(not r["rederives_equal"] for r in record_rows):
        return "broken"
    return "ok" if record_rows else "missing"


def status(repo_root):
    """The model of every declared experiment: its cells, the records that
    match each cell, and the status of each cell. The records that no cell
    claims are listed apart."""
    from implementation.library import run_record

    recs = records(repo_root)
    rederived = {}
    claimed = set()
    model = []
    for decl in load_all(repo_root):
        cells = []
        for cell in expand(decl):
            resolved = resolve(repo_root, cell)
            hits = sorted((r for r in recs.values()
                           if matches(r["described"], resolved)),
                          key=lambda r: (r["created"], r["id"]))
            rows = []
            for r in hits:
                claimed.add(r["id"])
                if r["id"] not in rederived:
                    rederived[r["id"]] = run_record.rederive(r["dir"])
                rep = rederived[r["id"]]
                rows.append({
                    "id": r["id"], "created": r["created"],
                    "sha256": r["sha256"],
                    "composition": r["described"]["composition"],
                    "rederive": rep, "rederives_equal": rederives_equal(rep),
                    "metrics": {m: r["record"]["metrics"][m]["value"]
                                for m in cell["metrics"]},
                })
            for row, r in zip(rows[1:], hits[1:]):
                row["agreement"] = agreement(hits[0]["dir"], r["dir"],
                                             cell["metrics"])
            cells.append({"id": cell_id(decl, cell), "values": cell,
                          "resolved": resolved,
                          "family": family(decl, resolved),
                          "records": rows, "status": cell_status(rows)})
        model.append({k: decl[k] for k in (
            "id", "path", "sha256", "question", "procedure", "declared",
            "declared_after_runs", "fixed", "vary")}
            | {"declared_note": decl.get("declared_note", ""),
               "cells": cells})
    return {
        "experiments": model,
        "records": {rid: {"sha256": r["sha256"], "created": r["created"],
                          "composition": r["described"]["composition"]}
                    for rid, r in recs.items()},
        "unclaimed": sorted(set(recs) - claimed),
    }


def _yes(flag):
    return "yes" if flag else "NO"


def lines(model):
    """The status model as lines of text, for `make status`."""
    out = []
    for exp in model["experiments"]:
        fixed = exp["fixed"]
        out.append("%s  %s" % (exp["id"], exp["path"]))
        out.append("  %s; fixed: %s" % (exp["procedure"], "; ".join(
            "%s %s" % (k, ", ".join(v) if isinstance(v, list) else v)
            for k, v in fixed.items())))
        out.append("  declared %s%s" % (
            exp["declared"],
            ", after the runs" if exp["declared_after_runs"] else ""))
        families = sorted({c["family"] for c in exp["cells"]})
        out.append("  family %s" % ", ".join(f[:16] for f in families))
        for cell in exp["cells"]:
            out.append("  %-24s %s" % (cell["id"], cell["status"]))
            for row in cell["records"]:
                out.append("    record %s  re-derives equal: %s  %s" % (
                    row["id"], _yes(row["rederives_equal"]),
                    "  ".join("%s %r" % (m, v)
                              for m, v in row["metrics"].items())))
                if "agreement" in row:
                    out.append("      against %s: %s" % (
                        cell["records"][0]["id"],
                        _agreement_text(row["agreement"])))
    out.append("")
    out.append("records under runs/ that no cell claims: %s"
               % (", ".join(model["unclaimed"]) or "none"))
    return out


def _agreement_text(rep):
    return "pairs %s, scores %s, minutia counts %s, metrics %s" % (
        _yes(rep["pairs_equal"]), _yes(rep["scores_equal"]),
        _yes(rep["minutia_counts_equal"]),
        _yes(all(rep["metrics_equal"].values())))
