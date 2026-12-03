# Demo-day script: experiments to run beforehand, and what to capture

Run every experiment at least once BEFORE the meeting and save the evidence.
Slides use screenshots from these runs; the live moment is optional.

## Before the meeting (allow about 2 hours in total)

### 0. Setup (15 min)
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # Java 17+ needed for Spark
git init && git add . && git commit -m "Demo baseline"
make selftest                            # references PASS, analyst code FAILS
```
Set up Claude Code through Ask Sage (docs/ASKSAGE.md), open `claude` once in
this folder and accept the trust prompt.

### 1. SAS golden files (30 min, on the SAS remote desktop)
Follow docs/RUN_SAS.md, then `python tools/compare_golden.py --promote`.
**Capture:** SAS log end, the PROC PRINT of hospice rates, and the
compare_golden PASS output.

### 2. Demo 1, Agentic Translation: HVLDL (15 to 30 min)
```bash
make demo-translate-dry      # capture: the prompt and the gate check
make demo-translate          # the real run
```
The orchestrator checks the spec gate, runs the agent headlessly, then
re-runs the job and the parity test itself.

**Capture:**
- `legacy/sas/01_hvldl.sas` side by side with the agent's `src/HVLDL/job.py`
  (the `# SAS:` comments make the mapping visible)
- `reports/HVLDL/parity.md` showing PASS on both outputs
- if the first attempt failed: the failing report and the retry (this is a
  GREAT slide, because it shows the loop working)
- `runs/audit_log.jsonl` lines for the run
- elapsed time per attempt (in the audit log, `seconds`)

### 3. Demo 2, Agentic QA: DTC-PAC (30 to 45 min)
Run it twice for an honest comparison:
```bash
make demo-qa-cold                 # agent WITHOUT the team pattern library
# save reports/DTCPAC/qa_findings.md as qa_findings_cold.md, then reset:
rm -rf qa_fixed reports/DTCPAC
make demo-qa                      # agent WITH the team pattern library
```
Optional, if time: `make demo-qa-independent` (true double programming:
the agent first writes its own version from the spec without seeing the
analyst's code).

Score each run against `examples/solutions/DTCPAC/ANSWER_KEY.md`
(presenter only). Count a bug as found when the findings name the right logic
AND the corrected copy fixes it.

**Capture:**
- the baseline parity report of the analyst code (every agency's rate wrong)
- `reports/DTCPAC/qa_findings.md` summary table
- the final parity PASS of `qa_fixed/DTCPAC/job.py`
- your scorecard: cold run vs. with-knowledge run (found X of 4 each)

### 4. Optional: Codex comparison
```bash
git checkout -b codex-trial
python tools/orchestrate.py convert HVLDL --agent codex
```

## Numbers already verified (synthetic data, default seed)

| Fact | Value |
|---|---|
| Beneficiaries / claim lines | 20,000 / about 300,000 rows across 10 files |
| HVLDL stays in period / in denominator | 1,474 / 1,085 |
| DTC-PAC stays in period / in denominator | 1,518 / 1,181 |
| Analyst code with 4 bugs | 1,799 stays instead of 1,518; all 30 agencies wrong; max error 16.6 pts |
| Smallest bug | 5 of 1,518 stays (December discharge, January death) |
| Reference PySpark vs. pandas reference | 0 mismatches on all columns |

## The live moment (optional, 60 seconds)
Lowest risk: show the parity test, not the agent.
```bash
python tools/run_job.py DTCPAC --src qa && python tools/parity.py DTCPAC     # FAIL
python tools/run_job.py DTCPAC --src qa_fixed && python tools/parity.py DTCPAC   # PASS
```
Each run takes about 20 to 40 seconds on a laptop. Have screenshots ready in
case the network or laptop misbehaves.

## Talking points that keep you credible
- "Synthetic data, simplified demo logic, not our official measure code."
- "The agent never saw a data row. It worked from code, the spec, and counts."
- "A script decides PASS, not the agent. The orchestrator re-checks every claim."
- Show the cold vs. with-knowledge result honestly, including misses.
