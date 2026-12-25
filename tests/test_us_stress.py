import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from backtests.stress.accounts import entry, withdraw
from backtests.stress.audit import perturbations
from backtests.stress.events import matched
from backtests.stress.outcomes import forecast, spaced
from backtests.stress.signals import GRID, option_flags, signals, synchrony, term
from backtests.stress.trades import addon, controls
from backtests.us_lab.common import calendar, month_ends, read
from backtests.us_lab.flows import liquidate
from backtests.us_lab.frontier import integer_path
from backtests.us_lab.industry import SECTORS

D = Path("results/research/us-stress")


def test_option_lag_boundaries_and_gap(tmp_path, monkeypatch):
    ix = pd.date_range("2009-09-18", periods=5)
    raw = pd.DataFrame(dict(VIX=[19, 20, 21, 22, 23], VIX3M=20.0), index=ix)
    f = option_flags(raw, ix)
    assert f.iloc[0].isna().all()
    assert not f.iloc[1].any() and f[100].iloc[2] == 0 and f[105].iloc[3] == 0
    assert f.iloc[-1].all()
    monkeypatch.setattr("backtests.stress.signals.CACHE", tmp_path)
    for c in raw.columns:
        raw[c].rename("CLOSE").iloc[:-1].to_csv(
            tmp_path / f"{c}.txt", index_label="DATE", date_format="%m/%d/%Y"
        )
    with pytest.raises(ValueError, match="incomplete"):
        term(ix)


def test_all_signals_match_prefix_and_require_complete_windows():
    ix = calendar().sessions_in_range("2010-01-04", "2020-04-08")
    rng = np.random.default_rng(123)
    c = pd.DataFrame(
        np.exp(rng.normal(0, 0.01, (len(ix), 9)).cumsum(axis=0)),
        index=ix,
        columns=SECTORS,
    )
    q = pd.DataFrame(dict(Open=c.XLP, Close=c.XLK))
    raw = pd.DataFrame(dict(VIX=rng.uniform(15, 25, len(ix)), VIX3M=20.0), index=ix)
    full = signals(q, q, c, raw)
    assert len(full) == 3 * len(GRID)
    assert full["green_day", 126].first_valid_index() == ix[125]
    assert full["daily", 100].first_valid_index() == ix[1]
    ends = ix[month_ends(ix)]
    assert full["dispersion", 60].first_valid_index() == ends[61]
    for k, series in signals(q.iloc[:-123], q.iloc[:-123], c.iloc[:-123], raw).items():
        pd.testing.assert_series_equal(series, full[k].iloc[:-123])
    r = c.pct_change()
    assert synchrony(r, 63).iloc[-1] == pytest.approx(
        r.tail(63).corr().to_numpy()[np.triu_indices(9, 1)].mean()
    )


def scenario(opens, closes, base, signals, blocks, mode="gate", initial=100000):
    ix = pd.bdate_range("2020-01-01", periods=len(opens))
    frame = pd.DataFrame(dict(Open=opens, Close=closes), index=ix)
    return addon(
        frame,
        *[pd.Series(a, index=ix) for a in (base, signals, blocks)],
        mode,
        0.001,
        initial=initial,
    )


def test_block_does_not_consume_attempt_entry_equality_stop_and_reset():
    path, w, tr = scenario(
        [100] * 10,
        [100, 90, 90, 100, 99, 110, 120, 130, 110, 101],
        [1, 0.5, 0.5, 0.5, 0.5, 0.5, 1, 0.5, 0.5, 0.5],
        [False, True, True, False, False, True, False, False, True, False],
        [False, True] + [False] * 8,
    )
    np.testing.assert_array_equal(w, [1, 0.5, 1, 1, 0.5, 0.5, 1, 0.5, 1, 1])
    assert not path.traded[0] and path.traded[3] and path.traded[5]
    assert len(tr) == 2 and tr[0]["reason"] == "stop" and tr[1]["reason"] == "open"
    assert tr[0]["price_change"] == 0


def test_unaffordable_does_not_create_phantom_entry_or_late_fill():
    path, w, tr = scenario(
        [100, 100, 1000, 100, 100, 500],
        [100] * 6,
        [0, 0, 0, 0, 0, 0],
        [False, True, False, True, False, False],
        [False] * 6,
        initial=500,
    )
    assert not path.traded[2] and len(tr) == 1 and path.traded[4]
    assert w[2] == 0
    _, w, tr = scenario(
        [10] * 4, [10] * 4, [1, 0.5, 0.5, 0.5], [False, False, False, True], [False] * 4
    )
    assert not tr and w[-1] == 1


def test_exit_filters_only_when_requested():
    args = (
        [100] * 6,
        [100] * 6,
        [1, 0.5, 0.5, 0.5, 0.5, 0.5],
        [False, False, True, False, False, True],
        [False, False, False, True, False, False],
    )
    assert scenario(*args)[1][-1] == 1
    _, w, tr = scenario(*args, mode="exit")
    assert w[-1] == 0.5 and tr[0]["reason"] == "filter" and len(tr) == 1


def test_integer_active_path_and_sensitivity_match():
    q, t = read("QQQ"), read("TQQQ")
    s = read("SPY")
    base, cross = controls(t)
    assert base.iloc[:30].eq(1).all()
    guards = dict(perturbations(q, s))
    prices, weights, _ = addon(t, base, cross, guards["window126"], "gate", 0.001)
    reference = integer_path(t, pd.Series(weights, index=t.index), 0.001)
    np.testing.assert_allclose(prices.equity, reference.equity)
    variants = pd.read_csv(D / "sensitivity.csv", index_col="model")
    summary = pd.read_csv(D / "summary.csv", index_col="model")
    for days in (84, 126, 168):
        for col in ["cagr", "mdd", "cost2_cagr", "cost5_cagr", "longest_days"]:
            assert variants.loc[f"window{days}", col] == pytest.approx(
                summary.loc[f"gate_green_day__{days}", col]
            )


def test_refill_decision_does_not_use_execution_price():
    op = np.ones((1, 25))
    op[:, 12] = 2
    prev = np.ones_like(op)
    rules = [(12, "annual"), (12, "positive"), (12, "never")]

    def run():
        return withdraw(op, rules, 0.05, 0, 0, 0.001, prev)[0]

    x = run()
    assert x[1] == pytest.approx(x[2]) and x[0] > x[1]
    prev[:, 12] = 1.1
    assert run()[0] == pytest.approx(run()[1])


def test_households_match_fixed_spending_and_flat_market():
    op = np.ones((1, 121))
    for n in [0, 12, 24, 36, 60]:
        original = liquidate(op, n, 0.001)
        result = withdraw(op, [(n, "never")], 0.05, 0, 0, 0.001, op)
        np.testing.assert_allclose(result[:, 0], original)
    for n in [1, 3, 6, 12]:
        assert entry(op, n, 0.0, 0.001)[0] == pytest.approx(0.999 / 1.001)
    assert entry(op, 12, 0.03, 0)[0] > entry(op, 1, 0.03, 0)[0]


def test_matches_exclude_calendar_conflicts_and_spaced_horizons():
    ix = pd.date_range("2019-01-01", periods=10, freq="7D")
    x = pd.Series(np.arange(10), index=ix)
    a, b = matched(x, ix[[1, 3, 6, 7]], ix[[4]], 7)
    assert list(a.index) == [ix[1]] and b.iloc[0] == 1
    assert list(spaced([1, 1, 0, 1, 1, 1, 1], 3)) == [0, 3, 6]


def test_forecasts_retrain_only_on_completed_pairs():
    ix = pd.date_range("2000-01-01", periods=80, freq="MS")
    x = pd.DataFrame(
        {"current": np.arange(80) + 1.0, "risk": np.arange(80) + 3.0, "flag": 0.0},
        index=ix,
    )
    before = forecast(x)
    assert before.index[0] == ix[60]
    np.testing.assert_allclose(before.baseline, before.augmented)
    x.loc[ix[70] :, "risk"] *= 4
    pd.testing.assert_frame_equal(before.iloc[:10], forecast(x).iloc[:10])


def test_coverage_of_frozen_panels():
    checks = pd.read_csv(D / "checks.csv")
    assert checks.groupby("family").size().eq(3).all() and len(checks) == 168
    assert checks.groupby("family").primary.sum().eq(1).all()
    assert len(pd.read_csv(D / "households.csv")) == 3248
    assert len(pd.read_csv(D / "events.csv")) == 160
    assert len(pd.read_csv(D / "risk-audit.csv")) == 36
    assert set(pd.read_csv(D / "periods.csv").fee_rate) == {0.001, 0.002, 0.005}
    assert "Cboe" in json.loads((D / "metadata.json").read_text())["inputs"]
    for f in D.glob("*.gz"):
        with gzip.open(f, "rt") as file:
            assert next(file).strip()


def test_isolation_requires_calendar_coverage_for_both_controls():
    ix = pd.date_range("2014-12-26", periods=7, freq="7D")
    x = pd.Series(np.arange(7), index=ix)
    assert len(matched(x, ix[[1, 4]], [], 7, first_year=2000)[0]) == 2
    a, b = matched(x, ix[[1, 4]], [], 7, first_year=2015)
    assert list(a.index) == [ix[4]] and b.iloc[0] == 4
    table = pd.read_csv(D / "events.csv", parse_dates=["first_event"])
    clean = table[table.isolated]
    assert (
        (clean.first_event - pd.to_timedelta(clean.days, unit="D")).dt.year >= 2015
    ).all()


def test_rate_state_keeps_first_month_without_inventing_transition():
    data = pd.read_csv(D / "horizons.csv")
    spy = data[(data.asset == "SPY") & (data.horizon == 12)]

    def samples(name):
        return spy[(spy.signal == name) & (spy.selection != "spaced")].n.sum()

    assert samples("inverted") == 394
    assert samples("released") == samples("new_inversion") == 393
