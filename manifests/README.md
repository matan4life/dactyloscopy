# manifests/

Machine-readable manifests, `MAN-<name>.v<N>.json`, and the per-file checksum lists under `checksums/`.
Every number in a manifest carries a status: `VERIFIED`, `APPROX`, `UNVERIFIED` or `CONFLICT`.
Code never reads a `CONFLICT` field: it raises. It may print an `UNVERIFIED` field, but a result never depends on one. A result that uses an `APPROX` field names it.
`make verify` checks every manifest and names each field that it could not check.
Never edit a manifest that a run names. A change is a new version file; the old version stays for the runs that cite it.
Not here: input data, minutiae, derived artifacts or results.
