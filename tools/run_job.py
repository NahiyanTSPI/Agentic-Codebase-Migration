"""Run one converted PySpark job locally.

Usage:
    python tools/run_job.py HVLDL                      # uses src/HVLDL/job.py
    python tools/run_job.py DTCPAC --src qa         # run the analyst code under QA
    python tools/run_job.py HVLDL --src examples/solutions # run a reference solution

Prints only row counts and column names (never row values), so it is safe for
an agent to run it.
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

from config import ROOT, SRC


def load_job(pid: str, src_root: Path):
    path = src_root / pid / "job.py"
    if not path.exists():
        raise SystemExit(f"No job found at {path.relative_to(ROOT)}")
    spec = importlib.util.spec_from_file_location(f"job_{pid}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for attr in ("INPUTS", "OUTPUTS", "run"):
        if not hasattr(module, attr):
            raise SystemExit(f"{path.name} must define {attr} (see src/_template/job.py)")
    return module


def run(pid: str, upstream: str = "golden", src_root: Path = SRC) -> dict[str, str]:
    from spark_io import get_spark, resolve_inputs, write_output

    job = load_job(pid, src_root)
    spark = get_spark(f"run-{pid}")
    inputs = resolve_inputs(spark, job.INPUTS, upstream)
    results = job.run(spark, inputs)

    missing = set(job.OUTPUTS) - set(results)
    if missing:
        raise SystemExit(f"run() did not return outputs: {sorted(missing)}")

    written = {}
    for name in job.OUTPUTS:
        df = results[name]
        path = write_output(df, pid, name)
        written[name] = str(path.relative_to(ROOT))
        print(f"[{pid}] {name}: {df.count():,} rows, columns={df.columns}")
    return written


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("program_id")
    ap.add_argument("--upstream", choices=["golden", "converted"], default="golden")
    ap.add_argument("--src", default="src", help="folder holding <PID>/job.py")
    args = ap.parse_args()
    try:
        run(args.program_id, args.upstream, ROOT / args.src)
    except Exception as exc:  # show the error type, not data
        print(f"[{args.program_id}] JOB FAILED: {type(exc).__name__}: {str(exc)[:500]}")
        sys.exit(1)


if __name__ == "__main__":
    main()
