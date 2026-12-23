"""Does memory help? The same failures, with and without it, scored against causes we planted ourselves.

    python -m relapse bench                 every failure, both arms
    python -m relapse bench --only crash    a few of them

Each trial is a pair. First an incident to learn from, then the test incident, which is either a repeat of the same
failure or its lookalike: the same symptom with a different cause, where a careless memory would mislead.
Both arms see the same second incident. Approval is automatic here and nowhere else.
"""

from __future__ import annotations

import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from .agent import build_graph
from .memory import LocalMemory
from .shop.lab import FAULTS, Lab

CONFIG = {"recursion_limit": 80}


def run_incident(lab: Lab, fault_id: str, investigator, memory, seed: int) -> dict:
    lab.reset()
    fault = lab.inject(fault_id, seed)
    symptom = lab.wait_until_broken()
    graph = build_graph(lab, investigator, memory, InMemorySaver())
    config = {**CONFIG, "configurable": {"thread_id": "t"}}
    out = graph.invoke({"id": f"{fault_id}-{seed}-{time.time_ns()}", "symptom": symptom}, config)
    first = None
    while out.get("__interrupt__"):
        first = first or out["diagnosis"]
        out = graph.invoke(Command(resume={"approved": True, "by": "benchmark"}), config)
    fix = (first or {}).get("fix", {})
    return {"fault": fault_id, "cause_correct": bool(first) and first["cause"] == fault.cause,
            "fix_correct": bool(first) and (fix["action"], fix["service"], fix["key"]) == (fault.fix.action, fault.fix.service, fault.fix.key),
            "resolved": out["status"] == "resolved", "answer": (first or {}).get("cause"),
            "checks": sum(e["tool"] != "submit_diagnosis" for e in out["evidence"]), "seconds": round(out["seconds"], 2), **out["usage"]}


def trials(only: list[str] | None) -> list[tuple[str, str, str]]:
    """(kind, learn from, test on)"""
    ids = only or list(FAULTS)
    return [("repeat", f, f) for f in ids] + [("lookalike", FAULTS[f].lookalike, f) for f in ids if FAULTS[f].lookalike]


def summarise(rows: list[dict]) -> dict:
    mean = lambda k: round(statistics.mean(r[k] for r in rows), 4)  # noqa: E731
    return {"n": len(rows), "cause_accuracy": mean("cause_correct"), "fix_accuracy": mean("fix_correct"), "resolved": mean("resolved"),
            "mean_checks": mean("checks"), "mean_seconds": mean("seconds"), "mean_tokens": mean("tokens_in") + mean("tokens_out"),
            "mean_cost_usd": round(statistics.mean(r["cost_usd"] for r in rows), 6)}


def bench(root: Path, investigator, make_memory=lambda scope: LocalMemory(), memory_name: str = "local", only=None,
          seed: int = 1, workers: int = 3, log=print) -> dict:
    todo = trials(only)
    root.mkdir(parents=True, exist_ok=True)
    Lab(root, traffic=False)._template_db()

    def worker(w: int) -> list[dict]:
        home, rows = root / f"worker-{w}", []
        home.mkdir(exist_ok=True)
        template = home / "inventory-template.sqlite"
        if not template.exists():
            template.write_bytes((root / "inventory-template.sqlite").read_bytes())
        lab = Lab(home, traffic=False)
        try:
            for kind, learn, test in todo[w::workers]:
                memory = make_memory(f"{kind}-{learn}-{test}")
                run_incident(lab, learn, investigator, memory, seed)
                for arm, m in (("no memory", None), ("memory", memory)):
                    row = {"kind": kind, "arm": arm, "learned_from": learn, **run_incident(lab, test, investigator, m, seed + 1)}
                    rows.append(row)
                    log(f"{kind:9} {test:19} {arm:9} {'correct' if row['cause_correct'] else 'WRONG  '} {row['checks']:2} checks")
        finally:
            lab._halt()
        return rows

    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = [r for part in pool.map(worker, range(workers)) for r in part]
    summary = {kind: {arm: summarise([r for r in rows if r["kind"] == kind and r["arm"] == arm]) for arm in ("no memory", "memory")}
               for kind in ("repeat", "lookalike") if any(r["kind"] == kind for r in rows)}
    return {"investigator": investigator.name, "is_language_model": investigator.name != "scripted", "memory": memory_name,
            "date": datetime.now(UTC).strftime("%Y-%m-%d"), "seed": seed, "summary": summary, "rows": rows}


def markdown(result: dict) -> str:
    who = result["investigator"] if result["is_language_model"] else "scripted runbook (no language model)"
    lines = [f"Investigator: {who}. Memory: {result['memory']}. Date: {result['date']}. Seed: {result['seed']}.", "",
             "| Second incident | Memory | Trials | Right cause | Right fix | Resolved | Checks | Tokens | Cost |", "|---|---|---|---|---|---|---|---|---|"]
    for kind, arms in result["summary"].items():
        for arm, s in arms.items():
            state = "on" if arm == "memory" else "off"
            lines.append(f"| {kind} | {state} | {s['n']} | {s['cause_accuracy']:.0%} | {s['fix_accuracy']:.0%} | {s['resolved']:.0%} "
                         f"| {s['mean_checks']:.1f} | {s['mean_tokens']:.0f} | ${s['mean_cost_usd']:.4f} |")
    return "\n".join(lines) + "\n"


def save(result: dict, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    stem = "scripted" if not result["is_language_model"] else "".join(c if c.isalnum() else "-" for c in result["investigator"])
    (folder / f"{stem}.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    (folder / f"{stem}.md").write_text(markdown(result), encoding="utf-8")
    return folder / f"{stem}.json"
