from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
import requests

from scripts import paper_open as paper, run_paper_open as runner
from scripts.install_paper_wake import wake_times

MARKET = paper.session(date(2026, 12, 22))
OPEN = MARKET.opening
SWAP = paper.Signal((D(1), D(0)), (D(".5"), D(".5")))
WALLET = paper.Account({"SGOV": 101, "TQQQ": 0}, {"SGOV": 101, "TQQQ": 0}, D(99999), D(".001"))


def test_sessions_cross_weekend_holiday_and_dst():
    assert paper.session(date(2026, 12, 25)) is None
    assert paper.session(date(2026, 12, 28)).previous == "2026-12-24"
    for start, end, hours in [
        (date(2027, 3, 12), date(2027, 3, 15), [23, 22]),
        (date(2027, 11, 5), date(2027, 11, 8), [22, 23]),
    ]:
        times = wake_times(start, end)
        assert [t.hour for t in times] == hours
        assert all(t.minute == 20 and t + timedelta(minutes=10) == paper.session(t.date()).opening
                   for t in times)


def test_agree_on_open_and_previous_session():
    today = {"date": "2026-12-22", "regularMarket": {"startTime": OPEN.isoformat()}}
    calendar = {"today": today, "previousBusinessDay": {"date": MARKET.previous}}
    paper.verify_calendar(calendar, MARKET)
    today["regularMarket"] = None
    with pytest.raises(paper.Stop):
        paper.verify_calendar(calendar, MARKET)


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/v1/orders"), ("POST", "/api/v1/orders/1/modify"),
    ("DELETE", "/api/v1/conditional-orders/1"), ("GET", "/api/v1/unknown"),
    ("POST", "/api/v1/orders/1/cancel"), ("PUT", "/oauth2/token"),
])
def test_transport_rejects_order_mutations_before_network(monkeypatch, method, path):
    monkeypatch.setattr(requests.Session, "send", lambda *a, **k: pytest.fail("network"))
    with pytest.raises(paper.Stop):
        paper.ReadOnlySession().request(method, paper.BASE_URL + path)


def test_top_quote_must_be_recent_and_after_open():
    book = {"currency": "USD", "bids": [{"price": "100.01", "volume": "20"}]}
    for offset in (-1, 0, 1):
        book["timestamp"] = (OPEN + timedelta(seconds=offset)).isoformat()
        q = paper.parse_quote(book, "bids", OPEN, OPEN + timedelta(seconds=1))
        assert (q is not None) == (offset >= 0)
    assert paper.parse_quote(book, "bids", OPEN, OPEN + timedelta(seconds=12)) is None
    assert paper.parse_quote(book, "bids", OPEN + timedelta(seconds=2), OPEN) is None
    book["bids"][0]["volume"] = "0"
    assert paper.parse_quote(book, "bids", OPEN, OPEN) is None


@pytest.mark.parametrize("size,sold,bought", [(100, 50, 99), (10, 10, 19)])
def test_sell_half_before_buy_only_with_net_proceeds(size, sold, bought):
    calls = []
    sale_time = OPEN + timedelta(seconds=2)

    def quote(symbol, side, earliest):
        calls.append((symbol, side, earliest))
        if side == "bids":
            return paper.Quote(sale_time, D(100), size)
        return paper.Quote(sale_time + timedelta(seconds=1), D(50), 1000)

    r = paper.simulate(MARKET, SWAP, WALLET, quote)
    assert calls == [("SGOV", "bids", OPEN), ("TQQQ", "asks", sale_time)]
    sale, purchase = r.fills
    assert sale.requested == 50 and sale.quantity == sold and purchase.quantity == bought
    assert r.balance == sold * D("99.90") - bought * D("50.05")
    assert ("부분체결" in r.note) == (size < 50)
    assert len(r.message(MARKET)) <= 200 and "실주문 없음" in r.message(MARKET)


def test_missing_bid_no_purchase_and_missing_ask_keeps_proceeds():
    def missing_sale(symbol, side, earliest):
        assert side == "bids"
        return None

    assert not paper.simulate(MARKET, SWAP, WALLET, missing_sale).fills
    r = paper.simulate(MARKET, SWAP, WALLET, lambda s, side, t:
                       paper.Quote(t, D(100), 100) if side == "bids" else None)
    assert len(r.fills) == 1 and r.balance == D("4995.00")
    assert "매수 생략" in r.note


def test_no_rebalance_on_drift():
    change = paper.Signal(SWAP.after, SWAP.after)
    assert not paper.simulate(MARKET, change, WALLET, lambda *a: pytest.fail("quote")).fills


def test_trade_window_and_once_only_notification(monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr(runner, "notify", lambda root, message: sent.append(message))
    monkeypatch.setattr(runner, "run", lambda *a: paper.Result((), D(0), "목표 유지"))
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a: SimpleNamespace(
        terminate=lambda: None, wait=lambda timeout: None))
    for minute in (-70, -10, -3, 0, 3):
        monkeypatch.setattr(runner, "now", lambda: OPEN + timedelta(minutes=minute))
        runner.main(tmp_path, tmp_path)
        assert len(sent) == int(minute >= -10)
    assert (tmp_path / "2026-12-22.status").read_text().strip().endswith(" sent")


def test_late_start_no_catch_up(monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr(runner, "notify", lambda root, message: sent.append(message))
    monkeypatch.setattr(runner, "run", lambda *a: pytest.fail("late execution"))
    monkeypatch.setattr(runner, "now", lambda: OPEN + timedelta(minutes=3))
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a: SimpleNamespace(
        terminate=lambda: None, wait=lambda timeout: None))
    runner.main(tmp_path, tmp_path)
    assert len(sent) == 1 and "중단" in sent[0]


def test_paper_memo_only_to_self_and_check_result(monkeypatch):
    monkeypatch.setattr(runner, "kakao_token", lambda root: "test")
    def post(url, **kwargs):
        assert url == "https://kapi.kakao.com/v2/api/talk/memo/default/send"
        assert "실주문 없음" in kwargs["data"]["template_object"]
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"result_code": -1})
    monkeypatch.setattr(requests, "post", post)
    with pytest.raises(paper.Stop):
        runner.notify(None, "실주문 없음")


def test_sellable_cap_ask_depth_and_no_use_of_existing_cash():
    wallet = paper.Account(WALLET.shares, {"SGOV": 7}, D(1000000), D(".001"))
    def quote(symbol, side, earliest):
        if symbol == "SGOV":
            return paper.Quote(earliest, D(100), 100)
        return paper.Quote(earliest, D(50), 4)
    result = paper.simulate(MARKET, SWAP, wallet, quote)
    sale, purchase = result.fills
    assert (sale.quantity, purchase.requested, purchase.quantity) == (7, 13, 4)
    assert result.balance == D("499.10")
    assert "7/50주" in result.message(MARKET) and "4/13주" in result.message(MARKET)


def test_signal_requires_settled_data_before_quote(tmp_path, monkeypatch):
    import pandas as pd
    stale = pd.DataFrame(index=pd.date_range("2026-10-01", "2026-12-18"))
    monkeypatch.setattr(paper, "load_market_data", lambda _: SimpleNamespace(
        tqqq=stale, qqq=stale, ixic=stale))
    with pytest.raises(paper.Stop, match="직전 거래일"):
        paper.signal(tmp_path, MARKET, None)


def test_account_to_cash_and_back():
    to_cash = paper.Signal((D(1), D(0)), (D(0), D(0)))
    quote = lambda s, side, t: paper.Quote(t, D("100"), 1000)
    result = paper.simulate(MARKET, to_cash, WALLET, quote)
    assert result.balance == D("10089.90")
    half_entry = paper.Signal(to_cash.after, (D(0), D(".5")))
    result = paper.simulate(MARKET, half_entry, WALLET, quote)
    assert result.fills[0].quantity == 499 and result.balance == D("49.60")


def test_mock_open_with_fresh_bid_then_ask(monkeypatch, tmp_path):
    class Client:
        def _account_get(self, path, seq, params):
            assert path == "/api/v1/orderbook"
            bid = params["symbol"] == "SGOV"
            return {"timestamp": OPEN.isoformat(), "currency": "USD",
                    "bids" if bid else "asks": [{"price": "100" if bid else "50", "volume": "1000"}]}
    monkeypatch.setattr(runner, "connect", lambda *a: (Client(), 1))
    monkeypatch.setattr(runner, "signal", lambda *a: SWAP)
    monkeypatch.setattr(runner, "account", lambda *a: WALLET)
    monkeypatch.setattr(runner, "now", lambda: OPEN)
    monkeypatch.setattr(paper, "now", lambda: OPEN)
    marks = []
    result = runner.run(tmp_path, MARKET, marks.append)
    assert marks == ["preflight", "signal-ready", "account", "ready", "quoting"]
    assert result.fills[-1].quantity == 99
    assert "매도 순액 $4,995.00" in result.message(MARKET)


@pytest.mark.parametrize("day, expected_hour", [
    (date(2026, 12, 22), 23),
    (date(2027, 3, 15), 22),
    (date(2027, 11, 8), 23),
])
def test_service_ignores_early_launch_and_runs_once_at_exchange_time(
    day, expected_hour, monkeypatch, tmp_path,
):
    opening = paper.session(day).opening
    start = opening - timedelta(minutes=10)
    assert (start.hour, start.minute) == (expected_hour, 20)
    calls = []
    times = iter([start - timedelta(hours=7), start - timedelta(seconds=1),
                  start, start + timedelta(seconds=10), opening])
    monkeypatch.setattr(runner, "now", lambda: next(times))
    monkeypatch.setattr(runner.time, "sleep", lambda n: None)
    monkeypatch.setattr(runner, "main", lambda root, state:
                        calls.append((state / "clock.status").read_text()))
    with pytest.raises(StopIteration):
        runner.serve(tmp_path, tmp_path)
    assert len(calls) == 1
    assert calls[0].startswith(start.isoformat())
    assert f"start={start.isoformat()}" in calls[0]


def test_service_rechecks_new_york_day_after_sleep_and_holiday(monkeypatch, tmp_path):
    monday = paper.session(date(2026, 12, 28))
    times = iter([
        paper.datetime.fromisoformat("2026-12-25T23:20:00+09:00"),
        paper.datetime.fromisoformat("2026-12-28T00:20:00+09:00"),
        monday.opening - timedelta(minutes=9, seconds=51),
    ])
    calls = []
    monkeypatch.setattr(runner, "now", lambda: next(times))
    monkeypatch.setattr(runner.time, "sleep", lambda n: None)
    monkeypatch.setattr(runner, "main", lambda root, state:
                        calls.append((state / "clock.status").read_text()))
    with pytest.raises(StopIteration):
        runner.serve(tmp_path, tmp_path)
    assert len(calls) == 1
    assert "NY=2026-12-28 start=2026-12-28T23:20:00+09:00" in calls[0]
