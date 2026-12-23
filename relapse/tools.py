"""The read-only checks an investigator may run, described once for the graph, the LLM and the UI."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .shop.common import SERVICES
from .shop.lab import CAUSES, FIX_ACTIONS, Lab


@dataclass(frozen=True)
class Tool:
    name: str
    about: str
    per_service: bool
    run: Callable[[Lab, dict], dict]


TOOLS: dict[str, Tool] = {t.name: t for t in [
    Tool("service_health", "Which services answer a health check.", False, lambda lab, a: lab.service_health()),
    Tool("service_metrics", "Request counts, statuses and latency for one service over the last 10 seconds.", True,
         lambda lab, a: lab.service_metrics(a["service"])),
    Tool("service_logs", "Warnings and errors one service has logged since the trouble began, grouped with counts.", True,
         lambda lab, a: lab.service_logs(a["service"])),
    Tool("recent_changes", "Every deploy, config edit, job and restart. A recent change is a lead, not proof.", False,
         lambda lab, a: lab.recent_changes()),
    Tool("service_config", "One service's current settings and release beside the last known good ones.", True,
         lambda lab, a: lab.service_config(a["service"])),
    Tool("database_check", "Inventory database: indexes, query plan, lock wait and running jobs.", False,
         lambda lab, a: lab.database_check()),
    Tool("bank_check", "Time one harmless call to each bank endpoint.", False, lambda lab, a: lab.bank_check()),
]}


class BadRequest(ValueError):
    """The investigator asked for something that does not exist. It is told so and may try again."""


def run_tool(lab: Lab, name: str, args: dict) -> dict:
    tool = TOOLS.get(name)
    if not tool:
        raise BadRequest(f"no such check: {name}")
    if tool.per_service and args.get("service") not in SERVICES:
        raise BadRequest(f"{name} needs a service: one of {', '.join(SERVICES)}")
    return tool.run(lab, {"service": args["service"]} if tool.per_service else {})


def openai_tools() -> list[dict]:
    def spec(name, about, props, required):
        return {"type": "function", "function": {"name": name, "description": about, "parameters": {
            "type": "object", "properties": props, "required": required, "additionalProperties": False}}}

    why = {"why": {"type": "string", "description": "One short sentence: what this check will tell you."}}
    service = {"service": {"type": "string", "enum": list(SERVICES)}}
    out = [spec(t.name, t.about, {**(service if t.per_service else {}), **why}, [*(["service"] if t.per_service else []), "why"])
           for t in TOOLS.values()]
    out.append(spec("submit_diagnosis", "Finish: name the cause and propose one fix for a person to approve.", {
        "cause": {"type": "string", "enum": sorted(CAUSES)},
        **service,
        "explanation": {"type": "string", "description": "Two sentences at most, for the engineer on call."},
        "evidence": {"type": "array", "items": {"type": "string"}, "description": "Ids of the checks that prove it, such as E2."},
        "fix": {"type": "object", "additionalProperties": False, "required": ["action", "service"], "properties": {
            "action": {"type": "string", "enum": list(FIX_ACTIONS)}, **service,
            "key": {"type": "string", "description": "The setting to restore. Only for restore_config."}}},
    }, ["cause", "service", "explanation", "evidence", "fix"]))
    return out
