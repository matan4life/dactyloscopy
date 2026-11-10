# implementation/tools/

C source that a builder stage compiles into a binary for the runtime image. A run invokes the binary as a command.
`manifests/MAN-tools.v2.json` pins each file twice: the git blob id of the source and the sha256 of the binary. `scripts/check_tools.sh` checks both.
Do not edit `iso-extract.c`, not even a comment: its blob id is part of the tool's identity.
`.dockerignore` admits each file here by name, so a new file changes what leaves this machine.
Not here: imported code, or third-party source. Third-party tools arrive through the `Dockerfile`, pinned and checked there.
