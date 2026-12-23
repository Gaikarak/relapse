"""The incident workflow as a LangGraph graph.

recall -> investigate (one check per step) -> approve (waits for a person) -> repair -> verify -> remember
                ^------------------------------- rejected, or the fix did not work -------'
"""

from __future__ import annotations

import operator
import time
from collections.abc import Callable
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .memory import Memory, symptom_text
from .shop.common import SERVICES
from .shop.lab import CAUSES, FIX_ACTIONS, Fix, Lab
from .tools import BadRequest, run_tool

MAX_CHECKS = 18
MAX_FIXES = 2
MAX_TOKENS = 80_000
VERIFY_ORDERS = 40  # enough to exhaust leaking slots again, so a restart cannot pass for a cure


class Incident(TypedDict, total=False):
    id: str
    symptom: dict
    recalled: list[dict]
    evidence: Annotated[list[dict], operator.add]  # every check and what it returned, in order
    diagnosis: dict | None
    decision: dict | None
    attempts: Annotated[list[dict], operator.add]  # fixes that were carried out, and whether the shop recovered
    usage: dict
    seconds: float  # time spent investigating; waiting for a person is not counted
    status: str  # investigating, awaiting_approval, resolved, unresolved


def check_diagnosis(args: dict, evidence: list[dict]) -> dict:
    """Refuse a diagnosis that is malformed or cites a check that was never run."""
    fix = args.get("fix") if isinstance(args.get("fix"), dict) else {}
    if args.get("cause") not in CAUSES:
        raise BadRequest("cause is not one of the allowed causes")
    if args.get("service") not in SERVICES or fix.get("service") not in SERVICES:
        raise BadRequest(f"service must be one of {', '.join(SERVICES)}")
    if fix.get("action") not in FIX_ACTIONS:
        raise BadRequest(f"fix.action must be one of {', '.join(FIX_ACTIONS)}")
    if fix["action"] == "restore_config" and not fix.get("key"):
        raise BadRequest("restore_config needs fix.key, the setting to restore")
    ran = {e["id"] for e in evidence if e["tool"] != "submit_diagnosis" and "error" not in e["result"]}
    cited = [e for e in args.get("evidence") or [] if isinstance(e, str)]
    if not cited or not set(cited) <= ran:
        raise BadRequest(f"evidence must cite checks that were run: {', '.join(sorted(ran)) or 'none yet'}")
    clean = Fix(fix["action"], fix["service"], fix.get("key") if fix["action"] == "restore_config" else None)
    return {"cause": args["cause"], "service": args["service"], "explanation": str(args.get("explanation", ""))[:600], "evidence": cited,
            "fix": {"action": clean.action, "service": clean.service, "key": clean.key, "text": clean.describe()}}


def build_graph(lab: Lab, investigator, memory: Memory | None, checkpointer, emit: Callable[[str, dict], Any] = lambda kind, data: None):
    def recall(state: Incident) -> dict:
        found = memory.recall(state["symptom"]) if memory else []
        emit("recalled", {"incidents": found})
        return {"recalled": found, "status": "investigating", "usage": {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}, "seconds": 0.0}

    def investigate(state: Incident) -> dict:
        start = time.perf_counter()
        checks = [e for e in state.get("evidence", []) if e["tool"] != "submit_diagnosis"]
        if len(checks) >= MAX_CHECKS or state["usage"]["tokens_in"] + state["usage"]["tokens_out"] >= MAX_TOKENS:
            return give_up("The investigation reached its limit without proof.")
        move = investigator.next_move({"evidence": [], "attempts": [], **state})
        usage = {k: v + move.usage.get(k, 0) for k, v in state["usage"].items()}
        if move.tool == "give_up":
            return {**give_up(move.why), "usage": usage}
        entry = {"id": f"E{len(state.get('evidence', [])) + 1}", "tool": move.tool, "args": move.args, "why": move.why}
        diagnosis = None
        try:
            if move.tool == "submit_diagnosis":
                diagnosis = check_diagnosis(move.args, state.get("evidence", []))
                entry["result"] = {"accepted": True}
            else:
                entry["result"] = run_tool(lab, move.tool, move.args)
        except BadRequest as e:
            entry["result"] = {"error": str(e)}
        seconds = state["seconds"] + time.perf_counter() - start
        if diagnosis:
            emit("diagnosis", {**diagnosis, "usage": usage, "seconds": round(seconds, 2)})
        else:
            emit("check", {**entry, "ms": round((time.perf_counter() - start) * 1000), "usage": usage})
        return {"evidence": [entry], "usage": usage, "seconds": seconds, "diagnosis": diagnosis,
                "status": "awaiting_approval" if diagnosis else "investigating"}

    def give_up(reason: str) -> dict:
        emit("gave_up", {"reason": reason})
        return {"status": "unresolved", "diagnosis": None}

    def approve(state: Incident) -> dict:
        decision = interrupt({"fix": state["diagnosis"]["fix"]})  # the run is checkpointed here until a person answers
        if decision.get("approved") is True:
            emit("approved", {"by": decision.get("by", "unknown")})
            return {"decision": decision}
        reason = str(decision.get("reason") or "no reason given")[:300]
        emit("rejected", {"by": decision.get("by", "unknown"), "reason": reason})
        return {"decision": decision, "diagnosis": None, "status": "investigating",
                "attempts": [{"fix": state["diagnosis"]["fix"], "outcome": "rejected"}],
                "evidence": [feedback(state, {"rejected_by_person": reason})]}

    def feedback(state: Incident, result: dict) -> dict:
        d = state["diagnosis"]
        return {"id": f"E{len(state['evidence']) + 1}", "tool": "submit_diagnosis", "why": "", "result": result,
                "args": {k: d[k] for k in ("cause", "service", "explanation", "evidence")} | {"fix": {k: d["fix"][k] for k in ("action", "service", "key")}}}

    def repair(state: Incident) -> dict:
        fix = state["diagnosis"]["fix"]
        try:
            emit("repairing", {"fix": fix["text"]})
            lab.apply(Fix(fix["action"], fix["service"], fix["key"]))
        except ValueError as e:
            emit("repair_refused", {"reason": str(e)})
        return {}

    def verify(state: Incident) -> dict:
        lab.probe(4)  # let requests that were already in flight drain first
        after = lab.probe(VERIFY_ORDERS)
        emit("verified", {"recovered": after["healthy"], **after})
        attempt = {"fix": state["diagnosis"]["fix"], "outcome": "recovered" if after["healthy"] else "still broken"}
        if after["healthy"]:
            return {"attempts": [attempt], "status": "resolved"}
        carried_out = sum(a["outcome"] != "rejected" for a in state.get("attempts", [])) + 1
        return {"attempts": [attempt], "status": "unresolved" if carried_out >= MAX_FIXES else "investigating",
                "evidence": [feedback(state, {"fix_did_not_work": after})]}

    def remember(state: Incident) -> dict:
        d, by_id = state["diagnosis"], {e["id"]: e for e in state["evidence"]}
        if memory:
            memory.remember({"id": state["id"], "symptom": state["symptom"], "symptom_text": symptom_text(state["symptom"]),
                             "cause": d["cause"], "service": d["service"], "explanation": d["explanation"], "fix_text": d["fix"]["text"],
                             "checks": [{"tool": by_id[i]["tool"], "args": by_id[i]["args"]} for i in d["evidence"]],
                             "steps": sum(e["tool"] != "submit_diagnosis" for e in state["evidence"]),
                             "seconds": round(state["seconds"], 2), "tokens": state["usage"]["tokens_in"] + state["usage"]["tokens_out"], "at": time.time()})
            emit("remembered", {"cause": d["cause"]})
        return {}

    after_check = {"investigating": "investigate", "awaiting_approval": "approve", "unresolved": END}
    g = StateGraph(Incident)
    for node in (recall, investigate, approve, repair, verify, remember):
        g.add_node(node.__name__, node)
    g.add_edge(START, "recall")
    g.add_edge("recall", "investigate")
    g.add_conditional_edges("investigate", lambda s: s["status"], after_check)
    g.add_conditional_edges("approve", lambda s: "repair" if s["diagnosis"] else "investigate", ["repair", "investigate"])
    g.add_edge("repair", "verify")
    g.add_conditional_edges("verify", lambda s: s["status"], {"resolved": "remember", "investigating": "investigate", "unresolved": END})
    g.add_edge("remember", END)
    return g.compile(checkpointer=checkpointer)
