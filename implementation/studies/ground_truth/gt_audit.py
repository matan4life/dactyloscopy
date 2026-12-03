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
from typing import NamedTuple

import numpy as np
from PIL import Image, ImageDraw

from implementation.alignment import alignment, pixels
from implementation.common import corpus, declarations, runfiles
from implementation.extraction import templates
from implementation.studies.ground_truth import ground_truth
from implementation.common import matching, rigid

SCALE = 2
PAIRS_PER_REASON = 5        # the smallest overlaps, the smallest margins, the random direct
WHITE = 255
CIRCLE_RADIUS_PX = 6        # px of the scaled overlay, as the cross
CIRCLE_COLOUR = (0, 150, 0)
CROSS_HALF_PX = 5
CROSS_COLOUR = (200, 0, 200)
CAPTION_LINE_PX = 16
CAPTION_MARGIN_PX = 8
CAPTION_INSET_PX = 4
CAPTION_DECIMALS = 3


class OverlayPair(NamedTuple):
    """The two impressions of a pair to overlay: the gray images and the
    mindtct minutiae."""
    image_a: Image.Image
    image_b: Image.Image
    minutiae_a: rigid.Minutiae
    minutiae_b: rigid.Minutiae


class _Sources(NamedTuple):
    """Where the audit reads the images and the templates, the tolerances of
    the run, and where it writes."""
    subset_dir: str
    directories: dict
    tolerances: dict
    output_dir: str


def run(repo_root, subset_id, derived_root):
    """Draw the overlays of the audit of one subset. Returns the output
    directory and the list of the overlays."""
    declaration, _ = declarations.read(repo_root, ground_truth.DECLARATION)
    ground_truth_directory = runfiles.locate_output_dir(derived_root, "gt", subset_id)
    pair_records = ground_truth.read_output(ground_truth_directory, "pairs.json")
    tolerances = ground_truth.read_output(ground_truth_directory,
                                          "record.json")["result"]["tolerance"]
    subset_dir, _, directories = locate_images(repo_root, subset_id, derived_root)
    sources = _Sources(subset_dir, directories, tolerances,
                       runfiles.locate_output_dir(derived_root, "audit", subset_id))
    os.makedirs(sources.output_dir, exist_ok=True)
    drawn = []
    for reason, pair_index in choose(pair_records, declaration["random"]["seed"]):
        pair_record = pair_records[pair_index]
        file_name = _draw_audit_overlay(sources, pair_record, reason)
        drawn.append(
            {"reason": reason, "a": pair_record["a"], "b": pair_record["b"], "file": file_name})
    with open(os.path.join(sources.output_dir, "audit.json"), "w", encoding="utf-8",
              newline="\n") as file:
        json.dump({"subset": subset_id, "drawn": drawn}, file, indent=1)
        file.write("\n")
    return sources.output_dir, drawn


def locate_images(repo_root, subset_id, derived_root):
    """The directory of the images of a subset, after they are verified, the
    names of the images, and the template directory of each extractor."""
    resolved = matching.resolve(repo_root, subset_id)
    corpus.verify_images(resolved)
    names = sorted(resolved["checksum_list"]["expected"])
    directories = templates.find_directories(templates.load_inputs(derived_root, subset_id))
    return resolved["subset_dir"], names, directories


def choose(pair_records, seed):
    """The audit list: (reason, record index), in the declared order, each
    pair once."""
    chosen, seen = [], set()
    for reason, pair_indices in _list_reasons(pair_records, seed):
        _add_unseen(chosen, seen, (reason, pair_indices))
    return chosen


def _list_reasons(pair_records, seed):
    """Each reason of the audit with its pair indices, in the declared order."""
    map_only = [pair_index for pair_index, pair_record in enumerate(pair_records)
                if pair_record["provenance"] == "map-only"]
    map_edges = [pair_index for pair_index, pair_record in enumerate(pair_records)
                 if pair_record["edge_status"].startswith("map")]
    return [
        ("flagged or disputed", [pair_index for pair_index, pair_record in enumerate(pair_records)
                                 if pair_record["edge_status"] in ("flagged", "disputed")]),
        ("no ground truth", [pair_index for pair_index, pair_record in enumerate(pair_records)
                             if not pair_record["provenance"]]),
        ("map-only, smallest overlap", sorted(map_only, key=lambda pair_index: (
            pair_records[pair_index]["overlap_share"], pair_index))[:PAIRS_PER_REASON]),
        ("smallest margin", sorted(map_edges, key=lambda pair_index: (
            _find_margin(pair_records[pair_index]), pair_index))[:PAIRS_PER_REASON]),
        ("random direct", _draw_direct_pairs(pair_records, seed))]


def _find_margin(pair_record):
    """The margin N* - N2 of the extractor with the larger N*."""
    return pair_record["per_extractor"][_choose_larger_extractor(pair_record)]["margin"]


def _choose_larger_extractor(pair_record):
    """The extractor with the larger N*; a tie takes the first."""
    return ground_truth.choose_extractor(
        templates.EXTRACTORS,
        {extractor: entry["n_star"] for extractor, entry in pair_record["per_extractor"].items()})


def _draw_direct_pairs(pair_records, seed):
    """At most PAIRS_PER_REASON direct pairs, drawn with the generator of the
    audit, in index order."""
    direct = [pair_index for pair_index, pair_record in enumerate(pair_records)
              if pair_record["provenance"] == "direct"]
    random_generator = np.random.default_rng([seed, ground_truth.AUDIT_STREAM])
    picked = sorted(random_generator.choice(len(direct), min(PAIRS_PER_REASON, len(direct)),
                                            replace=False).tolist())
    return [direct[index] for index in picked]


def _add_unseen(chosen, seen, reason_indices):
    """Add to `chosen` each pair index of one reason that it does not hold."""
    reason, pair_indices = reason_indices
    for pair_index in pair_indices:
        if pair_index not in seen:
            seen.add(pair_index)
            chosen.append((reason, pair_index))


def _draw_audit_overlay(sources, pair_record, reason):
    """Draw the overlay of one pair into the output directory. Returns its
    file name."""
    transform = pair_record["transform"]
    if transform is None:
        transform = _search_best_direct(pair_record, sources.directories, sources.tolerances)
    pair = (pair_record["a"], pair_record["b"])
    images = [Image.open(os.path.join(sources.subset_dir, name)).convert("L") for name in pair]
    minutiae = [read_mindtct_minutiae(sources.directories, name) for name in pair]
    file_name = "%s__%s.png" % (os.path.splitext(pair_record["a"])[0],
                                os.path.splitext(pair_record["b"])[0])
    overlay = draw_overlay(OverlayPair(*images, *minutiae), tuple(transform),
                           _build_caption(pair_record, reason))
    overlay.save(os.path.join(sources.output_dir, file_name))
    return file_name


def _search_best_direct(pair_record, directories, tolerances):
    """For a pair without a ground truth: the best direct transform of the
    extractor with the larger N*, searched again at the tolerances."""
    best_extractor = _choose_larger_extractor(pair_record)
    read_minutiae = templates.read_mindtct if best_extractor == "mindtct" else templates.read_iso
    rows = [read_minutiae(directories[best_extractor], os.path.splitext(name)[0])[0]
            for name in (pair_record["a"], pair_record["b"])]
    if best_extractor == "iso-extract":
        rows = [[row for row in image_rows if row[templates.KIND_FIELD] in templates.TYPED]
                for image_rows in rows]
    search = alignment.search(alignment.Problem(
        rigid.build_minutiae(rows[0]), rigid.build_minutiae(rows[1]),
        tolerances[best_extractor]["position_px"], tolerances[best_extractor]["direction_deg"]))
    return search["T"] or (0.0, 0.0, 0.0)


def read_mindtct_minutiae(directories, name):
    """The mindtct minutiae of one image, from its kept template."""
    return rigid.build_minutiae(
        templates.read_mindtct(directories["mindtct"], os.path.splitext(name)[0])[0])


def _build_caption(pair_record, reason):
    """The caption lines of the overlay of one pair."""
    return ["%s -> %s   [%s]" % (pair_record["a"], pair_record["b"], reason),
            "edge %s, provenance %s, reason %s, overlap %s"
            % (pair_record["edge_status"], pair_record["provenance"], pair_record["reason"],
               None if pair_record["overlap_share"] is None
               else round(pair_record["overlap_share"], CAPTION_DECIMALS)),
            "   ".join("%s: N* %d, N2 %d, %s" % (
                extractor, entry["n_star"], entry["n2"], entry["class"])
                       for extractor, entry in pair_record["per_extractor"].items()),]


def draw_overlay(overlay_pair, transform, caption):
    """The overlay image of one pair."""
    rgb = _overlay_images(overlay_pair, transform)
    draw = ImageDraw.Draw(rgb)
    height_b = overlay_pair.image_b.size[1]
    for x, y in overlay_pair.minutiae_b.positions:
        _draw_circle(draw, (x * SCALE, (height_b - y) * SCALE))
    minutiae_a = overlay_pair.minutiae_a
    for x, y in (rigid.apply_transform(transform, minutiae_a.positions)
                 if len(minutiae_a.positions) else []):
        _draw_cross(draw, (x * SCALE, (height_b - y) * SCALE))
    return _add_caption(rgb, caption)


def _overlay_images(overlay_pair, transform):
    """Image a moved into the frame of b in red, b in green and blue, scaled."""
    image_a, image_b = overlay_pair.image_a, overlay_pair.image_b
    moved = image_a.transform(image_b.size, Image.AFFINE, pixels.compute_affine(
        transform, image_a.size[1], image_b.size[1]), resample=Image.BILINEAR, fillcolor=WHITE)
    rgb = Image.merge("RGB", (moved, image_b, image_b))
    return rgb.resize((rgb.size[0] * SCALE, rgb.size[1] * SCALE), Image.NEAREST)


def _draw_circle(draw, centre_px):
    column_px, row_px = centre_px
    draw.ellipse([column_px - CIRCLE_RADIUS_PX, row_px - CIRCLE_RADIUS_PX,
                  column_px + CIRCLE_RADIUS_PX, row_px + CIRCLE_RADIUS_PX],
                 outline=CIRCLE_COLOUR, width=2)


def _draw_cross(draw, centre_px):
    column_px, row_px = centre_px
    draw.line([column_px - CROSS_HALF_PX, row_px - CROSS_HALF_PX,
               column_px + CROSS_HALF_PX, row_px + CROSS_HALF_PX],
              fill=CROSS_COLOUR, width=2)
    draw.line([column_px - CROSS_HALF_PX, row_px + CROSS_HALF_PX,
               column_px + CROSS_HALF_PX, row_px - CROSS_HALF_PX],
              fill=CROSS_COLOUR, width=2)


def _add_caption(rgb, caption):
    """The image under its caption lines, on white."""
    canvas = Image.new("RGB", (rgb.size[0], rgb.size[1] + CAPTION_LINE_PX * len(caption)
                               + CAPTION_MARGIN_PX), "white")
    canvas.paste(rgb, (0, CAPTION_LINE_PX * len(caption) + CAPTION_MARGIN_PX))
    caption_draw = ImageDraw.Draw(canvas)
    for line_index, line in enumerate(caption):
        caption_draw.text((CAPTION_INSET_PX, CAPTION_INSET_PX + CAPTION_LINE_PX * line_index),
                          line, fill="black")
    return canvas
