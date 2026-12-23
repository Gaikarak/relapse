"""Plumbing shared by the four shop services: live config, JSON logs and request metrics."""

from __future__ import annotations

import json
import os
import time
import uuid
from collections import deque
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

SERVICES = ("storefront", "orders", "inventory", "payments")


def runtime_dir() -> Path:
    return Path(os.environ["RELAPSE_RUNTIME"])


def write_json(path: Path, value) -> None:
    """Replace a file atomically. Windows refuses while a reader has it open, so retry briefly."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(value, indent=2), encoding="utf-8")
    for attempt in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 39:
                raise
            time.sleep(0.01)


class LiveJson:
    """A JSON file re-read when it changes, so a config edit takes effect without a restart."""

    def __init__(self, path: Path):
        self.path, self._stamp, self._value = path, None, {}

    def get(self) -> dict:
        try:
            info = self.path.stat()
            stamp = (info.st_mtime_ns, info.st_ino)  # two quick writes can share a timestamp, but not a file
            if stamp != self._stamp:
                self._value, self._stamp = json.loads(self.path.read_text(encoding="utf-8")), stamp
        except (OSError, json.JSONDecodeError):
            pass  # mid-replace: keep the last good value
        return self._value


class Service:
    """One shop service: a FastAPI app plus its config, log file and rolling metrics."""

    def __init__(self, name: str):
        self.name = name
        self.config = LiveJson(runtime_dir() / "config" / f"{name}.json")
        self.release = self.config.get()["release"]  # fixed for the life of the process, like a real deploy
        self.log_path = runtime_dir() / "logs" / f"{name}.jsonl"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.samples: deque = deque(maxlen=600)
        self.gauges: dict = {}
        self.app = FastAPI(title=name, docs_url=None, redoc_url=None)
        self._routes()

    def log(self, level: str, message: str, **fields) -> None:
        line = {"ts": round(time.time(), 3), "service": self.name, "level": level, "message": message, **fields}
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")

    def _routes(self) -> None:
        @self.app.middleware("http")
        async def measure(request: Request, call_next):
            if request.method == "GET":
                return await call_next(request)
            start = time.perf_counter()
            response = await call_next(request)
            self.samples.append((time.time(), response.status_code, (time.perf_counter() - start) * 1000))
            return response

        @self.app.get("/health")
        async def health():
            return {"service": self.name, "status": "up", "release": self.release}

        @self.app.get("/metrics")
        async def metrics(window_s: float = 10):
            rows = [s for s in self.samples if s[0] > time.time() - window_s]
            ms = sorted(r[2] for r in rows)
            statuses: dict[str, int] = {}
            for r in rows:
                statuses[str(r[1])] = statuses.get(str(r[1]), 0) + 1
            pick = lambda q: round(ms[min(len(ms) - 1, int(len(ms) * q))], 1) if ms else None  # noqa: E731
            return {"service": self.name, "window_s": window_s, "requests": len(rows), "statuses": statuses,
                    "p50_ms": pick(0.5), "p95_ms": pick(0.95), **self.gauges}


def fail(status: int, error: str, **extra) -> JSONResponse:
    return JSONResponse({"error": error, **extra}, status_code=status)
