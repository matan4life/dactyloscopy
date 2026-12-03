"""Steps 5 and 6 of E0: the poses of the impressions of one finger, and the
accuracy of that map.

A pose g_k maps the finger frame into impression k: x_k = R(psi_k) x + s_k.
An edge (a, b) with transform T says x_b = T(x_a). The map gives
T_ab = g_b g_a^-1, so phi_ab = psi_b - psi_a and t_ab = s_b - R(phi_ab) s_a.

The fit, for each connected component of the edges:
1. fix the pose of the node with the most edges (a tie takes the node that
   comes first in `nodes`);
2. build a spanning tree on the edges with the largest weight, and unwrap
   each edge rotation to within 180 degrees of the tree;
3. solve the rotations by linear least squares, then the translations, with
   the rotations fixed;
4. refine all poses together by iteratively reweighted Gauss-Newton with a
   Huber loss of scale `scale_px` on the position residuals of the matched
   point pairs of every edge.
"""
from typing import NamedTuple

import numpy as np

from implementation.common import rigid

ITERATIONS = 100
POSE_PARAMETERS = 3        # rotation_rad, tx_px, ty_px of a free node
STEP_TOLERANCE = 1e-10     # the refinement stops when no step is larger
NORM_FLOOR = 1e-300        # keeps the Huber weight finite at a zero residual


class _Component(NamedTuple):
    """One connected component to fit: its nodes and edges, its fixed node,
    the other nodes, and the index of each of these among them."""
    nodes: list
    edges: list
    fixed: str
    free_nodes: list
    index_of: dict


class _EdgeTerms(NamedTuple):
    """The terms of the residuals of one edge under the current poses."""
    relative_a: np.ndarray          # the points of a less the translation of a
    rotation: np.ndarray            # R(psi_b - psi_a)
    rotation_derivative: np.ndarray


def fit(nodes, edges, scale_px):
    """Poses for every node that an edge reaches, and the fixed node and
    member nodes of each component. `edges`: dicts with a, b, T, weight,
    and pa, qb, the matched points of a and b."""
    poses, fitted_components = {}, []
    for component in find_components(nodes, edges):
        if len(component) < 2:
            continue
        component_edges = [edge for edge in edges if edge["a"] in component]
        component_poses, fixed = _fit_poses(component, component_edges, scale_px)
        poses.update(component_poses)
        fitted_components.append({"fixed": fixed, "nodes": component})
    return poses, fitted_components


def find_components(nodes, edges):
    """The connected components of `edges` over `nodes`, each in node order."""
    parent = {node: node for node in nodes}

    def find_root(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for edge in edges:
        root_a, root_b = find_root(edge["a"]), find_root(edge["b"])
        if root_a != root_b:
            parent[root_b] = root_a
    groups = {}
    for node in nodes:
        groups.setdefault(find_root(node), []).append(node)
    return list(groups.values())


def _fit_poses(nodes, edges, scale_px):
    """The poses of the nodes of one component, and its fixed node."""
    fixed = _choose_fixed_node(nodes, edges)
    free_nodes = [node for node in nodes if node != fixed]
    component = _Component(nodes, edges, fixed, free_nodes,
                           {node: index for index, node in enumerate(free_nodes)})
    tree_rotations_deg = _compute_tree_rotations(nodes, edges, fixed)
    rotations_deg = _solve_rotations(component, tree_rotations_deg)
    translations_px = _solve_translations(component, rotations_deg)
    parameters = _pack_parameters(component, rotations_deg, translations_px)
    _refine_poses(component, parameters, scale_px)
    return _unpack_poses(component, parameters), fixed


def _choose_fixed_node(component, edges):
    """The node with the most edges; a tie takes the first."""
    degree = {node: 0 for node in component}
    for edge in edges:
        if edge["a"] in degree:
            degree[edge["a"]] += 1
            degree[edge["b"]] += 1
    return max(component, key=lambda node: (degree[node], -component.index(node)))


def _compute_tree_rotations(component, edges, fixed):
    """Node rotations, in degrees, along a maximum-weight spanning tree."""
    neighbours = _build_spanning_tree(component, edges)
    rotations_deg, queue = {fixed: 0.0}, [fixed]
    while queue:
        node = queue.pop(0)
        queue += _visit_neighbours(neighbours[node], node, rotations_deg)
    return rotations_deg


def _visit_neighbours(node_neighbours, node, rotations_deg):
    """Give each neighbour of `node` not yet reached its rotation along the
    tree. Returns those neighbours, in order."""
    reached = []
    for neighbour, rotation_deg in node_neighbours:
        if neighbour not in rotations_deg:
            rotations_deg[neighbour] = rotations_deg[node] + rotation_deg
            reached.append(neighbour)
    return reached


def _build_spanning_tree(component, edges):
    """The neighbours of each node on a maximum-weight spanning tree, with
    the rotation of the edge to each; a tie takes the first edge."""
    order = sorted(range(len(edges)),
                   key=lambda edge_index: (-edges[edge_index]["weight"], edge_index))
    parent = {node: node for node in component}

    def find_root(node):
        while parent[node] != node:
            node = parent[node]
        return node

    neighbours = {node: [] for node in component}
    for edge_index in order:
        name_a, name_b = edges[edge_index]["a"], edges[edge_index]["b"]
        if find_root(name_a) != find_root(name_b):
            parent[find_root(name_b)] = find_root(name_a)
            rotation_deg = edges[edge_index]["T"][0]
            neighbours[name_a].append((name_b, rotation_deg))
            neighbours[name_b].append((name_a, -rotation_deg))
    return neighbours


def _solve_rotations(component, tree_rotations_deg):
    """The rotations of the nodes by linear least squares: psi_b - psi_a =
    the edge rotation, unwrapped to within 180 degrees of the tree."""
    rows, right_hand_side = [], []
    for edge in component.edges:
        equation, rotation_deg = _build_rotation_equation(component, edge, tree_rotations_deg)
        rows.append(equation)
        right_hand_side.append(rotation_deg)
    rotations_deg = {component.fixed: 0.0}
    if component.free_nodes:
        solution = np.linalg.lstsq(np.array(rows), np.array(right_hand_side), rcond=None)[0]
        rotations_deg.update({node: float(solution[component.index_of[node]])
                              for node in component.free_nodes})
    return rotations_deg


def _build_rotation_equation(component, edge, tree_rotations_deg):
    """The row and the right-hand side of the rotation equation of one edge."""
    name_a, name_b = edge["a"], edge["b"]
    rotation_deg = edge["T"][0]
    rotation_deg += 360.0 * np.round(
        (tree_rotations_deg[name_b] - tree_rotations_deg[name_a] - rotation_deg) / 360.0)
    equation = np.zeros(len(component.free_nodes))
    if name_b in component.index_of:
        equation[component.index_of[name_b]] += 1
    if name_a in component.index_of:
        equation[component.index_of[name_a]] -= 1
    return equation, rotation_deg


def _solve_translations(component, rotations_deg):
    """The translations of the nodes by linear least squares, with the
    rotations fixed: s_b - R(d) s_a = T(c_a) - R(d) c_a, d = psi_b - psi_a."""
    rows, right_hand_side = [], []
    for edge in component.edges:
        block, target = _build_translation_equation(component, edge, rotations_deg)
        rows.append(block)
        right_hand_side.append(target)
    translations_px = {component.fixed: np.zeros(2)}
    if component.free_nodes:
        solution = np.linalg.lstsq(np.vstack(rows), np.concatenate(right_hand_side),
                                   rcond=None)[0]
        translations_px.update(
            {node: solution[2 * component.index_of[node]:2 * component.index_of[node] + 2]
             for node in component.free_nodes})
    return translations_px


def _build_translation_equation(component, edge, rotations_deg):
    """The rows and the right-hand side of the translation equation of one
    edge, at the centroid c_a of its points of a."""
    name_a, name_b = edge["a"], edge["b"]
    rotation = rigid.build_rotation_matrix(rotations_deg[name_b] - rotations_deg[name_a])
    centroid = edge["pa"].mean(0) if len(edge["pa"]) else np.zeros(2)
    target = rigid.apply_transform(edge["T"], centroid[None])[0] - rotation @ centroid
    block = np.zeros((2, 2 * len(component.free_nodes)))
    if name_b in component.index_of:
        block[:, 2 * component.index_of[name_b]:2 * component.index_of[name_b] + 2] += np.eye(2)
    if name_a in component.index_of:
        block[:, 2 * component.index_of[name_a]:2 * component.index_of[name_a] + 2] -= rotation
    return block, target


def _pack_parameters(component, rotations_deg, translations_px):
    """The vector of the poses of the free nodes: rotation_rad, tx_px, ty_px each."""
    parameters = np.zeros(POSE_PARAMETERS * len(component.free_nodes))
    for node in component.free_nodes:
        start = POSE_PARAMETERS * component.index_of[node]
        parameters[start:start + POSE_PARAMETERS] = [
            np.radians(rotations_deg[node]), translations_px[node][0], translations_px[node][1]]
    return parameters


def _refine_poses(component, parameters, scale_px):
    """Refine all poses together, in place: iteratively reweighted
    Gauss-Newton with a Huber loss of scale `scale_px`."""
    for _ in range(ITERATIONS if component.free_nodes else 0):
        step = _compute_step(component, parameters, scale_px)
        parameters += step
        if np.abs(step).max() < STEP_TOLERANCE:
            break


def _compute_step(component, parameters, scale_px):
    """One Gauss-Newton step: the weighted normal equations over every edge
    with matched points."""
    normal_matrix = np.zeros((len(parameters), len(parameters)))
    gradient = np.zeros(len(parameters))
    for edge in component.edges:
        if not len(edge["pa"]):
            continue
        jacobian, residuals = _linearise_edge(component, edge, parameters)
        weights = _compute_huber_weights(residuals, scale_px)
        normal_matrix += np.einsum("p,pci,pcj->ij", weights, jacobian, jacobian)
        gradient += np.einsum("p,pci,pc->i", weights, jacobian, residuals)
    return np.linalg.lstsq(normal_matrix, -gradient, rcond=None)[0]


def _linearise_edge(component, edge, parameters):
    """The Jacobian of the residuals of the matched points of one edge, and
    the residuals."""
    terms, residuals = _compute_residuals(component, edge, parameters)
    relative_derivative = terms.relative_a @ terms.rotation_derivative.T
    jacobian = np.zeros((len(terms.relative_a), 2, len(parameters)))
    if edge["b"] in component.index_of:
        offset = POSE_PARAMETERS * component.index_of[edge["b"]]
        jacobian[:, :, offset] += relative_derivative
        jacobian[:, :, offset + 1:offset + POSE_PARAMETERS] += np.eye(2)
    if edge["a"] in component.index_of:
        offset = POSE_PARAMETERS * component.index_of[edge["a"]]
        jacobian[:, :, offset] -= relative_derivative
        jacobian[:, :, offset + 1:offset + POSE_PARAMETERS] -= terms.rotation
    return jacobian, residuals


def _compute_residuals(component, edge, parameters):
    """The terms of one edge under the poses `parameters`, and the residuals
    of its points of b: T_ab(pa) - qb."""
    rotation_a_rad, translation_a = _unpack(component, parameters, edge["a"])
    rotation_b_rad, translation_b = _unpack(component, parameters, edge["b"])
    turn_rad = rotation_b_rad - rotation_a_rad
    cosine, sine = np.cos(turn_rad), np.sin(turn_rad)
    rotation = np.array([[cosine, -sine], [sine, cosine]])
    rotation_derivative = np.array([[-sine, -cosine], [cosine, -sine]])
    relative_a = edge["pa"] - translation_a
    residuals = relative_a @ rotation.T + translation_b - edge["qb"]
    return _EdgeTerms(relative_a, rotation, rotation_derivative), residuals


def _compute_huber_weights(residuals, scale_px):
    """The Huber weight of each residual: 1 inside `scale_px`, scale over the
    norm outside."""
    residual_norms = np.hypot(residuals[:, 0], residuals[:, 1])
    return np.where(residual_norms <= scale_px, 1.0,
                    scale_px / np.maximum(residual_norms, NORM_FLOOR))


def _unpack(component, vector, node):
    """The rotation in radians and the translation of a node in `vector`;
    the fixed node has none."""
    if node == component.fixed:
        return 0.0, np.zeros(2)
    offset = POSE_PARAMETERS * component.index_of[node]
    return vector[offset], vector[offset + 1:offset + POSE_PARAMETERS]


def _unpack_poses(component, parameters):
    """The pose of each node: (rotation_deg, tx_px, ty_px)."""
    poses = {}
    for node in component.nodes:
        rotation_rad, translation = _unpack(component, parameters, node)
        poses[node] = (float(rigid.wrap_angle(np.degrees(rotation_rad))), float(translation[0]),
                       float(translation[1]))
    return poses


def compute_transform(poses, name_a, name_b):
    """T_ab = g_b g_a^-1."""
    pose_a, pose_b = poses[name_a], poses[name_b]
    rotation_deg = pose_b[0] - pose_a[0]
    translation = (np.array(pose_b[1:])
                   - rigid.build_rotation_matrix(rotation_deg) @ np.array(pose_a[1:]))
    return (float(rigid.wrap_angle(rotation_deg)), float(translation[0]), float(translation[1]))


def is_in_same_component(fitted_components, name_a, name_b):
    """Are both images on the map, in one component?"""
    return any(name_a in component["nodes"] and name_b in component["nodes"]
               for component in fitted_components)


def leave_one_out(nodes, edges, scale_px):
    """For each edge: refit without it, then the median displacement on the
    points `edge["points"]` between its transform and the refitted map. None
    when the edge is the only path between its nodes or has no points."""
    values_px = []
    for edge_index, edge in enumerate(edges):
        rest = edges[:edge_index] + edges[edge_index + 1:]
        poses, fitted_components = fit(nodes, rest, scale_px)
        if not is_in_same_component(fitted_components, edge["a"],
                                    edge["b"]) or not len(edge["points"]):
            values_px.append(None)
            continue
        map_transform = compute_transform(poses, edge["a"], edge["b"])
        values_px.append(float(
            np.median(rigid.measure_displacement(edge["T"], map_transform, edge["points"]))))
    return values_px
