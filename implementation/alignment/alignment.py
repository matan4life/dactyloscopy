"""Step 1 and step 3 of E0: the direct alignment of one pair of templates.

Every minutia pair (i, j) gives one hypothesis: phi = theta_j - theta_i and
t = p_j - R(phi) p_i. Each hypothesis is counted, refined once by least
squares on its matches, and counted again. The hypotheses are ordered by
more matches, then the smaller residual RMS, then the lower i, then the lower
j. The best one is refined until its match set is stable, at most 3 passes.
Nothing is drawn at random.

A match set is kept as one row of `matched_j`: for each minutia i of the first set,
the index j it matches, or -1. The match rule is `rigid.match`, applied to
many transforms at once; a test checks the two against each other.

Three things make the numpy search fast without changing a result; a test
checks it against a frozen copy of the plain search,
`tests/alignment/reference_alignment.py`:
- the hypotheses run in chunks sorted by rotation, and a chunk computes
  distances only for the minutia pairs whose own rotation is within the
  direction tolerance of the rotations of the chunk; no other pair can pass;
- a hypothesis with fewer than two matches is not refined, so it is not
  counted again;
- the chunks are small, so that their arrays stay in the cache when many
  processes run at once.

The search has two backends. "rust" runs all of it in `implementation/alignment/kernel/src/lib.rs`
(`kernels.search`); "numpy" runs it here, and is the reference: the kernel
repeats its arithmetic in the same order. Tests check that both give the
same results, bit for bit. The environment variable GT_BACKEND selects one;
"rust" is the default, and a missing library stops the run.
"""
import os
from typing import NamedTuple

import numpy as np

from implementation.alignment import kernels
from implementation.common import rigid

BACKEND = os.environ.get("GT_BACKEND", "rust")
CHUNK = 64
MARGIN_DEG = 1e-6       # deg: the margin of the direction prefilter over rounding
N_CANDIDATES = 30        # hypotheses kept per genuine search for the distinct ones
RMS_INDEX = 3            # the best row of the kernel: rotation, tx, ty, then the RMS
REFINE_BATCH = 512       # hypotheses refined at once
MAX_REFINEMENT_PASSES = 3   # of the best hypothesis, until its match set is stable
MAX_CHOSEN = 3           # distinct hypotheses chosen at most


class Problem(NamedTuple):
    """A search of `minutiae_a` onto `minutiae_b` at two tolerances, in the
    order of the arguments of `kernels.find_match_sets` after the
    transforms."""
    minutiae_a: rigid.Minutiae
    minutiae_b: rigid.Minutiae
    tolerance_px: float
    tolerance_deg: float


class Transforms(NamedTuple):
    """The transforms of a list of hypotheses."""
    rotations_deg: np.ndarray
    translations_px: np.ndarray


class Hypotheses(NamedTuple):
    """The transforms of a list of hypotheses and their match sets, one row
    each: `matched_j` and the distance of each match."""
    rotations_deg: np.ndarray
    translations_px: np.ndarray
    matched_j: np.ndarray
    match_distance_px: np.ndarray


class HypothesisSearch(NamedTuple):
    """Every hypothesis after its second count, its match count, the E0
    order of the hypotheses and the best one after its last refinement."""
    hypotheses: Hypotheses
    n_matches: np.ndarray
    order: np.ndarray
    best: Hypotheses


class CandidatePairs(NamedTuple):
    """The minutia pairs that the direction prefilter keeps for a chunk, sorted
    by i, then j, and the turn theta_j - theta_i of each."""
    candidate_i: np.ndarray
    candidate_j: np.ndarray
    turn_deg: np.ndarray


def search(problem, n_candidates=0):
    """The direct alignment of minutiae a onto minutiae b at the tolerances
    of the Problem `problem`.

    Returns the best transform `T`, its match count `n`, residual RMS `rms`
    and `matches`, and `n2`, the largest exclusive support of any other
    hypothesis against it (step 3). With `n_candidates` above 0, also `candidates`:
    up to `n_candidates` hypotheses with distinct match sets, the largest exclusive
    support first."""
    n_minutiae_a, n_minutiae_b = (len(problem.minutiae_a.positions),
                                  len(problem.minutiae_b.positions))
    out = {"T": None, "n": 0, "rms": None, "matches": [], "n2": 0,
           "hypotheses": n_minutiae_a * n_minutiae_b}
    if n_candidates:
        out["candidates"] = []
    if not n_minutiae_a or not n_minutiae_b:
        return out
    if BACKEND == "rust":
        out.update(_search_in_kernel(problem, n_candidates))
    else:
        out.update(_search_with_numpy(problem, n_candidates))
    return out


def _search_in_kernel(problem, n_candidates):
    kernel_output = kernels.search(*problem, n_candidates)
    found = {"T": tuple(float(value) for value in kernel_output["best"][:RMS_INDEX]),
             "n": kernel_output["n"],
             "rms": float(kernel_output["best"][RMS_INDEX]) if kernel_output["n"] else None,
             "matches": build_matches(kernel_output["ja"]).tolist(), "n2": kernel_output["n2"]}
    if n_candidates:
        found["candidates"] = [_describe_kernel_candidate(*candidate)
                               for candidate in kernel_output["candidates"]]
    return found


def _describe_kernel_candidate(transform, counts, matched_j):
    return {"T": tuple(float(value) for value in transform), "n": int(counts[0]),
            "exclusive": int(counts[1]), "matches": build_matches(matched_j).tolist()}


def _search_with_numpy(problem, n_candidates):
    hypothesis_i, hypothesis_j = list_every_minutia_pair(len(problem.minutiae_a.positions),
                                                         len(problem.minutiae_b.positions))
    searched = search_hypotheses(problem, hypothesis_i, hypothesis_j)
    exclusive = searched.n_matches - _count_shared(searched.hypotheses.matched_j,
                                                   searched.best.matched_j[0])
    found = dict(describe_best(searched.best), n2=int(exclusive.max()))
    if n_candidates:
        found["candidates"] = _list_candidates(searched, exclusive, n_candidates)
    return found


def _count_shared(matched_j, best_matched_j):
    """For each hypothesis, the matches it shares with the best one."""
    return ((matched_j >= 0) & (matched_j == best_matched_j[None, :])).sum(1)


def _list_candidates(searched, exclusive, n_candidates):
    """Up to `n_candidates` hypotheses with distinct match sets: the largest
    exclusive support first, then the E0 order."""
    n_hypotheses = len(searched.order)
    rank = np.empty(n_hypotheses, int)
    rank[searched.order] = np.arange(n_hypotheses)
    candidates = []
    for hypothesis in _skip_repeated_match_sets(searched.hypotheses.matched_j,
                                                np.lexsort((rank, -exclusive))):
        candidates.append(_describe_candidate(searched, exclusive, hypothesis))
        if len(candidates) == n_candidates:
            break
    return candidates


def _skip_repeated_match_sets(matched_j, order):
    """Yield the hypotheses of `order` whose match set no earlier one has."""
    seen = set()
    for hypothesis in order:
        key = matched_j[hypothesis].tobytes()
        if key in seen:
            continue
        seen.add(key)
        yield hypothesis


def _describe_candidate(searched, exclusive, hypothesis):
    hypotheses = searched.hypotheses
    return {"T": _make_transform(hypotheses.rotations_deg[hypothesis],
                                 hypotheses.translations_px[hypothesis]),
            "n": int(searched.n_matches[hypothesis]),
            "exclusive": int(exclusive[hypothesis]),
            "matches": build_matches(hypotheses.matched_j[hypothesis]).tolist()}


def list_every_minutia_pair(n_minutiae_a, n_minutiae_b):
    """The exhaustive list: every pair of the two sets, in the E0 order of h."""
    grid_i, grid_j = np.meshgrid(np.arange(n_minutiae_a), np.arange(n_minutiae_b), indexing="ij")
    return grid_i.ravel(), grid_j.ravel()


def search_hypotheses(problem, hypothesis_i, hypothesis_j):
    """The numpy search over the hypotheses of the minutia pairs
    (hypothesis_i[h], hypothesis_j[h]): each is counted, refined once and
    counted again; the best in the E0 order is refined until stable."""
    hypotheses, n_matches, rms_px = count_and_refine(
        problem, _make_pair_hypotheses(problem, hypothesis_i, hypothesis_j))
    order = np.lexsort((hypothesis_j, hypothesis_i, rms_px, -n_matches))
    return HypothesisSearch(hypotheses, n_matches, order,
                            refine_best(problem, hypotheses, order[0]))


def _make_pair_hypotheses(problem, hypothesis_i, hypothesis_j):
    """The hypothesis of each minutia pair, with empty match sets."""
    minutiae_a, minutiae_b = problem.minutiae_a, problem.minutiae_b
    rotations_deg = rigid.wrap_angle(minutiae_b.directions[hypothesis_j]
                                     - minutiae_a.directions[hypothesis_i])
    translations_px = minutiae_b.positions[hypothesis_j] - np.einsum(
        "hab,hb->ha", rigid.build_rotation_matrices(rotations_deg),
        minutiae_a.positions[hypothesis_i])
    return make_hypotheses(Transforms(rotations_deg, translations_px), problem)


def make_hypotheses(transforms, problem):
    """The hypotheses of `transforms`, with empty match sets."""
    shape = (len(transforms.rotations_deg), len(problem.minutiae_a.positions))
    return Hypotheses(transforms.rotations_deg, transforms.translations_px,
                      np.zeros(shape, np.int32), np.zeros(shape))


def count_and_refine(problem, initial):
    """Count each hypothesis of `initial`, refine once on its matches each
    one with two matches or more, and count those again. Returns the
    hypotheses, their match counts and their residual RMS."""
    _count_selected(problem, initial, np.arange(len(initial.rotations_deg)))
    # a hypothesis with fewer than two matches is not refined: its
    # transform, match set and distances stay as counted
    refinable = np.nonzero((initial.matched_j >= 0).sum(1) >= 2)[0]
    hypotheses = _refine_selected(problem, initial, refinable)
    _count_selected(problem, hypotheses, refinable)
    n_matches, rms_px = count_matches_and_rms(hypotheses.matched_j, hypotheses.match_distance_px)
    return hypotheses, n_matches, rms_px


def _count_selected(problem, hypotheses, selected):
    """Count the hypotheses `selected` in chunks by rotation, into their rows."""
    for chunk in chunk_by_rotation(hypotheses.rotations_deg[selected]):
        rows = selected[chunk]
        hypotheses.matched_j[rows], hypotheses.match_distance_px[rows] = find_match_sets(
            Transforms(hypotheses.rotations_deg[rows], hypotheses.translations_px[rows]), problem)


def _refine_selected(problem, initial, refinable):
    """The hypotheses with those of `refinable` refined once on their matches."""
    rotations_deg, translations_px = initial.rotations_deg.copy(), initial.translations_px.copy()
    for start in range(0, len(refinable), REFINE_BATCH):
        batch = refinable[start:start + REFINE_BATCH]
        rotations_deg[batch], translations_px[batch] = refine(
            initial.matched_j[batch], problem,
            Transforms(initial.rotations_deg[batch], initial.translations_px[batch]))
    return Hypotheses(rotations_deg, translations_px, initial.matched_j, initial.match_distance_px)


def refine_best(problem, hypotheses, best):
    """The hypothesis at the position `best`, refined until its match set is
    stable, at most `MAX_REFINEMENT_PASSES` passes; a `Hypotheses` of one row."""
    picked = slice(best, best + 1)
    current = Hypotheses(hypotheses.rotations_deg[picked], hypotheses.translations_px[picked],
                         hypotheses.matched_j[picked], hypotheses.match_distance_px[picked])
    for _ in range(MAX_REFINEMENT_PASSES):
        refined = _refine_once(problem, current)
        is_stable = np.array_equal(refined.matched_j, current.matched_j)
        current = refined
        if is_stable:
            break
    return current


def _refine_once(problem, hypotheses):
    rotations_deg, translations_px = refine(
        hypotheses.matched_j, problem,
        Transforms(hypotheses.rotations_deg, hypotheses.translations_px))
    matched_j, match_distance_px = find_match_sets(Transforms(rotations_deg, translations_px),
                                                   problem)
    return Hypotheses(rotations_deg, translations_px, matched_j, match_distance_px)


def describe_best(best):
    """The transform `T`, match count `n`, residual RMS `rms` and `matches`
    of the best hypothesis, a `Hypotheses` of one row."""
    best_n_matches, best_rms_px = count_matches_and_rms(best.matched_j, best.match_distance_px)
    return {"T": _make_transform(best.rotations_deg[0], best.translations_px[0]),
            "n": int(best_n_matches[0]),
            "rms": float(best_rms_px[0]) if best_n_matches[0] else None,
            "matches": build_matches(best.matched_j[0]).tolist()}


def _make_transform(rotation_deg, translation_px):
    return (float(rigid.wrap_angle(rotation_deg)), float(translation_px[0]),
            float(translation_px[1]))


def chunk_by_rotation(rotations_deg):
    """Index arrays of `CHUNK` hypotheses each, in order of rotation."""
    order = np.argsort(rotations_deg, kind="stable")
    return [order[start:start + CHUNK] for start in range(0, len(order), CHUNK)]


def find_match_sets(transforms, problem):
    """The match sets of the hypotheses, Transforms `transforms`, of the
    Problem `problem`, and the distance of each match. Equal to the dense
    rule of `rigid.match` for each hypothesis."""
    if BACKEND == "rust":
        return kernels.find_match_sets(
            transforms.rotations_deg, rigid.build_rotation_matrices(transforms.rotations_deg),
            transforms.translations_px, *problem)
    if BACKEND != "numpy":
        raise ValueError("GT_BACKEND must be 'rust' or 'numpy', not %r" % BACKEND)
    return _find_match_sets_with_numpy(transforms, problem)


def _find_match_sets_with_numpy(transforms, problem):
    shape = (len(transforms.rotations_deg), len(problem.minutiae_a.positions))
    matched_j = np.full(shape, -1)
    match_distance_px = np.zeros(shape)
    candidate_pairs = _find_candidate_pairs(transforms.rotations_deg, problem)
    if not len(candidate_pairs.candidate_i):
        return matched_j, match_distance_px
    inside_distance_px = _measure_inside_distances(transforms, problem, candidate_pairs)
    distinct_i, nearest_j, nearest_distance_px = _find_nearest_by_row(
        inside_distance_px, candidate_pairs)
    distinct_j, nearest_i = _find_nearest_by_column(inside_distance_px, candidate_pairs)
    is_mutual = np.take_along_axis(nearest_i, np.searchsorted(distinct_j, nearest_j),
                                   1) == distinct_i[None, :]
    is_matched = np.isfinite(nearest_distance_px) & is_mutual
    matched_j[:, distinct_i] = np.where(is_matched, nearest_j, -1)
    match_distance_px[:, distinct_i] = np.where(is_matched, nearest_distance_px, 0.0)
    return matched_j, match_distance_px


def _find_candidate_pairs(rotations_deg, problem):
    """The minutia pairs whose own rotation lies within the direction
    tolerance of the rotations of the chunk; no other pair can match."""
    turn_deg = problem.minutiae_b.directions[None, :] - problem.minutiae_a.directions[:, None]
    middle_deg, half_range_deg = ((rotations_deg.max() + rotations_deg.min()) / 2.0,
                                  (rotations_deg.max() - rotations_deg.min()) / 2.0)
    candidate_i, candidate_j = np.nonzero(
        np.abs(rigid.wrap_angle(turn_deg - middle_deg))
        <= half_range_deg + problem.tolerance_deg + MARGIN_DEG)
    return CandidatePairs(candidate_i, candidate_j, turn_deg[candidate_i, candidate_j])


def _measure_inside_distances(transforms, problem, candidate_pairs):
    """The distance of each candidate pair under each hypothesis, infinite
    outside the two tolerances."""
    candidate_i, candidate_j = candidate_pairs.candidate_i, candidate_pairs.candidate_j
    positions_b = problem.minutiae_b.positions
    moved_a = np.einsum("hab,ib->hia", rigid.build_rotation_matrices(transforms.rotations_deg),
                        problem.minutiae_a.positions) + transforms.translations_px[:, None, :]
    distance_px = np.hypot(moved_a[:, candidate_i, 0] - positions_b[None, candidate_j, 0],
                           moved_a[:, candidate_i, 1] - positions_b[None, candidate_j, 1])
    is_inside = distance_px <= problem.tolerance_px
    is_inside &= np.abs(rigid.wrap_angle(
        candidate_pairs.turn_deg[None, :]
        - transforms.rotations_deg[:, None])) <= problem.tolerance_deg
    return np.where(is_inside, distance_px, np.inf)


def _find_nearest_by_row(inside_distance_px, candidate_pairs):
    """For each minutia i of the candidate pairs: the nearest j and its distance."""
    # rows: the candidate pairs come sorted by i, then j
    distinct_i, i_starts, i_segments = _find_segments(candidate_pairs.candidate_i)
    nearest_distance_px, nearest_candidate = _find_first_minimum(
        inside_distance_px, i_starts, i_segments)
    return distinct_i, candidate_pairs.candidate_j[nearest_candidate], nearest_distance_px


def _find_nearest_by_column(inside_distance_px, candidate_pairs):
    """For each minutia j of the candidate pairs: the nearest i."""
    # columns: sorted by j, then i
    candidate_i, candidate_j = candidate_pairs.candidate_i, candidate_pairs.candidate_j
    by_j = np.lexsort((candidate_i, candidate_j))
    distinct_j, j_starts, j_segments = _find_segments(candidate_j[by_j])
    _, nearest_candidate_by_j = _find_first_minimum(inside_distance_px[:, by_j],
                                                    j_starts, j_segments)
    return distinct_j, candidate_i[by_j][nearest_candidate_by_j]


def _find_segments(keys):
    """The start of each run of equal values in the sorted array `keys`."""
    values, starts = np.unique(keys, return_index=True)
    sizes = np.diff(np.append(starts, len(keys)))
    return values, starts, np.repeat(np.arange(len(values)), sizes)


def _find_first_minimum(distance_px, starts, segments):
    """For each segment of the columns of `dm`: the minimum, and the first
    column position that holds it."""
    minimum = np.minimum.reduceat(distance_px, starts, axis=1)
    columns_at_minimum = np.where(distance_px == minimum[:, segments],
                                  np.arange(distance_px.shape[1])[None, :], distance_px.shape[1])
    return minimum, np.minimum.reduceat(columns_at_minimum, starts, axis=1)


def refine(matched_j, problem, transforms):
    """One least-squares refinement of each hypothesis, Transforms
    `transforms`, on its matches `matched_j` between the minutiae of the
    Problem `problem`. A hypothesis with fewer than two matches stays as it
    is."""
    minutiae_a, minutiae_b = problem.minutiae_a, problem.minutiae_b
    is_matched = matched_j >= 0
    weights = is_matched.astype(float)
    n_matches = weights.sum(1)
    matched_positions_b = minutiae_b.positions[np.where(is_matched, matched_j, 0)]
    divisor = np.maximum(n_matches, 1)[:, None]
    mean_a = (weights[..., None] * minutiae_a.positions[None]).sum(1) / divisor
    mean_b = (weights[..., None] * matched_positions_b).sum(1) / divisor
    centred_a = minutiae_a.positions[None] - mean_a[:, None]
    centred_b = matched_positions_b - mean_b[:, None]
    sine_sum = (weights * (centred_a[..., 0] * centred_b[..., 1]
                           - centred_a[..., 1] * centred_b[..., 0])).sum(1)
    cosine_sum = (weights * (centred_a[..., 0] * centred_b[..., 0]
                             + centred_a[..., 1] * centred_b[..., 1])).sum(1)
    refined_rotations_deg = np.degrees(np.arctan2(sine_sum, cosine_sum))
    refined_translations_px = mean_b - np.einsum(
        "hab,hb->ha", rigid.build_rotation_matrices(refined_rotations_deg), mean_a)
    is_refinable = n_matches >= 2
    return (np.where(is_refinable, refined_rotations_deg, transforms.rotations_deg),
            np.where(is_refinable[:, None], refined_translations_px, transforms.translations_px))


def count_matches_and_rms(matched_j, match_distance_px):
    n_matches = (matched_j >= 0).sum(1)
    rms_px = np.sqrt((match_distance_px ** 2).sum(1) / np.maximum(n_matches, 1))
    return n_matches, np.where(n_matches > 0, rms_px, np.inf)


def build_matches(matched_j):
    i = np.nonzero(matched_j >= 0)[0]
    return np.stack([i, matched_j[i]], 1)


def choose_distinct(search_output, k_min, max_chosen=MAX_CHOSEN):
    """The distinct hypotheses of a search for a chance level `k_min`: each has
    an exclusive support of at least `k_min` against the best transform and
    against every hypothesis chosen before it."""
    chosen = []
    for candidate in search_output.get("candidates", []):
        if candidate["exclusive"] < k_min:
            break
        if not _is_distinct_from_all(candidate, chosen, k_min):
            continue
        chosen.append(candidate)
        if len(chosen) == max_chosen:
            break
    return chosen


def _is_distinct_from_all(candidate, chosen, k_min):
    return all(rigid.count_exclusive(candidate["matches"], earlier["matches"]) >= k_min
               for earlier in chosen)


def compute_k_min(counts, alpha):
    """The smallest c such that at most a fraction `alpha` of the counts
    reach c."""
    counts = np.asarray(counts, int)
    largest = int(counts.max()) if len(counts) else 0
    for level in range(largest + 2):
        if (counts >= level).sum() <= alpha * len(counts):
            return level
    return largest + 1


def classify_edge(n_matches, n_exclusive, k_min):
    if n_matches < k_min:
        return "weak"
    return "ambiguous" if n_exclusive >= k_min else "reliable"
