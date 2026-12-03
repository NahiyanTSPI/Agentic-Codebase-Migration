"""Acceptance tests: every translated program in src/ must match the SAS output."""
import pytest

import parity
import run_job
from config import SRC, load_inventory

CONVERTED = [r["program_id"] for r in load_inventory()
             if (SRC / r["program_id"] / "job.py").exists()]


@pytest.mark.skipif(not CONVERTED, reason="no translated programs in src/ yet")
@pytest.mark.parametrize("pid", CONVERTED or ["none"])
def test_program_matches_sas(pid):
    run_job.run(pid, upstream="golden")
    assert parity.check(pid)["status"] == "PASS", f"see reports/{pid}/parity.md"
