# Two reference methods

Brief RECS-6 compares the descriptor of `docs/descriptor.md` with two established methods.
Each line names its source. "Convention" marks a choice of this repository.
"Brief RECS-6" marks a choice of the plan, decided before any measurement.

## Sources

- [JY] X. Jiang, W.-Y. Yau, "Fingerprint minutiae matching based on the local and global
  structures", Proc. 15th ICPR, 2000, vol. 2, pp. 1038-1041, doi:10.1109/ICPR.2000.906252.
- [JY-P] X. Jiang, W. Ser, W.-Y. Yau, US patent 6,778,685 B1, "Two-stage local and global
  fingerprint matching technique for automated fingerprint verification/identification", 2004.
- [JG] T.-Y. Jea, V. Govindaraju, "A minutia-based partial fingerprint recognition system",
  Pattern Recognition 38(10), 2005, pp. 1672-1684, doi:10.1016/j.patcog.2005.03.016.
- [RKCJ] N. K. Ratha, K. Karu, S. Chen, A. K. Jain, "A real-time matching system for large
  fingerprint databases", IEEE TPAMI 18(8), 1996, pp. 799-813, doi:10.1109/34.531800.

The bibliographic data of the four sources were checked on 2026-12-02. Part of the text of
[JY-P] was read: the neighbours and the weights. The full texts of [JY] and [RKCJ] were not
read; "[JY]" in a line below means [JY] as Brief RECS-6 gives it.

## Jiang-Yau local structures, the geometric part

Inputs: the full minutia list of each impression, as for the descriptor. Angles are in degrees.
`wrap` is `rigid.wrap_angle`, to [-180, 180).

| item | definition | source |
|---|---|---|
| neighbours | the two nearest minutiae i1, i2 of minutia k, by Euclidean distance | [JY], [JY-P] |
| order | the nearest first | [JY-P] |
| tie | at equal distance, the lower index first | convention |
| distance | d_ki = hypot(x_i - x_k, y_i - y_k) | [JY] |
| radial angle | theta_ki = wrap(atan2(y_i - y_k, x_i - x_k) - phi_k), with atan2 in degrees | [JY]; sign and range: convention |
| relative direction | phi_ki = wrap(phi_i - phi_k) | [JY]; range: convention |
| feature vector | F_k = (d_k1, d_k2, theta_k1, theta_k2, phi_k1, phi_k2) | [JY], without the items below |
| left out | ridge counts (iso-extract gives none) and minutia types (they change between impressions; iso-extract leaves some untyped) | Brief RECS-6, as [JG] did |
| untyped minutia | keeps its direction as given | Brief RECS-6, as A3 |
| angle difference | c(x, y) = abs(wrap(x - y)), circular | convention: [JY-P] writes an absolute difference |
| dissimilarity | Delta(k, l) = w_d ((abs(d_k1 - d_l1)) + (abs(d_k2 - d_l2))) + w_a ((c(theta_k1, theta_l1) + c(phi_k1, phi_l1)) + (c(theta_k2, theta_l2) + c(phi_k2, phi_l2))), evaluated in this order | [JY] weighted difference; order: convention |
| weights | w_d = 1 / s_d with s_d = sqrt(2) sigma_pos; w_a = c / (sqrt(2) sigma_dir) of the extractor; sigma_pos and sigma_dir from the E1 levels record of fvc2002/DB1_B | Brief RECS-6; [JY-P] leaves W free |
| c | one of 0.125, 0.25, 0.5, 1, 2, 4, chosen on fvc2002/DB1_B | Brief RECS-6; 0.125 added after the first choice lay on the lower edge |
| ranking | every pair (k, l) of the two full lists, by Delta ascending; a tie takes the lower k, then the lower l | Brief RECS-6 |
| threshold | not used: [JY] sets the similarity to 0 above a threshold; the order by Delta is the same and has no ties at 0 | Brief RECS-6 |
| few minutiae | an impression with fewer than three minutiae gives no ranking | convention |

## Hough registration

Inputs: the E0 alignment sets of the two impressions. The model is a rotation and a
translation, as in E0.

| item | definition | source |
|---|---|---|
| vote | each pair (i in a, j in b) casts one vote: phi = wrap(theta_j - theta_i), t = p_j - R(phi) p_i, the E4 hypothesis of the pair | [RKCJ] votes of minutia pairs; one vote per pair with the minutia directions: Brief RECS-6 |
| bins | (floor((phi + 180) / b_theta), floor(t_x / b_t), floor(t_y / b_t)) | Brief RECS-6; the offset 180: convention |
| rotation axis | circular: ceil(360 / b_theta) bins; the last bin can be narrower | convention |
| bin sizes | b_theta = m x the E0 direction tolerance of the extractor; b_t = m x the E0 position tolerance | Brief RECS-6 |
| m | one of 0.25, 0.5, 1, 2, chosen on fvc2002/DB1_B | Brief RECS-6; 0.25 added after the first choice lay on the lower edge |
| peaks | the bins with a vote, ranked by the votes of their 3 x 3 x 3 neighbourhood, descending; a tie takes the lower (rotation, x, y) bin | Brief RECS-6; bins with a vote and the tie: convention |
| top K | the first K peaks | Brief RECS-6 |
| hypothesis | over the votes of the neighbourhood of a peak, in the order h = i n_b + j: the circular mean of phi, atan2(sum sin, sum cos), and the mean of t | Brief RECS-6; the order: convention |
| verification | as E4: each hypothesis is counted, refined once and counted again; the best in the E0 order is refined until its match set is stable, at most 3 passes | Brief RECS-6 |
| tie in verification | more matches, then the smaller RMS, then the earlier peak | convention |

## Implementation

The Rust kernels are in `implementation/references/kernel/`. The numpy references are in
`implementation/references/references.py`. `make reference-backends` compares them on
fvc2002/DB1_B. See `docs/experiments.md`.
