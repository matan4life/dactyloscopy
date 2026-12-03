"""Tests for the candidate lists of `implementation/alignment/prefilter.py` and the
success of `implementation/alignment/transforms.py`. Made-up minutiae only."""
import numpy as np

from implementation.alignment import alignment, prefilter, transforms
from implementation.common import declarations, rigid
from implementation.descriptor import filters
from implementation.extraction import templates
from implementation.studies.e2e3 import e2e3

PUBLISHED = (160.0, 9.0, 48.0)
IMAGE_HEIGHT_PX = 400
FOREGROUND_BLOCKS = 50       # the side of the block grid of the foreground
SEED = 6
PERMUTATION_SEED = 2
TRANSFORM = (0.0, 17.0, -11.0)
N_MINUTIAE = 40
POSITION_LOW_PX = 100
POSITION_HIGH_PX = 300
MATCH_RATIO_THRESHOLD = 0.3
TOLERANCE_PX = 7.5
TOLERANCE_DEG = 18.0
LIMIT_PX = 7.5
NEAR_ZERO_PX = 1e-6


def test_the_alignment_map_skips_minutiae_without_a_type():
    minutiae_a, _, _, _ = _make_minutiae_pair(n_minutiae=5)
    kinds = ["ending", "other", "bifurcation", "other", "ending"]
    images = {"x": _make_image(minutiae_a, kinds)}
    assert prefilter.map_alignment_indices(images, "x",
                                           "iso-extract").tolist() == [0, -1, 1, -1, 2]
    assert prefilter.map_alignment_indices(images, "x", "mindtct").tolist() == [0, 1, 2, 3, 4]


def test_a_skipped_candidate_keeps_its_place_in_k():
    indices_a = np.array([0, -1, 1, 2])
    candidate_i, candidate_j, skipped = prefilter.select_candidates(
        ([1, 0, 2, 3], [0, 0, 0, 0]), 2, (indices_a, np.array([0])))
    assert candidate_i.tolist() == [0] and candidate_j.tolist() == [0] and skipped == 1
    candidate_i, _, skipped = prefilter.select_candidates(
        ([1, 0, 2, 3], [0, 0, 0, 0]), None, (indices_a, np.array([0])))
    assert candidate_i.tolist() == [0, 1, 2] and skipped == 1
    assert prefilter.parse_k_values({"K": [1, 20, "all"]}) == [1, 20, None]


def test_the_lists_of_one_ranking_and_the_success():
    minutiae_a, minutiae_b, permutation, transform = _make_minutiae_pair()
    kinds = ["ending"] * len(minutiae_a.directions)
    images = {"a": _make_image(minutiae_a, kinds), "b": _make_image(minutiae_b, kinds)}
    context = {"published": PUBLISHED, "transform": transform}
    ranking = filters.rank_anchor_pairs("published", (minutiae_a, minutiae_b), context)
    alignment_map_a, alignment_map_b = (prefilter.map_alignment_indices(images, "a", "mindtct"),
                                        prefilter.map_alignment_indices(images, "b", "mindtct"))
    lists = prefilter.build_candidate_lists(
        ranking, prefilter.E4Lists([1, 5, None], MATCH_RATIO_THRESHOLD),
        (alignment_map_a, alignment_map_b))
    assert [entry[0] for entry in lists] == ["1", "5", "all", "threshold"]
    assert [len(entry[1]) for entry in lists[:3]] == [1, 5, len(ranking["anchor_a"])]
    out = prefilter.search(
        alignment.Problem(minutiae_a, minutiae_b, TOLERANCE_PX, TOLERANCE_DEG),
        (lists[0][1], lists[0][2]))
    _assert_the_success(transforms.ImagePair(images, "a", "b"), out["T"], transform)


def _assert_the_success(image_pair, kept_transform, transform):
    """The kept transform succeeds against the true one; no transform and a
    far one fail."""
    has_succeeded, apart_px = transforms.check_success(image_pair, (kept_transform, transform),
                                                       LIMIT_PX)
    assert has_succeeded and apart_px < NEAR_ZERO_PX
    assert transforms.check_success(image_pair, (None, transform), LIMIT_PX) == (False, None)
    assert transforms.check_success(image_pair, ((0.0, 40.0, 0.0), transform),
                                    LIMIT_PX)[0] is False


def test_the_gate_tolerances_must_be_those_of_the_declaration():
    declaration, _ = declarations.read_without_approval(".", e2e3.DECLARATION)
    declared = declaration["e4"]["tolerance_DB1_B"]
    record = {"result": {"tolerance": {
        extractor: {"position_px": declared[extractor][0], "direction_deg": declared[extractor][1]}
        for extractor in ("mindtct", "iso-extract")}}}
    assert (prefilter.check_gate_tolerances(declaration, record, "tolerance_DB1_B")["mindtct"]
            == tuple(declared["mindtct"]))
    record["result"]["tolerance"]["mindtct"]["position_px"] = 8.0
    try:
        prefilter.check_gate_tolerances(declaration, record, "tolerance_DB1_B")
    except ValueError:
        pass
    else:
        raise AssertionError("a different tolerance must stop")


def _make_image(minutiae, kinds):
    return {"height": IMAGE_HEIGHT_PX,
            "fg": np.ones((FOREGROUND_BLOCKS, FOREGROUND_BLOCKS), bool),
            "mindtct": {"all": minutiae, "align": minutiae, "kind": kinds},
            "iso-extract": {"all": minutiae, "align": rigid.select(minutiae, np.array(
                [kind in templates.TYPED for kind in kinds])), "kind": kinds}}


def _make_minutiae_pair(seed=SEED, n_minutiae=N_MINUTIAE):
    """Made-up minutiae of a, and b: a under `TRANSFORM`, in a shuffled order."""
    random_generator = np.random.default_rng(seed)
    minutiae_a = rigid.Minutiae(
        np.round(random_generator.uniform(POSITION_LOW_PX, POSITION_HIGH_PX, (n_minutiae, 2))),
        np.round(random_generator.uniform(0, 360, n_minutiae)))
    permutation = np.random.default_rng(PERMUTATION_SEED).permutation(n_minutiae)
    minutiae_b = rigid.Minutiae(rigid.apply_transform(
        TRANSFORM, minutiae_a.positions)[permutation], minutiae_a.directions[permutation])
    return minutiae_a, minutiae_b, permutation, TRANSFORM
