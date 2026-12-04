"""The two implementations of the reference methods, the Rust kernel and the
numpy references of `references.py`, `mcc.py`, `ibm.py` and `m3gl.py`, on
every comparison of fvc2002/DB1_B. It feeds nothing.

The comparisons: every genuine pair of the .MFR index (two files with one
sha256 left out, as in E0) and every pair of the .MFA index; both
extractors. For each comparison: the Jiang-Yau ranking at each c of the
grid; the Hough peaks at each m of the grid, K = 20; the verification of the
top 1 and the top 20 peaks; the MCC16 cylinders of both impressions and the
MCC ranking; the IBM order and the radial order, and the sequential reading
of the IBM order at k_min of the E0 record; the M3gl triplets of both
impressions, M and the global step. The rankings from stored features (the
Jiang-Yau features, the MCC cylinders, the IBM features, the M3gl triplets)
are compared too, and with the whole ranking of the Rust kernel. Each output is compared whole, every float bit for bit (by `repr`). The weights come from the E1 levels record, the bins
and the tolerances from the E0 record of the subset.

The output goes to `derived/recs/reference-backends/<subset>/record.json`.
"""
import json
import logging
import os
import time
from typing import NamedTuple

from implementation.alignment import alignment, prefilter
from implementation.common import corpus, runfiles
from implementation.descriptor import descriptor_backends
from implementation.extraction import templates
from implementation.references import ibm, m3gl, mcc, references

logger = logging.getLogger(__name__)

MODULES = tuple("implementation/references/%s.py" % module_name for module_name in (
    "references", "mcc", "ibm", "m3gl", "references_backends"))
SUBSETS = ("fvc2002/DB1_B",)
SERIAL_VARIABLE = "REFERENCE_BACKENDS_SERIAL"
LEVELS = "recs/e1-levels/fvc2002_DB1_B/record.json"
PEAKS = 20
BACKENDS = ("rust", "numpy")
_JOB = {}


class Setting(NamedTuple):
    """What the weights, the bins and the tolerances of one comparison come
    from: the E1 levels, the extractor, its E0 tolerances (position_px,
    direction_deg), the maps of the full lists into the alignment sets (a,
    b) and k_min of the extractor."""
    levels: dict
    extractor: str
    tolerances: tuple
    alignment_maps: tuple
    k_min: int


def _compare_task(task):
    pair_index, extractor = task
    name_a, name_b = _JOB["pairs"][pair_index]
    images = _JOB["images"]
    alignment_maps = tuple(prefilter.map_alignment_indices(images, name, extractor)
                           for name in (name_a, name_b))
    return compare((images[name_a][extractor]["all"], images[name_b][extractor]["all"]),
                   (images[name_a][extractor]["align"], images[name_b][extractor]["align"]),
                   Setting(_JOB["levels"], extractor, _JOB["tol"][extractor], alignment_maps,
                           _JOB["k_min"][extractor]))


def run(repo_root, subset_id, derived_root):
    """Compare the two backends on every comparison of `subset_id`, and
    write the record. Returns (the output directory, the record)."""
    if subset_id not in SUBSETS:
        raise ValueError("%s: the backend check runs on %s only" % (subset_id, ", ".join(SUBSETS)))
    started = time.time()
    alignment.BACKEND = "numpy"     # the numpy reference counts with numpy
    subset = descriptor_backends.load_subset(repo_root, subset_id, derived_root)
    levels_path = os.path.join(derived_root, LEVELS)
    levels = _read_levels(levels_path)
    e0 = runfiles.read_ground_truth(derived_root, subset_id)
    tolerances = _read_tolerances(e0["record"]["result"]["tolerance"])
    logger.info("%s: %d genuine and %d impostor pairs, both extractors", subset_id,
                len(subset.genuine), len(subset.impostor))
    passes = _run_passes(subset, levels, (tolerances, runfiles.read_e0_k_min(e0["record"])))
    record = {**_build_record_head(repo_root, subset),
              "levels_record_sha256": corpus.compute_sha256(levels_path),
              "e0_record_sha256": e0["record_sha256"], **_describe_grids(tolerances),
              **descriptor_backends.build_record_tail(passes, started)}
    return descriptor_backends.write_record(
        runfiles.locate_output_dir(derived_root, "reference-backends", subset_id), record)


def compare(minutiae_pair, alignment_pair, setting):
    """`None` when both backends agree on every output for the full lists
    `minutiae_pair` and the alignment sets `alignment_pair`; otherwise the
    first output that differs, from each, as text."""
    return descriptor_backends.find_first_difference(_list_differences(minutiae_pair,
                                                                       alignment_pair, setting))


def _list_differences(minutiae_pair, alignment_pair, setting):
    """Each comparison, as a generator: the Jiang-Yau ranking at each c, the
    Hough peaks at each m with their verifications, then MCC."""
    for angle_weight_factor in references.C_GRID:
        yield _compare_rankings(minutiae_pair, setting, angle_weight_factor)
    yield from _compare_jiang_yau_split(minutiae_pair, setting)
    for bin_factor in references.M_GRID:
        yield from _compare_hough(alignment_pair, setting.tolerances, bin_factor)
    yield from _compare_mcc(minutiae_pair)
    yield from _compare_ibm(minutiae_pair)
    yield _compare_sequential(minutiae_pair, alignment_pair, setting)
    yield from _compare_m3gl(minutiae_pair)


def _compare_rankings(minutiae_pair, setting, angle_weight_factor):
    weights = references.compute_weights(setting.levels, setting.extractor, angle_weight_factor)
    rust_output, numpy_output = (references.rank_by_jiang_yau(minutiae_pair, weights,
                                                              backend=backend)
                                 for backend in BACKENDS)
    return descriptor_backends.describe_difference("jy_rank c=%g" % angle_weight_factor,
                                                   rust_output, numpy_output)


def _compare_jiang_yau_split(minutiae_pair, setting):
    """The features of a and of b, then the ranking from them at each c:
    each backend, and the Rust ranking from features against the whole one,
    as a generator."""
    rust_features, numpy_features = (
        [references.compute_jiang_yau_features(minutiae, backend=backend)
         for minutiae in minutiae_pair] for backend in BACKENDS)
    yield descriptor_backends.describe_difference("jy_features", rust_features, numpy_features)
    for angle_weight_factor in references.C_GRID:
        weights = references.compute_weights(setting.levels, setting.extractor,
                                             angle_weight_factor)
        rust_output = references.rank_jiang_yau_features(rust_features, weights)
        yield descriptor_backends.describe_difference(
            "jy_rank_features c=%g" % angle_weight_factor, rust_output,
            references.rank_jiang_yau_features(numpy_features, weights, backend="numpy"))
        yield descriptor_backends.describe_difference(
            "jy_rank_features c=%g against jy_rank" % angle_weight_factor, rust_output,
            references.rank_by_jiang_yau(minutiae_pair, weights))


def _compare_hough(alignment_pair, tolerances, bin_factor):
    """The Hough peaks at one m, then the verification of the top 1 and of
    the top PEAKS peaks, as a generator."""
    hough_setting = references.HoughSetting(bin_factor * tolerances[1],
                                            bin_factor * tolerances[0], PEAKS)
    rust_output, numpy_output = (references.find_hough_peaks(alignment_pair, hough_setting,
                                                             backend=backend)
                                 for backend in BACKENDS)
    yield descriptor_backends.describe_difference("hough m=%g" % bin_factor, rust_output,
                                                  numpy_output)
    for list_length in (1, PEAKS):
        hypotheses = (rust_output["phi"][:list_length], rust_output["tx"][:list_length],
                      rust_output["ty"][:list_length])
        rust_search, numpy_search = (
            references.verify_hypotheses(alignment.Problem(*alignment_pair, *tolerances),
                                         hypotheses, backend=backend)
            for backend in BACKENDS)
        yield descriptor_backends.describe_difference(
            "hyp_search m=%g K=%d" % (bin_factor, list_length), rust_search, numpy_search)


def _compare_mcc(minutiae_pair):
    """The MCC16 cylinders of a and of b, the MCC ranking, and the ranking
    from the cylinders: each backend, and the Rust ranking from cylinders
    against the whole one, as a generator."""
    rust_cylinders, numpy_cylinders = (
        [mcc.compute_cylinders(minutiae, backend=backend) for minutiae in minutiae_pair]
        for backend in BACKENDS)
    for impression, rust_output, numpy_output in zip("ab", rust_cylinders, numpy_cylinders):
        yield descriptor_backends.describe_difference("mcc_cylinders %s" % impression,
                                                      rust_output, numpy_output)
    rust_output, numpy_output = (mcc.rank_by_mcc(minutiae_pair, backend=backend)
                                 for backend in BACKENDS)
    yield descriptor_backends.describe_difference("mcc_rank", rust_output, numpy_output)
    from_cylinders = mcc.rank_cylinders(rust_cylinders)
    yield descriptor_backends.describe_difference(
        "mcc_rank_cylinders", from_cylinders,
        mcc.rank_cylinders(numpy_cylinders, backend="numpy"))
    yield descriptor_backends.describe_difference("mcc_rank_cylinders against mcc_rank",
                                                  from_cylinders, rust_output)


def _compare_ibm(minutiae_pair):
    """The IBM features of a and of b, then each order: whole by each
    backend, and from the Rust features, as a generator."""
    rust_features, numpy_features = (
        [ibm.compute_features(minutiae, backend=backend) for minutiae in minutiae_pair]
        for backend in BACKENDS)
    yield descriptor_backends.describe_difference("ibm_features", rust_features, numpy_features)
    for order in ibm.ORDERS:
        rust_output, numpy_output = (ibm.rank_by_order(order, minutiae_pair, backend=backend)
                                     for backend in BACKENDS)
        yield descriptor_backends.describe_difference("%s_order" % order, rust_output,
                                                      numpy_output)
        yield descriptor_backends.describe_difference(
            "%s_order from features" % order, ibm.rank_features(order, rust_features),
            rust_output)


def _compare_sequential(minutiae_pair, alignment_pair, setting):
    """The sequential reading of the IBM order at k_min, by each backend."""
    order = ibm.rank_by_order("ibm", minutiae_pair)
    map_a, map_b = setting.alignment_maps
    reading = references.Reading(map_a[order["anchor_a"]], map_b[order["anchor_b"]],
                                 setting.k_min)
    problem = alignment.Problem(*alignment_pair, *setting.tolerances)
    return descriptor_backends.describe_difference(
        "ibm_sequential", *(references.search_sequentially(problem, reading, backend=backend)
                            for backend in BACKENDS))


def _compare_m3gl(minutiae_pair):
    """The M3gl triplets of a and of b, M from them, M of the whole filter,
    and the global step, as a generator."""
    rust_triplets, numpy_triplets = (
        [m3gl.compute_triplets(minutiae, backend=backend) for minutiae in minutiae_pair]
        for backend in BACKENDS)
    yield descriptor_backends.describe_difference("m3gl_triplets", rust_triplets,
                                                  numpy_triplets)
    rust_matches = m3gl.match_triplets(rust_triplets)
    yield descriptor_backends.describe_difference(
        "m3gl_match", rust_matches, m3gl.match_triplets(numpy_triplets, backend="numpy"))
    yield descriptor_backends.describe_difference("m3gl_match against m3gl_rank", rust_matches,
                                                  m3gl.match_locally(minutiae_pair))
    yield descriptor_backends.describe_difference(
        "m3gl_global", *(m3gl.choose_reference((minutiae_pair, rust_matches), backend=backend)
                         for backend in BACKENDS))


def _build_record_head(repo_root, subset):
    provenance = descriptor_backends.collect_provenance(repo_root, MODULES, subset.loaded)
    provenance.code["references_kernel"] = references.collect_kernel_provenance()
    return descriptor_backends.build_record_head("reference methods, two implementations",
                                                 subset, provenance)


def _read_levels(levels_path):
    """The levels of the E1 levels record."""
    with open(levels_path, encoding="utf-8") as file:
        return json.load(file)["levels"]


def _read_tolerances(recorded_tolerance):
    """The E0 tolerances of each extractor: (position_px, direction_deg)."""
    return {extractor: (float(recorded_tolerance[extractor]["position_px"]),
                        float(recorded_tolerance[extractor]["direction_deg"]))
            for extractor in templates.EXTRACTORS}


def _run_passes(subset, levels, e0_settings):
    """Both passes; `e0_settings` is (the tolerances, k_min) of the E0 record."""
    tolerances, k_min = e0_settings
    check = descriptor_backends.BackendCheck(_JOB, _compare_task, SERIAL_VARIABLE, _list_tasks,
                                             _describe_task)
    return [descriptor_backends.run_pass(check, kind, {"images": subset.images, "pairs": pairs,
                                                       "levels": levels, "tol": tolerances,
                                                       "k_min": k_min})
            for kind, pairs in descriptor_backends.list_pair_kinds(subset)]


def _list_tasks(n_pairs):
    return [(pair_index, extractor) for pair_index in range(n_pairs)
            for extractor in templates.EXTRACTORS]


def _describe_task(pairs, task):
    pair_index, extractor = task
    return {"a": pairs[pair_index][0], "b": pairs[pair_index][1], "extractor": extractor}


def _describe_grids(tolerances):
    return {"c_grid": list(references.C_GRID), "m_grid": list(references.M_GRID), "peaks": PEAKS,
            "mcc": dict(mcc.MCC16._asdict(), n_max=mcc.count_max_cells()),
            "m3gl": m3gl.PAPER._asdict(),
            "tolerances": {extractor: list(extractor_tolerances)
                           for extractor, extractor_tolerances in tolerances.items()}}
