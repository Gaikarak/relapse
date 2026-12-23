"""What the agent remembers: incidents a person approved a fix for and the shop then recovered from. Nothing else.

An investigation stores the symptom, the cause and the checks that proved it. Recall matches on symptoms only, since
that is all anyone knows when an incident begins, so a lookalike can and does come back. The agent must re-prove it.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Protocol

WORDS = {"429": "customers are turned away with 429", "500": "orders are rejected with 500", "502": "a call to another service fails, 502",
         "503": "a service says it is busy, 503", "504": "calls time out with 504"}


def symptom_text(symptom: dict) -> str:
    bad = sorted((s for s in symptom["statuses"] if s != "200"), key=lambda s: -symptom["statuses"][s])
    parts = [WORDS.get(s, f"requests fail with {s}") for s in bad]
    if (symptom["p95_ms"] or 0) >= 700:
        parts.append("checkout is very slow")
    return "; ".join(parts) or "checkout is unhealthy"


def _features(symptom: dict) -> set[str]:
    return {s for s in symptom["statuses"] if s != "200"} | ({"slow"} if (symptom["p95_ms"] or 0) >= 700 else set())


def similarity(a: dict, b: dict) -> float:
    x, y = _features(a), _features(b)
    return round(len(x & y) / len(x | y), 2) if x | y else 0.0


class Memory(Protocol):
    name: str

    def recall(self, symptom: dict, k: int = 3) -> list[dict]: ...
    def remember(self, incident: dict) -> None: ...
    def all(self) -> list[dict]: ...
    def clear(self) -> None: ...


class LocalMemory:
    """SQLite and set overlap on symptoms. No key, no model, and the baseline that Cognee is compared with."""

    name = "local"

    def __init__(self, path: Path | str = ":memory:"):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS incidents (id TEXT PRIMARY KEY, body TEXT NOT NULL)")

    def all(self) -> list[dict]:
        with self._lock:
            return [json.loads(r[0]) for r in self._db.execute("SELECT body FROM incidents ORDER BY rowid DESC")]

    def remember(self, incident: dict) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO incidents VALUES (?, ?)", (incident["id"], json.dumps(incident)))

    def recall(self, symptom: dict, k: int = 3) -> list[dict]:
        best: dict[str, dict] = {}
        for past in self.all():  # newest first, one per cause: three copies of the same incident teach nothing extra
            score = similarity(symptom, past["symptom"])
            if score >= 0.5 and score > best.get(past["cause"], {}).get("similarity", 0):
                best[past["cause"]] = {**past, "similarity": score}
        return sorted(best.values(), key=lambda p: -p["similarity"])[:k]

    def clear(self) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM incidents")
