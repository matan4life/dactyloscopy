"""An ISO/IEC 19794-2:2005 template, as `iso-extract` writes it, turned into
the `.xyt` file `bozorth3` reads, as `mindtct` writes it.

This is the instrument of `quality/INV-018`, and it is the canonical minutia
record in its smallest form: one set of minutiae, read from one tool's file
and written into another's, with every difference between the two
conventions applied as an explicit, named parameter rather than assumed.

The three differences, each a measured fact of this repository:

  frame     `mindtct`'s `.xyt` has its origin at the bottom left and its y
            runs 1..H, `y_xyt = H - y_image` (`INV-011` F-1, from the
            source); `iso-extract`'s template is in the image's own frame,
            origin top left (`INV-011` F-2, F-3, F-5).
  angle     `mindtct`'s `.xyt` angle is degrees, 0 east, counterclockwise,
            pointing away from the ridge, and reports a known orientation
            turned by half a circle (`INV-012` F-2: circular mean 178.624
            degrees over 648 points); `iso-extract`'s theta byte, in units
            of 360/256 degrees, reports it unturned (`INV-012` F-3: 0.117
            degrees). `INV-014` measured the same half turn on the corpus,
            3.20 and 3.52 degrees from exact on the two DB1 subsets. The
            turn is the parameter `turn_deg`; `D-4`, how the two angles are
            related, is an open question, and this module applies the
            measured relation as a parameter of an investigation, not as a
            decision.
  grid      `mindtct` writes 32 angle values 11.25 degrees apart;
            `iso-extract` 256 values 1.40625 degrees apart (`INV-012` F-7).
            `bozorth3` reads any integer degree (`INV-018` F-1), so the
            default keeps the finer grid rounded to a degree; `quantise` can
            snap it to `mindtct`'s 32 values so that the effect is a number.

The quality byte is carried through as the fourth column, which `bozorth3`
reads and, below its minutia cap, does not use (`INV-018` F-1); `quality`
can zero it so that too is a number.

Imported, never invoked as a command. Nothing here reads an image or runs
a tool: bytes in, bytes out.
"""

TEMPLATE_HEADER_BYTES = 28        # the minutia count is the byte before, at 27
MINUTIA_BYTES = 6
ISO_STEP_DEG = 360.0 / 256.0
MINDTCT_STEP_DEG = 11.25
MINUTIA_COUNT_OFFSET = 27         # the byte of the minutia count
WIDTH_OFFSET = 14                 # the big-endian word of the image width
HEIGHT_OFFSET = 16                # the big-endian word of the image height
BITS_PER_BYTE = 8
COORDINATE_MASK = 0x3FFF          # the low fourteen bits of a word
TYPE_SHIFT_BITS = 14              # the top two bits of the X word are the type
ANGLE_BYTE_OFFSET = 4             # in a minutia
QUALITY_BYTE_OFFSET = 5           # in a minutia
ROUNDING_HALF = 0.5
N_MINDTCT_DIRECTIONS = 32
MINDTCT_DIRECTION_ZERO_DEG = 270  # xytreps.c: the .xyt angle of direction index 0
HALF_TURN_DEG = 180


def _round_half_away_from_zero(value):
    """`lfs.h` line 96: round half away from zero; non-negative here."""
    return int(value + ROUNDING_HALF)


# xytreps.c lines 98-103 over the 32 direction indices, which INV-002 F-8
# lists as 0 11 22 34 ... 337 349 and INV-012 F-7 observed all 32 of
MINDTCT_GRID_DEG = tuple(
    sorted({(MINDTCT_DIRECTION_ZERO_DEG
             - _round_half_away_from_zero(direction_index * MINDTCT_STEP_DEG)) % 360
            for direction_index in range(N_MINDTCT_DIRECTIONS)}))


def convert(template, height, **params):
    """Template bytes in, `.xyt` bytes and the minutia count out."""
    minutiae, _, _ = read_ist(template)
    rows = convert_to_xyt_rows(minutiae, height, **params)
    return write_xyt(rows), len(rows)


def read_ist(template):
    """The minutiae of one template: (x, y, theta_byte, quality, type) each,
    plus the header's image width and height. The layout is `INV-011`
    F-2's, derived from the writer: count at offset 27, six bytes per
    minutia from 28 - a big-endian X word whose top two bits are the type and
    whose low fourteen are x, a Y word masked the same way, one angle byte,
    one quality byte."""
    minutiae = [_read_minutia(template, TEMPLATE_HEADER_BYTES + MINUTIA_BYTES * index)
                for index in range(template[MINUTIA_COUNT_OFFSET])]
    return (minutiae, read_big_endian_word(template, WIDTH_OFFSET),
            read_big_endian_word(template, HEIGHT_OFFSET))


def _read_minutia(template, offset):
    """(x, y, theta_byte, quality, type) of the minutia that starts at `offset`."""
    x_word = read_big_endian_word(template, offset)
    return (x_word & COORDINATE_MASK,
            read_big_endian_word(template, offset + 2) & COORDINATE_MASK,
            template[offset + ANGLE_BYTE_OFFSET],
            template[offset + QUALITY_BYTE_OFFSET], x_word >> TYPE_SHIFT_BITS)


def read_big_endian_word(template, offset):
    """The unsigned 16-bit big-endian word at `offset`."""
    return (template[offset] << BITS_PER_BYTE) | template[offset + 1]


def convert_to_xyt_rows(minutiae, height, turn_deg=HALF_TURN_DEG, quantise=None, quality="keep",
                        sense=1):
    """Rows of (x, y, theta_deg, q) in `mindtct`'s `.xyt` convention.

    turn_deg   the half turn `INV-012` measured, applied to the ISO angle;
               0 applies none, which `INV-018` measures the cost of.
    quantise   None keeps the ISO grid rounded to a degree; "mindtct32"
               snaps to the 32 values `mindtct` writes.
    quality    "keep" carries the ISO quality byte; "zero" writes 0.
    sense      1 keeps the angle's sense; -1 mirrors it, theta -> -theta,
               which is what a frame flip would do to a direction if the
               two tools' angles ran opposite ways. `INV-012` measured
               that they do not; `INV-018` measures what -1 costs."""
    _check_conversion(quantise, quality, sense)
    rows = []
    for x, y, angle_byte, quality_byte, _ in minutiae:
        angle_deg = (sense * angle_byte * ISO_STEP_DEG + turn_deg) % 360.0
        rounded_deg = int(round(angle_deg)) % 360
        if quantise == "mindtct32":
            rounded_deg = snap_to_mindtct_grid(rounded_deg)
        rows.append((x, height - y, rounded_deg, quality_byte if quality == "keep" else 0))
    return rows


def _check_conversion(quantise, quality, sense):
    """Refuse a parameter of `convert_to_xyt_rows` outside its values."""
    if quantise not in (None, "mindtct32"):
        raise ValueError("quantise must be None or 'mindtct32'")
    if quality not in ("keep", "zero"):
        raise ValueError("quality must be 'keep' or 'zero'")
    if sense not in (1, -1):
        raise ValueError("sense must be 1 or -1")


def snap_to_mindtct_grid(angle_deg):
    """The nearest of `mindtct`'s 32 angle values, ties to the lower."""
    return min(MINDTCT_GRID_DEG, key=lambda grid_deg: (
        min(abs(angle_deg - grid_deg), 360 - abs(angle_deg - grid_deg)), grid_deg))


def write_xyt(rows):
    """The bytes of a `.xyt` file: one line per minutia, four integers,
    space-separated, newline-terminated, in the order given."""
    return "".join("%d %d %d %d\n" % row for row in rows).encode("ascii")
