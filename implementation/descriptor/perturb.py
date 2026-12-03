"""The copies of E1 (declaration `experiments/E1-known-transforms.toml`,
steps 2 and 3): impression a, one perturbation P, the copy b = P(a).

A copy is a `Copy` (b, source): `b` a `rigid.Minutiae`, `source[q]` the
index in a of the minutia that b[q] comes from, or -1 for a spurious one.
`make` draws a copy from the generator that the seed, the stream, the
impression, the extractor, the condition, the level and the repeat key;
each condition takes that generator from it. The copies are drawn in the
parent process. Positions stay real numbers.
"""
import math
from typing import NamedTuple

import numpy as np

from implementation.common import rigid
from implementation.extraction import templates

# the integer codes of the generator key, [seed, stream, impression,
# extractor, condition, level, repeat]
CONDITIONS = ("identity", "translation", "rotation", "scale", "noise", "missing",
              "spurious", "crop", "joint")
RANDOM = ("noise", "missing", "spurious", "crop", "joint")
ORACLE = ("missing", "spurious", "crop", "joint")

ROUND_HALF_UP_OFFSET = 0.5   # floor(x + 0.5) rounds half up
MIN_POLYGON_VERTICES = 3     # fewer points span no area
DRAWS_PER_MISSING_POINT = 4  # a batch of rejection draws: so many per point still missing,
MIN_DRAWS = 8                # and at least so many


class Copy(NamedTuple):
    """A copy: `minutiae`, b, and `source`, for each minutia of b the index
    in a of the minutia it comes from, or -1 for a spurious one."""
    minutiae: rigid.Minutiae
    source: np.ndarray


class CopyPlan(NamedTuple):
    """How the copies of E1 are drawn: the seed and the stream of the copies,
    the number of repeats of a random condition, the conditions (condition,
    level index, value) and the declaration."""
    seed: int
    stream: int
    repeats: int
    conditions: list
    declaration: dict


class Impression(NamedTuple):
    """One impression and extractor that copies are drawn from: the indices
    that seed its draws, the extractor, its minutiae, its centre, and the
    permutation of its identity copy, drawn by `draw_impression_copies`."""
    impression_index: int
    extractor_index: int
    extractor: str
    minutiae: object
    centre: object
    permutation: np.ndarray = None


class Impressions(NamedTuple):
    """The impressions that copies are drawn from: the images, their names
    in order, and the centre of each impression and extractor."""
    images: dict
    names: list
    centres: dict


class CopyCondition(NamedTuple):
    """The condition of one copy, its level index, its value and its repeat."""
    condition: str
    level: object
    value: object
    repeat: int


IDENTITY_COPY = CopyCondition("identity", 0, None, 0)   # the key of the identity permutation


class Noise(NamedTuple):
    sigma_px: float
    sigma_deg: float


class _Perturbation(NamedTuple):
    """One perturbation P of impression a: its value, the centre of a, the
    levels of the declaration, the extractor, its unpaired share u, and the
    generator that P draws from."""
    minutiae_a: rigid.Minutiae
    centre: object
    value: object
    levels: dict
    extractor: str
    unpaired_share: float
    random_generator: np.random.Generator


def plan_copies(declaration, conditions):
    """The CopyPlan of `conditions` under the seed, the stream and the
    repeats of the declaration."""
    return CopyPlan(declaration["random"]["seed"], declaration["random"]["streams"]["copies"],
                    int(declaration["repeats"]["random"]), conditions, declaration)


def draw_copies(plan, impressions):
    """The copies of each of the Impressions, in the order of their names,
    and each extractor: {(name, extractor): copies}."""
    return {
        (name, extractor): draw_impression_copies(plan, Impression(
            impression_index, extractor_index, extractor,
            impressions.images[name][extractor]["all"], impressions.centres[(name, extractor)]))
        for impression_index, name in enumerate(impressions.names)
        for extractor_index, extractor in enumerate(templates.EXTRACTORS)}


def draw_impression_copies(plan, impression):
    """The copies of one Impression under the conditions of `plan`, in their
    order: `plan.repeats` repeats of a random condition, one copy of any
    other. Each copy is a dict of its condition, level, value, repeat, `b`,
    `source` and `oracle` centre."""
    permuted = impression._replace(permutation=draw_identity_permutation(plan, impression))
    copies = []
    for condition, level, value in plan.conditions:
        for repeat in range(plan.repeats if condition in RANDOM else 1):
            copies.append(_draw_copy(plan, permuted, CopyCondition(condition, level, value,
                                                                   repeat)))
    return copies


def draw_identity_permutation(plan, impression):
    """The permutation of the identity copy of an impression, which every
    deterministic condition takes."""
    return make_random_generator(plan, impression, IDENTITY_COPY).permutation(
        len(impression.minutiae.directions))


def _draw_copy(plan, impression, copy_condition):
    minutiae_b, source, oracle = make(plan, impression, copy_condition)
    return {"condition": copy_condition.condition, "level": copy_condition.level,
            "value": copy_condition.value, "repeat": copy_condition.repeat, "b": minutiae_b,
            "source": source, "oracle": oracle}


def list_conditions(declaration):
    """Each condition of the declaration: (condition, level index, value), in
    the order of [conditions]."""
    declared_conditions, levels = declaration["conditions"], declaration["levels"]
    angle_tolerance_deg = float(declaration["descriptor"]["angle_tolerance_deg"])
    entries = [("identity", 0, None), (
        "translation", 0, tuple(float(value) for value in declared_conditions["translation_px"]))]
    rotations_deg = [factor * angle_tolerance_deg
                     for factor in declared_conditions["rotation_factors"]] + list(
                         declared_conditions["rotation_extra_deg"])
    entries += _list_levels("rotation", rotations_deg)
    entries += _list_levels("scale", declared_conditions["scale"])
    entries += _list_levels("noise", declared_conditions["noise_factors"])
    entries += _list_levels("missing", declared_conditions["missing_factors"])
    entries += _list_levels("spurious", declared_conditions["spurious_factors"])
    entries += _list_levels("crop", [levels[name] for name in declared_conditions["crop_shares"]])
    entries += [("joint", 0, None)]
    return entries


def _list_levels(condition, values):
    return [(condition, level, float(value)) for level, value in enumerate(values)]


def make_random_generator(plan, impression, copy_condition):
    """The generator of one copy, keyed by the seed and the stream of the
    CopyPlan, the indices of the Impression, and the condition, the level
    and the repeat of the CopyCondition."""
    return np.random.default_rng([
        int(plan.seed), int(plan.stream), int(impression.impression_index),
        int(impression.extractor_index), CONDITIONS.index(copy_condition.condition),
        int(copy_condition.level), int(copy_condition.repeat)])


def make(plan, impression, copy_condition):
    """The copy of the minutiae of the Impression under one CopyCondition of
    the CopyPlan, about the centre of the impression. Returns (b, source,
    oracle_centre): `oracle_centre` is P applied to the centre of a by its
    rigid part. A deterministic condition takes the permutation of the
    impression; a random one draws its own after the copy."""
    levels = plan.declaration["levels"]
    unpaired_share = float(levels["u"][impression.extractor])
    apply_condition = _choose_condition(copy_condition.condition)
    random_generator = make_random_generator(plan, impression, copy_condition)
    copy = apply_condition(_copy_impression(impression.minutiae), _Perturbation(
        impression.minutiae, impression.centre, copy_condition.value, levels,
        impression.extractor, unpaired_share, random_generator))
    oracle_centre = _move_oracle_centre(impression.centre, copy_condition.condition,
                                        copy_condition.value)
    minutiae_b, source = _permute(copy, (copy_condition.condition, impression.permutation),
                                  random_generator)
    return minutiae_b, source, oracle_centre


def _permute(copy, ordering, random_generator):
    """(b, source) of `copy` in the order of the permutation of `ordering`
    (condition, permutation), or in one that a random condition draws."""
    condition, permutation = ordering
    if condition in RANDOM:
        permutation = random_generator.permutation(len(copy.source))
    elif permutation is None or len(permutation) != len(copy.source):
        raise ValueError("%s needs the permutation of the impression" % condition)
    permuted = _take(copy, np.asarray(permutation))
    return permuted.minutiae, permuted.source


def _move_oracle_centre(centre, condition, value):
    """The centre of a under the rigid part of P: only a translation moves it."""
    oracle_centre = np.asarray(centre, float)
    if condition == "translation":
        return oracle_centre + np.array(value, float)
    return oracle_centre


def _copy_impression(minutiae_a):
    return Copy(rigid.Minutiae(np.array(minutiae_a.positions, float),
                               np.array(minutiae_a.directions, float)),
                np.arange(len(minutiae_a.directions)))


def _choose_condition(condition):
    """The function that applies one condition to a copy."""
    if condition not in _CONDITION_FUNCTIONS:
        raise ValueError("unknown condition %r" % condition)
    return _CONDITION_FUNCTIONS[condition]


def _keep(copy, _):
    return copy


def _translate(copy, perturbation):
    return Copy(rigid.Minutiae(copy.minutiae.positions + np.array(perturbation.value, float),
                               copy.minutiae.directions), copy.source)


def _rotate_by_value(copy, perturbation):
    return _turn(copy, perturbation.centre, perturbation.value)


def _scale(copy, perturbation):
    value, centre = perturbation.value, perturbation.centre
    return Copy(rigid.Minutiae(value * (copy.minutiae.positions - centre) + centre,
                               copy.minutiae.directions), copy.source)


def _add_noise_at_level(copy, perturbation):
    sigmas = _read_sigmas(perturbation)
    return add_noise(copy, Noise(perturbation.value * sigmas.sigma_px,
                                 perturbation.value * sigmas.sigma_deg),
                     perturbation.random_generator)


def _remove_at_level(copy, perturbation):
    return remove_minutiae(copy, _count_unpaired(perturbation), perturbation.random_generator)


def _add_spurious_at_level(copy, perturbation):
    added = draw_spurious_minutiae(perturbation.minutiae_a.positions,
                                   _count_unpaired(perturbation), perturbation.random_generator)
    return add_spurious_minutiae(copy, added)


def _crop_at_level(copy, perturbation):
    return crop(copy, perturbation.value, perturbation.random_generator)


def _make_joint(copy, perturbation):
    """A joint row drawn at random: its crop, then u x n_left minutiae
    removed and as many spurious ones added, the noise of the extractor,
    and the rotation of the row."""
    random_generator = perturbation.random_generator
    joint_rows = perturbation.levels["joint_rows"]
    joint_row = joint_rows[int(random_generator.integers(len(joint_rows)))]
    copy = crop(copy, float(joint_row["overlap_share"]), random_generator)
    n_unpaired = compute_count(perturbation.unpaired_share, len(copy.source))
    around = copy.minutiae.positions.copy()
    copy = remove_minutiae(copy, n_unpaired, random_generator)
    copy = add_spurious_minutiae(copy,
                                 draw_spurious_minutiae(around, n_unpaired, random_generator))
    copy = add_noise(copy, _read_sigmas(perturbation), random_generator)
    return _turn(copy, perturbation.centre, float(joint_row["rotation_deg"]))


_CONDITION_FUNCTIONS = {"identity": _keep, "translation": _translate,
                        "rotation": _rotate_by_value, "scale": _scale,
                        "noise": _add_noise_at_level, "missing": _remove_at_level,
                        "spurious": _add_spurious_at_level, "crop": _crop_at_level,
                        "joint": _make_joint}


def _read_sigmas(perturbation):
    """The noise of the extractor in the levels: sigma_pos_px, sigma_dir_deg."""
    return Noise(float(perturbation.levels["sigma_pos_px"]),
                 float(perturbation.levels["sigma_dir_deg"][perturbation.extractor]))


def _count_unpaired(perturbation):
    """value x u x n of impression a, rounded."""
    return compute_count(perturbation.value * perturbation.unpaired_share,
                         len(perturbation.minutiae_a.directions))


def _turn(copy, centre, rotation_deg):
    return Copy(rigid.Minutiae(rotate(copy.minutiae.positions, centre, rotation_deg),
                               (copy.minutiae.directions + rotation_deg) % 360.0), copy.source)


def rotate(positions, centre, rotation_deg):
    """Positions turned by `rotation_deg` degrees about `centre`."""
    centre_array = np.asarray(centre, float)
    return ((np.asarray(positions, float) - centre_array)
            @ rigid.build_rotation_matrix(rotation_deg).T + centre_array)


def remove_minutiae(copy, n_removed, random_generator):
    """Remove k minutiae, drawn uniformly without replacement."""
    drop = random_generator.choice(len(copy.source), size=n_removed, replace=False)
    keep = np.setdiff1d(np.arange(len(copy.source)), drop)
    return _take(copy, keep)


def draw_spurious_minutiae(around, n_added, random_generator):
    """k minutiae uniform in the convex hull of `around`, with a direction
    uniform in [0, 360)."""
    added_positions = draw_uniform_in_hull(around, n_added, random_generator)
    return rigid.Minutiae(added_positions, random_generator.uniform(0.0, 360.0, n_added))


def add_spurious_minutiae(copy, added):
    """The copy with the minutiae `added` at its end, each without a source."""
    return Copy(rigid.Minutiae(np.vstack([copy.minutiae.positions, added.positions]),
                               np.concatenate([copy.minutiae.directions, added.directions])),
                np.concatenate([copy.source, -np.ones(len(added.directions), int)]))


def crop(copy, share, random_generator):
    """Keep share x n minutiae on one side of a straight cut in a random
    direction: the smallest projections; a tie keeps the lower index."""
    cut_direction_rad = math.radians(random_generator.uniform(0.0, 360.0))
    projections = (copy.minutiae.positions
                   @ np.array([math.cos(cut_direction_rad), math.sin(cut_direction_rad)]))
    keep = np.sort(np.argsort(projections, kind="stable")[:compute_count(share, len(copy.source))])
    return _take(copy, keep)


def add_noise(copy, noise, random_generator):
    positions = (copy.minutiae.positions
                 + random_generator.normal(0.0, noise.sigma_px, copy.minutiae.positions.shape))
    directions = (copy.minutiae.directions + random_generator.normal(
        0.0, noise.sigma_deg, copy.minutiae.directions.shape)) % 360.0
    return Copy(rigid.Minutiae(positions, directions), copy.source)


def _take(copy, keep):
    return Copy(rigid.Minutiae(copy.minutiae.positions[keep], copy.minutiae.directions[keep]),
                copy.source[keep])


def compute_count(fraction, n_minutiae):
    """The count f x n, rounded as the declaration says: floor(f x n + 0.5)."""
    return int(math.floor(fraction * n_minutiae + ROUND_HALF_UP_OFFSET))


def draw_uniform_in_hull(points, n_points, random_generator):
    """k points uniform in the convex hull of p, by rejection from its
    bounding box, in the order of the draws."""
    polygon = compute_convex_hull(points)
    if len(polygon) < MIN_POLYGON_VERTICES:
        raise ValueError("the convex hull of %d points has no area" % len(points))
    lower_corner, upper_corner = polygon.min(0), polygon.max(0)
    out = []
    while len(out) < n_points:
        draws = random_generator.uniform(
            lower_corner, upper_corner,
            (max(DRAWS_PER_MISSING_POINT * (n_points - len(out)), MIN_DRAWS), 2))
        out.extend(draws[is_inside_polygon(polygon, draws)].tolist())
    return np.array(out[:n_points], float).reshape(-1, 2)


def compute_convex_hull(points):
    """The convex hull of the points, counter-clockwise, by the monotone
    chain; collinear points are left out."""
    unique_points = sorted(set(map(tuple, np.asarray(points, float).tolist())))
    if len(unique_points) < MIN_POLYGON_VERTICES:
        return np.array(unique_points, float).reshape(-1, 2)
    lower, upper = _build_chain(unique_points), _build_chain(reversed(unique_points))
    return np.array(lower[:-1] + upper[:-1], float)


def _build_chain(points):
    """One half of the monotone chain: the points that turn left."""
    chain = []
    for point in points:
        while len(chain) >= 2 and _compute_cross_product(chain[-2], chain[-1], point) <= 0:
            chain.pop()
        chain.append(point)
    return chain


def _compute_cross_product(origin, first, second):
    return ((first[0] - origin[0]) * (second[1] - origin[1])
            - (first[1] - origin[1]) * (second[0] - origin[0]))


def is_inside_polygon(polygon, points):
    """For each point of q: is it inside the counter-clockwise convex
    polygon, edges included?"""
    points = np.asarray(points, float).reshape(-1, 2)
    is_inside = np.ones(len(points), bool)
    for edge in range(len(polygon)):
        edge_start, edge_end = polygon[edge], polygon[(edge + 1) % len(polygon)]
        is_inside &= ((edge_end[0] - edge_start[0]) * (points[:, 1] - edge_start[1])
                      - (edge_end[1] - edge_start[1]) * (points[:, 0] - edge_start[0]) >= 0)
    return is_inside
