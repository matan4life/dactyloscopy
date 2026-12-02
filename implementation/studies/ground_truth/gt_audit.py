"""Step 10 of E0: overlays for the owner.

Each overlay shows impression b with impression a moved into its frame by
the ground-truth transform. The red channel is a moved, green and blue are
b: where the ridges agree the overlay is grey, where they do not it is red
or cyan. Circles mark the mindtct minutiae of b; crosses mark the mindtct
minutiae of a under the transform. A pair without a ground truth is drawn
under the best direct transform of the extractor with the larger N*.

The pairs drawn: every flagged edge, every pair without a ground truth, the
5 map-only pairs with the smallest overlap share, the 5 map edges with the
smallest margin N* - N2, and 5 direct pairs drawn with the seed. The
overlays go to `derived/recs/audit/<subset>/`, and the list beside them.
They are biometric images and never enter the tree.
"""
import json
import os

import numpy as np
from PIL import Image, ImageDraw

from implementation.common import corpus, declarations, runfiles
from implementation.extraction import templates
from implementation.studies.ground_truth import ground_truth as gt
from implementation.common import matching, rigid

SCALE = 2


def choose(records, seed):
    """The audit list: (reason, record index), in the declared order, each
    pair once."""
    out, seen = [], set()

    def add(reason, ks):
        for k in ks:
            if k not in seen:
                seen.add(k)
                out.append((reason, k))

    add("flagged or disputed", [k for k, r in enumerate(records)
                                if r["edge_status"] in ("flagged", "disputed")])
    add("no ground truth", [k for k, r in enumerate(records) if not r["provenance"]])
    mo = [k for k, r in enumerate(records) if r["provenance"] == "map-only"]
    add("map-only, smallest overlap",
        sorted(mo, key=lambda k: (records[k]["overlap_share"], k))[:5])

    def margin(r):
        e0 = max(templates.EXTRACTORS, key=lambda e: (r["per_extractor"][e]["n_star"],
                                                -templates.EXTRACTORS.index(e)))
        return r["per_extractor"][e0]["margin"]

    edges = [k for k, r in enumerate(records) if r["edge_status"].startswith("map")]
    add("smallest margin", sorted(edges, key=lambda k: (margin(records[k]), k))[:5])
    direct = [k for k, r in enumerate(records) if r["provenance"] == "direct"]
    rng = np.random.default_rng([seed, 2])
    pick = sorted(rng.choice(len(direct), min(5, len(direct)), replace=False).tolist())
    add("random direct", [direct[i] for i in pick])
    return out


def _affine(T, height_a, height_b):
    """PIL AFFINE coefficients: a pixel (col, row) of b to a pixel of a."""
    inv = rigid.inverse(T)

    def to_a(col, row):
        x, y = rigid.apply(inv, [[col, height_b - row]])[0]
        return x, height_a - y

    o, ex, ey = to_a(0, 0), to_a(1, 0), to_a(0, 1)
    return (ex[0] - o[0], ey[0] - o[0], o[0], ex[1] - o[1], ey[1] - o[1], o[1])


def overlay(img_a, img_b, T, mins_a, mins_b, caption):
    """The overlay image of one pair."""
    ha, hb = img_a.size[1], img_b.size[1]
    moved = img_a.transform(img_b.size, Image.AFFINE, _affine(T, ha, hb),
                            resample=Image.BILINEAR, fillcolor=255)
    rgb = Image.merge("RGB", (moved, img_b, img_b))
    rgb = rgb.resize((rgb.size[0] * SCALE, rgb.size[1] * SCALE), Image.NEAREST)
    draw = ImageDraw.Draw(rgb)
    for x, y in mins_b.p:
        c, r = x * SCALE, (hb - y) * SCALE
        draw.ellipse([c - 6, r - 6, c + 6, r + 6], outline=(0, 150, 0), width=2)
    for x, y in rigid.apply(T, mins_a.p) if len(mins_a.p) else []:
        c, r = x * SCALE, (hb - y) * SCALE
        draw.line([c - 5, r - 5, c + 5, r + 5], fill=(200, 0, 200), width=2)
        draw.line([c - 5, r + 5, c + 5, r - 5], fill=(200, 0, 200), width=2)
    out = Image.new("RGB", (rgb.size[0], rgb.size[1] + 16 * len(caption) + 8), "white")
    out.paste(rgb, (0, 16 * len(caption) + 8))
    d = ImageDraw.Draw(out)
    for k, line in enumerate(caption):
        d.text((4, 4 + 16 * k), line, fill="black")
    return out


def run(repo_root, subset_id, derived_root):
    decl, _ = declarations.read(repo_root, gt.DECLARATION)
    gt_dir = runfiles.recs_dir(derived_root, "gt", subset_id)
    with open(os.path.join(gt_dir, "pairs.json"), encoding="utf-8") as fp:
        records = json.load(fp)
    with open(os.path.join(gt_dir, "record.json"), encoding="utf-8") as fp:
        tol = json.load(fp)["result"]["tolerance"]
    res = matching.resolve(repo_root, subset_id)
    corpus.verify_images(res)
    dirs = {e: templates.load_input(derived_root, subset_id, e)[0]
            for e in templates.EXTRACTORS}
    out_dir = os.path.join(derived_root, "recs", "audit", subset_id.replace("/", "_"))
    os.makedirs(out_dir, exist_ok=True)
    drawn = []
    for reason, k in choose(records, decl["random"]["seed"]):
        r = records[k]
        T = r["transform"]
        if T is None:
            T = _best_direct(r, dirs, r["a"], r["b"], tol)
        T = tuple(T)
        imgs = [Image.open(os.path.join(res["subset_dir"], n)).convert("L")
                for n in (r["a"], r["b"])]
        mins = [rigid.minutiae(templates.read_mindtct(
            dirs["mindtct"], os.path.splitext(n)[0])[0]) for n in (r["a"], r["b"])]
        caption = [
            "%s -> %s   [%s]" % (r["a"], r["b"], reason),
            "edge %s, provenance %s, reason %s, overlap %s" % (
                r["edge_status"], r["provenance"], r["reason"],
                None if r["overlap_share"] is None else round(r["overlap_share"], 3)),
            "   ".join("%s: N* %d, N2 %d, %s" % (e, v["n_star"], v["n2"], v["class"])
                       for e, v in r["per_extractor"].items()),
        ]
        name = "%s__%s.png" % (os.path.splitext(r["a"])[0], os.path.splitext(r["b"])[0])
        overlay(imgs[0], imgs[1], T, mins[0], mins[1], caption).save(
            os.path.join(out_dir, name))
        drawn.append({"reason": reason, "a": r["a"], "b": r["b"], "file": name})
    with open(os.path.join(out_dir, "audit.json"), "w", encoding="utf-8",
              newline="\n") as fp:
        json.dump({"subset": subset_id, "drawn": drawn}, fp, indent=1)
        fp.write("\n")
    return out_dir, drawn


def _best_direct(r, dirs, a, b, tol):
    """For a pair without a ground truth: the best direct transform of the
    extractor with the larger N*, searched again at the tolerances."""
    from implementation.alignment import alignment
    e0 = max(templates.EXTRACTORS, key=lambda e: (r["per_extractor"][e]["n_star"],
                                                  -templates.EXTRACTORS.index(e)))
    read = templates.read_mindtct if e0 == "mindtct" else templates.read_iso
    rows = [read(dirs[e0], os.path.splitext(n)[0])[0] for n in (a, b)]
    if e0 == "iso-extract":
        rows = [[x for x in rs if x[3] in templates.TYPED] for rs in rows]
    got = alignment.search(rigid.minutiae(rows[0]), rigid.minutiae(rows[1]),
                           tol[e0]["position_px"], tol[e0]["direction_deg"])
    return got["T"] or (0.0, 0.0, 0.0)
