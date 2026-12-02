"""Diagnostics of an E0 run. They decide nothing; they show what the owner
needs to decide.

1. Every pair above the stability limit: its state in the main run and in
   the run where its transform moved most, the extractor each transform
   came from, the best transform of each extractor with its count against
   k_min, and the exclusive support of each extractor's best transform
   against the other, on both extractors.
2. Overlays: each unstable pair under both transforms, side by side; every
   pair of the impressions that had no ground truth in attempt 2.
3. True pairs by position only, against the rule of the run (with the
   direction check): the counts and the contamination by position only, with
   the same draws as the run.
4. Image agreement: the band-passed correlation of the moved image a with
   image b over the overlap zone, as in the pilot. For each unstable pair,
   its main transform against its other transform. For every pair of the
   main run, its transform against the same transform moved by one ridge
   period across the ridges, both ways.
5. Strong alternatives: for each edge flagged in some run and not in the
   main run, the nearest strong hypothesis against it, in ridge periods.
6. Against attempt 3, where one is named for the subset: for each pair where
   the image agreed better with the other transform than with the main one,
   whether this run's ground truth is near the image's choice or near the
   main transform of attempt 3, and its tercile by N*.
7. The unstable pairs and impressions in ridge periods: how far apart the two
   runs farthest apart put them, over the ridge period of the overlap zone.
8. The selection: from all pairs to the main set, with the reason each pair
   leaves, and where each unstable pair is.
9. k_min on subsets of SUBSAMPLE_FINGERS fingers drawn from the subset, at
   the tolerance and alpha of the main run, when the subset has more fingers.

Outputs go to `derived/recs/diagnose/<subset>/`.
"""
import json
import os

import numpy as np
from PIL import Image, ImageDraw

from collections import Counter

from implementation.alignment import alignment, pixels, transforms
from implementation.common import corpus, declarations, runfiles
from implementation.extraction import templates
from implementation.studies.ground_truth import ground_truth as gt
from implementation.common import matching, rigid
from implementation.studies.ground_truth import gt_audit

FORMERLY_ISOLATED = {"fvc2002/DB1_B": ("101_5.tif", "103_8.tif", "109_6.tif")}
# the outputs of attempt 3 (declaration version 3), whose image verdicts point 6 reads
ATTEMPT_3 = {"fvc2002/DB1_B": "fvc2002_DB1_B.attempt-3"}
MARGIN = 0.05    # diagnostic convention: a smaller gap in correlation is no difference
SUBSAMPLE_FINGERS = 10   # as many fingers as fvc2002/DB1_B has
SUBSAMPLE_DRAWS = 1000   # diagnostic convention


def _verdict(first, second):
    if first is None or second is None:
        return "not measured"
    if second - first > MARGIN:
        return "second"
    if first - second > MARGIN:
        return "first"
    return "no difference"


def image_agreement(gray, images, data, main_key, rows):
    """Point 4."""
    from implementation.studies.ground_truth import gt_pilot as gp
    records, grid_pairs = data["pairs"], data["grid_pairs"]
    index = {(r["a"], r["b"]): k for k, r in enumerate(records)}
    unstable_rows = []
    for row in rows:
        k = index[(row["a"], row["b"])]
        first, second = list(row["runs"])
        T1, T2 = (grid_pairs[key][k]["transform"] for key in (first, second))
        out = {"a": row["a"], "b": row["b"], "runs": [first, second],
               "main_run_is": ("first" if first == main_key else
                               "second" if second == main_key else "neither")}
        if T1 and T2:
            p = pixels.Pair(gray, images, row["a"], row["b"], T1)
            if p.ok:
                out.update(first=p.correlation(), second=p.correlation(tuple(T2)))
        v = _verdict(out.get("first"), out.get("second"))
        out["better"] = v
        unstable_rows.append(out)
    unstable_keys = {(r["a"], r["b"]) for r in rows}
    all_rows = []
    for r in records:
        if not r["transform"]:
            continue
        p = pixels.Pair(gray, images, r["a"], r["b"], r["transform"])
        if not p.ok:
            continue
        g = p.correlation()
        plus, minus = p.correlation(p.shifted(1)), p.correlation(p.shifted(-1))
        shifts = [v for v in (plus, minus) if v is not None]
        shift = max(shifts) if shifts else None
        all_rows.append({"a": r["a"], "b": r["b"], "provenance": r["provenance"],
                         "unstable": (r["a"], r["b"]) in unstable_keys,
                         "period_px": p.period, "ncc": g, "ncc_plus": plus,
                         "ncc_minus": minus,
                         "shift_better": _verdict(g, shift) == "second"})
    beaten = [x for x in all_rows if x["shift_better"]]
    return {"margin": MARGIN,
            "unstable": {"counts": dict(Counter(x["better"] for x in unstable_rows)),
                         "pairs": unstable_rows},
            "ridge_shift": {
                "pairs_measured": len(all_rows),
                "shift_better": len(beaten),
                "shift_better_by_provenance": dict(Counter(x["provenance"] for x in beaten)),
                "shift_better_among_unstable": sum(x["unstable"] for x in beaten),
                "shift_better_impressions": dict(Counter(
                    n for x in beaten for n in (x["a"], x["b"])).most_common()),
                "ncc": gt.dist(x["ncc"] for x in all_rows),
                "pairs": all_rows}}


def alternatives_vs_ridge(gray, images, data):
    """Point 5: for each edge flagged in some run of the grid and not in the
    main run, the strong hypothesis that disagrees with the edge and is
    nearest to it, and its distance in ridge periods."""
    from implementation.studies.ground_truth import gt_pilot as gp
    res = data["record"]["result"]
    grid, gpairs, records = res["grid"], data["grid_pairs"], data["pairs"]
    main_key = "k=%g alpha=%g" % (res["k"], res["alpha"])
    pairs = [(r["a"], r["b"]) for r in records]
    by_k = {}
    for key, recs in gpairs.items():
        for k, r in enumerate(recs):
            if r["edge_status"] == "flagged" and gpairs[main_key][k]["edge_status"] != "flagged":
                by_k.setdefault(grid[key]["k"], []).append((key, k))
    rows = []
    for kk, items in sorted(by_k.items()):
        ks = sorted({k for _, k in items})
        any_key = items[0][0]
        tol = transforms.tolerances({e: (v["position_px"], v["direction_deg"])
                                     for e, v in grid[any_key]["tolerance"].items()})
        found = gt.search_all(images, [pairs[k] for k in ks], tol, keep=alignment.KEEP)
        local = {k: i for i, k in enumerate(ks)}
        for key, k in items:
            a, b = pairs[k]
            kmin = grid[key]["k_min"]
            g = {e: found[(local[k], e)] for e in templates.EXTRACTORS}
            cls = {e: alignment.edge_class(g[e]["n"], g[e]["n2"], kmin[e])
                   for e in templates.EXTRACTORS}
            reliable = [e for e in templates.EXTRACTORS if cls[e] == "reliable"]
            if not reliable:
                continue
            e0 = max(reliable, key=lambda e: (g[e]["n"], -templates.EXTRACTORS.index(e)))
            T, _, _ = gt.joint(images, a, b, g[e0]["T"], tol)
            against = [H for e in templates.EXTRACTORS for H in gt.strong(g[e], kmin[e])]
            gaps = [transforms.apart(images, a, b, T, tuple(H)) for H in against
                    if gt.disagrees(images, a, b, tuple(H), T, tol)]
            if not gaps:
                continue
            p = pixels.Pair(gray, images, a, b, T)
            period = p.period if p.ok else None
            gap = min(gaps)
            rows.append({"run": key, "a": a, "b": b, "classes": cls,
                         "gap_px": gap, "period_px": period,
                         "gap_in_periods": None if period is None else gap / period})
    ratios = [r["gap_in_periods"] for r in rows if r["gap_in_periods"] is not None]
    return {"edges": len(rows), "gap_in_periods": gt.dist(ratios),
            "gap_in_periods_bins": period_bins(ratios), "rows": rows}


def period_bins(ratios):
    """Gaps in ridge periods, in bins half a period wide around 1 and 2."""
    bins = {"below 0.75": 0, "0.75 to 1.25": 0, "1.25 to 1.75": 0,
            "1.75 to 2.25": 0, "above 2.25": 0}
    for x in ratios:
        if x < 0.75:
            bins["below 0.75"] += 1
        elif x < 1.25:
            bins["0.75 to 1.25"] += 1
        elif x < 1.75:
            bins["1.25 to 1.75"] += 1
        elif x < 2.25:
            bins["1.75 to 2.25"] += 1
        else:
            bins["above 2.25"] += 1
    return bins


def _main_key(res):
    return "k=%g alpha=%g" % (res["k"], res["alpha"])


def _position_tolerance(res):
    return gt.position_of(transforms.tolerances({e: (v["position_px"], v["direction_deg"])
                                                 for e, v in res["tolerance"].items()}))


def versus_attempt_3(images, data, derived_root, subset_id):
    """Point 6."""
    name = ATTEMPT_3.get(subset_id)
    if name is None:
        return None
    recs = os.path.join(derived_root, "recs")
    with open(os.path.join(recs, "diagnose", name, "diagnose.json"), encoding="utf-8") as fp:
        verdicts = json.load(fp)["image_agreement"]["unstable"]["pairs"]
    with open(os.path.join(recs, "gt", name, "record.json"), encoding="utf-8") as fp:
        old_main = _main_key(json.load(fp)["result"])
    with open(os.path.join(recs, "gt", name, "grid_pairs.json"), encoding="utf-8") as fp:
        old = json.load(fp)
    old_index = {(r["a"], r["b"]): k for k, r in enumerate(old[old_main])}
    index = {(r["a"], r["b"]): k for k, r in enumerate(data["pairs"])}
    limit = _position_tolerance(data["record"]["result"])
    rows = []
    for v in verdicts:
        if v["better"] != "other":
            continue
        a, b = v["a"], v["b"]
        k_old = old_index[(a, b)]
        T_main = old[old_main][k_old]["transform"]
        T_image = old[v["other_run"]][k_old]["transform"]
        r = data["pairs"][index[(a, b)]]
        row = {"a": a, "b": b,
               "attempt_3": {"main_run": old_main, "other_run": v["other_run"],
                             "ncc_main": v["main"], "ncc_other": v["other"]},
               "provenance": r["provenance"], "main_set": r["main_set"],
               "evidence": r["evidence"], "tercile": r["tercile"]}
        if r["transform"]:
            T = tuple(r["transform"])
            to_image = transforms.apart(images, a, b, T, tuple(T_image)) if T_image else None
            to_main = transforms.apart(images, a, b, T, tuple(T_main)) if T_main else None
            near_image = to_image is not None and to_image <= limit
            near_main = to_main is not None and to_main <= limit
            row.update(apart_from_the_image_choice_px=to_image,
                       apart_from_the_attempt_3_main_px=to_main,
                       near=("both" if near_image and near_main else
                             "the image's choice" if near_image else
                             "the main transform of attempt 3" if near_main else
                             "neither"))
        else:
            row["near"] = "no ground truth"
        rows.append(row)
    others = [r for r in rows if r["near"] not in ("the image's choice", "both")]
    return {"limit_px": limit, "pairs": len(rows),
            "near": dict(Counter(r["near"] for r in rows)),
            "not_near_the_image_choice_by_tercile": dict(Counter(
                "not in the main set" if r["tercile"] is None else "tercile %d" % r["tercile"]
                for r in others)),
            "rows": rows}


def unstable_in_periods(gray, images, data):
    """Point 7."""
    from implementation.studies.ground_truth import gt_pilot as gp
    res, gpairs, records = data["record"]["result"], data["grid_pairs"], data["pairs"]
    index = {(r["a"], r["b"]): k for k, r in enumerate(records)}

    def period(a, b, T):
        p = pixels.Pair(gray, images, a, b, tuple(T))
        return p.period if p.ok else None

    pair_rows = []
    for item in res["stability"]["unstable_pairs"]:
        if not item["runs"]:
            continue
        a, b = item["a"], item["b"]
        per = period(a, b, gpairs[item["runs"][0]][index[(a, b)]]["transform"])
        pair_rows.append({"a": a, "b": b, "runs": item["runs"], "gap_px": item["largest_px"],
                          "period_px": per,
                          "gap_in_periods": None if per is None else item["largest_px"] / per})
    imp_rows = []
    for name, v in sorted(res["stability"]["unstable_impressions"].items()):
        first, second = v["runs"]
        periods = []
        for k, r in enumerate(records):
            t1, t2 = gpairs[first][k]["map_transform"], gpairs[second][k]["map_transform"]
            if name in (r["a"], r["b"]) and t1 and t2:
                per = period(r["a"], r["b"], t1)
                if per is not None:
                    periods.append(per)
        per = float(np.median(periods)) if periods else None
        imp_rows.append({"impression": name, "runs": v["runs"], "gap_px": v["largest_px"],
                         "period_px": per,
                         "gap_in_periods": None if per is None else v["largest_px"] / per})
    out = {}
    for key, rows in (("pairs", pair_rows), ("impressions", imp_rows)):
        ratios = [r["gap_in_periods"] for r in rows if r["gap_in_periods"] is not None]
        out[key] = {"count": len(rows), "gap_in_periods": gt.dist(ratios),
                    "gap_in_periods_bins": period_bins(ratios), "rows": rows}
    return out


def selection(data):
    """Point 8."""
    res, records, gpairs = data["record"]["result"], data["pairs"], data["grid_pairs"]
    with_gt = [r for r in records if r["provenance"]]
    index = {(r["a"], r["b"]): k for k, r in enumerate(records)}
    unstable = []
    for item in res["stability"]["unstable_pairs"]:
        k = index[(item["a"], item["b"])]
        r = records[k]
        unstable.append({"a": r["a"], "b": r["b"], "largest_px": item["largest_px"],
                         "ground_truth_in_the_main_run": bool(r["provenance"]),
                         "edge_status_in_the_main_run": r["edge_status"],
                         "runs_with_a_ground_truth": sum(
                             1 for recs in gpairs.values() if recs[k]["provenance"])})
    return {
        "pairs": len(records),
        "duplicates_excluded": len(res["duplicates_excluded"]),
        "without_a_ground_truth": {
            "count": len(records) - len(with_gt),
            "by_edge_status": dict(Counter(r["edge_status"] for r in records
                                           if not r["provenance"]))},
        "with_a_ground_truth": len(with_gt),
        "excluded": {
            "the pair is unstable": sum(1 for r in with_gt if not r["stable_pair"]
                                        and r["stable_impressions"]),
            "an impression is unstable": sum(1 for r in with_gt if r["stable_pair"]
                                             and not r["stable_impressions"]),
            "both": sum(1 for r in with_gt if not r["stable_pair"]
                        and not r["stable_impressions"])},
        "main_set": sum(1 for r in records if r["main_set"]),
        "unstable_pairs": {
            "count": len(unstable),
            "with_a_ground_truth_in_the_main_run": sum(
                u["ground_truth_in_the_main_run"] for u in unstable),
            "rows": unstable}}


def k_min_spread(images, data, decl):
    """Point 9."""
    res = data["record"]["result"]
    names = sorted(images)
    fingers = sorted({corpus.finger_of(n) for n in names})
    if len(fingers) <= SUBSAMPLE_FINGERS:
        return None
    tol = {e: (v["position_px"], v["direction_deg"]) for e, v in res["tolerance"].items()}
    impostors = [(a, b) for k, a in enumerate(names) for b in names[k + 1:]
                 if corpus.finger_of(a) != corpus.finger_of(b)]
    found = gt.search_all(images, impostors, tol, full=False)
    counts = {e: np.array([found[(k, e)]["n"] for k in range(len(impostors))])
              for e in templates.EXTRACTORS}
    alpha = res["alpha"]
    at = {f: i for i, f in enumerate(fingers)}
    fa = np.array([at[corpus.finger_of(a)] for a, _ in impostors])
    fb = np.array([at[corpus.finger_of(b)] for _, b in impostors])
    seed = [decl["random"]["seed"], 2]
    rng = np.random.default_rng(seed)
    draws = {e: [] for e in templates.EXTRACTORS}
    sizes = set()
    for _ in range(SUBSAMPLE_DRAWS):
        chosen = np.zeros(len(fingers), bool)
        chosen[rng.choice(len(fingers), SUBSAMPLE_FINGERS, replace=False)] = True
        mask = chosen[fa] & chosen[fb]
        sizes.add(int(mask.sum()))
        for e in templates.EXTRACTORS:
            draws[e].append(alignment.k_min(counts[e][mask], alpha))
    return {"fingers": SUBSAMPLE_FINGERS, "of": len(fingers), "draws": SUBSAMPLE_DRAWS,
            "seed": seed, "alpha": alpha, "impostor_pairs_per_draw": sorted(sizes),
            "k_min_of_the_whole_subset": {e: alignment.k_min(counts[e], alpha)
                                          for e in templates.EXTRACTORS},
            "k_min_of_the_run": res["grid"][_main_key(res)]["k_min"],
            "k_min_by_draw": {e: gt.histogram(draws[e]) for e in templates.EXTRACTORS},
            "k_min_central_95": {e: [float(np.percentile(draws[e], 2.5)),
                                     float(np.percentile(draws[e], 97.5))]
                                 for e in templates.EXTRACTORS}}


def _load(repo_root, subset_id, derived_root):
    gt_dir = runfiles.recs_dir(derived_root, "gt", subset_id)
    out = {}
    for name in ("record.json", "pairs.json", "true_pairs.json", "grid_pairs.json"):
        with open(os.path.join(gt_dir, name), encoding="utf-8") as fp:
            out[name.split(".")[0]] = json.load(fp)
    return out


def unstable(images, data):
    """Point 1: the pairs above the stability limit, and why."""
    res = data["record"]["result"]
    grid, gp = res["grid"], data["grid_pairs"]
    main_key = "k=%g alpha=%g" % (res["k"], res["alpha"])
    index = {(r["a"], r["b"]): k for k, r in enumerate(data["pairs"])}
    rows = []
    for item in res["stability"]["unstable_pairs"]:
        if not item["runs"]:
            continue
        k = index[(item["a"], item["b"])]
        a, b = item["a"], item["b"]
        row = {"a": a, "b": b, "largest_px": item["largest_px"], "runs": {}}
        for key in item["runs"]:
            p = gp[key][k]
            tol = transforms.tolerances({e: (v["position_px"], v["direction_deg"])
                                         for e, v in grid[key]["tolerance"].items()})
            kmin = grid[key]["k_min"]
            best = {e: p["per_extractor"][e]["best_transform"] for e in templates.EXTRACTORS}
            zone_pts = transforms.zone(images, a, b, tuple(p["transform"] or best["mindtct"]))
            entry = {"edge_status": p["edge_status"], "provenance": p["provenance"],
                     "edge_from": p["edge_from"], "k_min": kmin,
                     "per_extractor": {e: {f: p["per_extractor"][e][f]
                                           for f in ("n_star", "n2", "class")}
                                       for e in templates.EXTRACTORS}}
            if all(best[e] for e in templates.EXTRACTORS):
                d = rigid.displacement(tuple(best["mindtct"]), tuple(best["iso-extract"]),
                                       zone_pts)
                entry["extractors_apart_px"] = float(np.median(d)) if len(d) else None
                ex = {}
                for one, other in (("iso-extract", "mindtct"), ("mindtct", "iso-extract")):
                    for e in templates.EXTRACTORS:
                        A, B = images[a][e]["align"], images[b][e]["align"]
                        ex["%s against %s, on %s" % (one, other, e)] = rigid.exclusive(
                            rigid.match(tuple(best[one]), A, B, *tol[e]),
                            rigid.match(tuple(best[other]), A, B, *tol[e]))
                entry["exclusive_support"] = ex
            row["runs"][key] = entry
        m, o = (row["runs"][key] for key in item["runs"])
        row["source_switched"] = m["edge_from"] != o["edge_from"]
        row["both_direct"] = m["provenance"] == o["provenance"] == "direct"
        rows.append(row)
    return main_key, rows


def _panel(gray, dirs, a, b, T, caption):
    mins = [rigid.minutiae(templates.read_mindtct(
        dirs["mindtct"], os.path.splitext(n)[0])[0]) for n in (a, b)]
    return gt_audit.overlay(gray[a], gray[b], tuple(T), mins[0], mins[1], caption)


def _side_by_side(left, right):
    out = Image.new("RGB", (left.size[0] + right.size[0] + 12,
                            max(left.size[1], right.size[1])), "white")
    out.paste(left, (0, 0))
    out.paste(right, (left.size[0] + 12, 0))
    ImageDraw.Draw(out).rectangle([left.size[0] + 4, 0, left.size[0] + 7, out.size[1]],
                                  fill="black")
    return out


def position_only(images, data, decl):
    """Point 3: true pairs and contamination by position only, beside the
    rule of the run."""
    res = data["record"]["result"]
    tol = transforms.tolerances({e: (v["position_px"], v["direction_deg"])
                                 for e, v in res["tolerance"].items()})
    position = gt.position_of(tol)
    taus = [position] + [float(v) for v in decl["true_pairs"]["tau_px_sensitivity"]]
    keys = ["delta"] + ["%g" % v for v in taus[1:]]
    names = sorted(images)
    rng = np.random.default_rng([decl["random"]["seed"], 1])
    true = {e: {key: [] for key in keys} for e in templates.EXTRACTORS}
    rule = {e: {key: [] for key in keys} for e in templates.EXTRACTORS}
    chance = {e: {key: [] for key in keys} for e in templates.EXTRACTORS}
    for r in data["pairs"]:
        if not r["provenance"]:
            continue
        a, b, T = r["a"], r["b"], tuple(r["transform"])
        others = [n for n in names if corpus.finger_of(n) != corpus.finger_of(a)]
        other = others[int(rng.integers(len(others)))]
        for e in templates.EXTRACTORS:
            A, B, C = (images[n][e]["all"] for n in (a, b, other))
            C = rigid.subset(C, templates.in_foreground(images[b], rigid.apply(T, C.p)))
            for tau, key in zip(taus, keys):
                true[e][key].append(len(rigid.match(T, A, B, tau)))
                rule[e][key].append(r["per_extractor"][e]["true_pairs"][key])
                chance[e][key].append(len(rigid.match(T, C, B, tau)))
    return {e: {key: {
        "true_pairs_by_position": gt.dist(true[e][key]),
        "true_pairs_by_the_rule": gt.dist(rule[e][key]),
        "contamination_share_by_position": (float(np.mean(chance[e][key])
                                                  / np.mean(true[e][key]))
                                            if np.mean(true[e][key]) else None)}
        for key in keys} for e in templates.EXTRACTORS}


def run(repo_root, subset_id, derived_root):
    decl, decl_ref = declarations.read(repo_root, gt.DECLARATION)
    data = _load(repo_root, subset_id, derived_root)
    res = matching.resolve(repo_root, subset_id)
    corpus.verify_images(res)
    names = sorted(res["checksum_list"]["expected"])
    dirs = {e: templates.load_input(derived_root, subset_id, e)[0]
            for e in templates.EXTRACTORS}
    images = templates.load_images(dirs, names)
    out = os.path.join(derived_root, "recs", "diagnose", subset_id.replace("/", "_"))
    os.makedirs(os.path.join(out, "overlays"), exist_ok=True)

    main_key, rows = unstable(images, data)
    gp = data["grid_pairs"]
    index = {(r["a"], r["b"]): k for k, r in enumerate(data["pairs"])}
    gray = {n: Image.open(os.path.join(res["subset_dir"], n)).convert("L")
            for n in names}
    drawn = []
    for row in rows:
        k = index[(row["a"], row["b"])]
        panels = []
        for key in row["runs"]:
            p, e = gp[key][k], row["runs"][key]
            T = p["transform"] or p["per_extractor"][e["edge_from"] or "mindtct"]["best_transform"]
            caption = ["%s -> %s   run %s" % (row["a"], row["b"], key),
                       "%s / %s, transform from %s" % (p["provenance"], p["edge_status"],
                                                       p["edge_from"]),
                       "   ".join("%s N* %d %s" % (x, v["n_star"], v["class"])
                                  for x, v in e["per_extractor"].items())
                       + "   k_min %s" % e["k_min"]]
            panels.append(_panel(gray, dirs, row["a"], row["b"], T, caption))
        name = "unstable_%s__%s.png" % (row["a"][:-4], row["b"][:-4])
        _side_by_side(*panels).save(os.path.join(out, "overlays", name))
        drawn.append({"reason": "unstable", "a": row["a"], "b": row["b"], "file": name})
    for imp in FORMERLY_ISOLATED.get(subset_id, ()):
        for r in data["pairs"]:
            if imp not in (r["a"], r["b"]) or not r["transform"]:
                continue
            caption = ["%s -> %s   formerly isolated: %s" % (r["a"], r["b"], imp),
                       "%s / %s, transform from %s" % (r["provenance"], r["edge_status"],
                                                       r.get("edge_from")),
                       "   ".join("%s N* %d %s" % (x, v["n_star"], v["class"])
                                  for x, v in r["per_extractor"].items())]
            name = "isolated_%s__%s.png" % (r["a"][:-4], r["b"][:-4])
            _panel(gray, dirs, r["a"], r["b"], r["transform"], caption).save(
                os.path.join(out, "overlays", name))
            drawn.append({"reason": "formerly isolated", "a": r["a"], "b": r["b"],
                          "file": name})

    arrays = {n: np.asarray(gray[n], np.float64) for n in names}
    record = {"record": {"kind": "E0 diagnostics", "provisional": True},
              "declaration": decl_ref, "dataset": {"id": subset_id},
              "ground_truth_record_sha256": corpus.sha256_of(
                  os.path.join(runfiles.recs_dir(derived_root, "gt", subset_id), "record.json")),
              "main_run": main_key,
              "unstable": rows,
              "unstable_counts": {
                  "pairs": len(rows),
                  "both_direct": sum(r["both_direct"] for r in rows),
                  "source_switched": sum(r["source_switched"] for r in rows),
                  "both_direct_and_source_switched": sum(
                      r["both_direct"] and r["source_switched"] for r in rows)},
              "position_only": position_only(images, data, decl),
              "alternatives_vs_ridge": alternatives_vs_ridge(arrays, images, data),
              "image_agreement": image_agreement(arrays, images, data, main_key, rows),
              "versus_attempt_3": versus_attempt_3(images, data, derived_root, subset_id),
              "unstable_in_periods": unstable_in_periods(arrays, images, data),
              "selection": selection(data),
              "k_min_spread": k_min_spread(images, data, decl),
              "overlays": drawn}
    runfiles.write_json(os.path.join(out, "diagnose.json"), record)
    return out, record
