"""Tests for the spec gate and the agent guard hook."""
import json
import subprocess
import sys

import spec_gate
from config import ROOT

GUARD = ROOT / ".claude" / "hooks" / "guard.py"


def test_approved_specs_pass_gate():
    assert spec_gate.check("HVLDL", "approved") == []
    assert spec_gate.check("DTCPAC", "approved") == []


def test_missing_spec_is_blocked():
    assert spec_gate.check("P999", "draft")


def test_template_is_blocked(tmp_path, monkeypatch):
    monkeypatch.setattr(spec_gate, "SPECS", ROOT / "specs")
    problems = spec_gate.check("_template", "approved")
    assert any("placeholder" in p for p in problems)
    assert any("not approved" in p for p in problems)


def guard(tool, tool_input):
    proc = subprocess.run([sys.executable, str(GUARD)],
                          input=json.dumps({"tool_name": tool, "tool_input": tool_input}),
                          capture_output=True, text=True)
    return proc.returncode


def test_guard_blocks_sensitive_reads():
    assert guard("Read", {"file_path": f"{ROOT}/golden/HVLDL/hvldl_stays.csv"}) == 2
    assert guard("Read", {"file_path": f"{ROOT}/data/input/hospice_claims.csv"}) == 2
    assert guard("Bash", {"command": "head -5 data/input/hospice_claims.csv"}) == 2
    assert guard("Bash", {"command": "python tools/parity.py DTCPAC --show-examples"}) == 2


def test_guard_blocks_legacy_edits_and_self_approval():
    assert guard("Edit", {"file_path": f"{ROOT}/legacy/sas/01_hvldl.sas",
                          "new_string": "x"}) == 2
    assert guard("Edit", {"file_path": f"{ROOT}/specs/HVLDL/spec.md",
                          "new_string": "Approved-by: agent"}) == 2


def test_guard_allows_normal_work():
    assert guard("Read", {"file_path": f"{ROOT}/data/sample/hospice_claims.csv"}) == 0
    assert guard("Read", {"file_path": f"{ROOT}/legacy/sas/02_dtc_pac.sas"}) == 0
    assert guard("Bash", {"command": "python tools/parity.py DTCPAC"}) == 0
    assert guard("Write", {"file_path": f"{ROOT}/specs/HVLDL/spec.md",
                           "content": "# Spec\n\nApproved-by:\n"}) == 0


def test_guard_blocks_windows_paths():
    win_root = str(ROOT).replace("/", "\\")
    assert guard("Read", {"file_path": f"{win_root}\\data\\input\\hospice_claims.csv"}) == 2
    assert guard("Read", {"file_path": f"{win_root}\\Golden\\HVLDL\\hvldl_stays.csv"}) == 2
    assert guard("Read", {"file_path": f"{win_root}\\examples\\solutions\\DTCPAC\\ANSWER_KEY.md"}) == 2
    assert guard("Grep", {"pattern": "x", "path": f"{win_root}\\outputs"}) == 2
    assert guard("Bash", {"command": "type data\\input\\mbsf.csv"}) == 2
    assert guard("Edit", {"file_path": f"{win_root}\\legacy\\sas\\01_hvldl.sas",
                          "new_string": "x"}) == 2
    assert guard("Read", {"file_path": f"{win_root}\\data\\sample\\mbsf.csv"}) == 0
    assert guard("Read", {"file_path": f"{win_root}\\qa_fixed\\DTCPAC\\job.py"}) == 0


def guard_env(tool, tool_input, env):
    import os
    proc = subprocess.run([sys.executable, str(GUARD)],
                          input=json.dumps({"tool_name": tool, "tool_input": tool_input}),
                          capture_output=True, text=True, env={**os.environ, **env})
    return proc.returncode


def test_guard_blocks_sas_golden_and_answer_key():
    assert guard("Read", {"file_path": f"{ROOT}/golden_sas/HVLDL/hvldl_stays.csv"}) == 2
    assert guard("Read", {"file_path": f"{ROOT}/examples/solutions/DTCPAC/ANSWER_KEY.md"}) == 2


def test_guard_independent_qa_mode():
    target = {"file_path": f"{ROOT}/qa/DTCPAC/job.py"}
    assert guard_env("Read", target, {"QA_INDEPENDENT": "0"}) == 0
    assert guard_env("Read", target, {"QA_INDEPENDENT": "1"}) == 2
    run_cmd = {"command": "python tools/run_job.py DTCPAC --src qa"}
    assert guard_env("Bash", run_cmd, {"QA_INDEPENDENT": "1"}) == 2
    fixed_cmd = {"command": "python tools/run_job.py DTCPAC --src qa_fixed"}
    assert guard_env("Bash", fixed_cmd, {"QA_INDEPENDENT": "0"}) == 0
