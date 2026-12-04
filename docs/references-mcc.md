# A third reference method: the local similarity of MCC

Brief RECS-8 compares the descriptor of `docs/descriptor.md` with the local
similarity of the Minutia Cylinder-Code. Each line names its source.
"Convention" marks a choice of this repository. "Brief RECS-8" marks a choice
of the plan, decided before any measurement. The other two reference methods
are in `docs/references.md`.

## Sources

- [MCC] R. Cappelli, M. Ferrara, D. Maltoni, "Minutia Cylinder-Code: a new
  representation and matching technique for fingerprint recognition", IEEE
  TPAMI 32(12), 2010, pp. 2128-2141, doi:10.1109/TPAMI.2010.52.

Brief RECS-8 states that the full texts of [MCC], [JY] and [RKCJ] were read
on 2026-12-04 from the owner's library. `docs/references.md` still says that
[JY] and [RKCJ] were not read. `experiments/REFERENCES-DB1A.toml` pins the
sha256 of that file, so it stays as it is.

The equations (1)-(17), Sections 3.1-3.3 and 5.2, Figs. 1-2 and Table 2
below were checked against the full text of [MCC] on 2026-12-04. The PDF is
`fingerprint_experiments/Minutia_Cylinder-Code_A_New_Representation_and_Matching_Technique_for_Fingerprint_Recognition.pdf`
in the owner's files.

## What is taken

| item | definition | source |
|---|---|---|
| taken | the cylinders and the local similarity of MCC16, real-valued with the sigmoid Psi | [MCC] Sections 3.1-3.3; Brief RECS-8 |
| not taken | the bit-based version; the global scores LSS, LSA, LSS-R and LSA-R | [MCC] Section 4; Brief RECS-8 |
| use | lambda, the gamma of eq. (17), ranks the anchor pairs, as the Jiang-Yau dissimilarity does | Brief RECS-8: [MCC] does not rank anchor pairs |

## Parameters

All from [MCC] Table 2, p. 2137, the column of MCC16. There is no tuning
(Brief RECS-8). Brief RECS-8 gives as the reason that the authors set them
at 500 dpi. [MCC] Section 5.2 says that the authors calibrated them on the
FVC2006 set DB2 with one extractor and kept them for all 20 data sets; that
page does not give a resolution.

| symbol | value | name in the code |
|---|---|---|
| R | 70 px | `radius_px` |
| N_S | 16 | `n_spatial_cells` |
| N_D | 6 | `n_directional_cells` |
| sigma_S | 28/3 px | `sigma_s_px` |
| sigma_D | 2 pi / 9 | `sigma_d_rad` |
| mu_Psi | 1/100 | `sigmoid_mu` |
| tau_Psi | 400 | `sigmoid_tau` |
| Omega | 50 px | `hull_offset_px` |
| min_VC | 0.75 N_max: "75% of the max. number of valid cells in a cylinder" | `min_valid_cells` (the fraction) |
| min_ME | 0.60 N_max: "60% of the max. number of matching elements" | `min_matchable_cells` (the fraction) |
| min_M | 2 | `min_neighbours` |
| delta_theta | pi / 2 | `max_direction_difference_rad` |

## The cylinder of a minutia m

Inputs: the full minutia list T of each impression, the same lists and
directions as for the descriptor and Jiang-Yau. Positions are in pixels.

| item | definition | source |
|---|---|---|
| direction | theta = fmod(radians(direction), 2 pi), plus 2 pi when it is negative: [0, 2 pi) | Brief RECS-8; the computation: convention |
| angle difference | d(t1, t2) = t1 - t2, moved into [-pi, pi) by 2 pi | eq. (9) |
| direction difference | d_theta(m1, m2) = d(theta_m1, theta_m2) | eq. (10) |
| cell sizes | Delta_S = 2 R / N_S; Delta_D = 2 pi / N_D | [MCC] Section 3.1 |
| directional cell | dphi_k = -pi + (k - 1/2) Delta_D, k = 1 ... N_D | eq. (1) |
| cell centre | p_ij = (x_m, y_m) + Delta_S R(theta_m) (u, v), u = i - (N_S + 1)/2, v = j - (N_S + 1)/2, R(theta) = [[cos, -sin], [sin, cos]] | eq. (2), with the sign of the deviation below |
| neighbourhood | the minutiae m_t != m with \|m_t - p_ij\| <= 3 sigma_S | eq. (3) |
| spatial weight | G_S(t) = exp(-t^2 / (2 sigma_S^2)) / (sigma_S sqrt(2 pi)) | eqs. (6)-(7) |
| directional weight | G_D(alpha) = (erf((alpha + Delta_D/2) / (sigma_D sqrt 2)) - erf((alpha - Delta_D/2) / (sigma_D sqrt 2))) / 2, the Gaussian area over the cell | eqs. (8), (11) |
| sigmoid | Psi(v) = Z(v, mu_Psi, tau_Psi) = 1 / (1 + exp(-tau_Psi (v - mu_Psi))) | eqs. (4)-(5) |
| cell value | C_m(i, j, k) = Psi(sum over the neighbourhood of G_S(\|m_t - p_ij\|) G_D(d(dphi_k, d_theta(m, m_t)))) | eqs. (4), (6), (8) |
| valid cell | \|m - p_ij\| <= R and p_ij in ConvHull(T, Omega); an invalid cell holds 0 | eq. (4); the 0: convention |
| ConvHull(T, Omega) | the convex hull of all minutiae of the impression, enlarged by Omega | [MCC] Section 3.1 |
| inside | a point is inside when it lies in the hull or within Omega of an edge; this is exact for a convex hull | Brief RECS-8 |
| few minutiae | fewer than 3 points off one line: the hull is their segment or their point, with the same Omega rule | Brief RECS-8 |
| hull | the monotone chain over the points sorted by x, then y; a repeated point counts once | convention |
| within R | Delta_S^2 (u^2 + v^2) <= R^2, from the cell indices, so that the test is the same in every cylinder | convention |
| N_max | N_D times the number of cells (i, j) within R; the same for every cylinder; the records hold it | Brief RECS-8 |
| valid cylinder | at least min_VC N_max valid cells, and at least min_M minutiae m_t != m with \|m_t - m\| <= R + 3 sigma_S | [MCC] Section 3.2, eq. (12) |

## The similarity of two cylinders a and b

| item | definition | source |
|---|---|---|
| masked vectors | c_a\|b and c_b\|a keep the elements valid in both cylinders and set the rest to 0 | eqs. (15)-(16) |
| lambda | lambda(a, b) = 1 - \|c_a\|b - c_b\|a\| / (\|c_a\|b\| + \|c_b\|a\|) when the pair is matchable; 0 otherwise | eq. (17), where it is gamma(a, b) |
| matchable | \|d_theta(a, b)\| <= delta_theta; at least min_ME N_max elements valid in both; \|c_a\|b\| + \|c_b\|a\| != 0 | [MCC] Section 3.3, the three conditions after eq. (17) |
| invalid cylinder | a pair with an invalid cylinder has lambda = 0 | Brief RECS-8 |
| ranking | all n_a n_b anchor pairs by lambda descending; a tie takes the lower k, then the lower l; the pairs with lambda = 0 keep that order at the end | Brief RECS-8, the rule of Jiang-Yau |

## Deviation from [MCC]

- Eq. (2) as printed puts the axis i along (cos theta_m, -sin theta_m).
  [MCC] Fig. 1 aligns the axis i with the direction of the minutia, and
  Fig. 2 draws the y axis downward.
- In this repository a rotation by phi maps p to R(phi) p and adds phi to
  each direction (`implementation/common/rigid.py`). The direction of a
  minutia is (cos theta, sin theta) in the frame of its position.
- With the printed sign, the cylinders of a turned impression differ from
  the cylinders of the impression. With R(theta_m) they agree, and the axis
  i lies along the minutia. `tests/references/test_mcc.py` checks both.
- Brief RECS-8 orders the sign that makes the cylinder turn with its
  minutia when the printed sign fails this test.

## Arithmetic

- A distance test compares squares: dx^2 + dy^2 <= r^2. Convention.
- A sum over the neighbours or over the elements runs in index order, from
  0. The element order is e = ((i - 1) N_S + (j - 1)) N_D + (k - 1).
  Convention: eq. (13) orders k first; the order changes only the rounding
  of the sums.
- erf, exp, cos and sin come from the C library, in numpy and in the
  kernel. Convention.
- The kernel builds a cylinder only from the minutiae within R + 3 sigma_S
  + 1 px of its minutia. A minutia farther away lies more than 3 sigma_S
  from every valid cell, so no value changes. The 1 px keeps any rounding on
  the safe side. The numpy reference uses every minutia, and `make
  reference-backends` compares the two. Convention.

## Implementation

The Rust kernel is `implementation/references/kernel/src/mcc.rs`, with
`hull.rs`. The numpy reference is `implementation/references/mcc.py`.
`make reference-backends` compares them on fvc2002/DB1_B. See
`docs/experiments.md`.

Each filter also runs in two parts, for the times of 1:N, where the features
of the gallery are stored:

| filter | features of one impression | ranking of a pair from them |
|---|---|---|
| MCC | `mcc.compute_cylinders` | `mcc.rank_cylinders` |
| Jiang-Yau | `references.compute_jiang_yau_features` | `references.rank_jiang_yau_features` |
| descriptor | `descriptor.describe`, steps 1 to 4 | `descriptor.compare_described`, steps 5 to 9 |
| Hough | none: the votes need both impressions | `references.find_hough_peaks` |

The two parts give the ranking of the whole filter, bit for bit. The tests
and `make reference-backends` check it.
