"""A pre-filter against the exhaustive search: the success of each filter,
list and extractor, and, as stage 1 of a cascade that falls back to the
exhaustive search below k_min, whether the filter pays off.
"""
from typing import NamedTuple

import numpy as np

from implementation.common import stats
from implementation.extraction import templates

ONE_RIDGE = (0.75, 1.25)     # [measures] one_ridge: the bin of the E0 diagnostic


class Outcome(NamedTuple):
    """The cascade on one row: accepted at stage 1, the final success, a
    false accept, and the total time."""
    is_accepted: bool
    is_successful: bool
    is_false_accept: bool
    time_ns: int


class CascadeGroup(NamedTuple):
    """The rows of one filter, K and extractor, paired with the exhaustive
    search: the finger of each row, its exhaustive success and times."""
    filter_name: str
    list_label: str
    extractor: str
    rows: list
    finger_indices: np.ndarray
    exhaustive_success: np.ndarray
    exhaustive_ns: np.ndarray
    stage1_ns: np.ndarray


class Level(NamedTuple):
    name: str
    k_min: int


class CascadeSetting(NamedTuple):
    """The ridge period of each pair and the stats.FingerBootstrap."""
    periods: dict
    bootstrap: stats.FingerBootstrap


def score_success(row):
    return 1.0 if row["success"] else 0.0


def build_success_cells(rows, bootstrap):
    """Success of each filter, list and extractor, and against the
    exhaustive search, paired by pair, with intervals of the
    stats.FingerBootstrap `bootstrap`."""
    groups = _group_rows(rows)
    for key in groups:
        groups[key].sort(key=lambda row: row["pair"])
    out = {}
    for (filter_name, list_label, extractor), group_rows in groups.items():
        cell = _build_success_cell(group_rows, bootstrap)
        if filter_name != "exhaustive":
            cell["minus_exhaustive"] = stats.compute_paired_difference(
                (group_rows, groups[("exhaustive", "all", extractor)]), score_success, bootstrap)
        out[(filter_name, list_label, extractor)] = cell
    return out, groups


def _group_rows(rows):
    """The rows by (filter, list, extractor), in the order of rows."""
    groups = {}
    for row in rows:
        groups.setdefault((row["filter"], row["list"], row["extractor"]), []).append(row)
    return groups


def _build_success_cell(group_rows, bootstrap):
    return {
        "pairs": len(group_rows), "skipped": int(sum(row["skipped"] for row in group_rows)),
        "success": bootstrap.compute_row_interval(group_rows, score_success)}


def compute_outcome(row, k_min):
    """(accepted, final success, false accept, total time) of one row."""
    is_accepted = row["n"] >= k_min
    is_successful = row["stage1_success"] if is_accepted else row["exhaustive_success"]
    time_ns = row["filter_ns"] + row["verify_ns"] + (0 if is_accepted else row["exhaustive_ns"])
    return Outcome(is_accepted, is_successful, is_accepted and not row["stage1_success"], time_ns)


def is_about_one_ridge(apart_px, period_px):
    """apart / period in [0.75, 1.25); a false accept without a period is
    not about one ridge period."""
    if apart_px is None or not period_px:
        return False
    return ONE_RIDGE[0] <= apart_px / period_px < ONE_RIDGE[1]


def build_cells(rows, levels, setting):
    """One cell per filter, K, extractor and level, in the order of rows,
    under the CascadeSetting `setting`."""
    out = []
    for key, group_rows in _group_rows(rows).items():
        group = _prepare_group(key, group_rows, setting.bootstrap.fingers)
        for level, k_min_by_extractor in levels.items():
            out.append(_build_cell(group, Level(level, k_min_by_extractor[group.extractor]),
                                   setting))
    return out


def _prepare_group(key, group_rows, fingers):
    filter_name, list_label, extractor = key
    return CascadeGroup(
        filter_name, list_label, extractor, group_rows,
        stats.find_finger_indices(group_rows, fingers),
        np.array([row["exhaustive_success"] for row in group_rows], float),
        np.array([row["exhaustive_ns"] for row in group_rows], float),
        np.array([row["filter_ns"] + row["verify_ns"] for row in group_rows], float))


def _build_cell(group, level, setting):
    """The cell of one group at one level: success, acceptance, times and
    whether the filter pays off."""
    outcomes = [compute_outcome(row, level.k_min) for row in group.rows]
    final = np.array([outcome.is_successful for outcome in outcomes], float)
    time_ns = np.array([outcome.time_ns for outcome in outcomes], float)
    minus = _compare_with_exhaustive(group, final, setting)
    cell = {"filter": group.filter_name, "list": group.list_label, "extractor": group.extractor,
            "level": level.name, "k_min": level.k_min, "pairs": len(group.rows),
            "success": setting.bootstrap.compute_index_interval(final, group.finger_indices),
            "minus_exhaustive": minus}
    cell.update(_count_acceptances(group, outcomes, setting.periods))
    cell.update(_measure_times(group, time_ns))
    cell["pays_off"] = bool(minus["hi"] >= 0.0 and time_ns.mean() < group.exhaustive_ns.mean())
    return cell


def _compare_with_exhaustive(group, final, setting):
    """The final success minus the exhaustive success: interval and p-value."""
    differences = final - group.exhaustive_success
    bootstrap_means = stats.compute_bootstrap_means(differences, group.finger_indices,
                                                    setting.bootstrap)
    return dict(stats.compute_interval(float(differences.mean()), bootstrap_means),
                p=stats.compute_p_value(float(differences.mean()), bootstrap_means))


def _count_acceptances(group, outcomes, periods):
    """The accepted and fallback shares, the false accepts, and those about
    one ridge period apart."""
    is_accepted = np.array([outcome.is_accepted for outcome in outcomes], bool)
    false_accepts = [row for row, outcome in zip(group.rows, outcomes)
                     if outcome.is_false_accept]
    is_one_ridge = [is_about_one_ridge(row["apart_px"], periods.get(row["pair"]))
                    for row in false_accepts]
    return {"accepted": float(is_accepted.mean()),
            "fallback": float(1.0 - is_accepted.mean()), "false_accepts": {
                "count": len(false_accepts), "share": len(false_accepts) / len(group.rows)},
            "one_ridge": {"count": int(sum(is_one_ridge)),
                          "share_of_false_accepts": sum(is_one_ridge) / len(false_accepts)
                          if false_accepts else None,
                          "without_period": sum(not periods.get(row["pair"])
                                                for row in false_accepts)}}


def _measure_times(group, time_ns):
    """The times of the cascade and of the exhaustive search, the speed-up
    and the break-even share of stage 1."""
    saving_ns = float(group.exhaustive_ns.mean() - time_ns.mean())
    extra_ns = float(group.stage1_ns.mean())
    return {"time_ns": compute_mean_and_median(time_ns),
            "exhaustive_ns": compute_mean_and_median(group.exhaustive_ns),
            "speed_up": float(group.exhaustive_ns.mean() / time_ns.mean()), "break_even": {
                "extra_ns": extra_ns, "saving_ns": saving_ns,
                "p_star": extra_ns / (extra_ns + saving_ns) if saving_ns > 0 else None}}


def compute_mean_and_median(values):
    values = np.asarray(values, float)
    return {"mean": float(values.mean()), "median": float(np.median(values))}


def list_payoffs(cascade_cells, main_level):
    """The (filter, K) that pay off for both extractors at the main level."""
    groups = {}
    for cell in cascade_cells:
        if cell["level"] == main_level:
            groups.setdefault((cell["filter"], cell["list"]), []).append(cell["pays_off"])
    return [list(key) for key, is_paying_off in groups.items()
            if len(is_paying_off) == len(templates.EXTRACTORS) and all(is_paying_off)]
