import exchange_calendars as xcals
import numpy as np
import pandas as pd
import pytest

from backtests.unlevered.engine import PathResult, metrics, simulate, windows
from backtests.unlevered.run import read_prices
from backtests.unlevered.signals import group, min_variance, single, tps, transitions
from scripts.fetch_unlevered import ResearchClient


def test_open_gap_both_fees_and_unfilled_last_signal():
    prices = np.array([[1.0, 1.0], [2.0, 1.0], [3.0, 2.0], [3.0, 4.0]])
    orders = np.array([[1.0, 0.0], [0.0, 1.0], [np.nan, np.nan], [0.0, 0.0]])
    path = simulate(prices, prices, orders)
    final = 1.5 / 1.001 * 0.999 / 1.001 * 2
    np.testing.assert_allclose(path.equity, [1, 1 / 1.001, final / 2, final])
    assert path.traded.tolist() == [False, True, True, False]
    orders[0] = [0.6, 0.6]
    with pytest.raises(ValueError):
        simulate(prices, prices, orders)


def test_partial_target_and_drift():
    o = np.array([[2.0], [4.0], [12.0], [12.0]])
    result = simulate(o, o, np.array([[0.5], [np.nan], [0.5], [0.5]]), fee=0)
    np.testing.assert_allclose(result.exposure, [0, 0.5, 0.75, 0.5])
    np.testing.assert_allclose(result.equity, [1, 1, 2, 2])


def test_drawdown_duration_censoring_and_start():
    path = PathResult(np.array([1, 0.5, 1, 0.9, 0.8, 0.9]), np.zeros(6), np.ones(6))
    days = np.arange(6)
    row = metrics(path, days, 0, 6)
    assert row["mdd"] == -0.5 and row["tuw_days"] == 2 and row["recovered"]
    assert row["longest_days"] == 3 and row["longest_open"]
    tail = metrics(path, days, 3, 6)
    assert not tail["recovered"] and tail["recovery_days"] == 1
    assert tail["total"] == pytest.approx(-0.1)


def test_windows_are_complete():
    days = pd.bdate_range("1999-03-10", "2026-12-23")
    r = [(days[a], days[b - 1]) for k, a, b in windows(days) if k == "r5"]
    assert r[0][0] == pd.Timestamp("1999-04-01")
    assert r[-1][1] == pd.Timestamp("2026-11-30")


def sample(n=520):
    dates = pd.bdate_range("2013-01-01", periods=n)
    rng = np.random.default_rng(123)
    c = pd.Series(np.exp(rng.normal(0, 0.02, n).cumsum()), index=dates)
    frame = pd.DataFrame(
        {"Close": c, "High": c * 1.01, "Low": c * 0.99, "Open": c * 0.998}
    )
    prices = pd.DataFrame(
        {
            "QQQ": c,
            "SPY": np.exp(rng.normal(0, 0.01, n).cumsum()),
            "GLD": np.exp(rng.normal(0, 0.015, n).cumsum()),
        }
    )
    ends = dates.month != (dates + pd.offsets.BDay()).month
    return frame, prices, ends


def test_no_future_price_and_warmup():
    f, p, ends = sample()
    models = dict(single(f, ends))
    assert models["faber10"].first_valid_index() == f.index[ends][9]
    assert models["risk-control"].first_valid_index() == f.index[41]
    assert models["stage6"].iloc[-1] == 1
    assert models["supertrend"].index[0] == f.index[9]
    for k, x in single(f.iloc[:387], ends[:387]):
        pd.testing.assert_series_equal(
            x.sort_index(), models[k].sort_index().loc[: f.index[386]]
        )
    groups = dict(group(p, ends, ["GLD"]))
    for k, x in group(p.iloc[:387], ends[:387], ["GLD"]):
        pd.testing.assert_frame_equal(x, groups[k].loc[: f.index[386]])
        assert (x.sum(axis=1) <= 1 + 1e-12).all()


def test_boundaries_precedence_and_covariance():
    x = pd.Series([False, True, True])
    y = pd.Series([False, False, True])
    np.testing.assert_allclose(transitions(x, y), [np.nan, 1, 0])
    np.testing.assert_allclose(min_variance(np.diag([1.0, 4.0])), [0.8, 0.2])
    np.testing.assert_allclose(min_variance(np.array([[1.0, 2.0], [2.0, 5.0]])), [1, 0])
    frame, _, ends = sample(310)
    frame.loc[:, :] = 1.0
    models = dict(single(frame, ends))
    assert models["faber10"].isna().all()
    assert models["channel20"].iloc[20] == 0
    assert models["risk-control"].iloc[41] == 1.0


def test_tps_uses_fill_and_freezes_purchases():
    c = pd.Series(
        [120.0, 119.0, 118.0, 117.0, 116.0, 115.0, 114.0, 113.0, 112.0, 130.0]
    )
    o = c.copy()
    o.iloc[4] = 115.5
    ma = pd.Series(100.0, index=c.index)
    ma.iloc[6] = 115.0
    orders = tps(c, o, ma)
    assert orders.dropna().to_dict() == {3: 0.1, 5: 0.3, 9: 0.0}


def test_fetch_page_limit_and_no_retries(monkeypatch):
    from scripts.toss_api import TossApiClient

    monkeypatch.setattr(TossApiClient, "get_candles", lambda self, symbol, **kw: kw)
    kw = ResearchClient("test", "test").get_candles("GLD", count=200, adjusted=True)
    assert kw == {
        "count": 100,
        "adjusted": True,
        "rate_limit_retries": 0,
        "transient_retries": 0,
    }


def test_session_gap(tmp_path):
    path = tmp_path / "data.csv"
    path.write_text(
        "Date,Open,High,Low,Close\n1999.03.10,1,1,1,1\n2026.12.23,1,1,1,1\n"
    )
    cal = xcals.get_calendar("XNAS", start="1999-03-01", end="2027-01-31")
    with pytest.raises(ValueError, match="session mismatch"):
        read_prices(path, "QQQ", cal)


def test_rising_prices_have_no_underwater_period():
    path = PathResult(np.arange(1, 7), np.zeros(6), np.ones(6))
    assert metrics(path, np.arange(6), 0, 6)["longest_days"] == 0


def test_selection_only_uses_december_close_and_prior_history():
    from backtests.unlevered.selection import blend

    index = pd.bdate_range("2000-12-01", "2006-12-20")
    dates = index[index.month != (index + pd.offsets.BDay()).month]
    orders = pd.DataFrame({"cash": 0.0, "hold": 1.0}, index=dates).reindex(index)
    history = {}
    n = len(index)
    for k in ("cash", "hold"):
        value = np.ones(n)
        if k == "hold":
            value[index < "2006"] = np.linspace(1, 2, (index < "2006").sum())
            value[index >= "2006"] = 0.2
        history[k] = PathResult(value, np.zeros(n), np.ones(n))
    signals, choices = blend(orders, history, np.arange(n))
    assert len(choices) == 4
    assert choices[0]["signal"].isoformat() == "2005-12-30"
    assert signals["leader1"].dropna().tolist() == [1.0] * 12
    assert signals["balanced1"].dropna().tolist() == [1.0] * 12


def test_drawdown_filter_includes_exactly_twenty_percent():
    f, _, ends = sample(310)
    f.loc[:, :] = 100.0
    day = f.index[ends][-1]
    f.loc[day, "Close"] = 80.0
    assert dict(single(f, ends))["near20"].loc[day]
    f.loc[day, "Close"] = 79.9999
    assert not dict(single(f, ends))["near20"].loc[day]


def test_risk_control_observation_lag_and_variance_month():
    f, _, ends = sample(310)
    rules = dict(single(f, ends))
    i = 41
    squared = np.log(f.Close / f.Close.shift()) ** 2
    vol = max(np.sqrt(squared.iloc[i - n : i].mean() * 252) for n in (20, 40))
    assert rules["risk-control"].iloc[i] == pytest.approx(min(1, 0.1 / vol))
    a, b = np.flatnonzero(ends)[:2]
    realized = f.Close.pct_change().iloc[a + 1 : b + 1]
    expected = min(1, 0.15**2 / 12 / ((realized - realized.mean()) ** 2).sum())
    assert rules["variance"].iloc[0] == pytest.approx(expected)


def test_endless_price_rally_and_no_sale():
    values = np.arange(1.0, 310.0)[:, None]
    signals = np.ones_like(values)
    path = simulate(values, values, signals)
    assert path.traded.sum() == 1
    assert path.equity[-1] == pytest.approx(309 / 2 / 1.001)
