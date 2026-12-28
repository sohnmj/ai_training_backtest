"""Run the saved Plan 14 comparison and check all windows against Git fixtures."""
import csv
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parent
CASE = ROOT / "results" / "current" / "14차_결합2_눌림전환4종"
OUTPUT = ROOT / "results" / "runs" / "plan14_B"


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def main():
    if sys.version_info < (3, 11) or not __debug__:
        raise SystemExit("Use Python 3.11+ without -O (tested on Python 3.12).")
    sys.path.insert(0, str(ROOT / "src"))
    print("Running 10 x 319 windows...", flush=True)
    runpy.run_path(str(ROOT / "experiments" / CASE.name / "replay.py"), run_name="__main__")
    for name, count in [("windows.csv", 3190), ("summary.csv", 10)]:
        actual = read_rows(OUTPUT / name)
        expected = read_rows(CASE / name)
        if len(actual) != count or actual != expected:
            raise SystemExit(f"Mismatch in {name}. Compare {OUTPUT} with {CASE}.")
    print("PASS: 3190 windows and 10 summary rows match the reference.")
    print("Output: results/runs/plan14_B/")


if __name__ == "__main__":
    main()
