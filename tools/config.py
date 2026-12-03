"""Central paths and inventory helpers shared by every tool."""
from __future__ import annotations

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

INVENTORY = ROOT / "inventory.csv"
LEGACY = ROOT / "legacy"
SPECS = ROOT / "specs"
SRC = ROOT / "src"
SOLUTIONS = ROOT / "examples" / "solutions"
DATA_INPUT = ROOT / "data" / "input"     # treat as sensitive: agents may NOT read
DATA_SAMPLE = ROOT / "data" / "sample"   # tiny synthetic sample: agents MAY read
GOLDEN = ROOT / "golden"                 # outputs produced by SAS: agents may NOT read
OUTPUTS = ROOT / "outputs"               # outputs produced by PySpark: agents may NOT read
REPORTS = ROOT / "reports"               # aggregate-only parity reports: agents MAY read
RUNS = ROOT / "runs"                     # audit trail

# Status lifecycle for each SAS program (see docs/ARCHITECTURE.md)
STATUSES = ["new", "spec_drafted", "approved", "converted", "verified", "failed"]

FIELDS = ["program_id", "sas_path", "description", "depends_on",
          "complexity", "status", "owner"]


def load_inventory() -> list[dict]:
    with INVENTORY.open(newline="") as f:
        return list(csv.DictReader(f))


def save_inventory(rows: list[dict]) -> None:
    with INVENTORY.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def get_program(pid: str) -> dict:
    for row in load_inventory():
        if row["program_id"] == pid:
            return row
    raise SystemExit(f"Program {pid} not found in inventory.csv")


def set_status(pid: str, status: str) -> None:
    assert status in STATUSES, status
    rows = load_inventory()
    for row in rows:
        if row["program_id"] == pid:
            row["status"] = status
    save_inventory(rows)


def dependencies(pid: str) -> list[str]:
    deps = get_program(pid)["depends_on"].strip()
    return [d.strip() for d in deps.split(";") if d.strip()]
