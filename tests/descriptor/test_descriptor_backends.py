"""Tests for `implementation/descriptor/descriptor_numpy.py` and
`implementation/descriptor/descriptor_backends.py`: the numpy check must equal
the Rust kernel bit for bit. Made-up minutiae only."""
import numpy as np
import pytest

from implementation.common import rigid
from implementation.descriptor import descriptor, descriptor_backends, descriptor_numpy

VARIANTS = descriptor_backends.VARIANTS


def _set(rng, n, spread, integer):
    p = rng.uniform(-spread, spread, (n, 2))
    t = rng.uniform(0, 360, n)
    if integer:
        p, t = np.round(p), np.round(t)
    return rigid.Minutiae(p, t)


def _params(side, sigma_1, sigma_2):
    return {"square_side_px": side, "distance_tolerance_px": sigma_1,
            "angle_tolerance_deg": sigma_2}


def test_the_numpy_check_equals_the_rust_kernel_bit_for_bit():
    """Sets of 2 to 170 minutiae spread so that a region holds up to about
    30; integer and real positions; several tolerances; centres given or
    the mean."""
    rng = np.random.default_rng(31)
    sizes = [2, 3, 5, 9, 17, 30, 60, 100, 140, 170]
    for trial in range(20):
        n = sizes[trial % len(sizes)]
        spread = 60.0 if n < 30 else 200.0
        a = _set(rng, n, spread, integer=trial % 2 == 0)
        b = rigid.Minutiae(a.p + rng.normal(0, 3.0, a.p.shape), a.t + rng.normal(0, 8.0, n))
        if trial % 2 == 0:
            b = rigid.Minutiae(np.round(b.p), np.round(b.t))
        params = _params(*[(160.0, 9.0, 48.0), (100.0, 5.0, 20.0), (220.0, 12.5, 30.0),
                           (60.0, 20.0, 90.0)][trial % 4])
        for region, angle in VARIANTS:
            assert descriptor_backends.compare(a, b, region, angle, params, matches=5) is None
            for m in (a, b):
                one = descriptor.describe(m, region, angle, params["square_side_px"])
                two = descriptor_numpy.describe(m, region, angle, params["square_side_px"])
                assert descriptor_backends._canon(one) == descriptor_backends._canon(two)


def test_the_numpy_check_equals_the_rust_kernel_on_the_edge_cases():
    """Coincident minutiae, a minutia at the centre, given centres, a region
    with fewer than two minutiae, an empty set."""
    params = _params(160.0, 9.0, 48.0)
    cases = [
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
    for m, centre in cases:
        for region, angle in VARIANTS:
            for other in (m, cases[0][0]):
                args = (region, angle, params["square_side_px"],
                        params["distance_tolerance_px"], params["angle_tolerance_deg"])
                one = descriptor.compare(m, other, *args, centre_a=centre)
                two = descriptor_numpy.compare(m, other, *args, centre_a=centre)
                assert descriptor_backends._canon(one) == descriptor_backends._canon(two)
            assert descriptor_backends.compare(m, m, region, angle, params) is None


def test_the_comparison_sees_one_bit(monkeypatch):
    rng = np.random.default_rng(32)
    a = _set(rng, 12, 60.0, integer=False)
    b = rigid.Minutiae(a.p + rng.normal(0, 3.0, a.p.shape), a.t)
    params = _params(160.0, 9.0, 48.0)
    assert descriptor_backends.compare(a, b, "square", "from_x_axis", params) is None
    real_compare, real_match = descriptor_numpy.compare, descriptor_numpy.match

    def nudged_compare(*args, **kw):
        out = real_compare(*args, **kw)
        out["score_sum"] = out["score_sum"].copy()
        out["score_sum"][0] = np.nextafter(out["score_sum"][0], np.inf)
        return out

    monkeypatch.setattr(descriptor_numpy, "compare", nudged_compare)
    got = descriptor_backends.compare(a, b, "square", "from_x_axis", params)
    assert got is not None and got["what"] == "compare"
    monkeypatch.setattr(descriptor_numpy, "compare", real_compare)

    def nudged_match(*args, **kw):
        out = real_match(*args, **kw)
        k, l, s = out[0]
        return [(k, l, float(np.nextafter(s, np.inf)))] + out[1:]

    monkeypatch.setattr(descriptor_numpy, "match", nudged_match)
    got = descriptor_backends.compare(a, b, "square", "from_x_axis", params)
    assert got is not None and got["what"].startswith("match")


def test_the_check_runs_on_db1_b_only(tmp_path):
    with pytest.raises(ValueError, match="DB1_B only"):
        descriptor_backends.run(str(tmp_path), "fvc2002/DB1_A", str(tmp_path))
