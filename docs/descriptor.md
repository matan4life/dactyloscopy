# Descriptor: definition

This note defines the descriptor that the code computes. Each line names its
source:

- a formula of the manuscript under revision, "The model of fingerprint
  descriptor based on Euclidean minutiae characteristics" (Pohuliaiev,
  Smelyakov), in the numbering of that version;
- a fix, with its reason;
- a convention.

The angle around the centre comes from the author's dissertation. No line
comes from earlier code.

## Names

The code, the records and the declarations use these names. A letter of the
manuscript appears only as a reference to its formula.

| name | meaning | manuscript |
|---|---|---|
| `a`, `b` | the two impressions of a comparison, as in E0 | 1, 2 |
| `centre` | the mean position of all minutiae of an impression | (x̄, ȳ), (12) |
| `centre_override` | a centre given by the caller instead of the mean | — |
| `region` | `square` or `disk` | (18) |
| `square_side_px` | the side of the square | B |
| `disk_radius_px` | the radius of the disk: `square_side_px / sqrt(pi)` | — |
| `region_minutiae` | the minutiae inside the region, in index order | M′ |
| `distances` | the matrix of distances between region minutiae | D, (19), (21) |
| `angle` | `from_x_axis`, `around_centre` or `from_minutia_direction` | A, (20), (21) |
| `anchor_a`, `anchor_b` | an anchor pair: one minutia of `a`, one of `b` | m₁, m₂ |
| `neighbour_a`, `neighbour_b` | a neighbour pair | m′₁, m′₂ |
| `distance_tolerance_px` | the tolerance on a distance difference | σ₁ |
| `angle_tolerance_deg` | the tolerance on an angle difference | σ₂ |
| `distance_difference_px`, `angle_difference_rad` | the differences of a neighbour pair | ΔD, ΔA, (23) |
| `neighbour_score` | the score of a compatible neighbour pair, 0 to 1 | S_m, (23), (24) |
| `matched_neighbours` | the number of neighbour pairs that the matching takes | n, (28) |
| `score_sum` | the sum of `neighbour_score` over those pairs | — |
| `match_ratio` | the share of neighbours matched | R, (28) |
| `match_ratio_threshold` | the threshold on `match_ratio` | R_threshold, (30) |
| `undefined_angles` | the number of ordered pairs of region minutiae with no angle | — |

## Input

The minutiae of one impression: position (x_k, y_k) in pixels and direction
θ_k in degrees, k = 0 … n − 1. They are the full list (`all`) that
`ground_truth.load_images` reads, in the frame of
`implementation/common/rigid.py`. Their indices are the indices of the E0
true pairs. The descriptor converts θ_k to radians as θ_k · (π / 180).

## Definition

| step | definition | source |
|---|---|---|
| 1. centre | `centre` = the mean of (x_k, y_k) over all n minutiae. It comes before the region, because the region is built around it. `centre_override` replaces it. | (12); the override is a convention for E1 and E2 |
| 2. region | `square`: \|x_k − c_x\| ≤ B/2 and \|y_k − c_y\| ≤ B/2. `disk`: ‖p_k − c‖ ≤ r, r = B/√π, the area of the square. | (18); the disk is a variant |
| 3. distances | D[i, j] = hypot(x_j − x_i, y_j − y_i) | (19) |
| 4. angles | Each in [0, 2π). `from_x_axis`: atan2(y_j − y_i, x_j − x_i) mod 2π. `around_centre`: (φ_i − φ_j) mod 2π, φ_i = atan2(y_i − c_y, x_i − c_x). `from_minutia_direction`: (atan2(y_j − y_i, x_j − x_i) − θ_i) mod 2π. | (20) for `from_x_axis`; the dissertation for `around_centre`; a variant for `from_minutia_direction` |
| 5. compatibility | For an anchor pair (a₀, b₀) and a neighbour pair (k, l), k ∈ M′_a ∖ {a₀}, l ∈ M′_b ∖ {b₀}: ΔD = \|D_a[a₀, k] − D_b[b₀, l]\|; δ = \|A_a[a₀, k] − A_b[b₀, l]\|; ΔA = min(δ, 2π − δ). The pair is compatible when ΔD ≤ σ₁ and ΔA ≤ σ₂, with σ₂ in radians: σ₂ · (π / 180). | (23); fix 1 |
| 6. score | `neighbour_score` = ½ (ΔD/σ₁ + ΔA/σ₂), in [0, 1]. An incompatible pair has no score. | (23), (24); fix 2 |
| 7. matching | Among the remaining rows and columns, take the compatible (k, l) with the smallest score. Remove row k and column l. Repeat until no compatible pair remains. `score_sum` adds the scores in the order the matching takes them, from 0. | (26)–(28); fix 4; tie rule: convention 2 |
| 8. match ratio | `match_ratio` = `matched_neighbours` / min(\|M′_a\| − 1, \|M′_b\| − 1), in [0, 1]. It is defined when both regions hold at least 2 minutiae. Otherwise the comparison has no anchor pairs, and the output says so. | (28); fix 3 |
| 9. output | Every anchor pair of M′_a × M′_b with `match_ratio`, `matched_neighbours` and `score_sum`. Order: `match_ratio` descending, then `score_sum` ascending, then `anchor_a`, then `anchor_b`. Threshold mode: `match_ratio` ≥ `match_ratio_threshold`. | the text after (28), and (30) |

## Fixes

Each fix makes a formula say what the method does. None changes the idea of
the method.

1. **The angle difference turns.** (23) takes \|A₁ − A₂\| without the turn.
   With the angles of (20), 179° and −179° then differ by 358°, not by 2°.
2. **The score is halved.** Without ½ the score of (23) lies in [0, 2],
   not in the [0, 1] that (24) states. The ½ changes no order.
3. **The ratio divides by the number of neighbours.** (23) leaves the anchors
   out of the matching, so at most min(\|M′₁\|, \|M′₂\|) − 1 pairs are taken.
   With the denominator of (28), R = 1 cannot be reached. For the same
   reason, the matrix of (25) runs over the neighbours, not over the anchors.
4. **The matching is greedy.** The text before (27) says that the matching
   maximises the number of pairs. The procedure of (27)–(28) takes the
   smallest score first. It gives a maximal matching, not a maximum one.
   The maximum matching with the smallest total score is an alternative,
   compared in E5 only.
5. **The angle covers every direction.** (20) has no case for Δx < 0 and
   Δy = 0. atan2 gives π there. With integer pixel positions, this case
   occurs.

## Conventions

1. **An angle that does not exist.** (20) says the angle of two coincident
   points does not exist. For `around_centre`, the same holds for a minutia
   at the centre. A neighbour pair whose angle does not exist is not
   compatible. The output gives `undefined_angles` for each impression.
2. **Ties.** Among equal scores, the matching takes the smaller k, then the
   smaller l.

## Parameters

No value comes from the manuscript. B = 160 px, σ₁ = 9 px, σ₂ = 48° and
R_threshold = 0.3 came from an earlier draft with another descriptor (owner,
2026-12-02). E1 and `experiments/E2E3-DB1A.toml` ran with them. Each
declaration chooses its own values.

## Variants

A variant is a pair (`region`, `angle`): 2 × 3 = 6 variants. The model of
the manuscript is (`square`, `from_x_axis`). All variants share the centre,
the distances and the comparison.

## Baseline

The baseline uses the information of the descriptor without angles. Nothing
in it is learned. Source: Brief RECS-4, step A2. Code:
`implementation/descriptor/baseline.py`, numpy only.

| step | definition |
|---|---|
| 1. region | Steps 1 to 3 of the model of the manuscript: `square`, B, the centre. |
| 2. profile | For each region minutia m: v(m) = its k smallest distances to the other region minutiae, ascending. |
| 3. score | For an anchor pair (i, j): Σ_{t ≤ k′} \|v_t(i) − v_t(j)\|, with k′ = min(k, \|M′_a\| − 1, \|M′_b\| − 1). |
| 4. output | Every anchor pair of M′_a × M′_b. Order: score ascending, then `anchor_a`, then `anchor_b`. A region with fewer than 2 minutiae gives no anchor pairs. |

k is one of 1 to 8 (convention). Part A of Brief RECS-4 chooses it on the
main set of fvc2002/DB1_B: the highest mean hit@20 of the two extractors.
A tie takes the smaller k.
