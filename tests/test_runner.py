import json
import os
import stat
import sys
import time
from decimal import Decimal
from unittest.mock import Mock, patch

import pytest

from specialk import cli
from specialk.api import Client, Rejected, payload
from specialk.runner import Journal, begin, fresh, paper, refresh, submit
from specialk.strategies import Market, plan


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "HOME", tmp_path)

    def forbid(*args, **kwargs):
        pytest.fail("Unexpected network access")

    monkeypatch.setattr("requests.Session.request", forbid)


@pytest.fixture
def m():
    now = time.time()
    return Market("KXBTC15M-EXAMPLE", Decimal(53), Decimal(49), now - 10, now + 890, 2, now)


@pytest.fixture
def db(tmp_path):
    j = Journal(tmp_path / "test.db")
    yield j
    j.db.close()


def test_status_orders_runs_by_start_after_an_older_run_is_updated(db):
    older = {"mode": "paper", "ticker": "OLD", "started": 10}
    newer = {"mode": "paper", "ticker": "NEW", "started": 20}
    db.save(older, new=True)
    db.save(newer, new=True)
    db.save({**older, "state": "closed"})

    assert [run["ticker"] for run in db.rows("paper")] == ["NEW", "OLD"]


def test_status_syncs_older_runs_beyond_text_display(tmp_path, monkeypatch, capsys):
    db = Journal(tmp_path / "journal.sqlite3")
    for i in range(21):
        db.save(
            dict(
                mode="paper",
                ticker=f"EXAMPLE-{i}",
                started=i,
                state="active" if i == 0 else "closed",
                strategy="paired",
                orders=[],
            ),
            new=True,
        )
    db.db.close()

    monkeypatch.setattr(sys, "argv", ["specialk", "status", "--sync"])
    with patch("time.sleep") as sleep:
        assert cli.main() == 0
    sleep.assert_called_once()
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[0] for line in lines] == [f"EXAMPLE-{i}" for i in range(20, 0, -1)]

    monkeypatch.setattr(sys, "argv", ["specialk", "status", "--json"])
    assert cli.main() == 0
    runs = json.loads(capsys.readouterr().out)
    assert len(runs) == 21
    assert runs[-1]["ticker"] == "EXAMPLE-0" and runs[-1]["state"] == "closed"


@pytest.mark.parametrize("runs", [[], [{"mode": "demo", "ticker": "OLD", "state": "closed"}]])
def test_signed_sync_without_outstanding_runs_needs_no_client(runs, tmp_path, monkeypatch, capsys):
    db = Journal(tmp_path / "journal.sqlite3")
    for run in runs:
        db.save(run, new=True)
    db.db.close()

    monkeypatch.setattr(sys, "argv", ["specialk", "status", "--mode", "demo", "--sync", "--json"])
    with patch.object(cli, "Client", side_effect=AssertionError("Unexpected client creation")):
        assert cli.main() == 0
    assert json.loads(capsys.readouterr().out) == runs


def test_claim_checks_mode_ticker_and_outstanding_state(db, m):
    old = {"ticker": "OLD", "mode": "demo", "started": 1}
    db.save(old, new=True)
    with pytest.raises(ValueError, match="unresolved"):
        claim(db, m)
    db.save({**old, "state": "closed"})
    claim(db, m)
    db.save({**old, "mode": "paper", "state": "active"}, new=True)
    claim(db, m, "paper")
    with pytest.raises(ValueError, match="Duplicate"):
        claim(db, m, "paper")


@pytest.mark.parametrize(
    "key,limit,bids",
    [
        ("paired", 44, {"yes": 44, "no": 44}),
        ("paired", 49, {}),
        ("favorite", 52, {"yes": 52}),
        ("favorite", 51, {}),
        ("underdog", 48, {"no": 48}),
        ("underdog", 39, {}),
    ],
)
def test_quotes(m, key, limit, bids):
    assert plan(m, key, limit, 1, 100) == bids


@pytest.mark.parametrize(
    "limit,qty,cap", [(0, 1, 100), (50, 1, 100), (42, 0, 100), (44, 2, 175), (45, 1, -1)]
)
def test_budget(m, limit, qty, cap):
    with pytest.raises(ValueError):
        plan(m, "paired", limit, qty, cap)


def test_payload(m):
    body = payload(m, "no", 38, 2, "id", 1234)
    assert body["side"] == "ask" and body["price"] == "0.6200"
    assert body["count"] == "2.00" and body["post_only"] and body["expiration_time"] == 1234
    assert body["exchange_index"] == 2 and body["cancel_order_on_pause"]


def test_paper_cannot_sign(monkeypatch):
    monkeypatch.setenv("SPECIALK_LIVE_KEY_FILE", "missing")
    api = Client("paper")
    assert not hasattr(api, "key")
    for method, path in [
        ("POST", "/markets"),
        ("DELETE", "/portfolio/orders"),
        ("GET", "/portfolio/balance"),
    ]:
        with pytest.raises(ValueError):
            api.call(path, method=method)


def test_cli(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["specialk", "preview", "--example"])
    assert cli.main() == 0
    assert "88c / 100c" in capsys.readouterr().out


@pytest.mark.parametrize(
    "args, message",
    [
        (["preview", "--quantity", "0"], "positive integers"),
        (["preview", "--strategy", "favorite", "--limit", "100"], "1-99"),
        (["run", "--mode", "live", "--limit", "50"], "below 50"),
        (["run", "--cap", "-1"], "positive integers"),
        (["run", "--seconds", "0"], "5–300"),
        (["run", "--mode", "demo", "--markets", "2"], "one market"),
    ],
)
def test_invalid_arguments_fail_before_opening_client_or_journal(
    monkeypatch, capsys, args, message
):
    client = Mock()
    monkeypatch.setattr(cli, "Client", client)
    monkeypatch.setattr(sys, "argv", ["specialk", *args])

    with pytest.raises(SystemExit) as error:
        cli.main()

    assert error.value.code == 2
    assert message in capsys.readouterr().err
    client.assert_not_called()
    assert list(cli.HOME.iterdir()) == []


def test_key_separation(monkeypatch):
    monkeypatch.delenv("SPECIALK_DEMO_KEY_ID", raising=False)
    monkeypatch.setenv("SPECIALK_LIVE_KEY_ID", "test")
    with pytest.raises(ValueError, match="DEMO_KEY"):
        Client("demo")


def claim(db, m, mode="demo"):
    return begin(db, mode, m, "paired", {"yes": 44, "no": 44}, 1, int(time.time()) + 30)


def test_restart(db, m):
    claim(db, m)
    with pytest.raises(ValueError):
        claim(db, m)
    claim(db, m, "paper")
    assert len(db.rows("demo")) == 1


def test_partial_submission(db, m):
    r = claim(db, m)
    api = Mock(mode="demo")
    api.call.side_effect = [{"order_id": "abc"}, TimeoutError(), {"order_id": "abc"}]
    with pytest.raises(TimeoutError):
        submit(api, db, m, r)
    assert [c.kwargs["method"] for c in api.call.call_args_list] == ["POST", "POST", "DELETE"]
    assert db.rows("demo")[0]["orders"][1]["status"] == "unknown"
    api.call.side_effect = None
    api.call.return_value = {"orders": []}
    with pytest.raises(ValueError):
        refresh(api, db, r)
    assert db.rows("demo")[0]["state"] == "active"


def test_cancellation_race(db, m):
    r = claim(db, m)
    api = Mock(mode="demo")
    api.call.side_effect = [{"order_id": "abc"}, Rejected(), {"order_id": "abc"}]
    with pytest.raises(Rejected):
        submit(api, db, m, r)
    api.call.side_effect = None
    api.call.return_value = {
        "orders": [
            dict(
                order_id="abc",
                ticker=m.ticker,
                status="canceled",
                client_order_id=r["orders"][0]["cid"],
                fill_count_fp="0.50",
                remaining_count_fp="0.00",
            )
        ]
    }
    refresh(api, db, r)
    assert r["orders"][0]["filled"] == "0.50" and r["state"] == "closed"


def test_paper_settlement(db, m):
    r = claim(db, m, "paper")
    api = Mock(mode="paper")
    from dataclasses import replace

    api.current.side_effect = [
        replace(m, yes=44, no=58),
        replace(m, yes=43, no=59),
        KeyboardInterrupt(),
    ]
    with patch("time.sleep"), pytest.raises(KeyboardInterrupt):
        paper(api, db, r)
    assert api.current.call_count == 3 and r["state"] == "pending"
    stored = db.rows("paper")[0]
    assert [o["status"] for o in stored["orders"]] == ["simulated", "interrupted"]
    api.settlement_market.return_value = {"status": "finalized", "result": "yes"}
    refresh(api, db, stored)
    assert db.rows("paper")[0]["gross_cents"] == 56


def test_paper_read_failure_interrupts_open_orders(db, m):
    r = claim(db, m, "paper")
    api = Mock()
    api.current.side_effect = TimeoutError()
    with patch("time.sleep"), pytest.raises(TimeoutError):
        paper(api, db, r)
    stored = db.rows("paper")[0]
    assert stored["state"] == "closed"
    assert [o["status"] for o in stored["orders"]] == ["interrupted", "interrupted"]


def test_paper_expiry_marks_orders_unfilled(db, m):
    r = claim(db, m, "paper")
    api = Mock()
    with patch("time.time", return_value=r["expiry"]):
        paper(api, db, r)
    stored = db.rows("paper")[0]
    assert stored["state"] == "closed"
    assert [o["status"] for o in stored["orders"]] == ["unfilled", "unfilled"]
    api.current.assert_not_called()


def test_stale(m):
    with patch("time.time", return_value=m.observed + 4), pytest.raises(ValueError):
        fresh(m, m.close - 1)


@pytest.mark.parametrize(
    ("statuses", "cursor", "valid"),
    [
        (["closed", "active"], "", True),
        (["closed"], "", False),
        (["active", "active"], "", False),
        (["closed", "active"], "more", False),
    ],
)
def test_snapshot_during_window_rollover(statuses, cursor, valid):
    window = dict(
        ticker="KXBTC15M-CURRENT",
        open_time="2026-01-01T00:00:00Z",
        close_time="2026-01-01T00:15:00Z",
        yes_ask_dollars="0.53",
        no_ask_dollars="0.49",
        exchange_index=2,
    )
    rows = [dict(window, status=status) for status in statuses]
    api = Client("paper")
    api.call = Mock(return_value={"markets": rows, "cursor": cursor})
    with patch("time.time", return_value=1767225601):
        if valid:
            assert api.current().ticker == "KXBTC15M-CURRENT"
        else:
            with pytest.raises(ValueError):
                api.current()


def test_throttle():
    c = Client("paper")
    c.session.request = Mock(return_value=Mock(status_code=429))
    with patch("time.sleep"), pytest.raises(RuntimeError):
        c.current()
    assert c.session.request.call_count == 4


def test_signed_request(tmp_path, monkeypatch):
    from base64 import b64decode

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    f = tmp_path / "dummy.pem"
    f.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    monkeypatch.setenv("SPECIALK_DEMO_KEY_ID", "fake")
    monkeypatch.setenv("SPECIALK_DEMO_KEY_FILE", str(f))
    c = Client("demo")
    c.session.request = Mock(return_value=Mock(status_code=200))
    c.call("/portfolio/orders", params={"limit": 2})
    args = c.session.request.call_args
    assert args.args[1].startswith("https://external-api-read.demo.kalshi.co/")
    h = args.kwargs["headers"]
    msg = h["KALSHI-ACCESS-TIMESTAMP"] + "GET/trade-api/v2/portfolio/orders"
    key.public_key().verify(
        b64decode(h["KALSHI-ACCESS-SIGNATURE"]),
        msg.encode(),
        padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32),
        hashes.SHA256(),
    )
    c.session.request.return_value.status_code = 429
    with pytest.raises(RuntimeError):
        c.call("/portfolio/events/orders", method="POST", body={})
    assert c.session.request.call_count == 2 and c.session.request.call_args.args[1].startswith(
        "https://external-api.demo.kalshi.co/"
    )


@pytest.mark.parametrize(
    "mode,late_at", [("paper", "start"), ("demo", "start"), ("demo", "confirm"), ("demo", "read")]
)
def test_late_window_records_closed_claim(monkeypatch, m, mode, late_at):
    cutoff = m.close - 32  # 30-second lifetime plus the two-second margin
    clock = Mock(return_value=cutoff if late_at == "start" else cutoff - 1)
    monkeypatch.setattr(time, "time", clock)
    api = Mock()
    api.current.return_value = m
    if late_at == "read":
        api.preflight.side_effect = lambda *_: setattr(clock, "return_value", cutoff)

    def confirm(_):
        if late_at == "confirm":
            clock.return_value = cutoff
        return f"DEMO {m.ticker}"

    prompt = Mock(side_effect=confirm)
    monkeypatch.setattr(cli, "Client", lambda _: api)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", prompt)
    monkeypatch.setattr(sys, "argv", ["specialk", "run", "--mode", mode])
    assert cli.main() == 0

    assert prompt.call_count == (late_at != "start")
    assert api.preflight.call_count == (late_at == "read")
    api.call.assert_not_called()
    journal = Journal(cli.HOME / "journal.sqlite3")
    try:
        (saved,) = journal.rows(mode)
        assert (saved["ticker"], saved["state"], saved["decision"], saved["orders"]) == (
            m.ticker,
            "closed",
            "skip",
            [],
        )
        with pytest.raises(ValueError, match="Duplicate"):
            claim(journal, m, mode)
    finally:
        journal.db.close()


@pytest.mark.parametrize("command", ["check", "status", "run"])
def test_recovery_advice_is_scoped_to_signed_runs(monkeypatch, capsys, command):
    monkeypatch.setattr(cli, "Client", Mock(side_effect=ValueError("Read unavailable")))
    args = ["specialk", command, "--mode", "demo"]
    if command == "status":
        args.append("--sync")
        journal = Journal(cli.HOME / "journal.sqlite3")
        try:
            journal.save({"mode": "demo", "ticker": "LOCAL", "state": "active"}, new=True)
        finally:
            journal.db.close()
    monkeypatch.setattr(sys, "argv", args)

    assert cli.main() == 1
    error = capsys.readouterr().err
    assert "Read unavailable" in error
    assert ("specialk status --mode demo --sync" in error) == (command == "run")


def test_no_orders_without_terminal(monkeypatch, m):
    fake = Mock(mode="live")
    fake.current.return_value = m
    monkeypatch.setattr(cli, "Client", lambda mode: fake)
    monkeypatch.setattr(sys, "argv", ["specialk", "run", "--mode", "live"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert cli.main() == 1
    fake.call.assert_not_called()
    fake.preflight.assert_not_called()


@pytest.mark.parametrize(
    "response",
    [
        [{"orders": [{}]}],
        [{"orders": [], "cursor": "more"}],
        [{"orders": []}, {"market_positions": [{"position_fp": "0.10"}]}],
        [{"orders": []}, {"market_positions": []}, {"balance_dollars": "0.87"}],
    ],
)
def test_preflight_blocks(m, response):
    c = Client("paper")
    c.call = Mock(side_effect=response)
    with pytest.raises(ValueError):
        c.preflight(m, 88)


def test_inconsistent_acknowledgment(db, m):
    r = claim(db, m)
    c = Mock(mode="demo")
    c.call.return_value = {"order_id": "wrong", "client_order_id": "other"}
    with pytest.raises(ValueError):
        submit(c, db, m, r)
    assert c.call.call_count == 1 and db.rows("demo")[0]["orders"][0]["status"] == "unknown"


def test_missing_response_does_not_cause_second_order(m, db):
    r = claim(db, m)
    c = Mock(mode="demo")
    c.call.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        submit(c, db, m, r)
    assert c.call.call_count == 1
    assert db.rows("demo")[0]["orders"][1]["status"] == "planned"


@pytest.mark.skipif(os.name != "posix", reason="POSIX directory permissions")
def test_status_creates_private_journal_directory(monkeypatch, tmp_path):
    directory = tmp_path / ".specialk"
    monkeypatch.setattr(cli, "HOME", directory)
    monkeypatch.setattr(sys, "argv", ["specialk", "status"])

    assert cli.main() == 0
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700


@pytest.mark.skipif(os.name != "posix", reason="POSIX directory permissions")
def test_status_checks_existing_directory_before_opening_journal(monkeypatch, tmp_path, capsys):
    directory = tmp_path / ".specialk"
    directory.mkdir()
    directory.chmod(0o750)
    monkeypatch.setattr(cli, "HOME", directory)
    monkeypatch.setattr(sys, "argv", ["specialk", "status"])

    assert cli.main() == 1
    assert "owner-only" in capsys.readouterr().err
    assert list(directory.iterdir()) == []

    directory.chmod(0o700)
    assert cli.main() == 0
    assert (directory / "journal.sqlite3").is_file()


@pytest.mark.skipif(os.name != "posix", reason="POSIX directory ownership")
def test_status_requires_directory_owned_by_current_user(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.os, "geteuid", lambda: tmp_path.stat().st_uid + 1)
    monkeypatch.setattr(sys, "argv", ["specialk", "status"])

    assert cli.main() == 1
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (400, {}, "rejected"),
        (401, {}, "rejected"),
        (403, {"error": {"code": "permission_denied"}}, "rejected"),
        (404, {"error": {"code": "market_not_found"}}, "rejected"),
        (410, {"error": {"code": "deprecated_v1_order_endpoint"}}, "rejected"),
        (429, {"error": {"code": "too_many_requests"}}, "rejected"),
        (409, {"error": {"code": "market_inactive"}}, "rejected"),
        (409, {"error": {"code": "order_already_exists"}}, "unknown"),
        (409, {"error": {"code": "order_in_progress"}}, "unknown"),
        (409, {"error": {"code": "unrecognized"}}, "unknown"),
        (429, {}, "unknown"),
        (429, None, "unknown"),
        (408, {}, "unknown"),
        (503, {"error": {"code": "service_unavailable"}}, "unknown"),
    ],
)
def test_create_failure_persists_outcome(db, m, status, body, expected):
    api = Client("paper")
    api.mode, api.key, api.key_id = "demo", Mock(), "fake"
    api.key.sign.return_value = b"fake"
    response = Mock(status_code=status)
    if body is None:
        response.json.side_effect = ValueError("invalid JSON")
    else:
        response.json.return_value = body
    api.session.request = Mock(return_value=response)
    run = claim(db, m)
    with pytest.raises(RuntimeError):
        submit(api, db, m, run)
    assert api.session.request.call_count == 1
    stored = db.rows("demo")[0]
    assert stored["orders"][0]["status"] == expected

    # On restart a definite rejection can close without a matching exchange order.
    api.call = Mock(return_value={"orders": []})
    if expected == "rejected":
        refresh(api, db, stored)
        assert db.rows("demo")[0]["state"] == "closed"
    else:
        with pytest.raises(ValueError, match="unavailable"):
            refresh(api, db, stored)
        assert db.rows("demo")[0]["state"] == "active"
