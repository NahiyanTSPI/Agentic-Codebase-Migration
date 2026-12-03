# Architecture

This kit rebuilds the Driftless idea ("specs in, verified software out") with
tools you own: Git, a coding agent (Claude Code or Codex), Python scripts, and
CI. Each Driftless feature maps to a file you can read and change.

| Driftless feature | This kit |
|---|---|
| Platform / task board | `inventory.csv` (+ GitHub Issues or Jira if you want a board) |
| BA Agent (shape) | `sas-analyst` subagent writes `specs/<PID>/spec.md` |
| Spec gate (block, not warn) | `tools/spec_gate.py` + human `approve` step + CI |
| Orchestrator (`driftless run`) | `tools/orchestrate.py` calling `claude -p` or `codex exec` |
| Builder agent (ship) | `converter` subagent + `sas-to-pyspark` skill |
| Verify | `tools/parity.py` vs SAS golden output, then `reviewer` subagent |
| Audit trail | `runs/audit_log.jsonl`, agent logs, Git history, PRs |
| Dashboard | `tools/orchestrate.py report` writes `runs/STATUS.md` |

## 1. Agentic Translation flow (SAS to PySpark)

```mermaid
flowchart TD
    A[SAS program in legacy/] --> B[Inventory row<br/>status: new]
    B --> C[ANALYZE<br/>sas-analyst subagent]
    C --> D[specs/PID/spec.md<br/>specs/PID/parity.yaml]
    D --> E{Spec gate<br/>draft}
    E -- blocked --> C
    E -- open --> F[HUMAN REVIEW<br/>edit spec, answer open questions]
    F --> G[orchestrate.py approve<br/>adds Approved-by]
    G --> H{Spec gate<br/>approved}
    H -- blocked --> F
    H -- open --> I{Upstream programs<br/>verified?}
    I -- no --> W[Wait for upstream]
    I -- yes --> J[CONVERT<br/>converter subagent<br/>writes src/PID/job.py]
    J --> K[run_job.py<br/>run PySpark on same input]
    K --> L[parity.py<br/>compare with SAS golden]
    L -- FAIL, attempts left --> M[Aggregate report fed back<br/>no row values]
    M --> J
    L -- FAIL, no attempts left --> X[status: failed<br/>human investigates]
    L -- PASS --> N[reviewer subagent<br/>read-only review]
    N --> O[Pull request<br/>spec + code + parity report]
    O --> P{CI gates<br/>spec gate + parity tests}
    P -- pass --> Q[Human merges<br/>status: verified]
    P -- fail --> J
```

Image version: [`docs/img/1_end_to_end_flow.png`](img/1_end_to_end_flow.png)


## 1b. Agentic QA flow (double programming)

The analyst's program is checked against the SAS golden output. When parity
fails, the QA agent explains each discrepancy and proves each fix, one bug at
a time. In independent mode it first writes its own version from the spec
without seeing the analyst's code (the guard hook enforces this).

```mermaid
flowchart TD
    S[Optional independent mode:<br/>agent writes its own version<br/>from the spec, qa/ blocked]
    A[Analyst PySpark code<br/>qa/DTCPAC/job.py] --> B[run_job + parity<br/>vs SAS golden]
    B --> C{PASS?}
    C -- yes --> Z[Human sign-off]
    C -- no --> D[QA agent reads aggregate report,<br/>spec, and code]
    S -.-> D
    D --> E[Hypothesis: root cause<br/>in one function]
    E --> F[Fix ONE bug in a copy<br/>qa_fixed/DTCPAC/job.py]
    F --> G[Re-run parity]
    G -- still FAIL --> D
    G -- PASS --> J[qa_findings.md:<br/>bug, spec rule, evidence, fix]
    J --> K[Orchestrator re-runs the<br/>fixed copy independently]
    K --> L[Human reviews findings<br/>and merges the fix]

    classDef agent fill:#e3f2e1,stroke:#3a7d34,color:#1b3d18
    classDef check fill:#e6eefb,stroke:#2f5fa8,color:#132c55
    classDef human fill:#fff4d6,stroke:#a07800,color:#4a3800
    class D,E,F,J,S agent
    class B,C,G,K check
    class Z,L human
```

Image version: [`docs/img/5_agentic_qa_flow.png`](img/5_agentic_qa_flow.png)

## 2. Status lifecycle for one program

```mermaid
stateDiagram-v2
    [*] --> new
    new --> spec_drafted: analyze + draft gate passes
    new --> failed: draft gate blocked
    spec_drafted --> approved: human approve + approved gate passes
    approved --> converted: agent wrote code, parity failed (retrying)
    converted --> verified: parity PASS
    approved --> verified: parity PASS on first attempt
    converted --> failed: out of attempts
    failed --> new: human fixes and resets
    verified --> [*]
```

Image version: [`docs/img/2_status_lifecycle.png`](img/2_status_lifecycle.png)


## 3. Data boundary (why the agent never sees PHI)

```mermaid
flowchart LR
    S5[src/PID/job.py<br/>written by agent]
    D1[(data/input<br/>real or PHI data)]
    T1[run_job.py]
    D3[(outputs<br/>PySpark results)]
    D2[(golden<br/>SAS results)]
    T2[parity.py]
    S4[reports/PID/parity.md<br/>counts and rates only]
    A1[Agent reads report<br/>and fixes code]

    S5 -- code --> T1
    D1 -- rows --> T1
    T1 -- rows --> D3
    D3 -- rows --> T2
    D2 -- rows --> T2
    T2 -- aggregates only --> S4
    S4 --> A1
    A1 -. edits .-> S5

    classDef agent fill:#e3f2e1,stroke:#3a7d34,color:#1b3d18
    classDef blocked fill:#fbe3e1,stroke:#b03a2e,color:#5a1a14
    classDef tool fill:#e6eefb,stroke:#2f5fa8,color:#132c55
    class S5,S4,A1 agent
    class D1,D2,D3 blocked
    class T1,T2 tool
```

Image version: [`docs/img/3_data_boundary.png`](img/3_data_boundary.png)


Green: the agent can read and write. Red: the agent is blocked (guard hook +
deny rules). Blue: scripts the agent may run; they touch the data, the agent
does not. Also readable by the agent: `legacy/` SAS files, `specs/`, and
`data/sample/` (20 synthetic rows).

The agent writes code and runs `run_job.py` and `parity.py`. Those scripts
read the data; the agent only gets back row counts, mismatch counts per
column, blank counts, and max numeric differences. Never record values, never
key IDs. On Databricks the same split holds: the job runs in the workspace,
and only the aggregate report leaves it.

## 4. Orchestrator retry loop

```mermaid
sequenceDiagram
    participant O as orchestrate.py
    participant A as Coding agent (claude -p / codex exec)
    participant R as run_job.py
    participant P as parity.py
    participant L as runs/audit_log.jsonl
    O->>O: spec gate (approved) + upstream verified?
    O->>A: CONVERT prompt (attempt 1)
    A->>R: run job
    A->>P: check parity, fix, repeat (inner loop)
    A-->>O: exits and claims PASS
    O->>R: re-run job independently
    O->>P: re-run parity independently
    P-->>O: FAIL + aggregate report
    O->>L: log attempt 1 FAIL
    O->>A: CONVERT prompt + report (attempt 2)
    A-->>O: exits
    O->>R: re-run
    O->>P: re-run
    P-->>O: PASS
    O->>L: log attempt 2 PASS
    O->>O: status = verified
```

Image version: [`docs/img/4_orchestrator_retry_loop.png`](img/4_orchestrator_retry_loop.png)


The orchestrator never trusts the agent's own "PASS". It always re-runs the
job and the parity check itself.

## 5. Key design decisions

1. **Parity against real SAS output is the acceptance test.** Unit tests the
   agent writes for itself can share its misunderstanding. The SAS output
   cannot.
2. **Each program is tested against SAS-produced upstream inputs** (golden
   mode). A bug in an upstream program cannot hide or cause a bug in the next one. A separate chain
   test (`run_job.py --upstream converted`) checks the whole pipeline.
3. **Jobs are pure functions** (`run(spark, inputs) -> outputs`). The same
   code runs locally on CSV and on Databricks on tables; only `spark_io.py`
   changes.
4. **Humans own two gates:** approving the spec and merging the PR. Agents
   cannot approve their own specs (the guard hook blocks it).
5. **Agent-agnostic.** `CLAUDE.md` and `AGENTS.md` carry the same rules, so
   you can compare Claude Code and Codex on identical programs.
