"""Parity check: compare the PySpark output with the SAS (golden) output.

This is the acceptance test for every migrated program.

Usage:
    python tools/parity.py HVLDL                  # agent-safe: aggregates only
    python tools/parity.py HVLDL--show-examples   # HUMANS ONLY: prints mismatching rows

Config comes from specs/<PID>/parity.yaml, for example:
    outputs:
      - name: member_cost_summary
        keys: [member_id]
        float_tolerance: 0.01
        ignore_columns: []
    normalize:
      blank_equals_null: true   # SAS character missing is a blank
      bool_as_int: true         # true/false vs 1/0

The default report contains ONLY counts and rates, never values or key IDs, so
it can be handed to an AI agent without exposing any record-level data.
Writes reports/<PID>/parity.json and reports/<PID>/parity.md.
Exit code 0 = PASS, 1 = FAIL.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import yaml

from config import GOLDEN, OUTPUTS, REPORTS, SPECS


def load_cfg(pid: str, cfg_path: Path | None = None) -> dict:
    path = cfg_path or SPECS / pid / "parity.yaml"
    if not path.exists():
        raise SystemExit(f"Missing {path}. Every program needs a parity.yaml.")
    return yaml.safe_load(path.read_text())


def _read(path: Path) -> pd.DataFrame:
    # Read everything as text; we decide types ourselves, consistently for both sides.
    # SAS exports may quote values or pad them; strip both.
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df.columns = [c.strip().upper() for c in df.columns]
    return df


def _normalize(s: pd.Series, norm: dict) -> pd.Series:
    s = s.astype(str).str.strip()
    if norm.get("bool_as_int", True):
        s = s.replace({"True": "1", "False": "0", "true": "1", "false": "0"})
    if norm.get("blank_equals_null", True):
        s = s.replace({"nan": "", "None": "", "NaN": "", "null": "", ".": "", "<NA>": ""})
    return s


def _as_numeric(a: pd.Series, b: pd.Series):
    """Return numeric versions of both columns if BOTH are fully numeric (ignoring blanks).
    Codes with leading zeros ('01', '0551') are compared as TEXT, so '1' never matches '01'."""
    lead0 = r"^0\d"
    if a.str.match(lead0).any() or b.str.match(lead0).any():
        return None, None
    na = pd.to_numeric(a.replace("", None), errors="coerce")
    nb = pd.to_numeric(b.replace("", None), errors="coerce")
    a_ok = na.notna().sum() == (a != "").sum()
    b_ok = nb.notna().sum() == (b != "").sum()
    if a_ok and b_ok:
        return na, nb
    return None, None


def compare_output(pid: str, out_cfg: dict, norm: dict, show_examples: bool,
                   golden_dir: Path | None = None, actual_dir: Path | None = None) -> dict:
    name = out_cfg["name"]
    keys = out_cfg["keys"]
    tol = float(out_cfg.get("float_tolerance", 1e-6))
    ignore = set(out_cfg.get("ignore_columns", []))

    golden_path = (golden_dir or GOLDEN / pid) / f"{name}.csv"
    actual_path = (actual_dir or OUTPUTS / pid) / f"{name}.csv"
    result = {"output": name, "status": "FAIL", "checks": {}}

    if not golden_path.exists():
        result["error"] = f"golden file missing: golden/{pid}/{name}.csv"
        return result
    if not actual_path.exists():
        result["error"] = (f"PySpark output missing: outputs/{pid}/{name}.csv "
                           f"(run: python tools/run_job.py {pid})")
        return result

    g = _read(golden_path)
    a = _read(actual_path)
    checks = result["checks"]

    # 1. Schema
    gcols = [c for c in g.columns if c not in ignore]
    acols = [c for c in a.columns if c not in ignore]
    checks["columns_missing_in_pyspark"] = sorted(set(gcols) - set(acols))
    checks["columns_extra_in_pyspark"] = sorted(set(acols) - set(gcols))
    common = [c for c in gcols if c in acols]

    for df in (g, a):
        for c in df.columns:
            df[c] = _normalize(df[c], norm)

    # 2. Row counts and key integrity
    checks["rows_golden"] = len(g)
    checks["rows_pyspark"] = len(a)
    missing_keys = [k for k in keys if k not in a.columns or k not in g.columns]
    if missing_keys:
        result["error"] = f"key columns not found: {missing_keys}"
        return result
    checks["duplicate_keys_golden"] = int(g.duplicated(keys).sum())
    checks["duplicate_keys_pyspark"] = int(a.duplicated(keys).sum())

    m = g.merge(a, on=keys, how="outer", suffixes=("_g", "_a"), indicator=True)
    checks["rows_only_in_golden"] = int((m["_merge"] == "left_only").sum())
    checks["rows_only_in_pyspark"] = int((m["_merge"] == "right_only").sum())
    both = m[m["_merge"] == "both"]

    # 3. Column-by-column values on matched rows
    col_report = {}
    examples = {}
    for c in common:
        if c in keys:
            continue
        gc, ac = both[f"{c}_g"], both[f"{c}_a"]
        ng, na_ = _as_numeric(gc, ac)
        if ng is not None:
            both_null = ng.isna() & na_.isna()
            close = (ng - na_).abs() <= tol
            ok = both_null | close.fillna(False)
            diff = (ng - na_).abs()
            entry = {"type": "numeric", "max_abs_diff": None if diff.dropna().empty
                     else round(float(diff.max()), 6)}
        else:
            ok = gc == ac
            entry = {"type": "text"}
        n_bad = int((~ok).sum())
        entry["mismatches"] = n_bad
        entry["mismatch_rate"] = round(n_bad / max(len(both), 1), 6)
        # Shape-only hints that help debugging without revealing values
        entry["null_golden_vs_pyspark"] = [int((gc == "").sum()), int((ac == "").sum())]
        col_report[c] = entry
        if show_examples and n_bad:
            examples[c] = both.loc[~ok, keys + [f"{c}_g", f"{c}_a"]].head(5)
    checks["columns"] = col_report

    passed = (
        not checks["columns_missing_in_pyspark"]
        and checks["rows_golden"] == checks["rows_pyspark"]
        and checks["rows_only_in_golden"] == 0
        and checks["rows_only_in_pyspark"] == 0
        and checks["duplicate_keys_pyspark"] == 0
        and all(v["mismatches"] == 0 for v in col_report.values())
    )
    result["status"] = "PASS" if passed else "FAIL"

    if show_examples:
        print(f"\n=== {name}: example mismatches (HUMAN REVIEW ONLY) ===")
        for c, df in examples.items():
            print(f"\n-- column {c}")
            print(df.to_string(index=False))
    return result


def to_markdown(report: dict) -> str:
    lines = [f"# Parity report: {report['program_id']}",
             f"Overall: **{report['status']}**  ({report['timestamp']})", ""]
    for r in report["outputs"]:
        lines.append(f"## Output `{r['output']}`: {r['status']}")
        if "error" in r:
            lines.append(f"- ERROR: {r['error']}")
            continue
        c = r["checks"]
        lines += [
            f"- rows golden / pyspark: {c['rows_golden']} / {c['rows_pyspark']}",
            f"- rows only in golden: {c['rows_only_in_golden']}, "
            f"only in pyspark: {c['rows_only_in_pyspark']}",
            f"- duplicate keys in pyspark: {c['duplicate_keys_pyspark']}",
            f"- columns missing in pyspark: {c['columns_missing_in_pyspark'] or 'none'}",
            f"- extra columns in pyspark: {c['columns_extra_in_pyspark'] or 'none'}",
            "", "| column | type | mismatches | rate | blanks (golden/pyspark) | max abs diff |",
            "|---|---|---|---|---|---|",
        ]
        for col, v in c["columns"].items():
            lines.append(f"| {col} | {v['type']} | {v['mismatches']} | {v['mismatch_rate']} | "
                         f"{v['null_golden_vs_pyspark'][0]}/{v['null_golden_vs_pyspark'][1]} | "
                         f"{v.get('max_abs_diff', '')} |")
        lines.append("")
    return "\n".join(lines)


def check(pid: str, show_examples: bool = False, cfg_path: Path | None = None) -> dict:
    cfg = load_cfg(pid, cfg_path)
    norm = cfg.get("normalize", {})
    outputs = [compare_output(pid, o, norm, show_examples) for o in cfg["outputs"]]
    report = {
        "program_id": pid,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": "PASS" if all(o["status"] == "PASS" for o in outputs) else "FAIL",
        "outputs": outputs,
    }
    d = REPORTS / pid
    d.mkdir(parents=True, exist_ok=True)
    (d / "parity.json").write_text(json.dumps(report, indent=2))
    (d / "parity.md").write_text(to_markdown(report))
    return report


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("program_id")
    ap.add_argument("--show-examples", action="store_true",
                    help="print mismatching rows (humans only; blocked for agents)")
    args = ap.parse_args()
    report = check(args.program_id, args.show_examples)
    print(to_markdown(report))
    print(f"PARITY: {report['status']}")
    sys.exit(0 if report["status"] == "PASS" else 1)


if __name__ == "__main__":
    main()
