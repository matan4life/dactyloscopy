"""Tests for `finger_map.py`, on made-up poses only."""
import numpy as np
import pytest

from implementation.common import rigid
from implementation.studies.ground_truth import finger_map


def _edges(poses, nodes, rng, wrong=None):
    """Every edge of `nodes`, from the true poses, with matched points."""
    edges = []
    pts = rng.uniform(0, 300, (30, 2))
    for k, a in enumerate(nodes):
        for b in nodes[k + 1:]:
            T = finger_map.transform(poses, a, b)
            if (a, b) == wrong:
                T = rigid.compose((25.0, 40.0, 0.0), T)
            pa = pts + rng.normal(0, 0.5, pts.shape)
            qb = rigid.apply(T, pts) + rng.normal(0, 0.5, pts.shape)
            edges.append({"a": a, "b": b, "T": T, "weight": 30, "pa": pa, "qb": qb})
    return edges


def test_the_poses_are_recovered_and_a_wrong_edge_stands_out():
    rng = np.random.default_rng(7)
    nodes = ["f_%d" % k for k in range(1, 9)]
    truth = {n: (float(rng.uniform(-170, 170)), *rng.uniform(-60, 60, 2))
             for n in nodes}
    edges = _edges(truth, nodes, rng)
    poses, comps = finger_map.fit(nodes, edges, 5.0)
    assert len(comps) == 1
    probe = np.array([[150.0, 150.0], [0.0, 0.0], [300.0, 300.0]])
    for e in edges:
        got = finger_map.transform(poses, e["a"], e["b"])
        want = finger_map.transform(truth, e["a"], e["b"])
        assert rigid.displacement(got, want, probe).max() < 1.0

    edges = _edges(truth, nodes, rng, wrong=("f_2", "f_5"))
    points = [rng.uniform(0, 300, (20, 2)) for _ in edges]
    loo = finger_map.leave_one_out(nodes, edges, 5.0, points)
    k = [i for i, e in enumerate(edges) if (e["a"], e["b"]) == ("f_2", "f_5")][0]
    assert loo[k] > 50
    assert max(v for i, v in enumerate(loo) if i != k) < 2.0


def test_components_and_a_bridge():
    nodes = ["a", "b", "c", "d"]
    edges = [{"a": "a", "b": "b", "T": (10.0, 1.0, 2.0), "weight": 5,
              "pa": np.zeros((3, 2)) + [[0, 0], [10, 0], [0, 10]],
              "qb": rigid.apply((10.0, 1.0, 2.0), [[0, 0], [10, 0], [0, 10]])}]
    assert finger_map.components(nodes, edges) == [["a", "b"], ["c"], ["d"]]
    poses, comps = finger_map.fit(nodes, edges, 5.0)
    assert comps == [{"fixed": "a", "nodes": ["a", "b"]}]
    assert finger_map.transform(poses, "a", "b") == pytest.approx((10.0, 1.0, 2.0))
    assert finger_map.leave_one_out(nodes, edges, 5.0, [np.zeros((1, 2))]) == [None]
