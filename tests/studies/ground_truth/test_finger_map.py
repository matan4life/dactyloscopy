"""Tests for `finger_map.py`, on made-up poses only."""
import itertools

import numpy as np
import pytest

from implementation.common import rigid
from implementation.studies.ground_truth import finger_map

SEED = 7
FIELD_PX = 300               # the matched points lie in [0, FIELD_PX) on both axes
N_POINTS = 30                # matched points per edge
N_PROBE_POINTS = 20
NOISE_PX = 0.5               # the sigma of the noise on a matched point
POSE_ROTATION_DEG = 170      # a true pose turns by at most this
POSE_SHIFT_PX = 60           # and moves by at most this on each axis
WRONG_ROTATION_DEG = 25.0    # the error of the wrong edge
WRONG_SHIFT_PX = 40.0
SCALE_PX = 5.0
RECOVERED_MAX_PX = 1.0
WRONG_EDGE_MIN_PX = 50
RIGHT_EDGE_MAX_PX = 2.0
N_NODES = 8
WRONG_PAIR = ("f_2", "f_5")


def test_the_poses_are_recovered_and_a_wrong_edge_stands_out():
    random_generator = np.random.default_rng(SEED)
    true_poses = _draw_poses(random_generator)
    edges = _build_edges(true_poses, random_generator)
    poses, fitted_components = finger_map.fit(list(true_poses), edges, SCALE_PX)
    assert len(fitted_components) == 1
    _assert_recovered(poses, true_poses, edges)

    edges = _build_edges(true_poses, random_generator, wrong=WRONG_PAIR)
    for edge in edges:
        edge["points"] = random_generator.uniform(0, FIELD_PX, (N_PROBE_POINTS, 2))
    leave_one_out_px = finger_map.leave_one_out(list(true_poses), edges, SCALE_PX)
    wrong_index = [index for index, edge in enumerate(edges)
                   if (edge["a"], edge["b"]) == WRONG_PAIR][0]
    assert leave_one_out_px[wrong_index] > WRONG_EDGE_MIN_PX
    assert max(value_px for index, value_px in enumerate(leave_one_out_px)
               if index != wrong_index) < RIGHT_EDGE_MAX_PX


def _draw_poses(random_generator):
    """The true pose of each node f_1 to f_8."""
    return {"f_%d" % number: (float(random_generator.uniform(-POSE_ROTATION_DEG,
                                                             POSE_ROTATION_DEG)),
                              *random_generator.uniform(-POSE_SHIFT_PX, POSE_SHIFT_PX, 2))
            for number in range(1, N_NODES + 1)}


def _build_edges(poses, random_generator, wrong=None):
    """Every edge of the nodes of `poses`, from the true poses, with matched
    points; the edge `wrong` gets a wrong transform."""
    edges = []
    points = random_generator.uniform(0, FIELD_PX, (N_POINTS, 2))
    for name_a, name_b in itertools.combinations(poses, 2):
        transform = finger_map.compute_transform(poses, name_a, name_b)
        if (name_a, name_b) == wrong:
            transform = rigid.compose_transforms((WRONG_ROTATION_DEG, WRONG_SHIFT_PX, 0.0),
                                                 transform)
        matched_points_a = points + random_generator.normal(0, NOISE_PX, points.shape)
        matched_points_b = (rigid.apply_transform(transform, points)
                            + random_generator.normal(0, NOISE_PX, points.shape))
        edges.append({"a": name_a, "b": name_b, "T": transform, "weight": N_POINTS,
                      "pa": matched_points_a, "qb": matched_points_b})
    return edges


def _assert_recovered(poses, true_poses, edges):
    """The transform of every edge from the fitted poses is that of the true poses."""
    probe_points = np.array([[150.0, 150.0], [0.0, 0.0], [300.0, 300.0]])
    for edge in edges:
        fitted = finger_map.compute_transform(poses, edge["a"], edge["b"])
        expected = finger_map.compute_transform(true_poses, edge["a"], edge["b"])
        assert rigid.measure_displacement(fitted, expected, probe_points).max() < RECOVERED_MAX_PX


def test_components_and_a_bridge():
    nodes = ["a", "b", "c", "d"]
    edges = [{"a": "a", "b": "b", "T": (10.0, 1.0, 2.0), "weight": 5,
              "pa": np.zeros((3, 2)) + [[0, 0], [10, 0], [0, 10]],
              "qb": rigid.apply_transform((10.0, 1.0, 2.0), [[0, 0], [10, 0], [0, 10]])}]
    assert finger_map.find_components(nodes, edges) == [["a", "b"], ["c"], ["d"]]
    poses, fitted_components = finger_map.fit(nodes, edges, SCALE_PX)
    assert fitted_components == [{"fixed": "a", "nodes": ["a", "b"]}]
    assert finger_map.compute_transform(poses, "a", "b") == pytest.approx((10.0, 1.0, 2.0))
    edges[0]["points"] = np.zeros((1, 2))
    assert finger_map.leave_one_out(nodes, edges, SCALE_PX) == [None]
