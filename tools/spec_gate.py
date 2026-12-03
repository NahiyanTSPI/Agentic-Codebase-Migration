"""Spec gate: block conversion until the spec is complete and approved.

This is the "Gate" step that Driftless sells as a platform feature, done as a
plain script you can run locally, in a git hook, or in CI.

Usage:
    python tools/spec_gate.py HVLDL--stage draft      # after the analyst writes it
    python tools/spec_gate.py HVLDL--stage approved   # before conversion may start
    python tools/spec_gate.py --all                   # check every program by status

Exit code 0 = gate open, 1 = gate blocked (with reasons).
"""
from __future__ import annotations

import argparse
import re
import sys

import yaml

from config import SPECS, load_inventory

REQUIRED_SECTIONS = [
    "## Purpose",
    "## Inputs",
    "## Outputs",
    "## Business Logic",
    "## SAS Semantics To Preserve",
    "## Edge Cases",
    "## Acceptance Criteria",
    "## Open Questions",
]
PLACEHOLDER = re.compile(r"\bTODO\b|\bTBD\b|<fill", re.IGNORECASE)
GWT = re.compile(r"^\s*-\s*Given .+When .+Then .+", re.IGNORECASE | re.MULTILINE)
APPROVED = re.compile(r"^Approved-by:[ \t]*(\S.*)$", re.MULTILINE)


def check(pid: str, stage: str) -> list[str]:
    problems: list[str] = []
    spec_path = SPECS / pid / "spec.md"
    parity_path = SPECS / pid / "parity.yaml"

    if not spec_path.exists():
        return [f"{spec_path} does not exist"]
    text = spec_path.read_text()

    for sec in REQUIRED_SECTIONS:
        if sec not in text:
            problems.append(f"missing section '{sec}'")

    if PLACEHOLDER.search(text):
        problems.append("spec still contains TODO / TBD / <fill ...> placeholders")

    n_ac = len(GWT.findall(text))
    if n_ac < 3:
        problems.append(f"need at least 3 Given/When/Then acceptance criteria, found {n_ac}")

    if not parity_path.exists():
        problems.append(f"{parity_path} does not exist")
    else:
        cfg = yaml.safe_load(parity_path.read_text()) or {}
        outs = cfg.get("outputs") or []
        if not outs:
            problems.append("parity.yaml has no outputs")
        for o in outs:
            if not o.get("name") or not o.get("keys"):
                problems.append("each parity.yaml output needs a name and keys")

    if stage == "approved" and not APPROVED.search(text):
        problems.append("spec is not approved (add a line 'Approved-by: <name> <date>')")
    return problems


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("program_id", nargs="?")
    ap.add_argument("--stage", choices=["draft", "approved"], default="draft")
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()

    if args.all:
        targets = []
        for row in load_inventory():
            if row["status"] in ("spec_drafted",):
                targets.append((row["program_id"], "draft"))
            elif row["status"] in ("approved", "converted", "verified"):
                targets.append((row["program_id"], "approved"))
    elif args.program_id:
        targets = [(args.program_id, args.stage)]
    else:
        ap.error("give a program_id or --all")

    blocked = False
    for pid, stage in targets:
        problems = check(pid, stage)
        if problems:
            blocked = True
            print(f"GATE BLOCKED  {pid} ({stage})")
            for p in problems:
                print(f"   - {p}")
        else:
            print(f"GATE OPEN     {pid} ({stage})")
    sys.exit(1 if blocked else 0)


if __name__ == "__main__":
    main()
