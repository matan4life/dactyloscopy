"""A pre-filter against the exhaustive search: the success of each filter,
list and extractor, and, as stage 1 of a cascade that falls back to the
exhaustive search below k_min, whether the filter pays off.
"""
import numpy as np

from implementation.common import stats
from implementation.extraction import templates

ONE_RIDGE = (0.75, 1.25)     # [measures] one_ridge: the bin of the E0 diagnostic


def success_value(r):
    return 1.0 if r["success"] else 0.0


def success_cells(rows, fingers, idx):
    """Success of each filter, list and extractor, and against the
    exhaustive search, paired by pair."""
    by = {}
    for r in rows:
        by.setdefault((r["filter"], r["list"], r["extractor"]), []).append(r)
    for key in by:
        by[key].sort(key=lambda r: r["pair"])
    out = {}
    for (name, label, e), rs in by.items():
        v = np.array([1.0 if r["success"] else 0.0 for r in rs])
        cell = {"pairs": len(rs), "skipped": int(sum(r["skipped"] for r in rs)),
                "success": stats.interval(float(v.mean()), stats.boot_mean(v, stats.fid(rs,
                                                                                        fingers),
                                                                           len(fingers), idx))}
        if name != "exhaustive":
            cell["minus_exhaustive"] = stats.paired(rs, by[("exhaustive", "all", e)],
                                                    success_value, fingers, idx)
        out[(name, label, e)] = cell
    return out, by


def outcome(row, k_min):
    """(accepted, final success, false accept, total time) of one row."""
    acc = row["n"] >= k_min
    final = row["stage1_success"] if acc else row["exhaustive_success"]
    t = row["filter_ns"] + row["verify_ns"] + (0 if acc else row["exhaustive_ns"])
    return acc, final, acc and not row["stage1_success"], t


def about_one_ridge(apart_px, period_px):
    """apart / period in [0.75, 1.25); a false accept without a period is
    not about one ridge period."""
    if apart_px is None or not period_px:
        return False
    return ONE_RIDGE[0] <= apart_px / period_px < ONE_RIDGE[1]


def _q(v):
    v = np.asarray(v, float)
    return {"mean": float(v.mean()), "median": float(np.median(v))}


def cells(rows, levels, periods, fingers, idx):
    """One cell per filter, K, extractor and level, in the order of rows."""
    by = {}
    for r in rows:
        by.setdefault((r["filter"], r["list"], r["extractor"]), []).append(r)
    out = []
    for (name, label, e), rs in by.items():
        f = stats.fid(rs, fingers)
        ex_s = np.array([r["exhaustive_success"] for r in rs], float)
        ex_t = np.array([r["exhaustive_ns"] for r in rs], float)
        stage = np.array([r["filter_ns"] + r["verify_ns"] for r in rs], float)
        for level, km in levels.items():
            res = [outcome(r, km[e]) for r in rs]
            acc = np.array([x[0] for x in res], bool)
            final = np.array([x[1] for x in res], float)
            t = np.array([x[3] for x in res], float)
            fa = [r for r, x in zip(rs, res) if x[2]]
            ridge = [about_one_ridge(r["apart_px"], periods.get(r["pair"])) for r in fa]
            d = final - ex_s
            boot = stats.boot_mean(d, f, len(fingers), idx)
            minus = dict(stats.interval(float(d.mean()), boot), p=stats.p_value(float(d.mean()),
                                                                                boot))
            saving = float(ex_t.mean() - t.mean())
            extra = float(stage.mean())
            out.append({
                "filter": name, "list": label, "extractor": e, "level": level,
                "k_min": km[e], "pairs": len(rs),
                "success": stats.interval(float(final.mean()),
                                          stats.boot_mean(final, f, len(fingers), idx)),
                "minus_exhaustive": minus,
                "accepted": float(acc.mean()), "fallback": float(1.0 - acc.mean()),
                "false_accepts": {"count": len(fa), "share": len(fa) / len(rs)},
                "one_ridge": {"count": int(sum(ridge)),
                              "share_of_false_accepts": sum(ridge) / len(fa) if fa else None,
                              "without_period": sum(not periods.get(r["pair"]) for r in fa)},
                "time_ns": _q(t), "exhaustive_ns": _q(ex_t),
                "speed_up": float(ex_t.mean() / t.mean()),
                "break_even": {"extra_ns": extra, "saving_ns": saving,
                               "p_star": extra / (extra + saving) if saving > 0 else None},
                "pays_off": bool(minus["hi"] >= 0.0 and t.mean() < ex_t.mean())})
    return out


def payoff_list(cs, main):
    """The (filter, K) that pay off for both extractors at the main level."""
    by = {}
    for c in cs:
        if c["level"] == main:
            by.setdefault((c["filter"], c["list"]), []).append(c["pays_off"])
    return [list(k) for k, v in by.items() if len(v) == len(templates.EXTRACTORS) and all(v)]
