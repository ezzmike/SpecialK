"""Terminal entry point."""

import argparse
import json
import os
import sys
import time
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path

from filelock import FileLock, Timeout

from .api import Client
from .runner import Journal, begin, fresh, paper, refresh, submit
from .strategies import STRATEGIES, Market, plan, validate_quote_options

HOME = Path.home() / ".specialk"


def prepare_journal_directory():
    HOME.mkdir(mode=0o700, exist_ok=True)
    if os.name == "posix":
        directory = HOME.stat()
        if directory.st_uid != os.geteuid() or directory.st_mode & 0o077:
            raise ValueError("Use an owner-only ~/.specialk directory. See the operator guide.")


def parser():
    p = argparse.ArgumentParser(
        prog="specialk", description="BTC 15-minute maker strategies. Paper by default."
    )
    p.add_argument("--version", action="version", version=version("specialk-runner"))
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("strategies", help="List strategies and defaults")
    check = sub.add_parser("check", help="Check signed reads and account readiness without trading")
    check.add_argument("--mode", choices=["demo", "live"], default="demo")
    for name in ("preview", "run", "status"):
        a = sub.add_parser(name)
        if name != "preview":
            a.add_argument("--mode", choices=["paper", "demo", "live"], default="paper")
        if name == "status":
            a.add_argument(
                "--sync", action="store_true", help="Refresh outstanding orders or paper outcomes"
            )
            a.add_argument("--json", action="store_true")
            continue
        a.add_argument("--strategy", choices=STRATEGIES, default="paired")
        a.add_argument("--limit", type=int, help="Per-contract limit in cents")
        a.add_argument("--quantity", type=int, default=1, help="Contracts per quoted side")
        a.add_argument(
            "--cap",
            type=int,
            default=100,
            help="Total principal cap in cents per market, before fees",
        )
        if name == "preview":
            a.add_argument("--example", action="store_true", help="Use a fixed offline example")
        if name == "run":
            a.add_argument("--seconds", type=int, default=30, help="Order lifetime (5–300)")
            a.add_argument(
                "--markets",
                type=int,
                default=1,
                help="Windows to observe (paper only for multiple)",
            )
    return p


def decision(a, m):
    bids = plan(m, a.strategy, a.limit, a.quantity, a.cap)
    amount = sum(bids.values()) * a.quantity
    quote = "   ".join(f"{side.upper()} {a.quantity} x {price}c" for side, price in bids.items())
    print(f"{m.ticker}   {a.strategy}   asks YES {m.yes.normalize():f}c / NO {m.no.normalize():f}c")
    print(f"{quote or 'SKIP'}   principal {amount}c / {a.cap}c before fees", flush=True)
    return bids, amount


def display(r):
    orders = "   ".join(
        f"{o['side']} {o['filled']}/{r['quantity']} @ {o['price']}c {o['status']}"
        for o in r["orders"]
    )
    if not orders:
        orders = "SKIP"
    gross = f"   gross {r['gross_cents']:+d}c" if "gross_cents" in r else ""
    print(f"{r['ticker']}   {r['strategy']}   {r['state']}   {orders}{gross}")


def skip_if_too_late(a, db, market):
    now = time.time()
    if now + a.seconds + 2 < market.close:
        return False
    begin(db, a.mode, market, a.strategy, {}, a.quantity, int(now))
    print("SKIP   too little time to close")
    return True


def run(a, db):
    api = Client(a.mode)
    previous = None
    print(f"SpecialK   {a.mode.upper()}   KXBTC15M   {a.markets} window(s)")
    for i in range(a.markets):
        if i:
            time.sleep(max(0, previous.close + 2 - time.time()))
        m = api.current()
        if previous and previous.ticker == m.ticker:
            raise ValueError("Window did not advance")
        previous = m
        bids, cost = decision(a, m)
        if not bids:
            begin(db, a.mode, m, a.strategy, {}, a.quantity, int(time.time()))
            continue
        if skip_if_too_late(a, db, m):
            continue
        if a.mode != "paper":
            print(
                "Orders can fill independently. Fees apply. Inventory remains through settlement."
            )
            expected = a.mode.upper() + " " + m.ticker
            if (
                not sys.stdin.isatty()
                or input(f"Type {expected} to submit for {a.seconds}s > ") != expected
            ):
                raise ValueError("Not confirmed")
            if skip_if_too_late(a, db, m):
                continue
            api.preflight(m, cost)
            current = api.current()
            if current.ticker != m.ticker or decision(a, current)[0] != bids:
                raise ValueError("Market or planned prices changed. Review again.")
            m = current
            if skip_if_too_late(a, db, m):
                continue
        expiry = int(time.time()) + a.seconds
        fresh(m, expiry)
        r = begin(db, a.mode, m, a.strategy, bids, a.quantity, expiry)
        if a.mode == "paper":
            paper(api, db, r)
        else:
            submit(api, db, m, r)
        display(r)


def main():
    command_line = parser()
    a = command_line.parse_args()
    if a.command in ("preview", "run"):
        if a.limit is None:
            a.limit = STRATEGIES[a.strategy][1]
        try:
            validate_quote_options(a.strategy, a.limit, a.quantity, a.cap)
        except ValueError as exc:
            command_line.error(str(exc))
    if a.command == "run":
        if not 5 <= a.seconds <= 300:
            command_line.error("--seconds must be in the range 5–300")
        if a.markets < 1 or (a.mode != "paper" and a.markets != 1):
            command_line.error(
                "Choose positive --markets in paper mode and one market in signed modes"
            )

    try:
        if a.command == "strategies":
            for n, (fn, price) in STRATEGIES.items():
                print(f"{n:10} {price:2}c   {fn.__doc__}")
        elif a.command == "check":
            api = Client(a.mode)
            m = api.current()
            api.preflight(m, 0)
            print(
                a.mode.upper(),
                m.ticker,
                "signed reads passed, no open orders or positions on this exchange",
            )
        elif a.command == "preview":
            decision(
                a,
                Market("EXAMPLE", Decimal(53), Decimal(49), 0, 900, 0, 0)
                if a.example
                else Client("paper").current(),
            )
        else:
            prepare_journal_directory()
            with FileLock(str(HOME / (a.mode + ".lock")), timeout=0):
                db = Journal(HOME / "journal.sqlite3")
                try:
                    if a.command == "run":
                        run(a, db)
                    else:
                        if a.sync and (outstanding := db.rows(a.mode, outstanding_only=True)):
                            api = Client(a.mode)
                            for r in outstanding:
                                refresh(api, db, r)
                                time.sleep(0.25)
                        rows = db.rows(a.mode, limit=-1 if a.json else 20)
                        if a.json:
                            print(json.dumps(rows, indent=2))
                        elif not rows:
                            print("No local runs for this mode.")
                        else:
                            for r in rows:
                                display(r)
                finally:
                    db.db.close()
        return 0
    except Timeout:
        print("Another process owns this mode.", file=sys.stderr)
    except (Exception, KeyboardInterrupt) as exc:
        # Avoid logging provider bodies, headers, paths or credential exceptions.
        msg = (
            str(exc)
            if type(exc) in (ValueError, RuntimeError) and len(str(exc)) < 140
            else type(exc).__name__
        )
        print("Stopped.", msg, file=sys.stderr)
        if a.command == "run" and a.mode != "paper":
            print(
                "If an order may have been submitted, check the exchange and run specialk status --mode "
                + a.mode
                + " --sync before retrying.",
                file=sys.stderr,
            )
    return 1
