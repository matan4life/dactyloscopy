"""Tests for `implementation/studies/ground_truth/gt_pilot.py`, on generated ridges."""
import numpy as np
import pytest

from implementation.alignment import pixels


def _stripes(shape, period, phase=0.0, angle=0.0):
    rr, cc = np.mgrid[0:shape[0], 0:shape[1]].astype(float)
    u = cc * np.cos(np.radians(angle)) + rr * np.sin(np.radians(angle))
    return 128 + 100 * np.cos(2 * np.pi * u / period + phase)


def test_the_ridge_period_is_measured():
    mask = np.ones((128, 128), bool)
    for period in (7.0, 9.0, 12.0):
        got = pixels.ridge_period(_stripes(mask.shape, period, angle=30), mask)
        assert got == pytest.approx(period, rel=0.08)


def test_the_correlation_is_phase_sensitive():
    mask = np.ones((96, 96), bool)
    a = pixels.bandpass(_stripes(mask.shape, 9.0), 9.0)
    same = pixels.bandpass(_stripes(mask.shape, 9.0, phase=0.3), 9.0)
    half = pixels.bandpass(_stripes(mask.shape, 9.0, phase=np.pi), 9.0)
    assert pixels.ncc(a, same, mask) > 0.9
    assert pixels.ncc(a, half, mask) < -0.9


def test_the_ridge_normal_is_across_the_ridges():
    mask = np.ones((96, 96), bool)
    # the intensity varies along the columns: the normal is along x
    assert abs(np.cos(pixels._ridge_normal(_stripes(mask.shape, 9.0, angle=0), mask))) \
        == pytest.approx(1.0, abs=0.01)
    # the intensity varies along the rows: the normal is along y
    assert abs(np.sin(pixels._ridge_normal(_stripes(mask.shape, 9.0, angle=90), mask))) \
        == pytest.approx(1.0, abs=0.01)
