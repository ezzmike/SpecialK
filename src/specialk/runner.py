"""One durable claim per mode and market. Never submit on recovery."""

import json
import re
import sqlite3
import time
import uuid
from decimal import Decimal

from .api import Rejected, payload

# Missing state must block further signed entries until reconciliation succeeds.
_UNRESOLVED = "json_extract(data, '$.state') IS NOT 'closed'"


class Journal:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS runs(
            mode TEXT, ticker TEXT, data TEXT NOT NULL, PRIMARY KEY(mode,ticker))""")

        self.db.execute("""CREATE INDEX IF NOT EXISTS runs_by_start
            ON runs(mode, json_extract(data, '$.started'))""")
        self.db.execute(f"""CREATE INDEX IF NOT EXISTS unresolved_by_start
            ON runs(mode, json_extract(data, '$.started')) WHERE {_UNRESOLVED}""")

    def blocks_claim(self, mode, ticker):
        if self.db.execute(
            "SELECT 1 FROM runs WHERE mode=? AND ticker=?", (mode, ticker)
        ).fetchone():
            return True
        if mode == "paper":
            return False
        outstanding = self.db.execute(
            f"SELECT 1 FROM runs WHERE mode=? AND {_UNRESOLVED} LIMIT 1", (mode,)
        )
        return outstanding.fetchone() is not None

    def rows(self, mode, *, limit=-1, outstanding_only=False):
        state_filter = f" AND {_UNRESOLVED}" if outstanding_only else ""
        return [
            json.loads(x[0])
            for x in self.db.execute(
                f"""SELECT data FROM runs WHERE mode=?{state_filter}
                    ORDER BY json_extract(data, '$.started') DESC, rowid DESC LIMIT ?""",
                (mode, limit),
            )
        ]

    def save(self, r, *, new=False):
        with self.db:
            self.db.execute(
                ("INSERT" if new else "INSERT OR REPLACE") + " INTO runs VALUES (?,?,?)",
                (r["mode"], r["ticker"], json.dumps(r)),
            )


def fresh(m, expiry):
    now = time.time()
    if not 0 <= now - m.observed <= 3 or now >= expiry - 1 or expiry > m.close:
        raise ValueError("Quote too old or nearing expiry")


def begin(db, mode, m, name, bids, qty, expiry):
    if db.blocks_claim(mode, m.ticker):
        raise ValueError("Duplicate window or unresolved submission. Check status --sync.")
    run = dict(
        mode=mode,
        ticker=m.ticker,
        strategy=name,
        quantity=qty,
        exchange=m.exchange,
        expiry=expiry,
        state="active",
        orders=[],
        started=time.time(),
    )
    if not bids:
        run.update(state="closed", decision="skip")
    for side, price in bids.items():
        run["orders"].append(
            dict(side=side, price=price, cid=str(uuid.uuid4()), filled="0", status="planned")
        )
    db.save(run, new=True)
    return run


def paper(api, db, r):
    remaining_status = "interrupted"
    try:
        while time.time() < r["expiry"]:
            time.sleep(1)
            if time.time() >= r["expiry"]:
                break
            m = api.current()
            if m.ticker != r["ticker"] or time.time() >= r["expiry"]:
                break
            for o in r["orders"]:
                if o["status"] == "planned" and getattr(m, o["side"]) < o["price"]:
                    o.update(status="simulated", filled=str(r["quantity"]))
                    db.save(r)
                    print("Simulated fill", o["side"], o["price"], flush=True)
            if all(o["status"] == "simulated" for o in r["orders"]):
                break
        remaining_status = "unfilled"
    finally:
        for o in r["orders"]:
            if o["status"] == "planned":
                o["status"] = remaining_status
        r["state"] = "pending" if any(o["status"] == "simulated" for o in r["orders"]) else "closed"
        db.save(r)


def _orders_for_run(api, r):
    scope = dict(ticker=r["ticker"], exchange_index=r["exchange"], subaccount=0)
    live = api.call("/portfolio/orders", params=scope)
    if live.get("cursor"):
        raise ValueError("Incomplete order list")
    orders = list(live["orders"])
    needed = {o["cid"] for o in r["orders"] if o["status"] not in ("planned", "unsent", "rejected")}
    if needed.difference(x.get("client_order_id") for x in orders):
        archived = api.call("/historical/orders", params=dict(ticker=r["ticker"], subaccount=0))
        if archived.get("cursor"):
            raise ValueError("Incomplete historical order list")
        # Historical orders cannot be filtered by shard in the request.
        for x in archived["orders"]:
            if x.get("client_order_id") in needed:
                if (
                    x.get("exchange_index") != r["exchange"]
                    or x.get("subaccount_number") not in (None, 0)
                    or x["status"] not in ("executed", "canceled")
                ):
                    raise ValueError("Historical order scope or status mismatch")
                orders.append(x)
    return orders


def refresh(api, db, r):
    if r["mode"] == "paper":
        if r["state"] == "active":
            for o in r["orders"]:
                if o["status"] == "planned":
                    o["status"] = "interrupted"
            r["state"] = (
                "pending" if any(o["status"] == "simulated" for o in r["orders"]) else "closed"
            )
            db.save(r)
        if r["state"] == "pending":
            m = api.settlement_market(r["ticker"])
            if m["status"] == "finalized" and m["result"] in ("yes", "no"):
                pnl = sum(
                    int(o["filled"]) * (100 * (m["result"] == o["side"]) - o["price"])
                    for o in r["orders"]
                )
                r.update(state="closed", gross_cents=pnl, result=m["result"])
                db.save(r)
        return
    orders = _orders_for_run(api, r)
    for o in r["orders"]:
        if o["status"] == "planned":
            o["status"] = "unsent"
            continue
        if o["status"] in ("unsent", "rejected"):
            continue
        match = [x for x in orders if x.get("client_order_id") == o["cid"]]
        if len(match) != 1:
            raise ValueError("Order state unavailable. Inspect account and sync again.")
        x = match[0]
        if (
            x["ticker"] != r["ticker"]
            or not x["order_id"]
            or x["order_id"] != o.get("id", x["order_id"])
        ):
            raise ValueError("Order identity conflict")
        filled, left = Decimal(x["fill_count_fp"]), Decimal(x["remaining_count_fp"])
        state = x["status"]
        if (
            not Decimal(o["filled"]) <= filled <= r["quantity"]
            or not 0 <= left <= r["quantity"] - filled
            or state not in ("resting", "executed", "canceled")
            or (state == "executed" and filled != r["quantity"])
            or (state != "resting" and left != 0)
        ):
            raise ValueError("Inconsistent exchange quantities")
        o.update(id=x["order_id"], status=state, filled=str(filled))
        for key in ("maker_fees_dollars", "taker_fees_dollars", "maker_fill_cost_dollars"):
            if key in x:
                o[key] = x[key]
    if all(o["status"] in ("unsent", "rejected", "executed", "canceled") for o in r["orders"]):
        r["state"] = "closed"
    db.save(r)


def submit(api, db, m, r):
    if api.mode == "paper" or api.mode != r["mode"]:
        raise ValueError("Mode mismatch")
    try:
        for o in r["orders"]:
            fresh(m, r["expiry"])
            o["status"] = "unknown"
            db.save(r)
            try:
                receipt = api.call(
                    "/portfolio/events/orders",
                    method="POST",
                    body=payload(m, o["side"], o["price"], r["quantity"], o["cid"], r["expiry"]),
                )
            except Rejected:
                o["status"] = "rejected"
                db.save(r)
                raise
            oid = receipt["order_id"]
            if (
                not re.fullmatch("[A-Za-z0-9_-]+", oid)
                or receipt.get("client_order_id", o["cid"]) != o["cid"]
            ):
                raise ValueError("Invalid acknowledgement")
            o.update(id=oid, status="accepted")
            db.save(r)
            print("Accepted", o["side"], oid, flush=True)
        time.sleep(max(0, r["expiry"] + 1 - time.time()))
    except BaseException:
        # Cancel known IDs only. Unacknowledged submissions retain exchange expiry.
        for o in r["orders"]:
            if "id" in o:
                try:
                    api.call(
                        "/portfolio/events/orders/" + o["id"],
                        method="DELETE",
                        params=dict(exchange_index=m.exchange, subaccount=0),
                    )
                except Exception:
                    print("Cancel unconfirmed. Check exchange immediately.")
        raise
    for wait in (0, 1, 2):
        time.sleep(wait)
        try:
            refresh(api, db, r)
        except ValueError:
            if wait == 2:
                raise
        if r["state"] == "closed":
            return
    raise ValueError("Entry still unresolved. Check exchange and sync.")
