"""The control room: runs the shop, starts incidents, streams everything the UI shows and takes the human decision."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import os
import random
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import BaseModel, Field

from .agent import build_graph
from .investigators import from_env
from .memory import LocalMemory, symptom_text
from .shop.common import SERVICES
from .shop.lab import FAULTS, TOPOLOGY, Lab, fix_dict

log = logging.getLogger("relapse")
ROOT = Path(__file__).resolve().parent.parent


class BreakRequest(BaseModel):
    fault: str | None = None  # None picks one at random


class Decision(BaseModel):
    approved: bool
    by: str = Field("visitor", max_length=60)
    reason: str = Field("", max_length=300)


class Busy(RuntimeError):
    pass


class ControlRoom:
    """One shop, one incident at a time. All state changes go through here under a lock."""

    def __init__(self, lab: Lab, investigator, memory, daily_limit: int = 0):
        self.lab, self.investigator, self.memory, self.daily_limit = lab, investigator, memory, daily_limit
        self.lock = threading.RLock()
        self.current: dict | None = None
        self.past: list[dict] = []
        self.health = dict.fromkeys(SERVICES, "up")
        self.memory_view: list[dict] = memory.all()
        self.started: list[float] = []
        self.version = 0
        self.resetting = False
        self._graph = self._config = None
        self._stop = threading.Event()
        threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self) -> None:
        while not self._stop.wait(1.5):
            try:
                self.health = self.lab.service_health()
            except Exception:  # the watcher must outlive a restart or a reset
                log.debug("health sweep failed", exc_info=True)

    def close(self) -> None:
        self._stop.set()
        self.lab.stop()

    def _emit(self, kind: str, data: dict) -> None:
        with self.lock:
            self.current["events"].append({"n": len(self.current["events"]), "at": round(time.time() - self.current["at"], 1), "kind": kind, **data})
            self.version += 1

    def _set(self, status: str) -> None:
        with self.lock:
            self.current["status"] = status
            self.version += 1

    def start(self, fault_id: str | None) -> str:
        with self.lock:
            if self.resetting:
                raise Busy("the shop is restarting")
            if self.current and self.current["status"] not in ("resolved", "unresolved"):
                raise Busy("an incident is already open")
            now = time.time()
            self.started = [t for t in self.started if t > now - 86_400]
            if self.daily_limit and len(self.started) >= self.daily_limit:
                raise Busy("this demo has reached its daily limit of incidents")
            self.started.append(now)
            fault = FAULTS[fault_id or random.choice(list(FAULTS))]
            used = bool(self.current or self.past)
            self._archive()
            self.current = {"id": f"inc-{int(now * 1000)}", "at": now, "status": "breaking", "symptom": fault.symptom, "fault": fault.id, "events": []}
            self.version += 1
            incident_id = self.current["id"]
        threading.Thread(target=self._run, args=(fault.id, used), daemon=True).start()
        return incident_id

    def _guard(self, work) -> None:
        try:
            work()
        except Exception as e:
            log.exception("incident failed")
            self._emit("gave_up", {"reason": f"The agent stopped: {type(e).__name__}. The shop can be reset."})
            self._set("unresolved")

    def _run(self, fault_id: str, used: bool) -> None:
        def work():
            if used:  # an earlier fix can mask the next failure: a shop on the backup bank does not notice a slow primary
                self.lab.reset()
            self.lab.inject(fault_id, seed=random.randrange(10_000))
            symptom = self.lab.wait_until_broken()
            self._emit("detected", {**symptom, "text": symptom_text(symptom)})
            self._graph = build_graph(self.lab, self.investigator, self.memory, InMemorySaver(), self._emit)
            self._config = {"recursion_limit": 80, "configurable": {"thread_id": self.current["id"]}}
            self._set("investigating")
            self._advance({"id": self.current["id"], "symptom": symptom})

        self._guard(work)

    def _advance(self, step) -> None:
        out = self._graph.invoke(step, self._config)
        self.memory_view = self.memory.all()
        with self.lock:
            self.current["checks"] = sum(e["tool"] != "submit_diagnosis" for e in out.get("evidence", []))
            self.current["seconds"] = round(out.get("seconds", 0), 2)
            self.current["usage"] = out.get("usage", {})
            self.current["used_memory"] = bool(out.get("recalled"))
        self._set(out["status"])

    def decide(self, incident_id: str, decision: Decision) -> None:
        with self.lock:
            if not self.current or self.current["id"] != incident_id:
                raise KeyError(incident_id)
            if self.current["status"] != "awaiting_approval":
                raise Busy("this incident is not waiting for a decision")
            self._set("repairing" if decision.approved else "investigating")  # a second click now finds nothing to decide
        threading.Thread(target=self._guard, args=(lambda: self._advance(Command(resume=decision.model_dump())),), daemon=True).start()

    def _archive(self) -> None:
        if self.current:
            self.past = [self.current, *self.past][:20]
            self.current = None

    def reset(self) -> None:
        with self.lock:
            if self.resetting or (self.current and self.current["status"] in ("breaking", "investigating", "repairing")):
                raise Busy("wait for the agent to pause before resetting the shop")
            self._archive()
            self.resetting = True
            self.version += 1
        try:
            self.lab.reset()
        finally:
            with self.lock:
                self.resetting = False
                self.version += 1

    def forget(self) -> None:
        with self.lock:
            self.memory.clear()
            self.memory_view = []
            self.version += 1

    def pulse(self, seconds: int = 90) -> list[dict]:
        """One point per second: how many checkouts worked, how many failed, and the slowest."""
        now, bins = int(time.time()), {}
        for ts, status, ms in list(self.lab.history):
            b = bins.setdefault(int(ts) - now, [0, 0, 0])
            b[0 if status < 400 else 1] += 1
            b[2] = max(b[2], ms)
        return [{"t": t, "ok": b[0], "bad": b[1], "ms": round(b[2])} for t, b in sorted(bins.items()) if t > -seconds]

    @staticmethod
    def _public(incident: dict | None) -> dict | None:
        """The planted cause stays hidden until the incident is over."""
        if not incident:
            return None
        out = {k: v for k, v in incident.items() if k != "fault"}
        if incident["status"] in ("resolved", "unresolved"):
            fault = FAULTS[incident["fault"]]
            out["truth"] = {"fault": fault.id, "cause": fault.cause, "service": fault.service, "fix": fix_dict(fault.fix), "lookalike": fault.lookalike}
        return out

    def view(self) -> dict:
        with self.lock:
            brain = {"name": self.investigator.name, "is_language_model": self.investigator.name != "scripted"}
            return {"version": self.version, "investigator": brain, "resetting": self.resetting or self.lab.closed,
                    "memory": {"kind": self.memory.name, "incidents": self.memory_view}, "services": self.health, "topology": TOPOLOGY,
                    "vitals": self.lab.vitals(), "pulse": self.pulse(), "current": self._public(self.current), "past": [self._public(p) for p in self.past]}


def make_memory(root: Path):
    """Cognee when it is installed, unless RELAPSE_MEMORY says otherwise."""
    wanted = os.getenv("RELAPSE_MEMORY") or ("cognee" if importlib.util.find_spec("cognee") else "local")
    if wanted == "cognee":
        from .cognee_memory import CogneeMemory
        return CogneeMemory(root / "cognee")
    return LocalMemory(root / "memory.sqlite")


def create_app(root: Path | None = None, investigator=None, memory=None) -> FastAPI:
    root = Path(root or os.getenv("RELAPSE_DATA", ROOT / "data"))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        root.mkdir(parents=True, exist_ok=True)
        lab = await asyncio.to_thread(Lab(root).start)
        app.state.room = ControlRoom(lab, investigator or from_env(), memory or make_memory(root), int(os.getenv("RELAPSE_DAILY_LIMIT", "0")))
        yield
        await asyncio.to_thread(app.state.room.close)

    app = FastAPI(title="Relapse", lifespan=lifespan)

    def room() -> ControlRoom:
        return app.state.room

    def attempt(work, *args):
        try:
            return work(*args)
        except Busy as e:
            raise HTTPException(409, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, f"not found: {e.args[0]}") from e

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/state")
    def state():
        return room().view()

    @app.get("/api/stream")
    async def stream():
        async def events():
            while True:
                yield f"data: {json.dumps(await asyncio.to_thread(room().view))}\n\n"
                seen = room().version
                for _ in range(10):  # a change is pushed within 0.1 s; otherwise the pulse refreshes every second
                    await asyncio.sleep(0.1)
                    if room().version != seen:
                        break

        return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/symptoms")
    def symptoms():
        groups: dict[str, list[str]] = {}
        for f in FAULTS.values():
            groups.setdefault(f.symptom, []).append(f.id)
        return [{"symptom": s, "faults": ids} for s, ids in groups.items()]

    @app.post("/api/incidents", status_code=202)
    def start(body: BreakRequest):
        return {"id": attempt(room().start, body.fault)}

    @app.post("/api/incidents/{incident_id}/decision", status_code=202)
    def decide(incident_id: str, body: Decision):
        attempt(room().decide, incident_id, body)
        return {"accepted": True}

    @app.post("/api/reset")
    def reset():
        attempt(room().reset)
        return {"reset": True}

    @app.delete("/api/memory")
    def forget():
        room().forget()
        return {"cleared": True}

    @app.get("/api/benchmarks")
    def benchmarks():
        files = sorted((ROOT / "results").glob("*.json"))
        return [{k: v for k, v in json.loads(f.read_text(encoding="utf-8")).items() if k != "rows"} for f in files]

    dist = ROOT / "web" / "dist"
    if dist.is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/")
        def index():
            return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
    return app
