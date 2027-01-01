"""Pure decisions. The runner owns credentials, sizing, risk checks and order lifetime."""

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class Market:
    ticker: str
    yes: Decimal  # executable ask in cents
    no: Decimal
    opened: float
    close: float
    exchange: int
    observed: float

    @classmethod
    def parse(cls, row, now):
        ticker = row["ticker"]
        if row["status"] != "active" or not re.fullmatch(r"KXBTC15M-[A-Z0-9-]+", ticker):
            raise ValueError("Expected active KXBTC15M")

        def epoch(key):
            dt = datetime.fromisoformat(row[key])
            if not dt.tzinfo:
                raise ValueError("Missing time zone")
            return dt.timestamp()

        yes, no = (Decimal(row[k + "_ask_dollars"]) * 100 for k in ("yes", "no"))
        exchange = row["exchange_index"]
        if (
            not 0 < yes < 100
            or not 0 < no < 100
            or yes + no <= 100
            or type(exchange) is not int
            or exchange < 0
        ):
            raise ValueError("Invalid or unavailable book")
        opened, close = epoch("open_time"), epoch("close_time")
        if not opened <= now < close or close - opened != 900:
            raise ValueError("Invalid window")
        return cls(ticker, yes, no, opened, close, exchange, now)


def validate_limit(strategy, limit):
    if type(limit) is not int or not 1 <= limit <= 99:
        raise ValueError("Use a 1-99 cent limit")
    if strategy == "paired" and limit >= 50:
        raise ValueError("Paired bids must be below 50 cents")


def paired(m, limit):
    """Bid the same price on YES and NO if both are passive."""
    validate_limit("paired", limit)
    return {"yes": limit, "no": limit} if limit < min(m.yes, m.no) else {}


def favorite(m, limit):
    """Quote one cent below the more expensive ask, subject to the limit."""
    side = "yes" if m.yes >= m.no else "no"
    price = int(getattr(m, side) - 1)
    return {side: price} if 1 <= price <= limit else {}


def underdog(m, limit):
    """Quote one cent below the cheaper ask, subject to the limit."""
    side = "no" if m.yes >= m.no else "yes"
    price = int(getattr(m, side) - 1)
    return {side: price} if 1 <= price <= limit else {}


STRATEGIES = {"paired": (paired, 44), "favorite": (favorite, 80), "underdog": (underdog, 45)}


def validate_quote_options(strategy, limit, qty, cap):
    validate_limit(strategy, limit)
    if any(type(x) is not int or x <= 0 for x in (qty, cap)):
        raise ValueError("Use positive integers for quantity and cap")


def plan(m, strategy, limit, qty, cap):
    validate_quote_options(strategy, limit, qty, cap)
    bids = STRATEGIES[strategy][0](m, limit)
    if any(
        side not in ("yes", "no")
        or type(px) is not int
        or not 1 <= px <= limit
        or px >= getattr(m, side)
        for side, px in bids.items()
    ):
        raise ValueError("Invalid or crossing bid")
    if sum(bids.values()) >= 100 or sum(bids.values()) * qty > cap:
        raise ValueError("Combined principal exceeds budget or quotes overlap")
    return bids
