"""The ISO-to-.xyt conversion, held to the three facts it implements.

`iso_xyt` turns an ISO/IEC 19794-2:2005 template into the `.xyt` file
`bozorth3` reads. The frame flip is `INV-011` F-1's, from the source; the
half turn is `INV-012` F-2 and F-3's, measured; the 32-value grid is
`INV-002` F-8's, listed. Each is a constant a test can hold the code to.

Every template below is built by the test, byte by byte, from the layout
`INV-011` F-2 derived: no template of any finger is read.
"""

import struct

from implementation.extraction import iso_xyt

WIDTH = 388
HEIGHT = 374
HEADER_BYTES = 28
LENGTH_OFFSET = 8            # the big-endian record length
SIZE_OFFSET = 14             # the width and height words
RESOLUTION_OFFSET = 18       # the two resolution words
RESOLUTION_VALUE = 197       # written into both resolution words
COUNT_OFFSET = 27
MINUTIA_BYTES = 6
TYPE_SHIFT_BITS = 14


def build_iso_template(minutiae, width=WIDTH, height=HEIGHT):
    """An ISO record with the given (x, y, theta_byte, quality, type)."""
    header = bytearray(HEADER_BYTES)
    header[:LENGTH_OFFSET] = b"FMR\x00 20\x00"
    struct.pack_into(">I", header, LENGTH_OFFSET, HEADER_BYTES + MINUTIA_BYTES * len(minutiae))
    struct.pack_into(">HH", header, SIZE_OFFSET, width, height)
    struct.pack_into(">HH", header, RESOLUTION_OFFSET, RESOLUTION_VALUE, RESOLUTION_VALUE)
    header[COUNT_OFFSET] = len(minutiae)
    body = b"".join(struct.pack(">HHBB", (type_code << TYPE_SHIFT_BITS) | x, y, angle_byte,
                                quality)
                    for x, y, angle_byte, quality, type_code in minutiae)
    return bytes(header) + body


def test_grid_is_the_set_inv_002_lists():
    assert list(iso_xyt.MINDTCT_GRID_DEG) == [
        0, 11, 22, 34, 45, 56, 67, 79, 90, 101, 112, 124, 135, 146, 157, 169,
        180, 191, 202, 214, 225, 236, 247, 259, 270, 281, 292, 304, 315, 326,
        337, 349]


def test_read_ist_decodes_the_layout():
    template = build_iso_template([(100, 50, 0, 80, 1), (16383, 16383, 255, 100, 2)])
    minutiae, width, height = iso_xyt.read_ist(template)
    assert (width, height) == (WIDTH, HEIGHT)
    assert minutiae == [(100, 50, 0, 80, 1), (16383, 16383, 255, 100, 2)]


def test_frame_flip_is_height_minus_y():
    # INV-011 F-1: y_xyt = ih - y_image, so row 0 reports ih and row ih
    # would report 0; x is unchanged
    rows = iso_xyt.convert_to_xyt_rows([(10, 0, 0, 5, 0), (20, HEIGHT, 0, 5, 0)], HEIGHT,
                                       turn_deg=0)
    assert [(row[0], row[1]) for row in rows] == [(10, HEIGHT), (20, 0)]


def test_angle_is_byte_times_360_over_256_plus_the_turn():
    # byte 64 is a quarter turn; with the measured half turn it reports 270
    rows = iso_xyt.convert_to_xyt_rows([(0, 0, 64, 0, 0)], 1)
    assert rows[0][2] == 270
    rows = iso_xyt.convert_to_xyt_rows([(0, 0, 64, 0, 0)], 1, turn_deg=0)
    assert rows[0][2] == 90


def test_angle_wraps_and_rounds_to_a_degree():
    # byte 255 is 358.59375; plus 180 is 538.59375, mod 360 is 178.59375,
    # which rounds to 179
    rows = iso_xyt.convert_to_xyt_rows([(0, 0, 255, 0, 0)], 1)
    assert rows[0][2] == 179


def test_sense_minus_one_mirrors_the_angle():
    rows = iso_xyt.convert_to_xyt_rows([(0, 0, 64, 0, 0)], 1, turn_deg=0, sense=-1)
    assert rows[0][2] == 270


def test_snap_to_the_grid_takes_the_nearest_and_ties_low():
    assert iso_xyt.snap_to_mindtct_grid(46) == 45
    assert iso_xyt.snap_to_mindtct_grid(5) == 0
    assert iso_xyt.snap_to_mindtct_grid(355) == 0
    assert iso_xyt.snap_to_mindtct_grid(6) == 11        # 6 is nearer 11 than 0
    rows = iso_xyt.convert_to_xyt_rows([(0, 0, 64, 0, 0)], 1, quantise="mindtct32")
    assert rows[0][2] in iso_xyt.MINDTCT_GRID_DEG


def test_quality_kept_or_zeroed():
    assert iso_xyt.convert_to_xyt_rows([(0, 0, 0, 77, 0)], 1)[0][3] == 77
    assert iso_xyt.convert_to_xyt_rows([(0, 0, 0, 77, 0)], 1, quality="zero")[0][3] == 0


def test_write_xyt_is_four_integers_per_line():
    assert iso_xyt.write_xyt([(1, 2, 3, 4), (5, 6, 7, 8)]) == b"1 2 3 4\n5 6 7 8\n"


def test_convert_counts_what_it_wrote():
    template = build_iso_template([(100, 50, 0, 80, 1), (30, 40, 128, 9, 0)])
    xyt, n_minutiae = iso_xyt.convert(template, HEIGHT)
    assert n_minutiae == 2
    assert xyt == b"100 324 180 80\n30 334 0 9\n"
