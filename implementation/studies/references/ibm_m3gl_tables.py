"""The tables of Brief RECS-9 (`experiments/REFERENCES-IBM-M3GL-DB1A.toml`):
the ranking with its comparisons, the length of M, the sequential reading
of the IBM order, the own choice of M3gl, the time comparisons and p* in
the three modes of the cascade. Pure functions of the rows that
`ibm_m3gl.py` measures.
"""
import numpy as np

from implementation.alignment import cascades
from implementation.common import stats
from implementation.extraction import templates
from implementation.studies.references import one_to_many, references_run, references_step1

COMPUTED = ("ibm", "radial", "m3gl")
COMPARATORS = ("A3", "manuscript", "jiang_yau", "mcc")
FIXED = (("I1: hit@20 of the IBM order minus chance", "ibm", 20),
         ("R1: hit@20 of the radial order minus chance", "radial", 20),
         ("G1: hit@1 of M3gl minus chance", "m3gl", 1))
# (name, the method whose hits come first, the other method, rank cutoff)
RANK_DIFFERENCES = (("I2: hit@20, A3 minus the IBM order", "A3", "ibm", 20),
                    ("I3: hit@20, A3 minus the radial order", "A3", "radial", 20),
                    ("I5: hit@20, the manuscript minus the IBM order", "manuscript", "ibm", 20),
                    ("G2: hit@1, M3gl minus MCC", "m3gl", "mcc", 1),
                    ("G3: hit@1, M3gl minus Jiang-Yau", "m3gl", "jiang_yau", 1))
# (name, the first stage, the second stage), both at K = 20
TIME_DIFFERENCES = (("I4: cascade time at K = 20, A3 minus the IBM order", "A3", "ibm"),
                    ("I6: cascade time at K = 20, the manuscript minus the IBM order",
                     "manuscript", "ibm"),
                    ("G4: cascade time at K = 20, M3gl minus Jiang-Yau", "m3gl", "jiang_yau"))
FIXED_DIRECTIONS = {name: "above 0" for name, _, _ in FIXED}
TIMED_LIST = "20"


# ------------------------------------------------------------ ranking
def build_ranking_tables(rank_rows, comparator_rows, bootstrap):
    """hit@K and chance of each computed method and each comparator, and
    the comparisons I1 to I3 and G1 to G3, with intervals of the
    stats.FingerBootstrap `bootstrap`. M3gl draws its chance at K' = min(K,
    abs(M))."""
    tables, comparisons = [], []
    for extractor in templates.EXTRACTORS:
        method_rows = _list_method_rows(rank_rows, comparator_rows, extractor)
        tables.extend(dict(_build_cell(method, rows, bootstrap), extractor=extractor)
                      for method, rows in method_rows.items())
        comparisons.extend(dict(comparison, extractor=extractor)
                           for comparison in _compare_rankings(method_rows, bootstrap))
    return tables, comparisons


def _list_method_rows(rank_rows, comparator_rows, extractor):
    """{method: rows in pair order} of one extractor; the comparators in
    the pair order of the computed methods."""
    out = {method: sorted((row for row in rank_rows
                           if row["method"] == method and row["extractor"] == extractor),
                          key=lambda row: row["pair"]) for method in COMPUTED}
    pairs = [row["pair"] for row in out["ibm"]]
    out.update({comparator: [comparator_rows[(comparator, pair_index, extractor)]
                             for pair_index in pairs] for comparator in COMPARATORS})
    return out


def _build_cell(method, rows, bootstrap):
    cell = references_step1.build_ranking_cell((method, rows), (method, rows), bootstrap)
    for rank_cutoff in references_run.HIT_K:
        cell["chance@%d" % rank_cutoff] = float(np.mean(compute_chances(rows, rank_cutoff)))
    return dict(cell, method=method)


def compute_chances(rows, rank_cutoff):
    """The chance of a random list of the length of each row's list at K:
    K' = min(K, list_length) when the row has a list length."""
    return np.array([stats.compute_chance(row["n_a"] * row["n_b"], row["G"],
                                          min(rank_cutoff, row.get("list_length", rank_cutoff)))
                     for row in rows], float)


def _compare_rankings(method_rows, bootstrap):
    comparisons = []
    for name, method, rank_cutoff in FIXED:
        differences = (stats.compute_hits(method_rows[method], rank_cutoff)
                       - compute_chances(method_rows[method], rank_cutoff))
        comparisons.append(_compare(name, (differences, method_rows[method]), bootstrap))
    for name, first, second, rank_cutoff in RANK_DIFFERENCES:
        differences = (stats.compute_hits(method_rows[first], rank_cutoff)
                       - stats.compute_hits(method_rows[second], rank_cutoff))
        comparisons.append(_compare(name, (differences, method_rows["ibm"]), bootstrap))
    return comparisons


def _compare(name, measured, bootstrap):
    """The comparison `name` of (the paired differences, their rows)."""
    differences, rows = measured
    return dict(references_step1.compare_differences(differences, rows, bootstrap), name=name)


# ------------------------------------------------------------ M, the IBM reading, the own choice
def describe_list_lengths(rank_rows, list_lengths):
    """abs(M) per extractor: the median and the quartiles, and the share of
    pairs with abs(M) < K for each K."""
    out = {}
    for extractor in templates.EXTRACTORS:
        lengths = np.array([row["list_length"] for row in rank_rows
                            if row["method"] == "m3gl" and row["extractor"] == extractor], float)
        out[extractor] = {"pairs": len(lengths), "quartiles": [
            float(value) for value in np.percentile(lengths, [25, 50, 75])],
            "share_below": {str(list_length): float(np.mean(lengths < list_length))
                            for list_length in list_lengths if list_length is not None}}
    return out


def describe_sequential(sequential_rows):
    """The sequential reading of the IBM order per extractor: the share of
    pairs where a pair reaches k_min, the median position of the first such
    pair and the E4 success of that pair."""
    out = {}
    for extractor in templates.EXTRACTORS:
        rows = [row for row in sequential_rows if row["extractor"] == extractor]
        reached = [row for row in rows if row["position"] is not None]
        out[extractor] = {
            "pairs": len(rows), "reached": len(reached),
            "share_reached": len(reached) / len(rows) if rows else None,
            "median_position": _find_median([row["position"] for row in reached]),
            "success_of_first": _find_share([row["success"] for row in reached])}
    return out


def describe_own_choice(choice_rows):
    """M3gl's own choice per extractor: the pairs with a reference, the
    median abs(E) of the chosen reference and the E4 success of its
    hypothesis, over all pairs."""
    out = {}
    for extractor in templates.EXTRACTORS:
        rows = [row for row in choice_rows if row["extractor"] == extractor]
        chosen = [row for row in rows if row["reference_count"] is not None]
        out[extractor] = {
            "pairs": len(rows), "with_reference": len(chosen),
            "median_reference_count": _find_median([row["reference_count"] for row in chosen]),
            "success": _find_share([row["success"] for row in rows])}
    return out


def describe_step_times(step_rows, times):
    """The mean time to the first IBM pair that reaches k_min, over the
    pairs that reach one, and the mean time of the global step of M3gl,
    over the pairs with a reference. `step_rows` is (sequential rows, own
    choice rows)."""
    sequential_rows, choice_rows = step_rows
    time_of = {(timing["filter"], timing["pair"], timing["extractor"]): timing["total_ns"]
               for timing in times}
    return {extractor: {
        "ibm_first_ns": _find_mean([time_of[("ibm_sequential", row["pair"], extractor)]
                                    for row in sequential_rows if row["extractor"] == extractor
                                    and row["position"] is not None]),
        "m3gl_global_ns": _find_mean([time_of[("m3gl_global", row["pair"], extractor)]
                                      for row in choice_rows if row["extractor"] == extractor
                                      and row["reference_count"] is not None])}
        for extractor in templates.EXTRACTORS}


def _find_median(values):
    return float(np.median(values)) if values else None


def _find_mean(values):
    return float(np.mean(values)) if values else None


def _find_share(flags):
    return float(np.mean([bool(flag) for flag in flags])) if flags else None


# ------------------------------------------------------------ times
def build_cascade_blocks(measured, k_min, bootstrap):
    """The cascade cells of 1:1, p* of the three modes and the time
    comparisons I4 and G4. `measured` is (E4 rows, times, split times)."""
    rows, times, split = measured
    setting = cascades.CascadeSetting({}, bootstrap)
    cells = {mode: cascades.build_cells(references_step1.build_cascade_rows(
        rows, one_to_many.make_mode_times(times, split, mode)), {"main": k_min}, setting)
        for mode in one_to_many.MODES}
    stage_rows = references_step1.build_cascade_rows(rows, times)
    return {"cascade": cells["one_to_one"],
            "pays_off": cascades.list_payoffs(cells["one_to_one"], "main"),
            "break_even": one_to_many.list_break_even(cells),
            "comparisons": compare_times(stage_rows, k_min, bootstrap)}


def compare_times(stage_rows, k_min, bootstrap):
    """I4, I6 and G4: the cascade time per pair at K = 20 of the first stage
    minus the second, over the pairs of the first."""
    by_key = {(row["filter"], row["list"], row["extractor"], row["pair"]): row
              for row in stage_rows}
    comparisons = []
    for name, first, second in TIME_DIFFERENCES:
        for extractor in templates.EXTRACTORS:
            stages = references_step1.select_stage_rows(
                by_key, extractor, ((first, TIMED_LIST), (second, TIMED_LIST)))
            differences = references_step1.compute_cascade_differences(
                (stages[first], stages[second]), k_min[extractor])
            comparisons.append(dict(references_step1.compare_differences(
                differences, stages[first], bootstrap), extractor=extractor, name=name))
    return comparisons
