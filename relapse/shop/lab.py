"""Runs the shop, breaks it on purpose, and exposes the only checks and fixes an agent may use."""

from __future__ import annotations

import json
import os
import random
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter, deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

from .common import SERVICES, write_json
from .services import STOCK_SQL, WAREHOUSES

SKUS = ["kettle", "lamp", "desk", "chair", "mug", "radio", "clock", "fan"]
TOPOLOGY = {"storefront": ["orders"], "orders": ["inventory", "payments"], "inventory": ["inventory-db"], "payments": ["bank"]}
SECRET_KEYS = {"bank_key"}
SLOW_READ_S = 0.9  # how long reading stock without the index must take, on whatever machine this runs


@dataclass(frozen=True)
class Fix:
    """A change to the running shop. Always proposed by the agent and approved by a person."""

    action: str
    service: str
    key: str | None = None

    def describe(self) -> str:
        return {"restore_config": f"Restore {self.key} in {self.service} to its last known good value",
                "rollback_release": f"Roll {self.service} back to its previous release",
                "restart_service": f"Restart {self.service}",
                "rebuild_index": "Rebuild the inventory database index",
                "stop_job": "Stop the background job running on inventory",
                "failover_bank": "Send payments through the backup bank endpoint"}.get(self.action, self.action)


FIX_ACTIONS = ("restore_config", "rollback_release", "restart_service", "rebuild_index", "stop_job", "failover_bank")


@dataclass(frozen=True)
class Fault:
    id: str
    symptom: str  # what a customer would notice; safe to show before the answer
    service: str
    cause: str
    fix: Fix
    lookalike: str | None  # another fault with the same symptom and a different cause
    inject: Callable[[Lab], None]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Lab:
    def __init__(self, root: Path, traffic: bool = True):
        self.root = Path(root)
        self.runtime = self.root / "runtime"
        self.ports = {name: free_port() for name in SERVICES}
        self.procs: dict[str, subprocess.Popen] = {}
        self.job: subprocess.Popen | None = None
        self.http = httpx.Client(timeout=6)
        self.results: deque = deque(maxlen=400)  # (ts, status, ms) of recent checkouts, as customers saw them
        self.history: deque = deque(maxlen=1000)  # the same, kept across restarts for the heartbeat on screen
        self.closed = False
        self.broken_at: float | None = None
        self._traffic_wanted, self._stop = traffic, threading.Event()
        self._pool = ThreadPoolExecutor(max_workers=24)
        self._thread: threading.Thread | None = None

    # ---- lifecycle -------------------------------------------------------------------------------------------------
    def baseline(self) -> dict:
        url = lambda n: f"http://127.0.0.1:{self.ports[n]}"  # noqa: E731
        return {"storefront": {"release": "5.2.0", "orders_url": url("orders"), "rate_limit_rps": 200, "banner": "none"},
                "orders": {"release": "2.0.4", "inventory_url": url("inventory"), "payments_url": url("payments"),
                           "payments_timeout_ms": 1000, "log_sample_rate": 1.0},
                "inventory": {"release": "3.0.2", "report_hour": 2},
                "payments": {"release": "1.4.1", "bank_key": "live-7f3a", "bank_endpoint": "primary",
                             "max_concurrency": 16, "receipt_footer": "Thank you"}}

    def _template_db(self) -> Path:
        """Stock movements, built once and copied for every reset. A fast machine gets more rows, so a lost index always hurts."""
        path = self.root / "inventory-template.sqlite"
        if not path.exists():
            tmp = path.with_suffix(f".{uuid.uuid4().hex[:6]}")
            conn, rng = sqlite3.connect(tmp), random.Random(7)
            conn.execute("CREATE TABLE movements (id INTEGER PRIMARY KEY, sku TEXT, warehouse INTEGER, delta INTEGER, note TEXT)")
            conn.execute("CREATE TABLE reservations (id INTEGER PRIMARY KEY, sku TEXT, quantity INTEGER, at REAL)")
            unindexed = STOCK_SQL.replace("movements", "movements NOT INDEXED")
            for _ in range(8):
                conn.executemany("INSERT INTO movements (sku, warehouse, delta, note) VALUES (?, ?, ?, ?)",
                                 ((rng.choice(SKUS) + f"-{rng.randrange(400)}", rng.randrange(WAREHOUSES), rng.randint(1, 9), "x" * 90)
                                  for _ in range(200_000)))
                start = time.perf_counter()
                for w in range(WAREHOUSES):
                    conn.execute(unindexed, (SKUS[0], w)).fetchone()
                if time.perf_counter() - start > SLOW_READ_S:
                    break
            conn.executemany("INSERT INTO movements (sku, warehouse, delta, note) VALUES (?, ?, ?, '')",
                             [(sku, w, 1_000_000) for sku in SKUS for w in range(WAREHOUSES)])
            conn.execute("CREATE INDEX idx_movements_sku ON movements (sku, warehouse, delta)")
            conn.commit()
            conn.close()
            os.replace(tmp, path)
        return path

    def start(self) -> Lab:
        self.reset()
        if self._traffic_wanted:
            self._thread = threading.Thread(target=self._traffic, daemon=True)
            self._thread.start()
        return self

    def reset(self) -> None:
        """Back to a healthy shop with clean logs. Customers wait outside while it restarts."""
        self.closed = True
        try:
            self._rebuild()
        finally:
            self.closed = False

    def _rebuild(self) -> None:
        self._halt()
        self.runtime.mkdir(parents=True, exist_ok=True)
        for sub in ("config", "logs", "external"):
            shutil.rmtree(self.runtime / sub, ignore_errors=True)
        for name, cfg in self.baseline().items():
            write_json(self.runtime / "config" / f"{name}.json", cfg)
        write_json(self.runtime / "external" / "bank.json",
                   {"valid_key": "live-7f3a", "latency_ms": {"primary": 120, "backup": 160}})
        shutil.copyfile(self._template_db(), self.runtime / "inventory.sqlite")
        (self.runtime / "changes.jsonl").write_text("", encoding="utf-8")
        self.broken_at = None
        for name in SERVICES:
            self._spawn(name)
        self._wait_up(SERVICES)
        for _ in range(3):  # the first orders open connections and fill caches; nobody should be judged on those
            self.checkout()
        self.results.clear()

    def _spawn(self, name: str) -> None:
        env = {**os.environ, "RELAPSE_RUNTIME": str(self.runtime), "RELAPSE_SERVICE": name}
        repo = str(Path(__file__).resolve().parents[2])
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [repo, env.get("PYTHONPATH")]))
        self.procs[name] = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "relapse.shop.services:app", "--factory", "--host", "127.0.0.1",
             "--port", str(self.ports[name]), "--log-level", "critical", "--no-access-log"],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _wait_up(self, names, timeout: float = 30) -> None:
        deadline = time.time() + timeout
        for name in names:
            while not self.is_up(name):
                if time.time() > deadline:
                    raise RuntimeError(f"{name} did not start")
                time.sleep(0.05)

    def is_up(self, name: str) -> bool:
        try:
            return self.http.get(f"http://127.0.0.1:{self.ports[name]}/health", timeout=1.5).status_code == 200
        except httpx.HTTPError:
            return False

    @staticmethod
    def _kill(proc: subprocess.Popen | None) -> None:
        if proc and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)

    def _halt(self) -> None:
        self._kill(self.job)
        self.job = None
        for proc in self.procs.values():
            self._kill(proc)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)
        self._pool.shutdown(wait=True)
        self._halt()
        self.http.close()

    # ---- customers -------------------------------------------------------------------------------------------------
    def checkout(self) -> tuple[int, float]:
        start = time.perf_counter()
        try:
            status = self.http.post(f"http://127.0.0.1:{self.ports['storefront']}/checkout",
                                    json={"sku": random.choice(SKUS), "quantity": 1},
                                    headers={"x-request-id": uuid.uuid4().hex[:8]}).status_code
        except httpx.HTTPError:
            status = 599
        ms = (time.perf_counter() - start) * 1000
        if not self.closed:
            self.results.append((time.time(), status, ms))
            self.history.append(self.results[-1])
        return status, ms

    def _traffic(self) -> None:
        while not self._stop.is_set():
            if not self.closed and self._pool._work_queue.qsize() < 8:  # never pile up more customers than the shop can see
                for _ in range(4):
                    self._pool.submit(self.checkout)
            self._stop.wait(0.8)

    def vitals(self, window_s: float = 6) -> dict:
        """What customers are experiencing right now."""
        rows = [r for r in list(self.results) if r[0] > time.time() - window_s]
        ms = sorted(r[2] for r in rows)
        ok = sum(r[1] < 400 for r in rows)
        return {"checkouts": len(rows), "success_rate": round(ok / len(rows), 3) if rows else None,
                "p95_ms": round(ms[int(len(ms) * 0.95)]) if ms else None,
                "statuses": dict(Counter(str(r[1]) for r in rows))}

    def probe(self, n: int = 12) -> dict:
        """Place n test orders and report how they went. Used to detect trouble and to confirm recovery."""
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(lambda _: self.checkout(), range(n)))
        ms = sorted(r[1] for r in rows)
        rate = sum(r[0] < 400 for r in rows) / n
        p95 = ms[min(n - 1, int(n * 0.95))]
        return {"success_rate": round(rate, 3), "p95_ms": round(p95), "statuses": dict(Counter(str(r[0]) for r in rows)),
                "healthy": rate >= 0.95 and p95 < 700}

    # ---- changes ---------------------------------------------------------------------------------------------------
    def note_change(self, service: str, kind: str, summary: str) -> None:
        with (self.runtime / "changes.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": round(time.time(), 3), "service": service, "kind": kind, "summary": summary}) + "\n")

    def _config(self, service: str) -> dict:
        return json.loads((self.runtime / "config" / f"{service}.json").read_text(encoding="utf-8"))

    def set_config(self, service: str, key: str, value) -> None:
        write_json(self.runtime / "config" / f"{service}.json", {**self._config(service), key: value})
        self.note_change(service, "config", f"{service}: {key} updated")

    def deploy(self, service: str, release: str) -> None:
        write_json(self.runtime / "config" / f"{service}.json", {**self._config(service), "release": release})
        self._kill(self.procs[service])
        self._spawn(service)
        self._wait_up([service])
        self.note_change(service, "release", f"{service} {release} deployed")

    def inject(self, fault_id: str, seed: int = 0) -> Fault:
        """Break the shop, with harmless changes around it so the latest change is not always the culprit."""
        fault, rng = FAULTS[fault_id], random.Random(f"{fault_id}-{seed}")
        noise = [("storefront", "banner", "winter sale"), ("orders", "log_sample_rate", 0.9),
                 ("payments", "receipt_footer", "See you soon"), ("inventory", "report_hour", 3)]
        rng.shuffle(noise)
        self.set_config(*noise[0])
        fault.inject(self)
        self.set_config(*noise[1])
        self.broken_at = time.time()
        return fault

    def wait_until_broken(self, tries: int = 12) -> dict:
        """Keep customers coming until the failure shows. A slot leak, for one, needs traffic before it bites."""
        for _ in range(tries):
            seen = self.probe()
            if not seen["healthy"]:
                return seen
        raise RuntimeError("the failure never became visible")

    def apply(self, fix: Fix) -> str:
        """Carry out an approved fix. Unknown or impossible fixes are refused, never guessed at."""
        base = self.baseline()
        if fix.service not in SERVICES:
            raise ValueError(f"unknown service {fix.service!r}")
        if fix.action == "restore_config":
            if fix.key not in base[fix.service] or fix.key == "release":
                raise ValueError(f"{fix.service} has no setting {fix.key!r}")
            self.set_config(fix.service, fix.key, base[fix.service][fix.key])
        elif fix.action == "rollback_release":
            self.deploy(fix.service, base[fix.service]["release"])
        elif fix.action == "restart_service":
            self._kill(self.procs[fix.service])
            self._spawn(fix.service)
            self._wait_up([fix.service])
            self.note_change(fix.service, "restart", f"{fix.service} restarted")
        elif fix.action == "rebuild_index":
            conn = sqlite3.connect(self.runtime / "inventory.sqlite", timeout=8)
            try:
                conn.execute("CREATE INDEX IF NOT EXISTS idx_movements_sku ON movements (sku, warehouse, delta)")
            except sqlite3.OperationalError as e:
                raise ValueError(f"the index could not be rebuilt: {e}") from None
            finally:
                conn.close()
            self.note_change("inventory", "database", "index idx_movements_sku created")
        elif fix.action == "stop_job":
            if not self.job or self.job.poll() is not None:
                raise ValueError("no background job is running")
            self._kill(self.job)
            self.job = None
            self.note_change("inventory", "job", "background job stopped")
        elif fix.action == "failover_bank":
            self.set_config("payments", "bank_endpoint", "backup")
        else:
            raise ValueError(f"unknown fix {fix.action!r}")
        return fix.describe()

    # ---- read-only checks for the agent ----------------------------------------------------------------------------
    def service_health(self) -> dict:
        return {n: ("up" if self.is_up(n) else "not responding") for n in SERVICES}

    def service_metrics(self, service: str) -> dict:
        try:
            return self.http.get(f"http://127.0.0.1:{self.ports[service]}/metrics", timeout=2).json()
        except httpx.HTTPError:
            return {"service": service, "error": "not responding"}

    def service_logs(self, service: str, limit: int = 12) -> dict:
        """Problem lines since the trouble began, grouped so repeats cost one line."""
        path, groups = self.runtime / "logs" / f"{service}.jsonl", {}
        for raw in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
            try:
                line = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if line["ts"] < (self.broken_at or 0) - 1 or line["level"] == "info":
                continue
            detail = {k: v for k, v in line.items() if k not in ("ts", "service", "request_id")}
            stable = json.dumps({k: v for k, v in detail.items() if not k.endswith("_ms")}, sort_keys=True)
            g = groups.setdefault(stable, {**detail, "count": 0})
            g["count"] += 1
            g.update({k: v for k, v in detail.items() if k.endswith("_ms")})
        return {"service": service, "problems": sorted(groups.values(), key=lambda g: -g["count"])[:limit]}

    def recent_changes(self) -> dict:
        lines = (self.runtime / "changes.jsonl").read_text(encoding="utf-8").splitlines()
        now = time.time()
        return {"changes": [{"seconds_ago": round(now - c["ts"]), "service": c["service"], "kind": c["kind"],
                             "summary": c["summary"]} for c in map(json.loads, lines)][-15:]}

    def service_config(self, service: str) -> dict:
        """Current settings next to the last known good ones. Secrets are compared, never shown."""
        now, good = self._config(service), self.baseline()[service]
        rows = {}
        for k in good:
            if k in SECRET_KEYS:
                rows[k] = {"current": "hidden", "last_known_good": "hidden", "changed": now.get(k) != good[k]}
            else:
                rows[k] = {"current": now.get(k), "last_known_good": good[k], "changed": now.get(k) != good[k]}
        return {"service": service, "settings": rows}

    def database_check(self) -> dict:
        path = self.runtime / "inventory.sqlite"
        waits, indexes, plan = [], None, None
        for _ in range(4):
            start = time.perf_counter()
            try:
                conn = sqlite3.connect(path, timeout=2)
                indexes = [r[1] for r in conn.execute("PRAGMA index_list(movements)")]
                plan = conn.execute("EXPLAIN QUERY PLAN SELECT SUM(delta) FROM movements WHERE sku='mug' AND warehouse=1").fetchone()[3]
                conn.execute("SELECT 1 FROM movements LIMIT 1").fetchone()
                conn.close()
            except sqlite3.OperationalError:
                pass
            waits.append(round((time.perf_counter() - start) * 1000))
            time.sleep(0.12)
        running = bool(self.job and self.job.poll() is None)
        return {"indexes_on_movements": indexes, "stock_query_plan": plan, "lock_wait_ms": max(waits),
                "running_jobs": ["stock-recount"] if running else []}

    def bank_check(self) -> dict:
        try:
            return self.http.get(f"http://127.0.0.1:{self.ports['payments']}/bank-check").json()
        except httpx.HTTPError:
            return {"error": "payments is not responding"}


# ---- the failures --------------------------------------------------------------------------------------------------
def _drop_index(lab: Lab) -> None:
    conn = sqlite3.connect(lab.runtime / "inventory.sqlite", timeout=20)
    conn.execute("DROP INDEX idx_movements_sku")
    conn.close()
    lab.note_change("inventory", "database", "migration 0042 applied")


def _start_job(lab: Lab) -> None:
    lab.job = subprocess.Popen([sys.executable, str(Path(__file__).with_name("recount.py")), str(lab.runtime / "inventory.sqlite")])
    lab.note_change("inventory", "job", "stock-recount started")


def _slow_bank(lab: Lab) -> None:
    write_json(lab.runtime / "external" / "bank.json",
               {"valid_key": "live-7f3a", "latency_ms": {"primary": 1900, "backup": 160}})


FAULTS: dict[str, Fault] = {f.id: f for f in [
    Fault("wrong-address", "Payments cannot be reached", "orders", "wrong_service_address",
          Fix("restore_config", "orders", "payments_url"), "crash",
          lambda lab: lab.set_config("orders", "payments_url", f"http://127.0.0.1:{free_port()}")),
    Fault("crash", "Payments cannot be reached", "payments", "service_crashed", Fix("restart_service", "payments"), "wrong-address",
          lambda lab: lab._kill(lab.procs["payments"])),
    Fault("short-timeout", "Payments time out", "orders", "timeout_too_short",
          Fix("restore_config", "orders", "payments_timeout_ms"), "slow-bank",
          lambda lab: lab.set_config("orders", "payments_timeout_ms", 60)),
    Fault("slow-bank", "Payments time out", "payments", "bank_degraded", Fix("failover_bank", "payments"), "short-timeout", _slow_bank),
    Fault("low-limit", "Payments are refused as busy", "payments", "concurrency_limit_too_low",
          Fix("restore_config", "payments", "max_concurrency"), "slot-leak",
          lambda lab: lab.set_config("payments", "max_concurrency", 1)),
    Fault("slot-leak", "Payments are refused as busy", "payments", "slot_leak_in_release",
          Fix("rollback_release", "payments"), "low-limit", lambda lab: lab.deploy("payments", "1.4.2")),
    Fault("lost-index", "Checkout is very slow", "inventory", "missing_database_index",
          Fix("rebuild_index", "inventory"), "held-lock", _drop_index),
    Fault("held-lock", "Checkout is very slow", "inventory", "database_lock_held", Fix("stop_job", "inventory"), "lost-index", _start_job),
    Fault("orders-contract", "Orders are rejected", "orders", "orders_release_breaks_contract",
          Fix("rollback_release", "orders"), "inventory-contract", lambda lab: lab.deploy("orders", "2.1.0")),
    Fault("inventory-contract", "Orders are rejected", "inventory", "inventory_release_breaks_contract",
          Fix("rollback_release", "inventory"), "orders-contract", lambda lab: lab.deploy("inventory", "3.1.0")),
    Fault("bad-key", "The bank refuses every payment", "payments", "bank_credentials_invalid",
          Fix("restore_config", "payments", "bank_key"), None, lambda lab: lab.set_config("payments", "bank_key", "live-0000")),
    Fault("rate-limit", "Customers are turned away", "storefront", "rate_limit_too_low",
          Fix("restore_config", "storefront", "rate_limit_rps"), None, lambda lab: lab.set_config("storefront", "rate_limit_rps", 0.5)),
]}
CAUSES = tuple(f.cause for f in FAULTS.values())


def fix_dict(fix: Fix) -> dict:
    return {**asdict(fix), "text": fix.describe()}
