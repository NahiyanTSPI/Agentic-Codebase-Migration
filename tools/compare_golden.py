"""Check the SAS golden files against the pandas reference, then promote them.

After you run legacy/sas/run_all.sas on the SAS server, copy the folder
golden_sas/ into this repo (next to golden/). Then:

    python tools/compare_golden.py            # compare golden_sas/ vs golden/ (pandas)
    python tools/compare_golden.py --promote  # if they match: SAS files become golden/

Why: the pandas reference and the SAS programs were written independently from
the same spec. If they agree, both are very likely right, and from then on the
parity test compares PySpark against REAL SAS output.

If they disagree, the report shows which columns differ (aggregates only).
Use --show-examples to see a few differing rows (this is your own synthetic
data, so that is fine here).
"""
from __future__ import annotations

import argparse
import shutil
import sys

import parity
from config import GOLDEN, ROOT, SPECS

SAS_DIR = ROOT / "golden_sas"
PANDAS_BACKUP = ROOT / "golden_pandas"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--promote", action="store_true")
    ap.add_argument("--show-examples", action="store_true")
    args = ap.parse_args()
    if not SAS_DIR.exists():
        sys.exit("golden_sas/ not found. Run legacy/sas/run_all.sas and copy golden_sas/ here.")

    all_ok = True
    for pid in ("HVLDL", "DTCPAC"):
        cfg = parity.load_cfg(pid, SPECS / pid / "parity.yaml")
        for out in cfg["outputs"]:
            r = parity.compare_output(pid, out, cfg.get("normalize", {}), args.show_examples,
                                      golden_dir=GOLDEN / pid, actual_dir=SAS_DIR / pid)
            ok = r["status"] == "PASS"
            all_ok &= ok
            print(f"{pid}/{out['name']}: pandas reference vs SAS -> {r['status']}")
            if not ok:
                print(parity.to_markdown({"program_id": pid, "status": r["status"],
                                          "timestamp": "", "outputs": [r]}))
    if not all_ok:
        sys.exit("SAS and pandas reference disagree. Investigate before promoting.")
    print("SAS output matches the pandas reference.")
    if args.promote:
        if not PANDAS_BACKUP.exists():
            shutil.copytree(GOLDEN, PANDAS_BACKUP)
        for pid in ("HVLDL", "DTCPAC"):
            for f in (SAS_DIR / pid).glob("*.csv"):
                shutil.copy(f, GOLDEN / pid / f.name)
        print("Promoted: golden/ now holds the SAS outputs (pandas copy kept in golden_pandas/).")


if __name__ == "__main__":
    main()
