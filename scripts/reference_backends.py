"""Compare the Rust kernels of the reference methods with their numpy
references on fvc2002/DB1_B.

Usage: python3 scripts/reference_backends.py fvc2002/DB1_B

Run it through `make reference-backends`. See
`implementation/references/references_backends.py`. Exit 0 when every output
agrees; 1 when one differs; 2 on usage.
"""
import os
import sys
import time

from implementation.references import references_backends


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    labdata = os.environ.get("LABDATA")
    if not labdata:
        print("LABDATA is not set.")
        return 2
    started = time.time()

    def log(text):
        print("[%6.0f s] %s" % (time.time() - started, text), flush=True)

    out, rec = references_backends.run(os.getcwd(), argv[1], os.path.join(labdata, "derived"),
                                       log=log)
    print("%d comparisons, %d differ: %s" % (rec["comparisons"], rec["differ"], out))
    return 1 if rec["differ"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
