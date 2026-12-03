"""Tests for `implementation/studies/ground_truth/gt_pilot.py`, on generated ridges."""
from typing import NamedTuple

import numpy as np
import pytest

from implementation.alignment import pixels

MEAN_LEVEL = 128             # of the generated stripes
AMPLITUDE = 100
PERIOD_RELATIVE_TOLERANCE = 0.08
NCC_MIN = 0.9                # the magnitude of the correlation of two aligned stripes
PERIOD_PX = 9.0


class Stripes(NamedTuple):
    """Straight stripes: their period, their phase, and the angle of their normal."""
    period: float
    phase: float = 0.0
    angle: float = 0.0


def _generate_stripes(shape, stripes):
    row_grid, column_grid = np.mgrid[0:shape[0], 0:shape[1]].astype(float)
    along_px = (column_grid * np.cos(np.radians(stripes.angle))
                + row_grid * np.sin(np.radians(stripes.angle)))
    return MEAN_LEVEL + AMPLITUDE * np.cos(2 * np.pi * along_px / stripes.period + stripes.phase)


def test_the_ridge_period_is_measured():
    is_in_zone = np.ones((128, 128), bool)
    for period in (7.0, 9.0, 12.0):
        got = pixels.measure_ridge_period(
            _generate_stripes(is_in_zone.shape, Stripes(period, angle=30)), is_in_zone)
        assert got == pytest.approx(period, rel=PERIOD_RELATIVE_TOLERANCE)


def test_the_correlation_is_phase_sensitive():
    is_in_zone = np.ones((96, 96), bool)
    base = pixels.apply_bandpass(_generate_stripes(is_in_zone.shape, Stripes(PERIOD_PX)),
                                 PERIOD_PX)
    same = pixels.apply_bandpass(
        _generate_stripes(is_in_zone.shape, Stripes(PERIOD_PX, phase=0.3)), PERIOD_PX)
    half = pixels.apply_bandpass(
        _generate_stripes(is_in_zone.shape, Stripes(PERIOD_PX, phase=np.pi)), PERIOD_PX)
    assert pixels.compute_ncc(base, same, is_in_zone) > NCC_MIN
    assert pixels.compute_ncc(base, half, is_in_zone) < -NCC_MIN


def test_the_ridge_normal_is_across_the_ridges():
    is_in_zone = np.ones((96, 96), bool)
    # the intensity varies along the columns: the normal is along x
    assert abs(np.cos(pixels.compute_ridge_normal(_generate_stripes(
        is_in_zone.shape, Stripes(PERIOD_PX, angle=0)), is_in_zone))) == pytest.approx(
            1.0, abs=0.01)
    # the intensity varies along the rows: the normal is along y
    assert abs(np.sin(pixels.compute_ridge_normal(_generate_stripes(
        is_in_zone.shape, Stripes(PERIOD_PX, angle=90)), is_in_zone))) == pytest.approx(
            1.0, abs=0.01)
