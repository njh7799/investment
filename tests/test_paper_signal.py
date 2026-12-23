from datetime import date
from types import SimpleNamespace

import pandas as pd
import pytest

from backtests import MarketData
from scripts import paper_open as paper, run_paper_open as runner


MARKET = paper.session(date(2026, 12, 23))


@pytest.fixture
def inputs(monkeypatch):
    sessions = paper.xcals.get_calendar("XNAS").sessions_in_range("2026-10-01", MARKET.previous)[-32:]
    frame = pd.DataFrame({"Open": 52., "High": 53., "Low": 51., "Close": 52.07}, index=sessions)
    market_data = MarketData(frame.copy(), frame.copy(), frame.copy())
    monkeypatch.setattr(paper, "load_market_data", lambda root: market_data)
    bars = [dict(timestamp=f"{day.date()}T14:00:00+09:00", currency="USD",
                 openPrice="52", highPrice="53", lowPrice="51", closePrice="52.07")
            for day in sessions]
    return market_data, bars


def feed(*batches):
    pages = iter(batches)
    def candles(symbol, count):
        assert (symbol, count) == ("TQQQ", 40)
        return {"candles": next(pages)}
    return SimpleNamespace(get_candles=candles)


@pytest.mark.parametrize("latest", ["52.08", "52.07", "52.09", "52.99"])
def test_recheck_recalculates_on_copy_using_second_response(inputs, monkeypatch, latest):
    data, bars = inputs
    snapshots = []
    def strategy(snapshot):
        snapshots.append(snapshot.tqqq.Close.iloc[-1])
        assert snapshot.tqqq.index.equals(data.tqqq.index)
        return None, pd.DataFrame({"SGOV": [.5, float(snapshots[-1] < 52.5)],
                                   "TQQQ": [.5, float(snapshots[-1] >= 52.5)]}), None, None
    monkeypatch.setattr(paper, "build_active_vo_allocation", strategy)
    current = dict(bars[-1], timestamp="2026-12-23T14:00:00+09:00", closePrice="99")
    client = feed([*bars[:-1], dict(bars[-1], closePrice="52.08")],
                  [current, *bars[:-1], dict(bars[-1], closePrice=latest)])
    if latest == "52.99":
        with pytest.raises(paper.Stop, match="신호 변경"):
            paper.signal(None, MARKET, client)
    else:
        assert paper.signal(None, MARKET, client).after == (1, 0)
    assert snapshots == [52.07, float(latest)]
    assert data.tqqq.Close.iloc[-1] == 52.07


def test_matching_bars_need_only_one_read(inputs, monkeypatch):
    data, bars = inputs
    expected = paper.Signal((1, 0), (0, 1))
    monkeypatch.setattr(paper, "_targets", lambda snapshot: expected)
    assert paper.signal(None, MARKET, feed(bars)) == expected


@pytest.mark.parametrize("invalid", ["missing", "duplicate", "NaN", "54", "bad_time", "currency"])
def test_bad_recheck_never_proceeds(inputs, monkeypatch, invalid):
    data, bars = inputs
    monkeypatch.setattr(paper, "_targets", lambda snapshot: snapshot is data)
    changed = [*bars[:-1], dict(bars[-1], closePrice="52.08")]
    if invalid == "missing":
        bad = bars[:-1]
    elif invalid == "duplicate":
        bad = bars + [bars[0]]
    else:
        extra = {"bad_time": {"timestamp": "2026-12-22T10:00:00"},
                 "currency": {"currency": "KRW"}}.get(invalid, {"closePrice": invalid})
        bad = [*bars[:-1], dict(bars[-1], **extra)]
    with pytest.raises(paper.Stop, match="일봉"):
        paper.signal(None, MARKET, feed(changed, bad))


@pytest.mark.parametrize("error", [paper.Stop("TQQQ 종가 재조회 후 매매 신호 변경"),
                                   RuntimeError("internal details")])
def test_stop_saves_stage_and_public_reason_only(tmp_path, monkeypatch, error):
    def abort(root, market, mark):
        mark("preflight")
        raise error
    messages = []
    monkeypatch.setattr(runner, "now", lambda: MARKET.opening)
    monkeypatch.setattr(runner, "run", abort)
    (tmp_path / "dot-open").touch()
    monkeypatch.setattr(runner, "notify", lambda *args: pytest.fail("Kakao"))
    monkeypatch.setattr(runner, "share_open", lambda state, day, message: messages.append(message))
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a: SimpleNamespace(
        terminate=lambda: None, wait=lambda timeout: None))
    runner.main(tmp_path, tmp_path)
    reason = (tmp_path / "2026-12-23.reason").read_text()
    assert "preflight" in reason and "internal details" not in reason
    assert ("신호 변경" if isinstance(error, paper.Stop) else "연결 확인") in reason
    assert messages[0].splitlines()[-1] in reason
    assert "stopped-dot-ready" in (tmp_path / "2026-12-23.status").read_text()


def test_cash_classification_uses_first_open_after_signal(inputs, monkeypatch):
    data, bars = inputs
    idx = data.tqqq.index[-4:]
    weights = pd.DataFrame({"SGOV": [.5, 1., 1., 1.], "TQQQ": [0., 0., 0., 0.]}, index=idx)
    monkeypatch.setattr(paper, "build_active_vo_allocation", lambda data: (None, weights, None, None))
    def candles(symbol, count):
        if symbol == "TQQQ":
            return {"candles": bars}
        assert symbol == "SGOV"
        return {"candles": [dict(bars[-2], openPrice="100", highPrice="101",
                                 lowPrice="99", closePrice="100")]}
    change = paper.signal(None, MARKET, SimpleNamespace(get_candles=candles))
    assert change.entry_day == idx[-2].date() and change.cash_reference == 100
    account = paper.Account({"SGOV": 50, "TQQQ": 0}, {"SGOV": 50}, paper.D(99), paper.ZERO)
    quote = lambda s, side, t: paper.Quote(t, paper.D(98), 1000)
    assert not paper.simulate(MARKET, change, account, quote).fills


def test_same_targets_use_corrected_entry_day_and_price_for_cash(inputs, monkeypatch):
    data, bars = inputs
    idx = data.tqqq.index[-4:]
    def strategy(snapshot):
        # Both forecasts end at 100% TQQQ. The revision shifts the entry one day.
        tqqq = [0., 0., 1., 1.] if snapshot.tqqq.Close.iloc[-1] == 52.08 else [0., 1., 1., 1.]
        weights = pd.DataFrame({"SGOV": 0., "TQQQ": tqqq}, index=idx)
        return None, weights, None, None
    monkeypatch.setattr(paper, "build_active_vo_allocation", strategy)
    revised = [*bars[:-1], dict(bars[-1], openPrice="53", closePrice="52.08")]
    change = paper.signal(None, MARKET, feed(revised, revised))
    assert change.entry_day == idx[-1].date() and change.cash_reference == 53
    assert data.tqqq.Open.iloc[-1] == 52
    account = paper.Account({"SGOV": 0, "TQQQ": 50}, {"TQQQ": 50}, paper.D("52.50"), paper.ZERO)
    quote = lambda s, side, t: paper.Quote(t, paper.D(50), 1000)
    assert not paper.simulate(MARKET, change, account, quote).fills
