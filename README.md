# Agentic Translation and Agentic QA: demo repo

Two working demos on **synthetic Medicare Part A and Part B data**, for the
Data Science and Analytics team presentation:

1. **Agentic Translation:** an AI agent translates a SAS quality measure
   program (Hospice Visits in the Last Days of Life, HVLDL) into PySpark. A
   script, not the agent, proves the output matches SAS.
2. **Agentic QA:** an AI agent acts as the second programmer in double
   programming. It reviews an analyst's PySpark version of Home Health
   Discharge to Community (DTC-PAC), finds the bugs, and proves each fix.

> **Disclaimer.** All data is 100% synthetic. Measure logic is a simplified
> demo version inspired by public CMS specifications (HQRP, HH QRP, HHVBP).
> It is NOT official CMS measure code.

![Agentic QA flow](docs/img/5_agentic_qa_flow.png)

## What is in the box

| Path | What it is |
|---|---|
| `data/input/` | 20,000 synthetic beneficiaries, 10 RIF-style files (MBSF, hospice, home health, inpatient, SNF, outpatient, carrier). See `docs/DATA.md` |
| `legacy/sas/` | SAS programs: import, HVLDL, DTC-PAC, export golden. **You run these on the SAS server** (`docs/RUN_SAS.md`) |
| `specs/HVLDL`, `specs/DTCPAC` | The measure specs (the contract every implementation follows) + parity config |
| `golden/` | Expected outputs. Ships with the pandas reference; replace with real SAS output |
| `qa/DTCPAC/job.py` | The analyst's PySpark code under QA review (it has bugs) |
| `src/` | Where the agent writes its translation (empty at start) |
| `tools/` | Data generator, parity test, spec gate, orchestrator, SAS comparison |
| `.claude/` | Claude Code agents (converter, reviewer, qa-reviewer), skill (SAS + claims patterns SP-01 to SP-19), guard hook, slash commands |
| `CLAUDE.md`, `AGENTS.md` | Rules for Claude Code and for Codex |
| `examples/solutions/` | **Presenter only.** Reference answers + QA answer key. Agents are blocked from it |
| `docs/` | `DEMO_SCRIPT.md` (start here), `RUN_SAS.md`, `ASKSAGE.md`, `DATA.md`, `ARCHITECTURE.md` (5 diagrams), `BREAKDOWN.md` |

## Quickstart

Prerequisites: Python 3.10 to 3.12, Java 17+ (for Spark), and Claude Code
(through Ask Sage, see `docs/ASKSAGE.md`) or Codex.

```bash
unzip agentic-demo.zip && cd agentic-demo
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
git init && git add . && git commit -m "Demo baseline"

make selftest        # reference answers PASS, analyst QA code FAILS, guardrails work
make status
```

The data and pandas golden files are already included. `make data`
regenerates them identically (fixed seed).

## The experiments (details in `docs/DEMO_SCRIPT.md`)

| Step | Command | Result to capture |
|---|---|---|
| 1. Real SAS golden files | run `legacy/sas/run_all.sas`, then `python tools/compare_golden.py --promote` | SAS and pandas agree |
| 2. Demo 1 Translation | `make demo-translate` | agent's PySpark matches SAS, parity PASS |
| 3. Demo 2 QA, cold | `make demo-qa-cold` | bugs found without team knowledge |
| 4. Demo 2 QA, with knowledge | `make demo-qa` | bugs found with the pattern library |
| 5. Optional | `make demo-qa-independent` | true double programming |

Without `make`: see the commands inside the `Makefile`.

## Guardrails (same as with real PHI)
- The agent never reads `data/input/`, `golden/`, `outputs/`, or the
  answer key. It sees code, specs, a 20-row sample, and **aggregate** parity
  reports (counts and rates, no rows, no IDs). A hook enforces this.
- Humans approve specs; the agent cannot.
- The orchestrator never trusts the agent's "PASS": it re-runs the job and
  the parity test itself and logs every step to `runs/audit_log.jsonl`.

## Already verified on the synthetic data

| Check | Result |
|---|---|
| Reference PySpark vs. independent pandas reference | 0 mismatches, both measures, all columns |
| Analyst DTC-PAC code (4 planted bugs) | 1,799 stays instead of 1,518; all 30 agency rates wrong; max error 16.6 pts |
| Each planted bug alone | detectable by the parity test |
| All 4 bugs fixed | parity PASS (no hidden fifth bug) |

## Moving to CMS Databricks
Only `tools/spark_io.py` changes (tables instead of CSV). See `docs/BREAKDOWN.md`.
