import numpy as np
import pandas as pd
import pytest

from backtests.core import run_weight_strategy
from backtests.us_lab.common import HERE, calendar, month_ends
from backtests.us_lab.flows import cohorts, liquidate, sequence
from backtests.us_lab.frontier import episodes, integer_path, resampling
from backtests.us_lab.industry import SECTORS, conditional_signals, signals, top_three
from backtests.us_lab.questions import compare, matched


def test_execution_matches_reference_from_second_open_and_no_final_fill():
    dates = pd.bdate_range("2001-01-01", periods=6)
    frame = pd.DataFrame(
        {"Open": [100, 120, 110, 79, 62, 95], "Close": [101, 102, 85, 68, 74, 92]},
        index=dates,
    )
    targets = pd.Series([1, 1, 0.5, 0, 0.6, 0], index=dates)
    ours = integer_path(frame, targets, 0.002)
    ref = run_weight_strategy(frame, targets, start=dates[1], fee_rate=0.002)
    np.testing.assert_allclose(ours.equity[1:], ref.equity)
    assert ours.equity[0] == 100000 and ours.traded.tolist() == [
        False,
        True,
        False,
        True,
        True,
        True,
    ]
    assert ours.exposure[-1] > 0
    with pytest.raises(ValueError):
        integer_path(frame, targets + 1, 0.001)


def test_episode_attribution_and_common_bootstrap():
    dates = pd.bdate_range("2014-01-01", periods=1100)
    frame = pd.DataFrame(
        {"Open": np.arange(1.0, 1101), "Close": np.arange(2.0, 1102)}, index=dates
    )
    x = pd.Series(1.0, index=dates)
    z = x.copy()
    z.iloc[[10, 12, 14, -3, -1]] = 0
    weights = {"active": x, "x__1": z, "x__2": z.copy()}
    paths = {(0.001, k): integer_path(frame, w, 0.001) for k, w in weights.items()}
    logs, events = episodes(weights, paths)
    np.testing.assert_allclose(events.groupby("model").relative_log.sum(), logs.sum())
    assert len(events.loc[events.kind == "episode"]) == 8
    left = resampling(logs, 50)
    np.testing.assert_allclose(left.iloc[0], left.iloc[1])
    pd.testing.assert_frame_equal(left, resampling(logs, 50))


def test_wealth_order_is_irrelevant_without_flows_but_reverses_with_deposits():
    changes = np.ones((1, 120))
    changes[0, 0] = 0.75
    changes[0, -1] = 1.6
    x = sequence(changes)
    assert x["withdraw_weak_first"] < x["withdraw_strong_first"]
    assert x["save_weak_first"] > x["save_strong_first"]
    np.testing.assert_allclose(x["withdraw_weak_first"] + x["save_weak_first"], 1.2)


def test_reserves_are_spent_first_and_fees_both_ways():
    flat = np.ones((1, 121))
    for n in (0, 12, 24, 36):
        np.testing.assert_allclose(liquidate(flat, n, 0), 0.5, atol=1e-12)
    fee = 0.001
    np.testing.assert_allclose(
        liquidate(flat, 12, fee), 0.95 * (1 - fee) / (1 + fee) - 108 / 240
    )
    flat[:, 1:] = 0.00001
    assert liquidate(flat, 0, fee)[0] == 0


def test_entry_cohorts_and_liquidation_dates():
    index = pd.date_range("1993-01-01", periods=124, freq="MS")
    f = pd.DataFrame({"Open": 100.0}, index=index)
    raw, orders, _ = cohorts(f)
    assert len(orders) == 3
    first = raw[(raw.experiment == "entry") & (raw.fee_rate == 0.001)]
    assert len(first) == 111 * 4
    assert (
        str(first.start.iloc[0]) == "1993-02-01"
        and str(first.end.iloc[0]) == "1994-02-01"
    )
    np.testing.assert_allclose(first.balance, 0.999 / 1.001)


def test_only_same_weekday_pairs_and_missing_group():
    dates = pd.date_range("2024-01-05", periods=6, freq="7D")
    data = pd.Series(np.arange(6.0), index=dates)
    observed, control = matched(data, dates[[0, 2, 4, 5]])
    assert observed.index.tolist() == [dates[2]]
    assert control.iloc[0] == 2
    row = compare("absent", data.iloc[:0], data)[0]
    assert row["n_a"] == 0 and row["difference"] == "NA"


def test_context_alignment_and_coverage():
    context = pd.read_csv(
        HERE / "context.csv", parse_dates=["month_end", "observation"]
    )
    assert (context.observation < context.month_end).all()
    assert (
        context.observation.dt.to_period("M") == context.month_end.dt.to_period("M")
    ).all()
    assert context.flag.isin([0, 1]).all()
    assert context.groupby("indicator").size().to_dict() == {
        "inverted": 406,
        "short_vol_high": 207,
    }
    assert len(pd.read_csv(HERE / "fomc.csv").date.unique()) == 215
    assert pd.read_csv(HERE / "bls.csv").groupby("event").date.nunique().eq(143).all()


def test_industry_signals_use_complete_history_and_fixed_tie_order():
    assert list(top_three(pd.Series(1.0, index=SECTORS)).iloc[:3]) == [1 / 3] * 3
    index = calendar().sessions[2000:2810]
    rng = np.random.default_rng(123)
    c = pd.DataFrame(
        np.exp(rng.normal(0, 0.01, (len(index), 9)).cumsum(axis=0)),
        index=index,
        columns=SECTORS,
    )

    def run(c):
        ends = month_ends(c.index)
        return dict(
            [
                *signals(c, ends),
                *conditional_signals(c.pct_change(), c.iloc[:, 0].pct_change(), ends),
            ]
        )

    rules = run(c)
    for name, w in run(c.iloc[:668]).items():
        pd.testing.assert_frame_equal(w, rules[name].loc[: index[667]])
        assert w.notna().all().all() and w.sum(axis=1).between(0, 1 + 1e-12).all()
    assert rules["winner_3"].index[1] == index[month_ends(index)][3]
    assert index.get_loc(rules["frequency_504"].index[1]) >= 504


def test_published_years_only_include_base_cost():
    from reporting.build import archived_years

    year = dict(
        model="vo",
        period="year",
        start="2026-01-02",
        end="2026-12-23",
        total=0.03,
        mdd=-0.1,
    )
    rows = archived_years([{**year, "fee_rate": f} for f in (0.001, 0.002)])
    assert len(rows) == 1 and rows[0]["partial"] and rows[0]["model"] == "vo"


def test_industry_diagnostics_need_a_following_complete_month():
    from backtests.us_lab.questions import industry_tests

    dates = calendar().sessions[2000:4300]
    c = pd.DataFrame(
        np.exp(
            np.random.default_rng(23).normal(0, 0.01, (len(dates), 9)).cumsum(axis=0)
        ),
        index=dates,
        columns=SECTORS,
    )
    ends = dates[month_ends(dates)]
    rows = industry_tests(c)
    dispersion = next(
        x for x in rows if x["section"] == "all" and x["question"] == "12_dispersion"
    )
    assert dispersion["end"] == ends[-2].date()
    assert dispersion["n_a"] + dispersion["n_b"] == len(ends) - 62


def test_archives_have_one_result_per_portfolio_and_fee():
    from backtests.us_lab.common import RESULTS, FEES

    for directory, expected in [("vo-frontier", 85), ("us-lab", 36)]:
        path = RESULTS / directory
        summary = pd.read_csv(path / "summary.csv").set_index("model")
        assert len(summary) == expected and summary.index.is_unique
        periods = pd.read_csv(path / "periods.csv")
        full = periods.loc[periods.period == "full"].set_index(["fee_rate", "model"])
        assert full.index.is_unique
        for rate, col in zip(FEES, ["cagr", "cost2_cagr", "cost5_cagr"], strict=True):
            pd.testing.assert_series_equal(
                summary[col], full.loc[rate].cagr, check_names=False
            )


def test_historical_statement_date_agrees_with_last_day_of_meeting():
    from scripts.prepare_us_context import statement_date

    title = "June 27-28 Meeting - 2007"
    assert statement_date(title, "20070618") == "20070628"
    with pytest.raises(ValueError):
        statement_date(title, "20070627")
    dates = pd.read_csv(HERE / "fomc.csv").date
    assert "2007-06-28" in dates.values and "2007-06-18" not in dates.values
