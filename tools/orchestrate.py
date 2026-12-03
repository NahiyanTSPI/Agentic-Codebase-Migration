"""Orchestrator: your own `driftless run`.

Moves each SAS program through the lifecycle
    new -> spec_drafted -> approved -> converted -> verified   (or failed)
by calling a coding agent headlessly, then checking the agent's work ITSELF
(spec gate, parity test). It never trusts the agent's own claim of success.

Commands:
    python tools/orchestrate.py status
    python tools/orchestrate.py analyze HCI             # agent drafts spec + parity.yaml
    python tools/orchestrate.py approve HCI --by "Your Name"   # human gate
    python tools/orchestrate.py convert HVLDL           # agent converts, we verify
    python tools/orchestrate.py convert --all           # every approved program, in dependency order
    python tools/orchestrate.py qa DTCPAC               # agentic QA review of qa/DTCPAC/job.py
    python tools/orchestrate.py qa DTCPAC --mode independent   # double programming, then review
    python tools/orchestrate.py qa DTCPAC --no-skill    # same, without the team pattern library
    python tools/orchestrate.py report                  # writes runs/STATUS.md for your manager

Options:
    --agent claude|codex   which coding agent to drive (default: claude)
    --max-attempts N       conversion retries with parity feedback (default: 3)
    --dry-run              print the agent commands instead of running them

Audit trail: every step appends a JSON line to runs/audit_log.jsonl and keeps
the agent transcript in runs/logs/.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import date, datetime, timezone

from config import (ROOT, RUNS, SPECS, dependencies, get_program,
                    load_inventory, set_status)

ANALYZE_PROMPT = """You are working in an agentic translation and QA demo repo. Follow CLAUDE.md (or AGENTS.md).
Task: ANALYZE program {pid} ({sas_path}). Do NOT write any PySpark code in this step.
1. Use the sas-analyst subagent (if available) to read {sas_path} and the data/sample files.
2. Write specs/{pid}/spec.md by copying specs/_template/spec.md and filling every section.
3. Write specs/{pid}/parity.yaml by copying specs/_template/parity.yaml.
4. Run: python tools/spec_gate.py {pid} --stage draft   and fix everything it reports.
Leave 'Approved-by:' empty. A human approves the spec.
End your answer with the line: SPEC: READY"""

CONVERT_PROMPT = """You are working in an agentic translation and QA demo repo. Follow CLAUDE.md (or AGENTS.md).
Task: CONVERT program {pid} ({sas_path}) to PySpark. Its spec is approved.
1. Read specs/{pid}/spec.md, {sas_path}, and the sas-to-pyspark skill patterns.
2. Use the converter subagent (if available) to write src/{pid}/job.py, following src/_template/job.py.
3. Loop, at most {max_iter} times:
     python tools/run_job.py {pid}
     python tools/parity.py {pid}
   Fix the code until parity prints PARITY: PASS. Use only the aggregate report; never try to read data/input, golden/ or outputs/.
4. Use the reviewer subagent (if available) to review src/{pid}/job.py against the spec. Fix blocking findings.
{feedback}
End your answer with the line: PARITY: PASS  or  PARITY: FAIL"""


def agent_command(agent: str, prompt: str) -> list[str]:
    if agent == "claude":
        # Headless Claude Code. Permissions and guard hooks come from .claude/settings.json
        return ["claude", "-p", prompt, "--output-format", "text",
                "--permission-mode", "acceptEdits", "--max-turns", "120"]
    if agent == "codex":
        # Headless Codex CLI. Check flags with `codex exec --help` for your version.
        return ["codex", "exec", "--full-auto", prompt]
    raise SystemExit(f"unknown agent {agent}")


def git_sha() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return ""


def audit(event: dict) -> None:
    RUNS.mkdir(exist_ok=True)
    event = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "git_sha": git_sha(), **event}
    with (RUNS / "audit_log.jsonl").open("a") as f:
        f.write(json.dumps(event) + "\n")


def run_agent(agent: str, prompt: str, pid: str, step: str, attempt: int,
              dry_run: bool, env_extra: dict | None = None) -> int:
    cmd = agent_command(agent, prompt)
    if dry_run:
        print(f"\n[dry-run] {pid} {step} attempt {attempt}:")
        print("  " + " ".join(cmd[:2]) + ' "<prompt>" ' + " ".join(cmd[3:]))
        print("  prompt:\n    " + prompt.replace("\n", "\n    "))
        return 0
    if shutil.which(cmd[0]) is None:
        raise SystemExit(f"'{cmd[0]}' is not installed or not on PATH")
    log_dir = RUNS / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = log_dir / f"{stamp}_{pid}_{step}_{attempt}.log"
    print(f"[{pid}] {step} (attempt {attempt}) running {agent}... log: {log_path.relative_to(ROOT)}")
    t0 = time.time()
    env = {**os.environ, **(env_extra or {})}
    with log_path.open("w") as log:
        proc = subprocess.run(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                              text=True, timeout=60 * 45, env=env)
    audit({"program_id": pid, "step": step, "agent": agent, "attempt": attempt,
           "exit_code": proc.returncode, "seconds": round(time.time() - t0, 1),
           "log": str(log_path.relative_to(ROOT))})
    return proc.returncode


def run_tool(args: list[str]) -> tuple[int, str]:
    proc = subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True,
                          text=True, timeout=60 * 20)
    return proc.returncode, proc.stdout + proc.stderr


# ----------------------------------------------------------------- commands
def cmd_status(_args) -> None:
    rows = load_inventory()
    print(f"{'program':8} {'status':13} {'complexity':10} {'depends_on':10} description")
    for r in rows:
        print(f"{r['program_id']:8} {r['status']:13} {r['complexity']:10} "
              f"{r['depends_on'] or '-':10} {r['description']}")


def cmd_analyze(args) -> None:
    targets = ([r["program_id"] for r in load_inventory() if r["status"] == "new"]
               if args.all else [args.program_id])
    for pid in targets:
        prog = get_program(pid)
        prompt = ANALYZE_PROMPT.format(pid=pid, sas_path=prog["sas_path"])
        run_agent(args.agent, prompt, pid, "analyze", 1, args.dry_run)
        if args.dry_run:
            continue
        code, out = run_tool(["tools/spec_gate.py", pid, "--stage", "draft"])
        print(out.strip())
        status = "spec_drafted" if code == 0 else "failed"
        set_status(pid, status)
        audit({"program_id": pid, "step": "spec_gate_draft", "result": status})


def cmd_approve(args) -> None:
    pid = args.program_id
    spec = SPECS / pid / "spec.md"
    if not spec.exists():
        raise SystemExit(f"{spec} not found. Run analyze first.")
    text = spec.read_text()
    line = f"Approved-by: {args.by} {date.today().isoformat()}"
    if "Approved-by:" in text:
        text = "\n".join(line if l.startswith("Approved-by:") else l for l in text.splitlines()) + "\n"
    else:
        text = text.rstrip() + "\n\n" + line + "\n"
    spec.write_text(text)
    code, out = run_tool(["tools/spec_gate.py", pid, "--stage", "approved"])
    print(out.strip())
    if code != 0:
        raise SystemExit("Approval recorded but gate still blocked. Fix the spec first.")
    set_status(pid, "approved")
    audit({"program_id": pid, "step": "approve", "approved_by": args.by})


def topo_order(pids: list[str]) -> list[str]:
    ordered, seen = [], set()

    def visit(p):
        if p in seen:
            return
        seen.add(p)
        for d in dependencies(p):
            if d in pids:
                visit(d)
        ordered.append(p)
    for p in pids:
        visit(p)
    return ordered


def cmd_convert(args) -> None:
    if args.all:
        targets = topo_order([r["program_id"] for r in load_inventory()
                              if r["status"] == "approved"])
    else:
        targets = [args.program_id]

    for pid in targets:
        prog = get_program(pid)
        # Gate 1: spec must be approved
        code, out = run_tool(["tools/spec_gate.py", pid, "--stage", "approved"])
        if code != 0:
            print(out.strip())
            print(f"[{pid}] skipped: spec gate blocked")
            continue
        # Gate 2: upstream programs must be verified
        not_ready = [d for d in dependencies(pid) if get_program(d)["status"] != "verified"]
        if not_ready:
            print(f"[{pid}] skipped: upstream not verified yet: {not_ready}")
            continue

        feedback = ""
        final = "failed"
        for attempt in range(1, args.max_attempts + 1):
            prompt = CONVERT_PROMPT.format(pid=pid, sas_path=prog["sas_path"],
                                           max_iter=3, feedback=feedback)
            run_agent(args.agent, prompt, pid, "convert", attempt, args.dry_run)
            if args.dry_run:
                final = "dry-run"
                break
            # Independent verification: we run the job and the parity test ourselves
            code, out = run_tool(["tools/run_job.py", pid])
            if code == 0:
                code, out = run_tool(["tools/parity.py", pid])
            print(out.strip()[-1500:])
            audit({"program_id": pid, "step": "parity", "attempt": attempt,
                   "result": "PASS" if code == 0 else "FAIL",
                   "report": f"reports/{pid}/parity.json"})
            if code == 0:
                final = "verified"
                break
            set_status(pid, "converted")
            feedback = ("5. The orchestrator re-ran the parity test and it FAILED. "
                        "Aggregate report (no data values):\n" + out.strip()[-3000:])
        if final != "dry-run":
            set_status(pid, final)
            print(f"[{pid}] final status: {final}")


QA_REVIEW_PROMPT = """You are working in an agentic translation and QA demo repo. Follow CLAUDE.md (or AGENTS.md).
Task: QA REVIEW of the analyst program qa/{pid}/job.py against specs/{pid}/spec.md.
Use the qa-reviewer subagent if available. Never edit qa/{pid}/job.py.
1. Baseline: python tools/run_job.py {pid} --src qa   then   python tools/parity.py {pid}
2. Find the root cause of every discrepancy (aggregate report only, never --show-examples).
3. Copy to qa_fixed/{pid}/job.py and fix ONE bug at a time, re-running
   python tools/run_job.py {pid} --src qa_fixed   and   python tools/parity.py {pid}   after each fix.
4. Write reports/{pid}/qa_findings.md (summary table, one section per bug with evidence, latent risks, final status).
{extra}
End your answer with the line: QA: <n> bugs found, final parity PASS   (or FAIL)"""

QA_INDEPENDENT_PROMPT = """You are working in an agentic translation and QA demo repo. Follow CLAUDE.md (or AGENTS.md).
Task: INDEPENDENT PROGRAMMING (double programming, phase 1) of {pid}.
You may NOT read or run anything under qa/ (it is blocked). Build your own version from the spec:
1. Read specs/{pid}/spec.md (and legacy/sas/ if useful). Write src/{pid}/job.py from src/_template/job.py.
2. Loop python tools/run_job.py {pid} and python tools/parity.py {pid} until PARITY: PASS.
End your answer with the line: PARITY: PASS  or  PARITY: FAIL"""


def _skills_dir():
    return ROOT / ".claude" / "skills"


def cmd_qa(args) -> None:
    pid = args.program_id
    hidden = ROOT / ".claude" / "_skills_hidden"
    if args.no_skill and _skills_dir().exists() and not args.dry_run:
        _skills_dir().rename(hidden)
        print("[qa] team pattern library hidden for this run (--no-skill)")
    try:
        extra = ""
        if args.mode == "independent":
            prompt = QA_INDEPENDENT_PROMPT.format(pid=pid)
            run_agent(args.agent, prompt, pid, "qa_independent", 1, args.dry_run,
                      env_extra={"QA_INDEPENDENT": "1"})
            if not args.dry_run:
                code, out = run_tool(["tools/run_job.py", pid])
                if code == 0:
                    code, out = run_tool(["tools/parity.py", pid])
                print(out.strip()[-800:])
                audit({"program_id": pid, "step": "qa_independent_parity",
                       "result": "PASS" if code == 0 else "FAIL"})
            extra = (f"5. Phase 2 of double programming: your own independent version is in src/{pid}/job.py "
                     "and passes parity. Compare its logic with the analyst code to explain each difference.")
        prompt = QA_REVIEW_PROMPT.format(pid=pid, extra=extra)
        run_agent(args.agent, prompt, pid, "qa_review", 1, args.dry_run)
        if args.dry_run:
            return
        # Independent check of the agent's work: the corrected copy must pass parity
        fixed = ROOT / "qa_fixed" / pid / "job.py"
        if fixed.exists():
            code, out = run_tool(["tools/run_job.py", pid, "--src", "qa_fixed"])
            if code == 0:
                code, out = run_tool(["tools/parity.py", pid])
            result = "PASS" if code == 0 else "FAIL"
        else:
            result, out = "NO_FIXED_COPY", ""
        print(out.strip()[-800:])
        print(f"[{pid}] QA corrected copy parity: {result}")
        print(f"[{pid}] findings: reports/{pid}/qa_findings.md")
        audit({"program_id": pid, "step": "qa_fixed_parity", "result": result,
               "no_skill": bool(args.no_skill), "mode": args.mode})
    finally:
        if hidden.exists():
            hidden.rename(_skills_dir())


def cmd_report(_args) -> None:
    rows = load_inventory()
    counts = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    lines = ["# SAS migration status", f"Generated {datetime.now():%Y-%m-%d %H:%M}", "",
             "| status | programs |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in sorted(counts.items())]
    lines += ["", "| program | status | complexity | last parity |", "|---|---|---|---|"]
    for r in rows:
        rep = ROOT / "reports" / r["program_id"] / "parity.json"
        last = json.loads(rep.read_text())["status"] if rep.exists() else "-"
        lines.append(f"| {r['program_id']} | {r['status']} | {r['complexity']} | {last} |")
    RUNS.mkdir(exist_ok=True)
    (RUNS / "STATUS.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def main() -> None:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--agent", choices=["claude", "codex"], default="claude")
    common.add_argument("--max-attempts", type=int, default=3)
    common.add_argument("--dry-run", action="store_true")

    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)

    sub.add_parser("status").set_defaults(fn=cmd_status)
    sub.add_parser("report").set_defaults(fn=cmd_report)
    for name, fn in (("analyze", cmd_analyze), ("convert", cmd_convert)):
        p = sub.add_parser(name, parents=[common])
        p.add_argument("program_id", nargs="?")
        p.add_argument("--all", action="store_true")
        p.set_defaults(fn=fn)
    p = sub.add_parser("qa", parents=[common])
    p.add_argument("program_id")
    p.add_argument("--mode", choices=["review", "independent"], default="review")
    p.add_argument("--no-skill", action="store_true",
                   help="hide the team pattern library for this run (a 'cold' agent)")
    p.set_defaults(fn=cmd_qa)
    p = sub.add_parser("approve", parents=[common])
    p.add_argument("program_id")
    p.add_argument("--by", required=True)
    p.set_defaults(fn=cmd_approve)

    args = ap.parse_args()
    if args.command in ("analyze", "convert") and not (args.all or args.program_id):
        ap.error("give a program_id or --all")
    args.fn(args)


if __name__ == "__main__":
    main()
