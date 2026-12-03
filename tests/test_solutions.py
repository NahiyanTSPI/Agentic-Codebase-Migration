"""Self-test of the demo: reference answers PASS, the analyst code FAILS.

If the reference solutions fail, the problem is in the data, the golden files,
or the harness, not in an agent's work. Run this first after any change.
"""
import pytest

import parity
import run_job
from config import ROOT, SOLUTIONS


@pytest.mark.parametrize("pid", ["HVLDL", "DTCPAC"])
def test_reference_solution_matches_golden(pid):
    run_job.run(pid, upstream="golden", src_root=SOLUTIONS)
    assert parity.check(pid)["status"] == "PASS"


def test_analyst_qa_code_is_caught():
    """The QA demo program has planted bugs: parity must FAIL on it."""
    run_job.run("DTCPAC", upstream="golden", src_root=ROOT / "qa")
    report = parity.check("DTCPAC")
    assert report["status"] == "FAIL"
    stays = report["outputs"][0]["checks"]
    assert stays["rows_pyspark"] != stays["rows_golden"]   # stay construction bug is visible
