"""Tests for `implementation/descriptor/descriptor_numpy.py` and
`implementation/descriptor/descriptor_backends.py`: the numpy check must equal
the Rust kernel bit for bit. Made-up minutiae only."""
import functools

import numpy as np
import pytest

from implementation.common import rigid
from implementation.descriptor import descriptor, descriptor_backends, descriptor_numpy

VARIANTS = descriptor_backends.VARIANTS
MANUSCRIPT_PARAMETERS = {"square_side_px": 160.0, "distance_tolerance_px": 9.0,
                         "angle_tolerance_deg": 48.0}
# (square_side_px, distance_tolerance_px, angle_tolerance_deg) of the trials
PARAMETER_SETS = ((160.0, 9.0, 48.0), (100.0, 5.0, 20.0), (220.0, 12.5, 30.0), (60.0, 20.0, 90.0))
SIZES = (2, 3, 5, 9, 17, 30, 60, 100, 140, 170)
N_TRIALS = 20
N_MATCHINGS = 5


def test_the_numpy_check_equals_the_rust_kernel_bit_for_bit():
    """Sets of 2 to 170 minutiae spread so that a region holds up to about
    30; integer and real positions; several tolerances; centres given or
    the mean."""
    random_generator = np.random.default_rng(31)
    for trial in range(N_TRIALS):
        minutiae_a, minutiae_b = _make_trial_pair(random_generator, trial)
        parameters = _make_parameters(*PARAMETER_SETS[trial % len(PARAMETER_SETS)])
        for region, angle in VARIANTS:
            setting = descriptor_backends.Setting(region, angle, parameters,
                                                  n_matchings=N_MATCHINGS)
            assert descriptor_backends.compare(minutiae_a, minutiae_b, setting) is None
            _assert_same_descriptions((minutiae_a, minutiae_b), (region, angle),
                                      parameters["square_side_px"])


def _make_trial_pair(random_generator, trial):
    """Impression a of one trial and its noisy copy b; rounded in an even
    trial."""
    n_minutiae = SIZES[trial % len(SIZES)]
    is_rounded = trial % 2 == 0
    minutiae_a = _make_random_minutiae(random_generator, n_minutiae,
                                       60.0 if n_minutiae < 30 else 200.0)
    if is_rounded:
        minutiae_a = _round_minutiae(minutiae_a)
    minutiae_b = rigid.Minutiae(
        minutiae_a.positions + random_generator.normal(0, 3.0, minutiae_a.positions.shape),
        minutiae_a.directions + random_generator.normal(0, 8.0, n_minutiae))
    if is_rounded:
        minutiae_b = _round_minutiae(minutiae_b)
    return minutiae_a, minutiae_b


def _make_random_minutiae(random_generator, n_minutiae, spread_px):
    positions = random_generator.uniform(-spread_px, spread_px, (n_minutiae, 2))
    directions = random_generator.uniform(0, 360, n_minutiae)
    return rigid.Minutiae(positions, directions)


def _round_minutiae(minutiae):
    return rigid.Minutiae(np.round(minutiae.positions), np.round(minutiae.directions))


def _make_parameters(square_side_px, distance_tolerance_px, angle_tolerance_deg):
    return {"square_side_px": square_side_px, "distance_tolerance_px": distance_tolerance_px,
            "angle_tolerance_deg": angle_tolerance_deg}


def _assert_same_descriptions(minutiae_pair, variant, square_side_px):
    for minutiae in minutiae_pair:
        rust_description = descriptor.describe(minutiae, *variant, square_side_px)
        numpy_description = descriptor_numpy.describe(minutiae, *variant, square_side_px)
        assert (descriptor_backends.format_canonical_text(rust_description)
                == descriptor_backends.format_canonical_text(numpy_description))


def test_the_numpy_check_equals_the_rust_kernel_on_the_edge_cases():
    """Coincident minutiae, a minutia at the centre, given centres, a region
    with fewer than two minutiae, an empty set."""
    cases = _list_edge_cases()
    for minutiae, centre in cases:
        for variant in VARIANTS:
            _assert_same_comparisons(minutiae, (minutiae, cases[0][0]), (variant, centre))
            setting = descriptor_backends.Setting(*variant, MANUSCRIPT_PARAMETERS)
            assert descriptor_backends.compare(minutiae, minutiae, setting) is None


def _list_edge_cases():
    """(minutiae, centre of a or None) of each edge case."""
    return [
        (rigid.Minutiae(np.array([[0., 0], [0, 0], [10, 0], [10, 0], [-5, 7]]),
                        np.array([0., 90, 180, 270, 45])), None),
        (rigid.Minutiae(np.array([[-10., 0], [10, 0], [0, 0], [0, 12], [0, -12]]),
                        np.array([10., 20, 30, 40, 50])), None),
        (rigid.Minutiae(np.array([[0., 0], [30, 0], [0, 40], [30, 40]]), np.zeros(4)),
         (500.0, 500.0)),
        (rigid.Minutiae(np.array([[0., 0], [30, 0], [0, 40], [30, 40]]), np.zeros(4)),
         (79.0, -3.5)),
        (rigid.Minutiae(np.array([[0., 0]]), np.zeros(1)), None),
        (rigid.Minutiae(np.zeros((0, 2)), np.zeros(0)), None),
    ]


def _assert_same_comparisons(minutiae, others, variant_and_centre):
    """`compare` of both implementations, from `minutiae` with its centre to
    each of `others`."""
    (region, angle), centre = variant_and_centre
    arguments = (region, angle, MANUSCRIPT_PARAMETERS["square_side_px"],
                 MANUSCRIPT_PARAMETERS["distance_tolerance_px"],
                 MANUSCRIPT_PARAMETERS["angle_tolerance_deg"])
    for other in others:
        rust_output = descriptor.compare(minutiae, other, *arguments, centre_a=centre)
        numpy_output = descriptor_numpy.compare(minutiae, other, *arguments, centre_a=centre)
        assert (descriptor_backends.format_canonical_text(rust_output)
                == descriptor_backends.format_canonical_text(numpy_output))


def test_the_comparison_sees_one_bit(monkeypatch):
    random_generator = np.random.default_rng(32)
    minutiae_a = _make_random_minutiae(random_generator, 12, 60.0)
    minutiae_b = rigid.Minutiae(minutiae_a.positions + random_generator.normal(
        0, 3.0, minutiae_a.positions.shape), minutiae_a.directions)
    setting = descriptor_backends.Setting("square", "from_x_axis", MANUSCRIPT_PARAMETERS)
    assert descriptor_backends.compare(minutiae_a, minutiae_b, setting) is None
    real_compare, real_match = descriptor_numpy.compare, descriptor_numpy.match
    monkeypatch.setattr(descriptor_numpy, "compare",
                        functools.partial(_compare_and_nudge, real_compare))
    got = descriptor_backends.compare(minutiae_a, minutiae_b, setting)
    assert got is not None and got["what"] == "compare"
    monkeypatch.setattr(descriptor_numpy, "compare", real_compare)
    monkeypatch.setattr(descriptor_numpy, "match", functools.partial(_match_and_nudge, real_match))
    got = descriptor_backends.compare(minutiae_a, minutiae_b, setting)
    assert got is not None and got["what"].startswith("match")


def _compare_and_nudge(real_compare, *arguments, **keywords):
    """The output of `real_compare` with its first score sum one bit higher."""
    out = real_compare(*arguments, **keywords)
    out["score_sum"] = out["score_sum"].copy()
    out["score_sum"][0] = np.nextafter(out["score_sum"][0], np.inf)
    return out


def _match_and_nudge(real_match, *arguments, **keywords):
    """The output of `real_match` with its first score one bit higher."""
    out = real_match(*arguments, **keywords)
    neighbour_a, neighbour_b, neighbour_score = out[0]
    return [(neighbour_a, neighbour_b, float(np.nextafter(neighbour_score, np.inf)))] + out[1:]


def test_the_check_runs_on_db1_b_only(tmp_path):
    with pytest.raises(ValueError, match="DB1_B only"):
        descriptor_backends.run(str(tmp_path), "fvc2002/DB1_A", str(tmp_path))
