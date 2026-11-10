# implementation/

The code that a run executes, and the source of the binaries that a run invokes.
`library/` holds Python that runs in the process, pinned by the code revision that a run record names.
`tools/` holds C source that a builder stage compiles into a binary, pinned by the source blob id and the binary digest in `manifests/MAN-tools.v2.json`.
Not here: manifests, declarations, run records, or third-party source.
