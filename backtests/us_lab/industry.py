"""Independent US sector experiments. Nine ETFs are kept in a fixed tie order."""

import numpy as np
import pandas as pd

from backtests.unlevered.engine import simulate

from .common import FEES, MAJOR, month_ends

SECTORS = ("XLK", "XLY", "XLP", "XLE", "XLF", "XLI", "XLV", "XLU", "XLB")


def top_three(values, ascending=False):
    if not np.isfinite(values).all():
        raise ValueError("incomplete cross section")
    return (values.rank(ascending=ascending, method="first") <= 3).astype(float) / 3


def signals(c, ends):
    """Rows are information dates. Absence of a row means retain shares."""
    months = c.loc[ends]
    returns = c.pct_change()
    equal = pd.Series(1 / len(c.columns), index=c.columns)
    initial = equal.to_frame().T.set_axis(c.index[:1])
    yield "hold9", initial
    for name, step in [("equal", 1), ("quarter", 3), ("annual", 12)]:
        dates = months.index[months.index.month % step == 0]
        yield (
            name,
            pd.DataFrame(
                equal.to_numpy()[None, :].repeat(len(dates) + 1, axis=0),
                index=c.index[:1].append(dates),
                columns=c.columns,
            ),
        )
    for symbol in c.columns:
        x = equal.copy()
        x[symbol] = 0
        x = x / x.sum()
        yield (
            "omit_" + symbol,
            pd.DataFrame(
                [x] * (len(months) + 1), index=c.index[:1].append(months.index)
            ),
        )

    for n in (3, 6, 12):
        mom = months.pct_change(n).iloc[n:]
        for side in ("winner", "loser"):
            picks = mom.rank(axis=1, method="first", ascending=side == "loser") <= 3
            yield f"{side}_{n}", pd.concat([initial, picks / 3])
    # Each month's most negative daily return, counting the first overnight gap.
    closed = returns.iloc[1:].groupby(returns.index[1:].to_period("M")).idxmin()
    closed.index = closed.index.to_timestamp()
    closed = closed.reindex(months.index.to_period("M").to_timestamp()).iloc[1:]
    unique = closed.apply(lambda x: ~x.duplicated(keep=False), axis=1)
    yield "unique_low", pd.concat([initial, (unique / 9).set_axis(months.index[1:])])


def conditional_signals(returns, market, ends):
    initial = pd.DataFrame(1 / 9, index=returns.index[:1], columns=returns.columns)
    for n in (126, 252, 504):
        rules = {key: {} for key in ("downside", "frequency", "correlation")}
        for i in np.flatnonzero(ends):
            if i < n:
                continue
            date = returns.index[i]
            block = returns.iloc[i - n + 1 : i + 1]
            sp = market.loc[block.index]
            down = block.loc[sp < 0]
            if down.empty:
                raise ValueError("no down sessions")
            rules["downside"][date] = top_three(down.mean())
            rules["frequency"][date] = top_three(
                down.gt(sp.loc[down.index], axis=0).mean()
            )
            corr = block.corr()
            avg = (corr.sum(min_count=len(corr)) - 1) / (len(corr) - 1)
            rules["correlation"][date] = top_three(avg, ascending=True)
        for k, values in rules.items():
            yield (
                f"{k}_{n}",
                pd.concat([initial, pd.DataFrame.from_dict(values, orient="index")]),
            )


def portfolios(frames):
    spy = frames["SPY"]
    c = pd.DataFrame({k: frames[k].Close for k in SECTORS})
    o = pd.DataFrame({k: frames[k].Open for k in SECTORS})
    ends = month_ends(c.index)
    paths = {}

    def add(name, frame, opens, closes):
        if not frame.columns.equals(opens.columns) or not frame.index.is_unique:
            raise ValueError("misaligned orders")
        orders = frame.reindex(c.index).to_numpy()
        for fee in FEES:
            paths[fee, name] = simulate(
                opens.to_numpy(), closes.to_numpy(), orders, fee
            )

    for name, orders in signals(c, ends):
        add(name, orders, o, c)
    for name, orders in conditional_signals(
        c.pct_change(), spy.Close.pct_change(), ends
    ):
        add(name, orders, o, c)
    op, cl = spy.Open.to_frame("SPY"), spy.Close.to_frame("SPY")
    initial = pd.DataFrame({"SPY": [1.0]}, index=c.index[:1])
    add("spy", initial, op, cl)
    for n in (1, 3, 6):
        x = c.loc[ends].pct_change(n).iloc[n:]
        fraction = (x > 0).mean(axis=1)
        for k, weight in [("breadth", fraction), ("contrary", 1 - fraction)]:
            add(f"{k}_{n}", pd.concat([initial, weight.to_frame("SPY")]), op, cl)
    return paths, c


def review(stats, rows):
    result = stats.loc[0.001].copy()
    result["cost2_cagr"] = stats.loc[0.002].cagr
    result["cost5_cagr"] = stats.loc[0.005].cagr
    fixed = rows.loc[(rows.fee_rate == 0.001) & rows.period.isin(MAJOR)].set_index(
        ["model", "period"]
    )
    for name, row in result.iterrows():
        control = (
            "spy" if name.startswith(("breadth_", "contrary_", "spy")) else "equal"
        )
        ref = result.loc[control]
        part, base = fixed.loc[name], fixed.loc[control]
        wins = int(
            (
                (part.cagr.round(12) > base.cagr.round(12))
                & (part.mdd.round(12) > base.mdd.round(12))
            ).sum()
        )
        result.loc[name, "benchmark"] = control
        result.loc[name, "fixed_wins"] = wins
        passed = (
            wins >= 2
            and row.annual_trades <= 20
            and all(
                round(row[col], 12) > round(ref[col], 12)
                for col in [
                    "cagr",
                    "mdd",
                    "cost2_cagr",
                    "r5_cagr_median",
                    "r10_cagr_median",
                    "r5_mdd_median",
                    "r10_mdd_median",
                ]
            )
        )
        result.loc[name, "screen"] = bool(passed)
    return result.reset_index()
