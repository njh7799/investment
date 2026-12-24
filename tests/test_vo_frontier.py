import numpy as np
import pandas as pd
import pytest

from backtests.core import MarketData, run_weight_strategy
from backtests.vo_frontier import REPRESENTATIVES, _breakout, _steps, _wait, build
from backtests.vo_v_recovery import build_active_vo_weights


def _prices(close, opening=None):
    opening = close if opening is None else opening
    return pd.DataFrame(
        {
            "Open": opening,
            "High": np.maximum(opening, close),
            "Low": np.minimum(opening, close),
            "Close": close,
        }
    )


def _ends(index):
    return pd.Series(index + pd.offsets.BMonthEnd(0) == index, index=index)


def test_grid_uses_reference_targets_and_is_invariant_to_future_data():
    index = pd.bdate_range("2020-01-09", "2021-05-31")
    rng = np.random.default_rng(700)
    close = pd.Series(
        100 * (1 + rng.normal(0, 0.017, len(index))).cumprod(), index=index
    )
    qqq = _prices(close, close.shift().fillna(100))
    tqqq = _prices(100 * (1 + 3 * close.pct_change().fillna(0)).cumprod())
    data = MarketData(qqq, qqq, tqqq)
    ends = _ends(index)
    weights = build(data, ends)
    assert list(weights)[:2] == ["vo", "active"]
    _, active, vo = build_active_vo_weights(data)
    pd.testing.assert_series_equal(weights["active"], active)
    pd.testing.assert_series_equal(weights["vo"], vo)
    assert len(weights) == 83 and len(REPRESENTATIVES) == 27
    for family, setting in REPRESENTATIVES.items():
        assert sum(k.startswith(f"{family}__") for k in weights) == 3
        assert f"{family}__{setting}" in weights
    cutoff = pd.Timestamp("2021-04-14")
    partial = MarketData(qqq.loc[:cutoff], qqq.loc[:cutoff], tqqq.loc[:cutoff])
    prefix = build(partial, ends.loc[:cutoff])
    for key, series in weights.items():
        assert series.iloc[0] == 1 and series.between(0, 1).all()
        pd.testing.assert_series_equal(series.loc[:cutoff], prefix[key])
    with pytest.raises(ValueError, match="month-end"):
        build(data, ends.iloc[:-1])


def test_monthly_variance_and_volatility_require_ready_confirmed_month_end():
    index = pd.bdate_range("2021-01-08", "2021-04-12")
    returns = pd.Series(np.resize([-0.025, 0.02], len(index)), index=index)
    returns.loc["2021-03-01":] = 0
    frame = _prices(100 * (1 + returns).cumprod())
    weights = build(MarketData(frame, frame, frame), _ends(index))
    feb = returns.loc["2021-02"]
    expected = {
        "monthly_var__p15": 0.15**2 / 12 / ((feb - feb.mean()) ** 2).sum(),
        "monthly_vol__n21": 0.20
        / (returns.loc[:"2021-02-26"].tail(21).std() * np.sqrt(252)),
        "monthly_steps__n21": 0.0,
    }
    for key, value in expected.items():
        series = weights[key]
        assert series.loc[:"2021-02-25"].eq(1).all()
        np.testing.assert_allclose(series.loc["2021-02-26":"2021-03-30"], value)
        assert series.loc["2021-03-31":].eq(1).all()


def test_peak_boundary_and_next_open_execution_on_changed_targets_only():
    index = pd.bdate_range("2020-01-01", "2021-04-01")
    q = pd.Series(100.0, index=index)
    q.loc["2020-12-31":] = 80.0
    q.loc["2021-01-01":] = 79.99
    q.loc["2021-03-31":] = 80.0
    t = _prices(pd.Series(100.0, index=index))
    targets = build(MarketData(t, _prices(q), t), _ends(index))
    peak = targets["vo_peak__d20"]
    assert peak.loc[:"2021-01-28"].eq(1).all()
    assert peak.loc["2021-01-29":"2021-03-30"].eq(0).all()
    assert peak.loc["2021-03-31":].eq(1).all()
    assert targets["vo_joint__d20"].loc["2021-01-29"] == 0.5
    result = run_weight_strategy(t, peak, start=index[1])
    assert result.trades.index.tolist() == [
        index[1],
        pd.Timestamp("2021-02-01"),
        index[-1],
    ]


def test_risk_boundaries_and_asymmetric_reentry():
    vol = pd.Series([np.nan, 0.2, 0.201, 0.3, 0.301])
    assert _steps(vol).tolist() == [1, 1, 0.5, 0.5, 0]
    base = pd.Series([1, 0.5, 1, 0, 0.5, 0.5, 1])
    blocked = pd.Series([False, True, True, True, True, False, True])
    assert _wait(base, blocked).tolist() == [1, 0.5, 0.5, 0, 0, 0.5, 0.5]
    close = pd.Series([10, 10, 10, 11, 10, 9, 12, 13, 13])
    base = pd.Series([0.0] * 7 + [1.0, 0.0])
    assert _breakout(base, close, 2).tolist() == [0, 0, 0, 0.5, 0.5, 0, 0.5, 1, 0]


@pytest.mark.parametrize("entry_open, expected", [(120.0, 0.5), (121.0, 0.0)])
def test_filtered_addon_observes_virtual_entry_even_without_final_buy(
    entry_open, expected
):
    index = pd.bdate_range("2020-01-01", "2020-09-01")
    close = pd.Series(100.0, index=index)
    opening = close.copy()
    # Exactly half of the last 126 days are green on July 31. August adds more.
    opening.iloc[index.get_loc("2020-07-31") - 62 :] = 99
    qqq = _prices(close, opening)
    t = close.copy()
    t.loc["2020-08-03":"2020-08-07"] = 60
    t.loc["2020-08-10":] = 120
    t_open = t.copy()
    t_open.loc["2020-08-13"] = entry_open
    tqqq = _prices(t, t_open)
    weights = build(MarketData(qqq, qqq, tqqq), _ends(index))
    active = weights["active"]
    filtered = weights["active_greenaddon__n126"]
    assert weights["vo_green__n126"].at["2020-07-31"] == 0.5
    assert active.at["2020-08-12"] == 0.5
    assert active.at["2020-08-13"] == expected
    assert filtered.loc["2020-08-03":"2020-08-28"].eq(0).all()
    assert filtered.at["2020-08-31"] == expected
