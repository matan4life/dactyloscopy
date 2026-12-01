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
   Huber loss of scale `scale` on the position residuals of the matched
   point pairs of every edge.
"""
import numpy as np

from implementation.library import rigid

ITERATIONS = 100


def components(nodes, edges):
    """The connected components of `edges` over `nodes`, each in node order."""
    parent = {n: n for n in nodes}

    def root(n):
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    for e in edges:
        ra, rb = root(e["a"]), root(e["b"])
        if ra != rb:
            parent[rb] = ra
    groups = {}
    for n in nodes:
        groups.setdefault(root(n), []).append(n)
    return list(groups.values())


def _fixed(comp, edges):
    degree = {n: 0 for n in comp}
    for e in edges:
        if e["a"] in degree:
            degree[e["a"]] += 1
            degree[e["b"]] += 1
    return max(comp, key=lambda n: (degree[n], -comp.index(n)))


def _tree_rotations(comp, edges, fixed):
    """Node rotations, in degrees, along a maximum-weight spanning tree."""
    order = sorted(range(len(edges)), key=lambda k: (-edges[k]["weight"], k))
    parent = {n: n for n in comp}

    def root(n):
        while parent[n] != n:
            n = parent[n]
        return n

    adj = {n: [] for n in comp}
    for k in order:
        a, b = edges[k]["a"], edges[k]["b"]
        if root(a) != root(b):
            parent[root(b)] = root(a)
            phi = edges[k]["T"][0]
            adj[a].append((b, phi))
            adj[b].append((a, -phi))
    psi, todo = {fixed: 0.0}, [fixed]
    while todo:
        n = todo.pop(0)
        for m, phi in adj[n]:
            if m not in psi:
                psi[m] = psi[n] + phi
                todo.append(m)
    return psi


def _pose_fit(comp, edges, scale):
    fixed = _fixed(comp, edges)
    free = [n for n in comp if n != fixed]
    col = {n: k for k, n in enumerate(free)}
    psi0 = _tree_rotations(comp, edges, fixed)

    # rotations: psi_b - psi_a = unwrapped phi_ab
    rows, rhs = [], []
    for e in edges:
        a, b = e["a"], e["b"]
        phi = e["T"][0]
        phi += 360.0 * np.round((psi0[b] - psi0[a] - phi) / 360.0)
        row = np.zeros(len(free))
        if b in col:
            row[col[b]] += 1
        if a in col:
            row[col[a]] -= 1
        rows.append(row)
        rhs.append(phi)
    psi = {fixed: 0.0}
    if free:
        sol = np.linalg.lstsq(np.array(rows), np.array(rhs), rcond=None)[0]
        psi.update({n: float(sol[col[n]]) for n in free})

    # translations: s_b - R(d) s_a = T(c_a) - R(d) c_a, with d = psi_b - psi_a
    rows, rhs = [], []
    for e in edges:
        a, b = e["a"], e["b"]
        R = rigid.rot(psi[b] - psi[a])
        c = e["pa"].mean(0) if len(e["pa"]) else np.zeros(2)
        target = rigid.apply(e["T"], c[None])[0] - R @ c
        block = np.zeros((2, 2 * len(free)))
        if b in col:
            block[:, 2 * col[b]:2 * col[b] + 2] += np.eye(2)
        if a in col:
            block[:, 2 * col[a]:2 * col[a] + 2] -= R
        rows.append(block)
        rhs.append(target)
    s = {fixed: np.zeros(2)}
    if free:
        sol = np.linalg.lstsq(np.vstack(rows), np.concatenate(rhs), rcond=None)[0]
        s.update({n: sol[2 * col[n]:2 * col[n] + 2] for n in free})

    # joint refinement
    x = np.zeros(3 * len(free))
    for n in free:
        x[3 * col[n]:3 * col[n] + 3] = [np.radians(psi[n]), s[n][0], s[n][1]]

    def unpack(v, n):
        if n == fixed:
            return 0.0, np.zeros(2)
        k = 3 * col[n]
        return v[k], v[k + 1:k + 3]

    for _ in range(ITERATIONS if free else 0):
        JtJ = np.zeros((len(x), len(x)))
        Jtr = np.zeros(len(x))
        for e in edges:
            if not len(e["pa"]):
                continue
            a, b = e["a"], e["b"]
            pa_, sa = unpack(x, a)
            pb_, sb = unpack(x, b)
            d = pb_ - pa_
            c, sn = np.cos(d), np.sin(d)
            R = np.array([[c, -sn], [sn, c]])
            dR = np.array([[-sn, -c], [c, -sn]])
            u = e["pa"] - sa
            r = u @ R.T + sb - e["qb"]
            norm = np.hypot(r[:, 0], r[:, 1])
            w = np.where(norm <= scale, 1.0, scale / np.maximum(norm, 1e-300))
            du = u @ dR.T
            J = np.zeros((len(u), 2, len(x)))
            if b in col:
                k = 3 * col[b]
                J[:, :, k] += du
                J[:, :, k + 1:k + 3] += np.eye(2)
            if a in col:
                k = 3 * col[a]
                J[:, :, k] -= du
                J[:, :, k + 1:k + 3] -= R
            JtJ += np.einsum("p,pci,pcj->ij", w, J, J)
            Jtr += np.einsum("p,pci,pc->i", w, J, r)
        step = np.linalg.lstsq(JtJ, -Jtr, rcond=None)[0]
        x += step
        if np.abs(step).max() < 1e-10:
            break
    poses = {}
    for n in comp:
        p, t = unpack(x, n)
        poses[n] = (float(rigid.wrap(np.degrees(p))), float(t[0]), float(t[1]))
    return poses, fixed


def fit(nodes, edges, scale):
    """Poses for every node that an edge reaches, and the fixed node and
    member nodes of each component. `edges`: dicts with a, b, T, weight,
    and pa, qb, the matched points of a and b."""
    poses, comps = {}, []
    for comp in components(nodes, edges):
        if len(comp) < 2:
            continue
        sub = [e for e in edges if e["a"] in comp]
        got, fixed = _pose_fit(comp, sub, scale)
        poses.update(got)
        comps.append({"fixed": fixed, "nodes": comp})
    return poses, comps


def transform(poses, a, b):
    """T_ab = g_b g_a^-1."""
    pa, pb = poses[a], poses[b]
    d = pb[0] - pa[0]
    t = np.array(pb[1:]) - rigid.rot(d) @ np.array(pa[1:])
    return (float(rigid.wrap(d)), float(t[0]), float(t[1]))


def same_component(comps, a, b):
    return any(a in c["nodes"] and b in c["nodes"] for c in comps)


def leave_one_out(nodes, edges, scale, points):
    """For each edge k: refit without it, then the median displacement on
    `points[k]` between its transform and the refitted map. None when the
    edge is the only path between its nodes or has no points."""
    out = []
    for k, e in enumerate(edges):
        rest = edges[:k] + edges[k + 1:]
        poses, comps = fit(nodes, rest, scale)
        if not same_component(comps, e["a"], e["b"]) or not len(points[k]):
            out.append(None)
            continue
        T = transform(poses, e["a"], e["b"])
        out.append(float(np.median(rigid.displacement(e["T"], T, points[k]))))
    return out
