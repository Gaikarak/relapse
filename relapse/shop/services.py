"""The shop: storefront -> orders -> inventory and payments, as four real HTTP services.

A failure here is a real one. A missing index makes SQLite scan the table, a held lock blocks readers, a bad timeout
cuts off a call that would have succeeded. Nothing in this file knows which failure is being injected.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import time

import httpx
from fastapi import Request

from .common import LiveJson, Service, fail, runtime_dir


def storefront() -> Service:
    s = Service("storefront")
    client = httpx.AsyncClient()
    bucket = {"tokens": 5.0, "at": time.monotonic()}

    @s.app.post("/checkout")
    async def checkout(request: Request):
        cfg, body = s.config.get(), await request.json()
        rid, now = request.headers.get("x-request-id", "-"), time.monotonic()
        rate = cfg["rate_limit_rps"]
        bucket["tokens"] = min(max(rate, 1), bucket["tokens"] + (now - bucket["at"]) * rate)
        bucket["at"] = now
        if bucket["tokens"] < 1:
            s.log("warn", "checkout rejected", request_id=rid, status=429)
            return fail(429, "too many requests")
        bucket["tokens"] -= 1
        start = time.perf_counter()
        try:
            r = await client.post(cfg["orders_url"] + "/orders", json=body, headers={"x-request-id": rid}, timeout=5)
        except httpx.HTTPError as e:
            s.log("error", "orders call failed", request_id=rid, error=type(e).__name__)
            return fail(502, "orders unavailable")
        ms = round((time.perf_counter() - start) * 1000)
        if r.status_code >= 400:
            s.log("error", "checkout failed", request_id=rid, status=r.status_code, duration_ms=ms)
            return fail(r.status_code, "checkout failed")
        s.log("info", "checkout ok", request_id=rid, duration_ms=ms)
        return r.json()

    return s


# Refusing a connection is instant on Linux and takes seconds on Windows. A short connect limit makes both the same failure.
CANNOT_CONNECT = (httpx.ConnectError, httpx.ConnectTimeout)


def orders() -> Service:
    s = Service("orders")
    client = httpx.AsyncClient()

    @s.app.post("/orders")
    async def create(request: Request):
        cfg, body = s.config.get(), await request.json()
        headers = {"x-request-id": request.headers.get("x-request-id", "-")}
        rid = headers["x-request-id"]
        field = "qty" if s.release == "2.1.0" else "quantity"  # 2.1.0 renamed the field without telling inventory
        try:
            r = await client.post(cfg["inventory_url"] + "/reserve", headers=headers, timeout=httpx.Timeout(4, connect=0.4),
                                  json={"sku": body["sku"], field: body["quantity"]})
        except CANNOT_CONNECT:
            s.log("error", "could not connect to inventory", request_id=rid)
            return fail(502, "inventory unavailable")
        except httpx.HTTPError as e:
            s.log("error", "inventory call failed", request_id=rid, error=type(e).__name__)
            return fail(504 if isinstance(e, httpx.TimeoutException) else 502, "inventory unavailable")
        if r.status_code >= 400:
            s.log("error", "inventory refused the reservation", request_id=rid, upstream_status=r.status_code)
            return fail(503 if r.status_code == 503 else 500, "reservation failed")
        start = time.perf_counter()
        try:
            p = await client.post(cfg["payments_url"] + "/charge", headers=headers,
                                  json={"amount": 100 * body["quantity"]}, timeout=httpx.Timeout(cfg["payments_timeout_ms"] / 1000, connect=0.4))
        except CANNOT_CONNECT:
            s.log("error", "could not connect to payments", request_id=rid)
            return fail(502, "payments unavailable")
        except httpx.TimeoutException:
            s.log("error", "payments call timed out", request_id=rid,
                  waited_ms=round((time.perf_counter() - start) * 1000))
            return fail(504, "payment timed out")
        except httpx.HTTPError as e:
            s.log("error", "payments call failed", request_id=rid, error=type(e).__name__)
            return fail(502, "payments unavailable")
        if p.status_code >= 400:
            s.log("error", "payments refused the charge", request_id=rid, upstream_status=p.status_code)
            return fail(p.status_code, "payment failed")
        s.log("info", "order placed", request_id=rid)
        return {"order_id": rid, "status": "placed"}

    return s


# Stock is the sum of a product's movements in each warehouse: instant with the index, a table scan per warehouse without.
STOCK_SQL = "SELECT COALESCE(SUM(delta), 0) FROM movements WHERE sku = ? AND warehouse = ?"
WAREHOUSES = 12


def inventory() -> Service:
    s = Service("inventory")
    db_path = runtime_dir() / "inventory.sqlite"

    def reserve(sku: str, quantity: int) -> int:
        conn = sqlite3.connect(db_path, timeout=1.5)
        conn.execute("PRAGMA synchronous=OFF")  # the shop is rebuilt on every reset, so a slow disk must not look like a failure
        try:
            stock = sum(conn.execute(STOCK_SQL, (sku, w)).fetchone()[0] for w in range(WAREHOUSES))
            if stock >= quantity:
                with conn:
                    conn.execute("INSERT INTO reservations (sku, quantity, at) VALUES (?, ?, ?)", (sku, quantity, time.time()))
            return stock
        finally:
            conn.close()

    @s.app.post("/reserve")
    async def reserve_route(request: Request):
        body, rid = await request.json(), request.headers.get("x-request-id", "-")
        required = ["sku", "quantity"] + (["warehouse_id"] if s.release == "3.1.0" else [])
        missing = [f for f in required if f not in body]
        if missing:
            s.log("error", "request validation failed", request_id=rid, missing=missing, received=sorted(body))
            return fail(422, "validation failed")
        start = time.perf_counter()
        try:
            stock = await asyncio.to_thread(reserve, body["sku"], body["quantity"])
        except sqlite3.OperationalError:
            s.log("error", "database operation failed", request_id=rid, db_ms=round((time.perf_counter() - start) * 1000))
            return fail(503, "inventory database unavailable")
        ms = round((time.perf_counter() - start) * 1000)
        s.log("warn" if ms > 250 else "info", "slow reservation" if ms > 250 else "reserved", request_id=rid, db_ms=ms)
        return {"reserved": True} if stock >= body["quantity"] else fail(409, "out of stock")

    return s


def payments() -> Service:
    s = Service("payments")
    bank_state = LiveJson(runtime_dir() / "external" / "bank.json")  # the outside world: not ours to configure
    slots = {"used": 0, "served": 0}

    def gauge():
        s.gauges.update(slots_in_use=slots["used"], slots_max=s.config.get()["max_concurrency"])

    gauge()

    async def call_bank(cfg: dict) -> tuple[int, int]:
        bank = bank_state.get()
        delay = bank["latency_ms"][cfg["bank_endpoint"]]
        await asyncio.sleep(delay / 1000)
        return (200 if cfg["bank_key"] == bank["valid_key"] else 401), delay

    @s.app.post("/charge")
    async def charge(request: Request):
        cfg, rid = s.config.get(), request.headers.get("x-request-id", "-")
        deadline = time.monotonic() + 0.1
        while slots["used"] >= cfg["max_concurrency"]:
            if time.monotonic() > deadline:
                gauge()
                s.log("error", "no free payment slot", request_id=rid)
                return fail(503, "payments busy")
            await asyncio.sleep(0.01)
        slots["used"] += 1
        slots["served"] += 1
        gauge()
        leak = s.release == "1.4.2" and slots["served"] % 2 == 0  # 1.4.2 forgets to hand back every second slot
        try:
            status, _ = await call_bank(cfg)
        finally:
            if not leak:
                slots["used"] -= 1
            gauge()
        if status != 200:
            s.log("error", "bank refused the call", request_id=rid, bank_status=status)
            return fail(502, "bank error")
        s.log("info", "charge completed", request_id=rid, endpoint=cfg["bank_endpoint"])
        return {"charged": True}

    @s.app.get("/bank-check")
    async def bank_check():
        """Time one call to each bank endpoint. Read-only: nothing is charged."""
        bank, cfg, out = bank_state.get(), s.config.get(), {}
        for name, delay in bank["latency_ms"].items():
            start = time.perf_counter()
            await asyncio.sleep(delay / 1000)
            out[name] = {"ms": round((time.perf_counter() - start) * 1000), "in_use": name == cfg["bank_endpoint"]}
        return out

    return s


def app():
    """uvicorn factory: RELAPSE_SERVICE picks which service this process is."""
    return {"storefront": storefront, "orders": orders, "inventory": inventory,
            "payments": payments}[os.environ["RELAPSE_SERVICE"]]().app
