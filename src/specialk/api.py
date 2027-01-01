"""Separate read/write origins, no redirects and no automatic order retries."""

import base64
import os
import time
from decimal import Decimal
from pathlib import Path

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from .strategies import Market


def payload(m, side, price, qty, cid, expiry):
    yes_price = price if side == "yes" else 100 - price
    return dict(
        ticker=m.ticker,
        side="bid" if side == "yes" else "ask",
        price=f"{yes_price / 100:.4f}",
        count=f"{qty}.00",
        post_only=True,
        time_in_force="good_till_canceled",
        expiration_time=expiry,
        self_trade_prevention_type="taker_at_cross",
        client_order_id=cid,
        cancel_order_on_pause=True,
        exchange_index=m.exchange,
        subaccount=0,
    )


class Rejected(RuntimeError):
    """Definitive validation rejection of an individual new order."""


def _create_rejected(response):
    if response.status_code in (400, 401, 403, 404, 410):
        return True
    if response.status_code not in (409, 429):
        return False
    try:
        body = response.json()
    except ValueError:
        return False
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return False
    code = error.get("code")
    if response.status_code == 429:
        return code == "too_many_requests"
    # An existing or in-progress client order can still have fills.
    return code in (
        "market_inactive",
        "trading_is_paused",
        "exchange_is_paused",
        "fill_or_kill_insufficient_resting_volume",
        "DECREASE_POSITION_ONLY",
        "TRADING_BLOCKED",
    )


class RateLimited(RuntimeError):
    pass


class MarketNotFound(RuntimeError):
    """The live market lookup returned HTTP 404."""


class Client:
    def __init__(self, mode):
        if mode not in ("paper", "demo", "live"):
            raise ValueError("Unknown mode")
        self.mode = mode
        self.domain = "demo.kalshi.co" if mode == "demo" else "kalshi.com"
        self.session = requests.Session()
        self.session.trust_env = False
        if mode != "paper":
            prefix = "SPECIALK_" + mode.upper()
            self.key_id = os.environ.get(prefix + "_KEY_ID", "").strip()
            path = os.environ.get(prefix + "_KEY_FILE", "")
            if not self.key_id or not path:
                raise ValueError(f"Set {prefix}_KEY_ID and {prefix}_KEY_FILE")
            self.key = serialization.load_pem_private_key(
                Path(path).expanduser().read_bytes(), None
            )
            if not isinstance(self.key, rsa.RSAPrivateKey):
                raise ValueError("RSA key required")

    def call(self, path, *, method="GET", params=None, body=None):
        public = path == "/markets" or path.startswith(("/markets/", "/historical/markets/"))
        if self.mode == "paper" and (not public or method != "GET"):
            raise ValueError("Paper mode is public read-only")
        host = "external-api-read" if method == "GET" else "external-api"
        route = "/trade-api/v2" + path
        headers = {}
        if self.mode != "paper":
            ts = str(time.time_ns() // 1_000_000)
            sig = self.key.sign(
                (ts + method + route).encode(),
                padding.PSS(
                    mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH
                ),
                hashes.SHA256(),
            )
            headers = {
                "KALSHI-ACCESS-KEY": self.key_id,
                "KALSHI-ACCESS-TIMESTAMP": ts,
                "KALSHI-ACCESS-SIGNATURE": base64.b64encode(sig).decode(),
            }
        r = self.session.request(
            method,
            f"https://{host}.{self.domain}{route}",
            params=params,
            json=body,
            headers=headers,
            timeout=4,
            allow_redirects=False,
        )
        if r.status_code == 404 and method == "GET" and path.startswith("/markets/"):
            raise MarketNotFound("Market unavailable on the live endpoint")
        if r.status_code == 429 and method == "GET":
            raise RateLimited("Read throttled")
        if method == "POST" and path == "/portfolio/events/orders" and _create_rejected(r):
            raise Rejected(f"Order rejected by Kalshi ({r.status_code})")
        if r.status_code not in (200, 201):
            raise RuntimeError(f"Kalshi HTTP {r.status_code} on {method} {path}. No retry.")
        return r.json()

    def settlement_market(self, ticker):
        try:
            row = self.call("/markets/" + ticker)["market"]
        except MarketNotFound:
            row = self.call("/historical/markets/" + ticker)["market"]
        if row["ticker"] != ticker:
            raise ValueError("Settlement market ticker mismatch")
        return row

    def current(self):
        for delay in (0, 1, 2, 4):
            time.sleep(delay)
            try:
                return self._snapshot()
            except RateLimited:
                continue
        raise RuntimeError("Market reads still throttled after backoff")

    def _snapshot(self):
        started = time.time()
        rows = self.call("/markets", params=dict(series_ticker="KXBTC15M", status="open", limit=5))
        # The open filter can include a previous window reported as closed at read time.
        active = [row for row in rows["markets"] if row["status"] == "active"]
        if len(active) != 1 or rows.get("cursor"):
            raise ValueError("Expected one open BTC window")
        market = Market.parse(active[0], started)
        if not 0 <= time.time() - started <= 3:
            raise ValueError("Slow market response")
        return market

    def preflight(self, m, cost):
        scope = dict(exchange_index=m.exchange, subaccount=0)
        for path, field, filters in [
            ("orders", "orders", dict(status="resting")),
            (
                "positions",
                "market_positions",
                dict(count_filter="position", settlement_status="unsettled"),
            ),
        ]:
            data = self.call("/portfolio/" + path, params={**scope, **filters})
            if data[field] != [] or data.get("cursor"):
                raise ValueError("Use an idle account")
        funds = self.call("/portfolio/balance", params=scope)
        cash = (
            Decimal(funds["balance_dollars"]) * 100
            if "balance_dollars" in funds
            else Decimal(funds["balance"])
        )
        if not cash.is_finite() or cash < cost:
            raise ValueError("Insufficient available funds")
