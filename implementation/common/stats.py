"""The statistics that the studies share.

- Intervals: cluster bootstrap by finger. A genuine pair counts with the
  multiplicity of its finger in a draw; an impostor pair of the fingers f
  and g counts with the multiplicity of f times that of g.
- p-value: two-sided, from the bootstrap distribution of a difference:
  min(1, 2 x the share of draws on the far side of 0); 1 when the estimate
  is 0.
- Holm at 0.05 over one family; McNemar exact, two-sided.
"""
import math
from typing import NamedTuple

import numpy as np

from implementation.common import matching

ALPHA = 0.05
LOW_PERCENTILE = 2.5     # the bounds of a 95 % bootstrap interval
HIGH_PERCENTILE = 97.5
TIE_WEIGHT = 0.5         # a tie counts one half
N_DRAWS = 2000           # bootstrap draws by default
LOW_DECILE_PERCENTILE = 10
HIGH_DECILE_PERCENTILE = 90


class RandomStream(NamedTuple):
    """A random stream of a declaration: its seed and its stream number."""
    seed: int
    stream: int


class FingerBootstrap(NamedTuple):
    """The cluster bootstrap by finger: the fingers in order, and the draws
    of their indices (`draw_fingers`)."""
    fingers: list
    draws: np.ndarray

    def compute_mean_interval(self, values, rows):
        """The mean of `values`, one for each row, and its interval
        (`compute_mean_interval`)."""
        return compute_mean_interval(values, find_finger_indices(rows, self.fingers), self)

    def compute_median_interval(self, values, rows):
        """The median of `values`, one for each row, and its interval."""
        return compute_median_interval(values, find_finger_indices(rows, self.fingers), self)

    def compute_cluster_means(self, values, rows):
        """The bootstrap means of `values`, one for each row."""
        return compute_cluster_bootstrap_means(values, find_finger_indices(rows, self.fingers),
                                               self)

    def compute_row_interval(self, rows, value):
        """The mean of `value(row)` over the rows and its interval
        (`compute_interval`)."""
        values = np.array([value(row) for row in rows], float)
        return compute_interval(float(values.mean()), compute_bootstrap_means(
            values, find_finger_indices(rows, self.fingers), self))

    def compute_index_interval(self, values, finger_indices):
        """The mean of `values`, of the fingers `finger_indices`, and its
        interval (`compute_interval`)."""
        return compute_interval(values.mean(), compute_bootstrap_means(values, finger_indices,
                                                                       self))


class ScoreFingers(NamedTuple):
    """The fingers of scored pairs: the finger index of each genuine pair,
    the two finger indices of each impostor pair, and the FingerBootstrap
    whose draws weigh them."""
    genuine_fingers: list
    impostor_fingers: list
    bootstrap: FingerBootstrap


# ------------------------------------------------------------ tables
def build_hit_cell(rows, bootstrap, rank_cutoffs):
    """The hit rate, the chance and their difference at each rank cutoff,
    with intervals of the FingerBootstrap `bootstrap`."""
    if not rows:
        return {"pairs": 0}
    finger_indices = find_finger_indices(rows, bootstrap.fingers)
    cell = {"pairs": len(rows), "share_G0": float(np.mean([row["G"] == 0 for row in rows])),
            "hit": {}, "chance": {}, "hit_minus_chance": {}}
    for rank_cutoff in rank_cutoffs:
        hit_values = compute_hits(rows, rank_cutoff)
        chance_values = compute_chances(rows, rank_cutoff)
        cell["hit"][str(rank_cutoff)] = bootstrap.compute_index_interval(hit_values,
                                                                         finger_indices)
        cell["chance"][str(rank_cutoff)] = float(chance_values.mean())
        cell["hit_minus_chance"][str(rank_cutoff)] = bootstrap.compute_index_interval(
            hit_values - chance_values, finger_indices)
    return cell


def is_above_zero(cell):
    return cell["lo"] is not None and cell["lo"] > 0.0


def is_below_zero(cell):
    return cell["hi"] is not None and cell["hi"] < 0.0


# ------------------------------------------------------------ predictions
def make_predictions(comparisons_b):
    return {(comparison["name"], comparison["extractor"]): find_side_of_zero(comparison)
            for comparison in comparisons_b}


def check_predictions(predictions, comparisons_a):
    """Each comparison: the predicted direction per extractor and whether it
    holds on DB1_A; a comparison holds when every predicted extractor holds."""
    out = {}
    for comparison in comparisons_a:
        predicted = predictions[(comparison["name"], comparison["extractor"])]
        cell = out.setdefault(comparison["name"], {"extractors": {}})
        cell["extractors"][comparison["extractor"]] = {
            "predicted": predicted, "holds": _check_prediction(predicted, comparison),
            "mean": comparison["mean"], "lo": comparison["lo"], "hi": comparison["hi"]}
    for cell in out.values():
        cell["holds"] = _decide_holding(cell["extractors"])
    return out


def _check_prediction(predicted, comparison):
    """Whether the comparison has the predicted direction; None without a
    prediction. A comparison of a Holm family must also be rejected."""
    if predicted == "no prediction":
        return None
    if comparison["holm"]:
        return (bool(comparison["rejected"])
                and ((comparison["mean"] > 0.0) == (predicted == "above 0")))
    return find_side_of_zero(comparison) == predicted


def _decide_holding(extractor_cells):
    """True when every predicted extractor holds; None without a prediction."""
    is_held_by_extractor = [extractor_cell["holds"]
                            for extractor_cell in extractor_cells.values()
                            if extractor_cell["holds"] is not None]
    return None if not is_held_by_extractor else all(is_held_by_extractor)


def find_side_of_zero(comparison):
    if is_above_zero(comparison):
        return "above 0"
    if is_below_zero(comparison):
        return "below 0"
    return "no prediction"


# ------------------------------------------------------------ differences
def compute_paired_difference(paired_rows, value, bootstrap):
    """value(x) - value(y) over the rows (x_rows, y_rows) paired by position:
    the mean, its interval and its p-value."""
    x_rows, y_rows = paired_rows
    _check_paired(x_rows, y_rows)
    differences = np.array(
        [value(x_row) - value(y_row) for x_row, y_row in zip(x_rows, y_rows)], float)
    finger_indices = find_finger_indices(x_rows, bootstrap.fingers)
    bootstrap_means = compute_bootstrap_means(differences, finger_indices, bootstrap)
    mean = float(differences.mean()) if len(differences) else None
    return dict(compute_interval(mean, bootstrap_means),
                p=compute_p_value(mean, bootstrap_means), pairs=len(differences))


def _check_paired(x_rows, y_rows):
    if [(row["pair"], row["extractor"])
        for row in x_rows] != [(row["pair"], row["extractor"]) for row in y_rows]:
        raise ValueError("the rows are not paired")


def compute_auc_difference(scores_x, scores_y, score_fingers):
    """AUC(x) - AUC(y), x and y each (genuine scores, impostor scores) of the
    same pairs, whose ScoreFingers are `score_fingers`."""
    auc_x = matching.compute_auc_at_1(list(scores_x[0]), list(scores_x[1]))
    auc_y = matching.compute_auc_at_1(list(scores_y[0]), list(scores_y[1]))
    bootstrap_x = compute_bootstrap_aucs(scores_x, score_fingers)
    bootstrap_y = compute_bootstrap_aucs(scores_y, score_fingers)
    return {"auc_x": auc_x, "auc_y": auc_y, "auc_x_interval": compute_interval(auc_x, bootstrap_x),
            "auc_y_interval": compute_interval(auc_y, bootstrap_y),
            "difference": dict(compute_interval(auc_x - auc_y, bootstrap_x - bootstrap_y),
                               p=compute_p_value(auc_x - auc_y, bootstrap_x - bootstrap_y))}


def compute_bootstrap_aucs(scores, score_fingers):
    """The AUC of the scores (genuine, impostor) in each bootstrap draw of
    the ScoreFingers `score_fingers`; impostor pairs weigh m_f x m_g."""
    draws = score_fingers.bootstrap.draws
    multiplicity = count_multiplicities(draws, len(score_fingers.bootstrap.fingers))
    genuine_fingers = np.asarray(score_fingers.genuine_fingers, int)
    fingers_a, fingers_b = (np.asarray(column, int)
                            for column in zip(*score_fingers.impostor_fingers))
    return np.array(
        [compute_weighted_auc(scores, (multiplicity[index][genuine_fingers],
                                       multiplicity[index][fingers_a]
                                       * multiplicity[index][fingers_b]))
         for index in range(len(draws))], float)


def count_multiplicities(draws, n_fingers):
    """For each draw, how often each finger was drawn: (n_draws, n_fingers)."""
    out = np.zeros((len(draws), n_fingers))
    for index, draw in enumerate(draws):
        out[index] = np.bincount(draw, minlength=n_fingers)
    return out


def compute_weighted_auc(scores, weights):
    """The Mann-Whitney AUC with average ranks for ties of the scores
    (genuine, impostor), each score counted with its weight of `weights`
    (genuine, impostor): P(g > i) + P(g = i) / 2."""
    genuine, impostor = np.asarray(scores[0], float), np.asarray(scores[1], float)
    genuine_weights, impostor_weights = weights
    distinct_scores, distinct_index = np.unique(impostor, return_inverse=True)
    distinct_weights = np.bincount(distinct_index, weights=impostor_weights,
                                   minlength=len(distinct_scores))
    weight_below = np.concatenate([[0.0], np.cumsum(distinct_weights)])
    left = np.searchsorted(distinct_scores, genuine, side="left")
    right = np.searchsorted(distinct_scores, genuine, side="right")
    numerator = (genuine_weights
                 * (weight_below[left]
                    + TIE_WEIGHT * (weight_below[right] - weight_below[left]))).sum()
    denominator = genuine_weights.sum() * impostor_weights.sum()
    return float(numerator / denominator) if denominator else None


# ------------------------------------------------------------ tests
def apply_holm(p_values, alpha=ALPHA):
    """Holm's step-down: for each p, True when rejected."""
    order = sorted(range(len(p_values)), key=lambda index: p_values[index])
    is_rejected = [False] * len(p_values)
    n_tests = len(p_values)
    for step, index in enumerate(order):
        if p_values[index] <= alpha / (n_tests - step):
            is_rejected[index] = True
        else:
            break
    return is_rejected


def compute_mcnemar(x_hits, y_hits):
    """Exact two-sided McNemar on paired 0/1 outcomes: b = x only, c = y
    only, p = min(1, 2 P(X <= min(b, c))), X ~ Bin(b + c, 1/2)."""
    is_x_hit, is_y_hit = np.asarray(x_hits, bool), np.asarray(y_hits, bool)
    x_only, y_only = int((is_x_hit & ~is_y_hit).sum()), int((~is_x_hit & is_y_hit).sum())
    n_discordant = x_only + y_only
    if not n_discordant:
        return {"x_only": x_only, "y_only": y_only, "p": 1.0}
    tail = sum(math.comb(n_discordant, successes)
               for successes in range(min(x_only, y_only) + 1)) / 2.0 ** n_discordant
    return {"x_only": x_only, "y_only": y_only, "p": float(min(1.0, 2.0 * tail))}


# ------------------------------------------------------------ hits and chances
def make_hit_scorer(rank_cutoff):
    return lambda row: 1.0 if is_hit(row, rank_cutoff) else 0.0


def compute_hits(rows, rank_cutoff):
    return np.array([is_hit(row, rank_cutoff) for row in rows], float)


def is_hit(row, rank_cutoff):
    """True when the row has a rank and the rank is at most `rank_cutoff`."""
    return row["rank"] is not None and row["rank"] <= rank_cutoff


def compute_chances(rows, rank_cutoff):
    return np.array(
        [compute_chance(row["n_a"] * row["n_b"], row["G"], rank_cutoff) for row in rows], float)


def compute_chance(n_anchor_pairs, n_true, rank_cutoff):
    """1 - C(N - G, K) / C(N, K): the chance that K anchor pairs drawn at
    random include a true one."""
    if n_true <= 0 or n_anchor_pairs <= 0:
        return 0.0
    if rank_cutoff >= n_anchor_pairs or n_anchor_pairs - n_true < rank_cutoff:
        return 1.0
    return 1.0 - math.prod((n_anchor_pairs - n_true - drawn) / (n_anchor_pairs - drawn)
                           for drawn in range(rank_cutoff))


# ------------------------------------------------------------ bootstrap
def read_bootstrap_stream(random_block):
    """The RandomStream of the bootstrap of a block of a declaration with a
    `seed` and `streams.bootstrap`."""
    return RandomStream(random_block["seed"], random_block["streams"]["bootstrap"])


def draw_bootstrap(random_stream, fingers):
    """The FingerBootstrap of `fingers`, drawn from the RandomStream."""
    return FingerBootstrap(fingers, draw_fingers(random_stream, fingers))


def draw_fingers(random_stream, fingers, n_draws=N_DRAWS):
    """`n_draws` draws, with replacement, of as many finger indices as there
    are fingers."""
    random_generator = np.random.default_rng([int(random_stream.seed),
                                              int(random_stream.stream)])
    return random_generator.integers(0, len(fingers), (n_draws, len(fingers)))


def find_finger_indices(rows, fingers):
    finger_index_of = {finger: index for index, finger in enumerate(fingers)}
    return np.array([finger_index_of[row["finger"]] for row in rows], int)


def compute_mean_interval(values, finger_indices, bootstrap):
    """The mean and the interval of the mean in the FingerBootstrap."""
    value_array = np.asarray(values, float)
    bootstrap_means = compute_cluster_bootstrap_means(values, finger_indices, bootstrap)
    return {"mean": float(value_array.mean()) if len(value_array) else None,
            "lo": float(np.percentile(bootstrap_means, LOW_PERCENTILE)),
            "hi": float(np.percentile(bootstrap_means, HIGH_PERCENTILE))}


def compute_median_interval(values, finger_indices, bootstrap):
    """The median and the interval of the median in the FingerBootstrap."""
    value_array = np.asarray(values, float)
    finger_index_array = np.asarray(finger_indices, int)
    groups = [value_array[finger_index_array == finger_index]
              for finger_index in range(len(bootstrap.fingers))]
    bootstrap_medians = [
        np.median(np.concatenate([groups[finger_index] for finger_index in draw]))
        for draw in bootstrap.draws]
    return {"median": float(np.median(value_array)),
            "lo": float(np.percentile(bootstrap_medians, LOW_PERCENTILE)),
            "hi": float(np.percentile(bootstrap_medians, HIGH_PERCENTILE))}


def compute_cluster_bootstrap_means(values, finger_indices, bootstrap):
    """The means of `values` in the draws of the FingerBootstrap, for finger
    indices of any integer form."""
    return compute_bootstrap_means(values, np.asarray(finger_indices, int), bootstrap)


def compute_bootstrap_means(values, finger_indices, bootstrap):
    """The means of `values`, of the fingers `finger_indices`, in the draws
    of the FingerBootstrap."""
    value_array = np.asarray(values, float)
    n_fingers, draws = len(bootstrap.fingers), bootstrap.draws
    sums = np.bincount(finger_indices, weights=value_array, minlength=n_fingers)
    counts = np.bincount(finger_indices, minlength=n_fingers).astype(float)
    return sums[draws].sum(1) / np.maximum(counts[draws].sum(1), 1)


def compute_interval(mean, bootstrap):
    """The mean and the 2.5 and 97.5 percentiles of the draws that have a
    value; a draw without one (an AUC with no impostor drawn) is counted."""
    bootstrap = np.asarray(bootstrap, float)
    finite = bootstrap[np.isfinite(bootstrap)]
    out = {"mean": None if mean is None else float(mean),
           "lo": float(np.percentile(finite, LOW_PERCENTILE)) if len(finite) else None,
           "hi": float(np.percentile(finite, HIGH_PERCENTILE)) if len(finite) else None}
    if len(finite) < len(bootstrap):
        out["draws_without_value"] = int(len(bootstrap) - len(finite))
    return out


def compute_p_value(mean, bootstrap):
    """Two-sided: min(1, 2 x the share of draws on the far side of 0)."""
    if mean is None or mean == 0.0:
        return 1.0
    bootstrap = np.asarray(bootstrap, float)
    bootstrap = bootstrap[np.isfinite(bootstrap)]
    far = np.mean(bootstrap <= 0.0) if mean > 0.0 else np.mean(bootstrap >= 0.0)
    return float(min(1.0, 2.0 * far))


# ------------------------------------------------------------ summaries and ranks
def summarise(values):
    value_array = np.asarray(values, float)
    if not len(value_array):
        return {"n": 0}
    return {"n": int(len(value_array)), "median": float(np.median(value_array)),
            "p10": float(np.percentile(value_array, LOW_DECILE_PERCENTILE)),
            "p90": float(np.percentile(value_array, HIGH_DECILE_PERCENTILE)),
            "max": float(value_array.max())}


def compute_median_or_none(values):
    return float(np.median(values)) if len(values) else None


def compute_spearman(values_x, values_y):
    """The Spearman correlation with average ranks for ties; None when one
    side is constant or has fewer than 2 values."""
    if len(values_x) < 2:
        return None
    ranks_x, ranks_y = compute_average_ranks(values_x), compute_average_ranks(values_y)
    ranks_x, ranks_y = ranks_x - ranks_x.mean(), ranks_y - ranks_y.mean()
    denominator = math.sqrt(float((ranks_x * ranks_x).sum()) * float((ranks_y * ranks_y).sum()))
    if denominator == 0.0:
        return None
    return float((ranks_x * ranks_y).sum()) / denominator


def compute_average_ranks(values):
    """Ranks from 1; tied values share the mean of their ranks."""
    values = np.asarray(values, float)
    n_values = len(values)
    if not n_values:
        return np.zeros(0)
    order = np.argsort(values, kind="mergesort")
    sorted_values = values[order]
    starts = np.r_[0, np.flatnonzero(sorted_values[1:] != sorted_values[:-1]) + 1]
    ends = np.r_[starts[1:], n_values]
    ranks = np.empty(n_values)
    ranks[order] = np.repeat((starts + ends + 1) / 2.0, ends - starts)
    return ranks
