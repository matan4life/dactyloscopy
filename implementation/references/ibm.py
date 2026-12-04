"""The centroid order of [IBM] and the radial order of
`docs/references-ibm-m3gl.md`: every anchor pair of two impressions in the
order of the distances of its minutiae from the centres of mass.

Two backends: "rust" runs `implementation/references/kernel/src/ibm.rs`,
built by `make rust-references` into `build/libreferences.so`; "numpy" is the
reference. `make reference-backends` checks that both give the same results,
bit for bit.

The features of one impression are its centre, the distance r of each
minutia from the centre and the rank rho of each minutia by r. An order
ranks the pairs from the features of a and of b.
"""
import ctypes

import numpy as np

from implementation.references import references

ORDERS = ("ibm", "radial")
_library = None
_pointer = ctypes.c_void_p
_size = ctypes.c_size_t


# ------------------------------------------------------------ the two backends
def compute_features(minutiae, backend="rust"):
    """The features of one impression: `centre` (2), `distances_px` (n) and
    `ranks` (n), 1 for the minutia nearest to the centre."""
    references.check_backend(backend)
    if not len(minutiae.directions):
        return {"centre": np.zeros(2), "distances_px": np.zeros(0),
                "ranks": np.zeros(0, np.int64)}
    if backend == "numpy":
        return compute_features_numpy(minutiae)
    return _compute_features_rust(minutiae)


def rank_features(order, features_pair, backend="rust"):
    """Every anchor pair (k, l) in the IBM order or in the radial order, from
    the features (a, b) of `compute_features`: `anchor_a`, `anchor_b` and
    `key`, the rank sum or the difference of the distances in px."""
    references.check_backend(backend)
    _check_order(order)
    if not len(features_pair[0]["ranks"]) or not len(features_pair[1]["ranks"]):
        return {"anchor_a": np.zeros(0, np.int64), "anchor_b": np.zeros(0, np.int64),
                "key": np.zeros(0)}
    if backend == "numpy":
        return rank_features_numpy(order, features_pair)
    return _rank_features_rust(order, features_pair)


def rank_by_order(order, minutiae_pair, backend="rust"):
    """`rank_features` from the full lists (a, b), the whole filter."""
    references.check_backend(backend)
    _check_order(order)
    if backend == "numpy" or not all(len(minutiae.directions) for minutiae in minutiae_pair):
        return rank_features(order, [compute_features(minutiae, backend)
                                     for minutiae in minutiae_pair], backend)
    return _rank_by_order_rust(order, minutiae_pair)


def _check_order(order):
    if order not in ORDERS:
        raise ValueError("order must be one of %s, not %r" % (ORDERS, order))


# ------------------------------------------------------------ numpy
def compute_features_numpy(minutiae):
    """The numpy reference of `compute_features`."""
    positions = np.asarray(minutiae.positions, np.float64).reshape(-1, 2)
    centre = np.array([_sum_in_order(positions[:, axis]) / len(positions)
                       for axis in range(2)])
    difference_x, difference_y = positions[:, 0] - centre[0], positions[:, 1] - centre[1]
    distances_px = np.sqrt(difference_x * difference_x + difference_y * difference_y)
    ranks = np.empty(len(positions), np.int64)
    ranks[np.argsort(distances_px, kind="stable")] = np.arange(1, len(positions) + 1)
    return {"centre": centre, "distances_px": distances_px, "ranks": ranks}


def _sum_in_order(values):
    """The plain sum, from 0, in index order."""
    total = 0.0
    for value in values.tolist():
        total += value
    return total


def rank_features_numpy(order, features_pair):
    """The numpy reference of `rank_features`."""
    features_a, features_b = features_pair
    n_minutiae_a, n_minutiae_b = len(features_a["ranks"]), len(features_b["ranks"])
    anchor_a = np.repeat(np.arange(n_minutiae_a), n_minutiae_b)
    anchor_b = np.tile(np.arange(n_minutiae_b), n_minutiae_a)
    if order == "ibm":
        ranks_a, ranks_b = features_a["ranks"][anchor_a], features_b["ranks"][anchor_b]
        key = ranks_a + ranks_b
        permutation = np.lexsort((anchor_b, anchor_a, np.maximum(ranks_a, ranks_b), key))
    else:
        key = np.abs(features_a["distances_px"][anchor_a] - features_b["distances_px"][anchor_b])
        permutation = np.argsort(key, kind="stable")
    return {"anchor_a": anchor_a[permutation].astype(np.int64),
            "anchor_b": anchor_b[permutation].astype(np.int64),
            "key": key[permutation].astype(np.float64)}


# ------------------------------------------------------------ the kernel
def _compute_features_rust(minutiae):
    positions, _ = references.make_contiguous_arrays(minutiae)
    n_minutiae = len(positions)
    features = {"centre": np.empty(2), "distances_px": np.empty(n_minutiae),
                "ranks": np.empty(n_minutiae, np.int64)}
    return_code = _load_library().ref_ibm_features(
        n_minutiae, positions.ctypes.data,
        *(features[key].ctypes.data for key in ("centre", "distances_px", "ranks")))
    references.check_return_code(return_code, "ref_ibm_features")
    return features


def _rank_features_rust(order, features_pair):
    key_name = "ranks" if order == "ibm" else "distances_px"
    dtype = np.int64 if order == "ibm" else np.float64
    values_a, values_b = (np.ascontiguousarray(features[key_name], dtype)
                          for features in features_pair)
    ranking = _allocate_ranking(len(values_a) * len(values_b))
    function = (_load_library().ref_ibm_order if order == "ibm"
                else _load_library().ref_radial_order)
    references.check_return_code(function(
        len(values_a), len(values_b), values_a.ctypes.data, values_b.ctypes.data,
        *(ranking[key].ctypes.data for key in ("anchor_a", "anchor_b", "key"))), order)
    return ranking


def _rank_by_order_rust(order, minutiae_pair):
    (positions_a, _), (positions_b, _) = (references.make_contiguous_arrays(minutiae)
                                          for minutiae in minutiae_pair)
    ranking = _allocate_ranking(len(positions_a) * len(positions_b))
    references.check_return_code(_load_library().ref_ibm_rank(
        len(positions_a), len(positions_b), positions_a.ctypes.data, positions_b.ctypes.data,
        ORDERS.index(order), *(ranking[key].ctypes.data
                               for key in ("anchor_a", "anchor_b", "key"))), "ref_ibm_rank")
    return ranking


def _allocate_ranking(n_pairs):
    return {"anchor_a": np.empty(n_pairs, np.int64), "anchor_b": np.empty(n_pairs, np.int64),
            "key": np.empty(n_pairs)}


def _load_library():
    """The kernel library with the IBM functions declared, loaded once."""
    global _library
    if _library is None:
        _library = _declare_functions(references.load_library())
    return _library


def _declare_functions(library):
    library.ref_ibm_features.argtypes = [_size] + [_pointer] * 4
    library.ref_ibm_features.restype = ctypes.c_int
    for function in (library.ref_ibm_order, library.ref_radial_order):
        function.argtypes = [_size] * 2 + [_pointer] * 5
        function.restype = ctypes.c_int
    library.ref_ibm_rank.argtypes = [_size] * 2 + [_pointer] * 2 + [ctypes.c_int] + [_pointer] * 3
    library.ref_ibm_rank.restype = ctypes.c_int
    return library
