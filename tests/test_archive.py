from unittest.mock import Mock

import pytest

from specialk.api import Client
from specialk.runner import Journal, refresh


def response(status, payload=None):
    reply = Mock(status_code=status)
    reply.json.return_value = payload
    return reply


def test_paper_settles_archived_market(tmp_path):
    api = Client("paper")
    market = dict(ticker="KXBTC15M-OLD", status="finalized", result="no")
    api.session.request = Mock(side_effect=[response(404), response(200, {"market": market})])
    run = dict(
        ticker=market["ticker"],
        mode="paper",
        state="pending",
        orders=[dict(side="no", price=37, filled="2")],
    )
    db = Journal(tmp_path / "journal.db")
    try:
        db.save(run, new=True)
        refresh(api, db, run)
        saved = db.rows("paper")[0]
        assert saved["state"] == "closed" and saved["gross_cents"] == 126
        assert [
            (c.args[0], c.args[1].split("/v2")[-1]) for c in api.session.request.call_args_list
        ] == [
            ("GET", "/markets/KXBTC15M-OLD"),
            ("GET", "/historical/markets/KXBTC15M-OLD"),
        ]
    finally:
        db.db.close()


@pytest.mark.parametrize(
    "replies",
    [
        [response(503)],
        [response(404), response(404)],
        [response(404), response(200, {"market": {"ticker": "KXBTC15M-OTHER"}})],
    ],
)
def test_paper_settlement_lookup_errors(replies):
    api = Client("paper")
    api.session.request = Mock(side_effect=replies)
    with pytest.raises((RuntimeError, ValueError)):
        api.settlement_market("KXBTC15M-OLD")
    assert api.session.request.call_count == len(replies)


@pytest.fixture
def signed_history(tmp_path):
    ticker = "KXBTC15M-OLD"
    run = dict(
        mode="demo",
        state="active",
        ticker=ticker,
        exchange=2,
        quantity=1,
        orders=[
            dict(status="accepted", id="live", cid="a", filled="0"),
            dict(status="unknown", cid="b", filled="0"),
        ],
    )
    order = dict(
        ticker=ticker,
        exchange_index=2,
        subaccount_number=0,
        status="canceled",
        fill_count_fp="0.50",
        remaining_count_fp="0",
    )
    live = {"orders": [dict(order, order_id="live", client_order_id="a")]}
    archive = {"orders": [dict(order, order_id="archived", client_order_id="b")]}
    db = Journal(tmp_path / "journal.db")
    try:
        db.save(run, new=True)
        yield db, run, live, archive
    finally:
        db.db.close()


def test_reconcile_across_order_tiers(signed_history):
    db, run, live, archive = signed_history
    api = Mock()
    api.call.side_effect = [live, archive]
    refresh(api, db, run)
    saved = db.rows("demo")[0]
    assert saved["state"] == "closed"
    assert [(o["id"], o["filled"]) for o in saved["orders"]] == [
        ("live", "0.50"),
        ("archived", "0.50"),
    ]
    assert [c.args[0] for c in api.call.call_args_list] == [
        "/portfolio/orders",
        "/historical/orders",
    ]
    assert api.call.call_args.kwargs == {"params": {"ticker": run["ticker"], "subaccount": 0}}


@pytest.mark.parametrize(
    "problem",
    ["cursor", "duplicate", "missing", "ticker", "exchange_index", "subaccount_number", "status"],
)
def test_incomplete_archive_leaves_run_active(signed_history, problem):
    db, run, live, archive = signed_history
    if problem == "cursor":
        archive["cursor"] = "next"
    elif problem == "duplicate":
        archive["orders"] *= 2
    elif problem == "missing":
        archive["orders"].clear()
    else:
        archive["orders"][0][problem] = {
            "ticker": "KXBTC15M-OTHER",
            "exchange_index": 3,
            "subaccount_number": 1,
            "status": "resting",
        }[problem]
    api = Mock()
    api.call.side_effect = [live, archive]
    with pytest.raises(ValueError):
        refresh(api, db, run)
    saved = db.rows("demo")[0]
    assert saved["state"] == "active"
    assert saved["orders"][1]["status"] == "unknown"
