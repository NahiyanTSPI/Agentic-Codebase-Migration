# Breakdown: how to build this yourself

This guide explains each building block in the order you would build it for
a real project, why it exists, and what to change for your environment.

## The core idea in one paragraph
An AI agent is good at translating code and bad at knowing when it is
wrong. So you never ask "is this conversion right?" You ask the original
system: run SAS and PySpark on the same input and compare the outputs. The
agent iterates until they match, and a script (not the agent) decides that
they match. Everything else (specs, gates, subagents, audit log) exists to
make that loop safe, repeatable, and reviewable.

---

## Build order

### Step 1. Inventory (half a day)
`inventory.csv`: one row per SAS program with `depends_on`, `complexity`,
`status`. In a real project, generate it by scanning the SAS code base:
which datasets each program reads (`set`, `merge`, `from`) and writes
(`data out.x`, `create table`). Dependencies decide conversion order.

Complexity rule of thumb:
- low: PROC SORT, simple DATA step filters, PROC SQL
- medium: RETAIN, FIRST./LAST., MERGE, PROC MEANS/FREQ
- high: macros generating code, LAG in conditions, arrays, hash objects, PROC
  REPORT/TABULATE, statistical PROCs (LOGISTIC, MIXED, PHREG)

Start the pilot with 2 low, 2 medium, 1 high.

### Step 2. Golden outputs (the most important step)
For each program, run the ORIGINAL SAS on a fixed input snapshot and export
every output table:
```sas
proc export data=out.hvldl_stays
    outfile="/secure/golden/HVLDL/hvldl_stays.csv" dbms=csv replace;
run;
```
Rules:
- Freeze the input snapshot. SAS and PySpark must read identical data.
- Export dates as ISO (`format service_date yymmdd10.;`) to make comparison easy.
- Write down SAS options that affect output (`missing=`, `options validvarname`).
- Pick inputs that hit edge cases: missing values, ties, empty groups,
  leap years, year boundaries. Real data usually has them; check.

### Step 3. Parity harness (`tools/parity.py`)
Compares PySpark output to golden by key. Design choices that matter:
- Compare by **keys**, not row order (Spark has no stable order).
- Normalize both sides the same way: blanks vs nulls (SAS has no character
  null), true/false vs 1/0, numeric tolerance for floating point.
- Report **aggregates only** by default: row counts, rows only on one side,
  duplicate keys, per-column mismatch counts, blank counts, max numeric
  difference. That report is safe to hand to an agent. Values are behind a
  `--show-examples` flag for humans.
- Self-test the harness: reference solutions must PASS and a known bug must
  FAIL (`tests/test_solutions.py`). A test that cannot fail proves nothing.

Off-the-shelf alternatives: `datacompy` (pandas and Spark), `chispa` (Spark
DataFrame equality for unit tests). The homemade version here is ~200 lines
so you can see and control exactly what the agent receives.

### Step 4. Job contract (`src/_template/job.py`, `tools/spark_io.py`)
Every converted program is a pure function:
```python
INPUTS = {"hospice_claims": "raw:hospice_claims", "hospice_revenue": "raw:hospice_revenue"}
OUTPUTS = ["hvldl_stays", "hvldl_provider"]
def run(spark, inputs): ... return {"hvldl_stays": df1, "hvldl_provider": df2}
```
No paths or table names inside the job. `spark_io.py` decides where inputs
come from (local CSV, golden upstream, Databricks tables). This is what makes
the same code testable on a laptop and deployable to Databricks, and it lets
you test each program against the SAS version of its upstream inputs.

### Step 5. Spec template and spec gate (`specs/_template`, `tools/spec_gate.py`)
The spec is the contract between the analyst step, the human, and the
converter. Required sections include "SAS Semantics To Preserve", because
that is where conversions fail. The gate blocks:
- missing sections, leftover TODO/TBD placeholders
- fewer than 3 Given/When/Then acceptance criteria
- missing `parity.yaml` or keys
- conversion without a human `Approved-by:` line

Run it locally, in the orchestrator, and in CI so it cannot be skipped.

### Step 6. Agent configuration
- `CLAUDE.md` / `AGENTS.md`: workflow, hard data rules, code rules, the exact
  commands the agent may run. Keep it short; agents follow short rules better.
- Subagents (`.claude/agents/`): separate roles so each has a focused prompt
  and only the tools it needs. The reviewer is read-only on purpose.
- Skill (`.claude/skills/sas-to-pyspark/`): the pattern library. This is
  your team's accumulated knowledge. Every time a conversion fails parity for
  a new reason, add a pattern. After a few dozen programs it becomes the most
  valuable file in the repo.
- Guardrails (`.claude/settings.json` + `.claude/hooks/guard.py`): deny rules
  for built-in tools, plus a hook that also inspects shell commands. The hook
  exits with code 2 to block a call and explain why.

### Step 7. Orchestrator (`tools/orchestrate.py`)
A loop over the inventory. For each program it:
1. checks the spec gate and that upstream programs are verified
2. calls the agent headlessly (`claude -p ...` or `codex exec ...`)
3. re-runs the job and parity **itself** (never trusts the agent's claim)
4. on failure, retries with the aggregate report as feedback
5. writes status to `inventory.csv` and every event to `runs/audit_log.jsonl`

Extensions you may want later:
- git worktrees (`git worktree add ../wt-HCI -b migrate/HCI`) to run
  several programs in parallel
- open a PR automatically per program (`gh pr create`) with the spec, code,
  and parity report
- cost tracking: `claude -p --output-format json` returns usage you can log

### Step 8. CI (`.github/workflows/ci.yml`)
On every pull request: spec gate for all approved programs, harness self-
test, parity tests. Required status checks in GitHub make the gates
non-optional. This replaces "governance by platform" with "governance by CI".

---

## Moving to Databricks

What changes is only the plumbing in `tools/spark_io.py` and where the
parity check runs.

1. **Inputs and outputs become tables**
   ```python
   def read_raw(spark, name):
       return spark.table(f"{CATALOG}.raw.{name}")
   def write_output(df, pid, name):
       df.write.mode("overwrite").saveAsTable(f"{CATALOG}.migrated.{name}")
   ```
2. **Golden outputs become tables too.** Load the SAS exports into
   `{CATALOG}.golden.<name>` once. Parity then compares two tables inside
   Databricks.
3. **Run the job and parity where the data is.** Options:
   - Databricks Connect from your machine (code runs locally, Spark runs in
     the workspace). Check your workspace's docs for using it with serverless
     compute.
   - A Databricks job (defined with Databricks Asset Bundles) that runs
     `run_job.py` + `parity.py` and writes only the aggregate JSON report
     somewhere the agent can read.
4. **Keep the agent outside the data.** The agent edits code in the repo and
   triggers the job; it only reads the aggregate report back. That is the
   same boundary as in the demo, enforced by workspace permissions instead of
   a local hook.
5. **Spark settings**: Databricks serverless runs with ANSI SQL mode on by
   default (stricter casts and overflow errors). Test locally with
   `spark.sql.ansi.enabled=true` to catch differences early.

---

## Reusing this for other migrations

The kit is not SAS-specific. Swap three things:

| Migration | Legacy files | Golden output from | Pattern library about |
|---|---|---|---|
| SQL Server stored procedures to dbt or PySpark | `.sql` procs | running the procs on a snapshot | T-SQL NULL rules, temp tables, cursors, collation |
| R scripts to Python | `.R` | running R and saving outputs | 1-based indexing, factor handling, NA semantics, `dplyr` to pandas |
| Excel/VBA reports to Python | workbooks | the existing report files | formula evaluation, rounding, date serials |
| Informatica / SSIS to PySpark | exported mappings | target tables from a run | lookup caching, router logic, type coercion |
| Stata to Python (research) | `.do` files | `.dta` outputs | missing value ordering (also "largest" in Stata), `egen`, `by:` |

Everything else (inventory, spec gate, job contract, parity harness,
orchestrator, audit log, CI) stays the same.

---

## A two-week pilot plan

| Days | Goal | Output |
|---|---|---|
| 1 to 2 | Pick 5 to 10 programs, export golden outputs from SAS | `golden/`, inventory |
| 3 to 4 | Adapt `spark_io.py` to your environment, run the harness self-test | green self-test |
| 5 to 7 | Analyze all pilot programs, review and approve specs | approved specs |
| 8 to 10 | Convert with Claude Code (and Codex on the same programs if you want a comparison) | verified programs |
| 11 to 12 | Collect metrics, update the pattern library | `runs/STATUS.md`, metrics |
| 13 to 14 | Write up results and recommendation | memo for your manager |

Metrics worth reporting:
- first-attempt parity pass rate, and pass rate after retries
- human time per program (spec review + code review + fixes)
- agent cost per program (tokens from the JSON output)
- failure reasons, grouped by pattern ID (tells you what to teach the skill)
- comparison with a manual conversion of one similar program

## Known limits of the demo
- Golden files are produced by a pandas re-implementation, because SAS is
  not available here. Real golden files must come from SAS.
- Local CSV I/O via pandas is fine for demo sizes only.
- The guard hook works for Claude Code. Codex relies on its own sandbox.
- No parallel worktrees, PR automation, or cost tracking yet (see Step 7).
