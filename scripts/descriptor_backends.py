"""Compare the Rust kernel of the descriptor with its numpy check on every
comparison of one subset: fvc2002/DB1_B only.

Usage: python3 scripts/descriptor_backends.py <subset>

Run it through `make descriptor-backends`, after `make extract` with both
extractors. The record goes to
`$LABDATA/derived/recs/descriptor-backends/<subset>/record.json`; see
`implementation/descriptor/descriptor_backends.py`. Exit 0 when no comparison
differs, 1 when one does, 2 on usage.
"""
import os
import sys
import time

from implementation.descriptor import descriptor_backends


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

    out, rec = descriptor_backends.run(os.getcwd(), argv[1], os.path.join(labdata, "derived"),
                                       log=log)
    print("%d comparisons, %d differ: %s" % (rec["comparisons"], rec["differ"], out))
    return 1 if rec["differ"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
