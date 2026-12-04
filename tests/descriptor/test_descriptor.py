"""Tests for `implementation/descriptor/descriptor.py` and
`implementation/descriptor/kernel/src/lib.rs` against `docs/descriptor.md`. Made-up minutiae
only. Each worked example computes its expected values by hand, in the test,
from the geometry it builds."""
import itertools
import math

import numpy as np
import pytest

from implementation.common import rigid
from implementation.descriptor import descriptor
from implementation.descriptor.descriptor_backends import format_canonical_text

SQUARE_SIDE_PX = 160.0
DISTANCE_TOLERANCE_PX = 9.0
ANGLE_TOLERANCE_DEG = 48.0
RADIANS_PER_DEGREE = math.pi / 180.0
VARIANTS = [(region, angle) for region in descriptor.REGIONS for angle in descriptor.ANGLES]
EXACT_TOLERANCE = 1e-15       # atan2 of an exact half turn
HAND_VALUE_TOLERANCE = 1e-12  # a value that the test computes by hand
SUM_TOLERANCE = 1e-9          # a score sum or an angle after many float operations
# the setting of the manuscript; a test changes one item of it by a keyword
MANUSCRIPT_SETTING = {"region": "square", "angle": "from_x_axis",
                      "square_side_px": SQUARE_SIDE_PX,
                      "distance_tolerance_px": DISTANCE_TOLERANCE_PX,
                      "angle_tolerance_deg": ANGLE_TOLERANCE_DEG}


# --- worked examples, one for each step, fix and convention ---------------

def test_worked_example():
    """Four points per set; b moves the fourth point 3 px along x. Anchor
    pair (0, 0): neighbours 1 and 2 match exactly, neighbour 3 within the
    tolerances, every other neighbour pair is more than 9 px apart."""
    minutiae_a = _make_minutiae([(0, 0), (30, 0), (0, 40), (30, 40)])
    minutiae_b = _make_minutiae([(0, 0), (30, 0), (0, 40), (33, 40)])
    distance_difference_px = abs(50.0 - math.hypot(33.0, 40.0))
    angle_difference_rad = abs(math.atan2(40.0, 30.0) - math.atan2(40.0, 33.0))
    neighbour_score = 0.5 * (distance_difference_px / DISTANCE_TOLERANCE_PX
                             + angle_difference_rad / (ANGLE_TOLERANCE_DEG * RADIANS_PER_DEGREE))
    out = _compare(minutiae_a, minutiae_b)
    assert out["region_minutiae"] == (4, 4) and out["anchor_pairs_defined"]
    matched_neighbours, match_ratio, score_sum = _find_anchor_pair_output(out, 0, 0)
    assert (matched_neighbours, match_ratio) == (3, 1.0)            # 3 / (min(4, 4) - 1)
    assert score_sum == pytest.approx(neighbour_score, abs=HAND_VALUE_TOLERANCE)
    taken = _match(minutiae_a, minutiae_b, (0, 0))
    assert [(neighbour_a, neighbour_b)
            for neighbour_a, neighbour_b, _ in taken] == [(1, 1), (2, 2), (3, 3)]
    assert taken[0][2] == 0.0 and taken[1][2] == 0.0
    assert taken[2][2] == pytest.approx(neighbour_score, abs=HAND_VALUE_TOLERANCE)
    assert len(out["anchor_a"]) == 16 and _is_in_order(out)


def _make_minutiae(points, directions=None):
    positions = np.array(points, float).reshape(-1, 2)
    direction_array = (np.zeros(len(positions)) if directions is None
                       else np.array(directions, float))
    return rigid.Minutiae(positions, direction_array)


def _compare(minutiae_a, minutiae_b, **changes):
    """`descriptor.compare` with MANUSCRIPT_SETTING, except `changes`."""
    return descriptor.compare(minutiae_a, minutiae_b, **{**MANUSCRIPT_SETTING, **changes})


def _find_anchor_pair_output(out, i, j):
    output_index = np.flatnonzero((out["anchor_a"] == i) & (out["anchor_b"] == j))
    assert len(output_index) == 1
    output_index = int(output_index[0])
    return (int(out["matched_neighbours"][output_index]), float(out["match_ratio"][output_index]),
            float(out["score_sum"][output_index]))


def _match(minutiae_a, minutiae_b, anchor_pair, **changes):
    """`descriptor.match` of `anchor_pair` with MANUSCRIPT_SETTING, except
    `changes`."""
    i, j = anchor_pair
    return descriptor.match(minutiae_a, minutiae_b, i, j, **{**MANUSCRIPT_SETTING, **changes})


def _is_in_order(out):
    keys = list(zip(-out["match_ratio"], out["score_sum"], out["anchor_a"], out["anchor_b"]))
    return keys == sorted(keys)


def test_the_angle_difference_turns():
    """Fix 1: the neighbour lines at +1 and -1 degree are 2 degrees apart,
    and so are those at 179 and -179 degrees."""
    for line_deg in (1.0, 179.0):
        x, y = (100 * math.cos(line_deg * RADIANS_PER_DEGREE),
                100 * math.sin(line_deg * RADIANS_PER_DEGREE))
        minutiae_a, minutiae_b = (_make_minutiae([(0, 0), (x, y)]),
                                  _make_minutiae([(0, 0), (x, -y)]))
        matched_neighbours, _, score_sum = _find_anchor_pair_output(
            _compare(minutiae_a, minutiae_b, angle_tolerance_deg=3.0), 0, 0)
        assert (matched_neighbours == 1
                and score_sum == pytest.approx(0.5 * 2.0 / 3.0, abs=SUM_TOLERANCE))
        assert _find_anchor_pair_output(_compare(minutiae_a, minutiae_b, angle_tolerance_deg=1.9),
                                        0, 0)[0] == 0


def test_the_score_is_halved():
    """Fix 2: a distance difference of half the tolerance and no angle
    difference score 0.25, not 0.5."""
    minutiae_a, minutiae_b = _make_minutiae([(0, 0), (10, 0)]), _make_minutiae([(0, 0), (14.5, 0)])
    assert _match(minutiae_a, minutiae_b, (0, 0)) == [(1, 1, 0.25)]
    assert _find_anchor_pair_output(_compare(minutiae_a, minutiae_b), 0, 0) == (1, 1.0, 0.25)


def test_the_ratio_divides_by_the_number_of_neighbours():
    """Fix 3: 5 region minutiae against 3; anchor pair (0, 0) matches both
    neighbours of b, so R = 2 / (min(5, 3) - 1) = 1."""
    minutiae_a = _make_minutiae([(0, 0), (20, 0), (0, 25), (30, 30), (-20, 10)])
    minutiae_b = _make_minutiae([(0, 0), (20, 0), (0, 25)])
    out = _compare(minutiae_a, minutiae_b)
    assert out["region_minutiae"] == (5, 3)
    assert _find_anchor_pair_output(out, 0, 0) == (2, 1.0, 0.0)


def test_the_matching_is_greedy():
    """Fix 4: distance differences (k1, l1) 2, (k1, l2) 6, (k2, l1) 8,
    (k2, l2) 16. Greedy takes (k1, l1) and stops: 1 pair. The maximum
    matching, (k1, l2) and (k2, l1), has 2."""
    minutiae_a = _make_minutiae([(0, 0), (10, 0), (20, 0)])
    minutiae_b = _make_minutiae([(0, 0), (12, 0), (4, 0)])
    assert _match(minutiae_a, minutiae_b, (0, 0)) == [(1, 1, 0.5 * (
        2.0 / DISTANCE_TOLERANCE_PX + 0.0 / (ANGLE_TOLERANCE_DEG * RADIANS_PER_DEGREE)))]
    assert _find_anchor_pair_output(_compare(minutiae_a, minutiae_b), 0, 0)[:2] == (1, 0.5)


def test_the_angle_covers_every_direction():
    """Fix 5: a neighbour straight to the left, dx < 0 and dy = 0, has the
    angle pi."""
    description = descriptor.describe(_make_minutiae([(0, 0), (-10, 0)]), "square", "from_x_axis",
                                      SQUARE_SIDE_PX)
    assert description["angles"][0, 1] == pytest.approx(math.pi, abs=EXACT_TOLERANCE)
    assert description["angles"][1, 0] == 0.0


def test_ties_take_the_smaller_indices():
    """Convention 2: two neighbours of a at one point tie for l = 1, and
    two neighbours of b tie for k = 1; the smaller index wins."""
    minutiae_a, minutiae_b = (_make_minutiae([(0, 0), (10, 0), (10, 0)]),
                              _make_minutiae([(0, 0), (10, 0)]))
    assert _match(minutiae_a, minutiae_b, (0, 0)) == [(1, 1, 0.0)]
    assert _match(minutiae_b, minutiae_a, (0, 0)) == [(1, 1, 0.0)]


def test_a_neighbour_without_an_angle_is_not_compared():
    """Convention 1: a neighbour at the point of its anchor has no angle,
    so no neighbour pair is compatible; for around_centre, a minutia at the
    centre has none."""
    coincident_minutiae = _make_minutiae([(0, 0), (0, 0)])
    for angle in descriptor.ANGLES:
        out = _compare(coincident_minutiae, coincident_minutiae, angle=angle)
        assert out["undefined_angles"] == (2, 2)
        assert set(out["matched_neighbours"].tolist()) == {0}
    centred_minutiae = _make_minutiae([(-10, 0), (10, 0), (0, 0)])       # the centre is (0, 0)
    description = descriptor.describe(centred_minutiae, "square", "around_centre", SQUARE_SIDE_PX)
    assert description["undefined_angles"] == 4
    assert np.isnan(description["angles"][0, 2]) and np.isnan(description["angles"][2, 1])
    assert description["angles"][0, 1] == pytest.approx(math.pi, abs=EXACT_TOLERANCE)
    out = _compare(centred_minutiae, centred_minutiae, angle="around_centre")
    assert _find_anchor_pair_output(out, 0, 0)[0] == 1           # neighbour 1 only, not 2


def test_the_regions():
    """Step 2: with the centre at (0, 0), the square keeps |x|, |y| <= 80;
    the disk keeps a distance <= 160 / sqrt(pi) = 90.27."""
    minutiae = _make_minutiae([(90, 0), (91, 0), (80, 80), (81, 0), (0, 0)])
    square_description = descriptor.describe(minutiae, "square", "from_x_axis", SQUARE_SIDE_PX,
                                             centre=(0.0, 0.0))
    disk_description = descriptor.describe(minutiae, "disk", "from_x_axis", SQUARE_SIDE_PX,
                                           centre=(0.0, 0.0))
    assert square_description["region_minutiae"].tolist() == [2, 4]
    assert disk_description["region_minutiae"].tolist() == [0, 3, 4]
    assert square_description["centre"].tolist() == [0.0, 0.0]


def test_the_centre_is_the_mean():
    """Step 1: the mean of all minutiae, before the region. The far point
    moves the centre to (52.5, 5) and itself falls outside the square; the
    mean of the three points left would be (3.33, 6.67)."""
    minutiae = _make_minutiae([(0, 0), (10, 0), (0, 20), (200, 0)])
    description = descriptor.describe(minutiae, "square", "from_x_axis", SQUARE_SIDE_PX)
    assert description["centre"].tolist() == [210 / 4, 20 / 4]
    assert description["region_minutiae"].tolist() == [0, 1, 2]


def test_the_three_angles():
    """Step 4, entry by entry, for minutiae (0, 0) at 90 degrees, (10, 0)
    at 0 and (0, 10) at 0."""
    minutiae = _make_minutiae([(0, 0), (10, 0), (0, 10)], [90.0, 0.0, 0.0])
    pi = math.pi
    _assert_angles(descriptor.describe(minutiae, "square", "from_x_axis",
                                       SQUARE_SIDE_PX)["angles"],
                   {(0, 1): 0.0, (0, 2): pi / 2, (1, 0): pi, (1, 2): 3 * pi / 4,
                    (2, 0): 3 * pi / 2, (2, 1): 7 * pi / 4})
    _assert_angles(descriptor.describe(minutiae, "square", "from_minutia_direction",
                                       SQUARE_SIDE_PX)["angles"],
                   {(0, 1): 3 * pi / 2, (0, 2): 0.0, (1, 0): pi, (1, 2): 3 * pi / 4})
    centre_description = descriptor.describe(minutiae, "square", "around_centre", SQUARE_SIDE_PX)
    centre_x_px, centre_y_px = centre_description["centre"]
    polar_rad = [math.atan2(y - centre_y_px, x - centre_x_px)
                 for x, y in [(0, 0), (10, 0), (0, 10)]]
    _assert_angles(centre_description["angles"],
                   {(i, j): _turn(polar_rad[i] - polar_rad[j])
                    for i, j in itertools.permutations(range(3), 2)})


def _assert_angles(angles, expected_rad):
    """Each entry [i, j] of `expected_rad` against the angle matrix."""
    for (i, j), expected_angle_rad in expected_rad.items():
        assert angles[i, j] == pytest.approx(expected_angle_rad, abs=HAND_VALUE_TOLERANCE)


def _turn(angle_rad):
    return angle_rad % (2 * math.pi)


def test_fewer_than_two_region_minutiae_give_no_anchor_pairs():
    out = _compare(_make_minutiae([(0, 0)]), _make_minutiae([(0, 0), (5, 5)]))
    assert not out["anchor_pairs_defined"] and len(out["anchor_a"]) == 0
    out = _compare(_make_minutiae(np.zeros((0, 2))), _make_minutiae([(0, 0), (5, 5)]))
    assert out["region_minutiae"] == (0, 2) and not out["anchor_pairs_defined"]


def test_bad_input_is_refused():
    minutiae = _make_minutiae([(0, 0), (10, 0)])
    with pytest.raises(ValueError):
        _compare(minutiae, minutiae, region="ring")
    with pytest.raises(ValueError):
        _compare(minutiae, minutiae, distance_tolerance_px=0.0)
    with pytest.raises(ValueError):
        _match(minutiae, minutiae, (0, 0), centre_a=(500.0, 500.0))   # the anchor is outside


def test_a_missing_library_stops_the_run(monkeypatch):
    monkeypatch.setattr(descriptor, "_lib", None)
    monkeypatch.setattr(descriptor, "LIBRARY", "build/no-such-library.so")
    with pytest.raises(RuntimeError):
        descriptor.compare(_make_minutiae([(0, 0)]), _make_minutiae([(0, 0)]), "square",
                           "from_x_axis", 1, 1, 1)


# --- properties --------------------------------------------------------------

def test_identity():
    """One set against itself: each (i, i) has R = 1 and a score sum of 0;
    its matching is (k, k) for every neighbour k, in index order."""
    random_generator = np.random.default_rng(1)
    minutiae = _make_integer_set(random_generator, 30)
    for region, angle in VARIANTS:
        out = _compare(minutiae, minutiae, region=region, angle=angle)
        assert out["undefined_angles"] == (0, 0) and _is_in_order(out)
        outputs = _index_outputs_by_anchor_pair(out)
        for i in range(30):
            assert outputs[(i, i)] == (29, 0.0)
        assert (_match(minutiae, minutiae, (7, 7), region=region, angle=angle)
                == [(neighbour, neighbour, 0.0) for neighbour in range(30) if neighbour != 7])


def _make_integer_set(random_generator, n_minutiae, half_width_px=40):
    """n distinct integer positions in [-half_width_px, half_width_px]^2,
    integer directions."""
    seen = set()
    while len(seen) < n_minutiae:
        seen.add(tuple(int(coordinate)
                       for coordinate in random_generator.integers(-half_width_px,
                                                                   half_width_px + 1, 2)))
    positions = np.array(sorted(seen), float)
    random_generator.shuffle(positions)
    return rigid.Minutiae(positions, random_generator.integers(0, 360, n_minutiae).astype(float))


def _index_outputs_by_anchor_pair(out):
    return {(int(i), int(j)): (int(matched_neighbours), float(score_sum))
            for i, j, matched_neighbours, score_sum in
            zip(out["anchor_a"], out["anchor_b"], out["matched_neighbours"], out["score_sum"])}


def test_translation():
    """An integer translation: the same output for the angles from the
    x-axis and from the minutia direction; around the centre, whose position
    rounds differently, the same matches and score sums within 1e-9."""
    random_generator = np.random.default_rng(2)
    minutiae_a = _make_integer_set(random_generator, 25)
    minutiae_b = _make_noisy_copy(random_generator, minutiae_a)
    moved_a = rigid.Minutiae(minutiae_a.positions + np.array([17.0, -11.0]), minutiae_a.directions)
    for region, angle in VARIANTS:
        original_output, moved_output = (
            _compare(minutiae_a, minutiae_b, region=region, angle=angle),
            _compare(moved_a, minutiae_b, region=region, angle=angle))
        if angle == "around_centre":
            _assert_same_matches(original_output, moved_output)
        else:
            _assert_same_lists(original_output, moved_output)


def _make_noisy_copy(random_generator, minutiae):
    return rigid.Minutiae(
        minutiae.positions + random_generator.normal(0, 2.0, minutiae.positions.shape),
        minutiae.directions + random_generator.normal(0, 5.0, len(minutiae.directions)))


def _assert_same_matches(original_output, changed_output):
    """The same anchor pairs, matches and score sums within SUM_TOLERANCE."""
    original_by_pair, changed_by_pair = (_index_outputs_by_anchor_pair(original_output),
                                         _index_outputs_by_anchor_pair(changed_output))
    assert original_by_pair.keys() == changed_by_pair.keys()
    for anchor_pair in original_by_pair:
        assert original_by_pair[anchor_pair][0] == changed_by_pair[anchor_pair][0]
        assert (original_by_pair[anchor_pair][1]
                == pytest.approx(changed_by_pair[anchor_pair][1], abs=SUM_TOLERANCE))


def _assert_same_lists(original_output, changed_output):
    for key in ("anchor_a", "anchor_b", "matched_neighbours", "score_sum", "match_ratio"):
        assert np.array_equal(original_output[key], changed_output[key])


def test_rotation():
    """The disk with an angle around the centre or from the minutia
    direction: rotating a changes no match and no score sum beyond 1e-9."""
    random_generator = np.random.default_rng(3)
    minutiae_a = _make_integer_set(random_generator, 25)
    minutiae_b = _make_noisy_copy(random_generator, minutiae_a)
    for rotation_deg in (17.0, 90.0, 133.0, 250.0):
        for angle in ("around_centre", "from_minutia_direction"):
            _assert_same_matches(
                _compare(minutiae_a, minutiae_b, region="disk", angle=angle),
                _compare(_rotate(minutiae_a, rotation_deg), minutiae_b, region="disk",
                         angle=angle))


def _rotate(minutiae, rotation_deg, about=(3.0, -2.0)):
    cosine, sine = (math.cos(rotation_deg * RADIANS_PER_DEGREE),
                    math.sin(rotation_deg * RADIANS_PER_DEGREE))
    offsets = minutiae.positions - np.array(about)
    positions = np.stack([cosine * offsets[:, 0] - sine * offsets[:, 1],
                          sine * offsets[:, 0] + cosine * offsets[:, 1]], 1) + np.array(about)
    return rigid.Minutiae(positions, minutiae.directions + rotation_deg)


def test_the_angle_from_the_x_axis_turns_with_the_print():
    """Every angle from the x-axis moves by the rotation, modulo 2 pi."""
    random_generator = np.random.default_rng(4)
    minutiae = _make_integer_set(random_generator, 20)
    original_description = descriptor.describe(minutiae, "disk", "from_x_axis", SQUARE_SIDE_PX)
    for rotation_deg in (17.0, 133.0):
        rotated_description = descriptor.describe(_rotate(minutiae, rotation_deg), "disk",
                                                  "from_x_axis", SQUARE_SIDE_PX)
        assert np.array_equal(original_description["region_minutiae"],
                              rotated_description["region_minutiae"])
        is_off_diagonal = ~np.eye(len(original_description["region_minutiae"]), dtype=bool)
        error_rad = np.abs((rotated_description["angles"] - original_description["angles"]
                            - rotation_deg * RADIANS_PER_DEGREE)[is_off_diagonal])
        error_rad = np.minimum(error_rad % (2 * math.pi), 2 * math.pi - error_rad % (2 * math.pi))
        assert error_rad.max() < SUM_TOLERANCE


def test_the_order_of_the_minutiae_does_not_matter():
    """Permuting the minutia list of a gives the same output, mapped."""
    random_generator = np.random.default_rng(5)
    minutiae_a = _make_integer_set(random_generator, 25)
    minutiae_b = _make_noisy_copy(random_generator, minutiae_a)
    permutation = random_generator.permutation(25)
    shuffled = rigid.Minutiae(minutiae_a.positions[permutation],
                              minutiae_a.directions[permutation])
    for region, angle in VARIANTS:
        original_by_pair = _index_outputs_by_anchor_pair(
            _compare(minutiae_a, minutiae_b, region=region, angle=angle))
        shuffled_by_pair = {(int(permutation[i]), j): output
                            for (i, j), output in _index_outputs_by_anchor_pair(
                                _compare(shuffled, minutiae_b, region=region,
                                         angle=angle)).items()}
        assert original_by_pair == shuffled_by_pair


def test_the_kernel_record():
    provenance = descriptor.collect_kernel_provenance()
    assert provenance["library"] == descriptor.LIBRARY and len(provenance["library_sha256"]) == 64
    assert set(provenance["sources"]) == set(descriptor.SOURCES)


def test_stored_descriptions_give_the_comparison():
    """`compare_described` on two descriptions equals `compare`, every
    variant, bit for bit."""
    random_generator = np.random.default_rng(7)
    minutiae_a = _make_integer_set(random_generator, 30)
    minutiae_b = _make_noisy_copy(random_generator, minutiae_a)
    for region, angle in VARIANTS:
        descriptions = [descriptor.describe(minutiae, region, angle, SQUARE_SIDE_PX)
                        for minutiae in (minutiae_a, minutiae_b)]
        from_descriptions = descriptor.compare_described(
            descriptions, (region, angle, SQUARE_SIDE_PX),
            (DISTANCE_TOLERANCE_PX, ANGLE_TOLERANCE_DEG))
        whole = _compare(minutiae_a, minutiae_b, region=region, angle=angle)
        assert format_canonical_text(from_descriptions) == format_canonical_text(whole)
