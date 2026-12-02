"""Compare the two implementations of the E0 search on every search of the
published ground-truth run of one subset.

Usage: python3 -m implementation.alignment <subset>

Run it through `make gt-backends`, after `make ground-truth`. The record
goes to `$LABDATA/derived/recs/backends/<subset>/record.json`; see
`implementation/alignment/gt_backends.py`. Exit 0 when no search differs, 1
when one does, 2 on usage.
"""
import os
import sys
import time

from implementation.alignment import gt_backends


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

    out, rec = gt_backends.run(os.getcwd(), argv[1], os.path.join(labdata, "derived"),
                               log=log)
    print("%d searches, %d differ: %s" % (rec["searches"], rec["differ"], out))
    return 1 if rec["differ"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
