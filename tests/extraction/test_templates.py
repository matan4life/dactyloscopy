"""Tests for `implementation/extraction/templates.py`. Made-up maps only."""
import numpy as np

from implementation.extraction import templates


def test_the_foreground_reads_the_xyt_frame():
    image = {"height": 16, "fg": np.array([[True, False], [False, False]])}
    # the top-left block of the image: x in [0, 8), y_xyt in (8, 16]
    assert templates.is_in_foreground(image, [
        [1, 15], [1, 9], [1, 7], [9, 15], [-1, 15]]).tolist() == [True, True, False, False, False]
    assert templates.compute_foreground_points(image).tolist() == [[4.0, 12.0]]
