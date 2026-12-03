"""Verify the QA answer key: each planted bug is real, detectable, and the full list.

1. Isolated effect: start from the analyst code with ALL bugs fixed, re-insert
   ONE bug at a time, run, and report what the parity test sees.
2. Completeness: with all four fixes applied, parity must PASS (so there is no
   fifth, unknown bug).

Run from the repo root:  python examples/solutions/DTCPAC/verify_answer_key.py
Writes examples/solutions/DTCPAC/answer_key_results.json
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))
import parity  # noqa: E402

ANALYST = (ROOT / "qa" / "DTCPAC" / "job.py").read_text()

B3_BUG = '''    bene_year = mb.select("BENE_ID", "BENE_ENROLLMT_REF_YR",
                          F.col("BENE_BIRTH_DT").alias("BIRTH"),
                          F.col("BENE_DEATH_DT").alias("DEATH"))
    stays = stays.withColumn("DISCH_YR", F.year("STAY_END"))
    stays = stays.join(bene_year, (stays.BENE_ID == bene_year.BENE_ID) &
                       (stays.DISCH_YR == bene_year.BENE_ENROLLMT_REF_YR), "left") \\
                 .drop(bene_year.BENE_ID).drop("BENE_ENROLLMT_REF_YR")'''
B3_FIX = '''    bene = mb.groupBy("BENE_ID").agg(F.min("BENE_BIRTH_DT").alias("BIRTH"),
                                     F.max("BENE_DEATH_DT").alias("DEATH"))
    stays = stays.join(bene, "BENE_ID", "left")'''
ENR_END = ('F.when(F.col("DEATH").isNotNull() & (F.col("DEATH") < F.col("WIN_END")), '
           'F.col("DEATH")).otherwise(F.col("WIN_END"))')

BUGS = {
    "B1": ("Stay grouping uses the old 2-day gap rule instead of 14 days",
           '(F.col("gap") > 2)', '(F.col("gap") >= 14)'),
    "B2": ("Follow-up window ends on day 30, not day 31 (off by one)",
           'F.date_add("STAY_END", 30)', 'F.date_add("STAY_END", 31)'),
    "B3": ("Death date read only from the discharge-year MBSF row", B3_BUG, B3_FIX),
    "B4": ("Enrollment required after death (decedents excluded instead of failed)",
           '(F.year("WIN_END") * 12 + F.month("WIN_END")).alias("M2")',
           f'(F.year({ENR_END}) * 12 + F.month({ENR_END})).alias("M2")'),
}


def apply(code: str, fix_ids: list[str]) -> str:
    for b in fix_ids:
        _, bug, fix = BUGS[b]
        assert bug in code, f"{b} text not found in analyst code"
        code = code.replace(bug, fix)
    return code


def run_variant(code: str) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "DTCPAC"
        d.mkdir()
        (d / "job.py").write_text(code)
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "run_job.py"), "DTCPAC",
                            "--src", tmp], cwd=ROOT, capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(r.stdout + r.stderr)
    rep = parity.check("DTCPAC")
    st, pv = rep["outputs"][0]["checks"], rep["outputs"][1]["checks"]
    return {
        "status": rep["status"],
        "rows_golden": st["rows_golden"], "rows_pyspark": st["rows_pyspark"],
        "rows_only_golden": st["rows_only_in_golden"], "rows_only_pyspark": st["rows_only_in_pyspark"],
        "stay_column_mismatches": {k: v["mismatches"] for k, v in st["columns"].items() if v["mismatches"]},
        "agencies_with_wrong_rate": pv["columns"]["OBS_DTC_RATE"]["mismatches"],
        "max_rate_error": pv["columns"]["OBS_DTC_RATE"]["max_abs_diff"],
    }


def main() -> None:
    results = {"all_bugs": run_variant(ANALYST)}
    all_fixed = apply(ANALYST, list(BUGS))
    results["all_fixed"] = run_variant(all_fixed)
    for b in BUGS:
        only_b = apply(ANALYST, [x for x in BUGS if x != b])   # every bug fixed except b
        results[f"only_{b}"] = {"description": BUGS[b][0], **run_variant(only_b)}
    for k, v in results.items():
        print(f"{k:10s} {json.dumps(v)}")
    out = Path(__file__).with_name("answer_key_results.json")
    out.write_text(json.dumps(results, indent=2))
    # leave outputs/ in the state of the real analyst code
    run_variant(ANALYST)
    assert results["all_fixed"]["status"] == "PASS", "fixing all 4 bugs must give PASS"
    for b in BUGS:
        assert results[f"only_{b}"]["status"] == "FAIL", f"{b} alone must be detectable"
    print("Answer key verified: 4 bugs, each detectable alone, all fixed = PASS")


if __name__ == "__main__":
    main()
