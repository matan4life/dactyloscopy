# Two more reference methods: the centroid order of the IBM patent and M3gl

Brief RECS-9 compares the descriptor of `docs/descriptor.md` with two more
methods that use only the minutia template. Each line names its source.
"Convention" marks a choice of this repository. "Brief RECS-9" marks a choice
of the plan, decided before any measurement. The other reference methods
are in `docs/references.md` and `docs/references-mcc.md`.

## Sources

- [IBM] A. K. Jain, L. Hong, R. M. Bolle, S. U. Pankanti, "Determining an
  alignment estimation between two (fingerprint) images", US Patent
  6,314,197 B1, 2001: the reference matcher 605, steps 790 to 798, and the
  centre of mass of the minutiae.
- [M3gl] M. A. Medina-Pérez, M. García-Borroto, A. E. Gutierrez-Rodríguez,
  L. Altamirano-Robles, "Improving fingerprint verification using minutiae
  triplets", Sensors 12(3), 2012, pp. 3418-3437, doi:10.3390/s120303418,
  CC BY 3.0.

The text of [IBM] was read for this file on 2026-12-04: the PDF is
`fingerprint_experiments/US6314197.pdf` in the owner's files. The reference
matcher 605 is in col. 9, line 55, to col. 11, line 9. It agrees with Brief
RECS-9.

The full text of [M3gl] was read for this file on 2026-12-04: the PDF is
`fingerprint_experiments/sensors-12-03418.pdf` in the owner's files. Where
Brief RECS-9 and [M3gl] differ, [M3gl] wins; the last section lists each
difference.

## Common rules

- Inputs: the full minutia list of each impression, as for the descriptor,
  Jiang-Yau and MCC. An untyped iso-extract minutia keeps its direction.
  Brief RECS-9.
- A direction in radians is theta = fmod(radians(direction), 2 pi), plus
  2 pi when negative: [0, 2 pi), as in `docs/references-mcc.md`. Convention.
- A sum runs in index order, from 0. atan, sqrt, cos and sin come from the C
  library, in numpy and in the kernels. Convention.

## Method 1: the centroid order of [IBM]

| item | definition | source |
|---|---|---|
| centre | c = (1/n) sum of the positions of all n minutiae of the impression | [IBM] col. 10, lines 1-15: x_c = (1/M) sum x_i, y_c = (1/M) sum y_i, M the number of minutiae |
| distance | r(i) = sqrt((x_i - c_x)^2 + (y_i - c_y)^2) | Brief RECS-9 |
| rank | rho(i) in 1 ... n orders the minutiae of one impression by r ascending; a tie takes the lower index | Brief RECS-9 |
| features of one impression | c, r and rho | Brief RECS-9 |
| first pair | the minutia closest to the centre in each impression | [IBM] col. 9, line 65, to col. 10, line 19: step 790 selects "in the increasing order of the distance of the minutiae from the center of mass" |
| IBM order | every pair (k, l) ascending by rho_a(k) + rho_b(l); a tie takes the lower max(rho_a(k), rho_b(l)), then the lower k, then the lower l | Brief RECS-9, its reading of step 796 of [IBM] col. 10, lines 19-24: "a next pair is selected (e.g., the next closest pair to the respective centers of mass)" |
| radial order | every pair (k, l) ascending by abs(r_a(k) - r_b(l)); a tie takes the lower k, then the lower l | Brief RECS-9; not in [IBM] |
| not taken | the ridge endings only, [IBM] col. 11, lines 7-9 (types change between impressions; iso-extract leaves some untyped); the ridge alignment score of step 792 and its threshold a_s = 0.8, col. 10, lines 49-52 (the E0 verification replaces it) | Brief RECS-9 |
| not taken | the alternative of [IBM] col. 10, lines 53-64: score every pair and take the best; the exhaustive search of E4 plays this part | convention |
| sequential reading | [IBM] stops at the first pair that passes the threshold (step 793) and fails when no pair is left (step 795), col. 10, lines 19-27; here the IBM order is verified pair by pair until one reaches k_min | Brief RECS-9; reported, no prediction |

## Method 2: M3gl

### Helpers (Section 2)

| item | definition | source |
|---|---|---|
| ed | ed(p_i, p_j) = sqrt((x_i - x_j)^2 + (y_i - y_j)^2) | eq. (1) |
| ad_pi | ad_pi(a, b) = min(abs(a - b), 2 pi - abs(a - b)) | eq. (2) |
| ad_2pi | ad_2pi(a, b) = b - a if b > a, else b - a + 2 pi: in (0, 2 pi] | eq. (3) |
| ang | ang(p_i, p_j) with dx = x_i - x_j and dy = y_i - y_j: atan(dy/dx) if dx > 0 and dy >= 0; atan(dy/dx) + 2 pi if dx > 0 and dy < 0; atan(dy/dx) + pi if dx < 0; pi/2 if dx = 0 and dy > 0; 3 pi/2 if dx = 0 and dy < 0 | eq. (4), with its signs of dx and dy |

### m-triplets (Sections 3 and 5)

| item | definition | source |
|---|---|---|
| neighbours | the c nearest minutiae of each minutia p by ed; a tie takes the lower index | Section 5; the tie: convention |
| triplets | every triplet of p and two of its nearest; a set of three minutiae counts once | Section 5 |
| same place | a triplet with two minutiae at one position is not built: ang is not defined there | convention |
| arrangement | p_1 is the minutia of the lowest index; p_2 and p_3 follow clockwise: (x_2 - x_1)(y_3 - y_1) - (y_2 - y_1)(x_3 - x_1) > 0, which is clockwise in an image whose y axis points down; three minutiae on one line keep their index order | Section 3: "clockwise arranged starting on p_1"; p_1, the frame and the line: convention |
| sides | d_i = ed of the two minutiae other than p_i; d_max, d_mid, d_min the three sorted | Section 3, Fig. 4 |
| angles alpha | alpha_(2i-1) = ad_2pi(ang(p_i, p_(i+1)), theta_i), alpha_(2i) = ad_2pi(ang(p_i, p_(i+2)), theta_i), indices cyclic | Section 3, Fig. 4; the order of each pair: convention |
| angles beta | beta_i = ad_2pi(theta_i, theta_(i+1)), the rotation of the direction of p_(i+1) onto that of p_i, indices cyclic | Section 3, Fig. 4; which pair is beta_i: convention |
| shift | shift(r) moves p_2, p_3, p_1 to the places 1, 2, 3, with their sides and angles | Section 4 |
| order | the triplets ascending by d_max; a tie takes the lower sorted index triple | Section 5; the tie: convention |
| features of one impression | the triplets in that order | Brief RECS-9 |

### Similarity (Section 4)

| item | definition | source |
|---|---|---|
| s_inv | s_inv(t, r) = 0 when abs(d_max^t - d_max^r) > t_l, or the same for d_mid or d_min; otherwise the maximum of s_part(t, r), s_part(t, shift(r)), s_part(t, shift(shift(r))); a tie takes the earlier shift | eqs. (5), (11), Theorems 1-3; the tie: convention |
| s_part | 0 when s_theta, s_d, s_alpha or s_beta is 0; otherwise 1 - (1 - s_d)(1 - s_alpha)(1 - s_beta) | eq. (6) |
| s_theta | 0 when ad_pi(theta_i^t, theta_i^r) > pi/4 for some i; otherwise 1 | eq. (7) |
| s_d | 0 when abs(d_i^t - d_i^r) > t_l for some i; otherwise 1 - max_i abs(d_i^t - d_i^r) / t_l | eq. (8) |
| s_alpha | 0 when ad_pi(alpha_i^t, alpha_i^r) > t_a for some i of 1 ... 6; otherwise 1 - max_i ad_pi / t_a | eq. (9) |
| s_beta | the same over beta_1 ... beta_3 | eq. (10) |

### Local matching: the candidate list (Section 5.1)

| item | definition | source |
|---|---|---|
| query and template | the query Q is impression a, with its triplets R; the template P is impression b, with its triplets T | Section 5.1; which is which: convention |
| A | every pair (r, t) with s_inv(t, r) > 0 | Section 5.1, step 2; the binary search of the paper finds the same set |
| order of A | s_inv descending; a tie takes the lower r, then the lower t | Section 5.1, step 3; the tie: Brief RECS-9 |
| B | the three correspondences of the shift that gives s_inv(t, r) | Section 5.1, step 5a |
| M | each correspondence of B enters M when neither of its minutiae is in M; the three enter in the order of r from its p_1 | Section 5.1, step 5b; the order: Brief RECS-9 |
| candidate list | M in its order of entry: the anchor pairs (q in a, p in b); abs(M) <= min(n_a, n_b) | Brief RECS-9 |
| K | at a K of the common list M3gl gives K' = min(K, abs(M)) candidates; "all" is abs(M) | Brief RECS-9 |
| chance | 1 - C(N - G, K') / C(N, K'), N = n_a n_b: a random list of the same length | Brief RECS-9 |

### Global matching: M3gl's own choice (Section 5.2)

| item | definition | source |
|---|---|---|
| reference | each pair (q_i, p_i) of M, q_i = (x_1, y_1, theta_1), p_i = (x_2, y_2, theta_2) | Section 5.2, step 2 |
| moved minutia | for (q_j, p_j) of M, q_j = (x_3, y_3, theta_3): x' = cos(dtheta)(x_3 - x_1) - sin(dtheta)(y_3 - y_1) + x_2, y' = sin(dtheta)(x_3 - x_1) + cos(dtheta)(y_3 - y_1) + y_2, theta' = theta_3 - theta_1 + theta_2, dtheta = theta_2 - theta_1 | Section 5.2, step 2(b)i |
| theta' | taken into [0, 2 pi) by fmod and 2 pi before ad_pi | convention: see the differences below |
| E | (q_j, p_j), p_j = (x_4, y_4, theta_4), enters E when no pair of E holds q_j or p_j, ed(q', p_j) <= t_g, ad_pi(ad_2pi(theta_2, theta_1), ad_2pi(theta_4, theta_3)) <= t_a and ad_pi(theta', theta_4) <= t_a | Section 5.2, step 2(b)ii |
| own choice | the reference with the largest abs(E); a tie takes the earlier pair of M; its E4 hypothesis is verified as every candidate | Brief RECS-9; reported, no prediction |
| not taken | the score n^2 / (abs(P) abs(Q)) of Section 5.3 | Brief RECS-9 |

### Parameters (Section 6)

The values that the authors chose on FVC2004 DB1_B-DB4_B and used for all
databases. There is no tuning (Brief RECS-9).

| symbol | value | name in the code |
|---|---|---|
| c | 4 | `n_nearest` |
| t_l | 12 | `local_distance_px` |
| t_a | pi/6 | `angle_rad` |
| t_g | 12 | `global_distance_px` |
| the limit of s_theta | pi/4 | `direction_limit_rad` (eq. (7)) |

t_l and t_g are in pixels: [M3gl] gives no unit, and fvc2002/DB1 is 500
dpi. Convention of Brief RECS-9.

## Differences between Brief RECS-9 and [M3gl]

[M3gl] wins in each case.

- ad_2pi: the brief gives [0, 2 pi). Eq. (3) gives 2 pi when b = a, so its
  range is (0, 2 pi].
- s_alpha and s_beta: the text after eq. (10) says "0 if at least two
  compared angles differ more than t_a". Eqs. (9) and (10) give 0 when one
  differs. The equations are used.
- theta' in the global step is not taken into [0, 2 pi) in [M3gl]. With
  abs(a - b) > 2 pi, eq. (2) gives a negative value, and the angle test
  passes for any direction. theta' is taken into [0, 2 pi) first.
- The limit of s_theta is pi/4, as the brief reads it. So M3gl rejects a
  pair of triplets whose directions differ by more than 45 deg: the
  rotation share of Brief RECS-9 is counted at 45 deg.

## Implementation

See `docs/experiments.md`. Each method has a Rust kernel and a numpy
reference; `make reference-backends` compares them on fvc2002/DB1_B.
