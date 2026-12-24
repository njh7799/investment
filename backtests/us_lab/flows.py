"""All households observe identical first-of-month prices within a cohort."""

import numpy as np
import pandas as pd

from .common import FEES

DRAW = 1 / 240


def ordered(gross, flow):
    """Cash flow at the start of each month. Positive flow starts from zero."""
    forward = np.full(len(gross), float(flow <= 0))
    for change in gross.T:
        forward = np.maximum(0, forward + flow) * change
    return forward


def sequence(gross):
    reverse = gross[:, ::-1]
    np.testing.assert_allclose(ordered(gross, 0), ordered(reverse, 0), rtol=1e-12)
    first = gross[:, :12].prod(axis=1)
    last = reverse[:, :12].prod(axis=1)
    forward_bad = first < last
    result = {"first_year": first - 1, "last_year": last - 1}
    for label, flow in [("withdraw", -DRAW), ("save", DRAW)]:
        a, b = ordered(gross, flow), ordered(reverse, flow)
        result[label + "_weak_first"] = np.where(forward_bad, a, b)
        result[label + "_strong_first"] = np.where(forward_bad, b, a)
    return result


def liquidate(opens, reserve, fee):
    """Reserve a number of scheduled withdrawals, then sell just enough each month."""
    cash = np.full(len(opens), reserve * DRAW)
    shares = (1 - cash) / (opens[:, 0] * (1 + fee))
    for price in opens[:, :-1].T:
        need = np.maximum(DRAW - cash, 0)
        cash = np.maximum(0, cash - DRAW)
        shares = np.maximum(0, shares - need / (price * (1 - fee)))
    return shares * opens[:, -1] * (1 - fee) + cash


def cohorts(spy):
    first = spy.Open.groupby(spy.index.to_period("M")).nth(0).iloc[1:]
    prices = first.to_numpy()
    savings = np.lib.stride_tricks.sliding_window_view(prices, 13)
    income = np.lib.stride_tricks.sliding_window_view(prices, 121)
    order = pd.DataFrame(sequence(income[:, 1:] / income[:, :-1]))
    order.insert(0, "start", first.index[:-120].date)
    paths = []
    for label, terms, choices in [
        ("entry", 12, (1, 3, 6, 12)),
        ("reserve", 120, (0, 12, 24, 36)),
    ]:
        for fee in FEES:
            for n in choices:
                if label == "entry":
                    units = (1 / savings[:, :n]).mean(axis=1) / (1 + fee)
                    end = units * savings[:, -1] * (1 - fee)
                else:
                    end = liquidate(income, n, fee)
                paths.append(
                    pd.DataFrame(
                        {
                            "experiment": label,
                            "fee_rate": fee,
                            "months": n,
                            "start": first.index[:-terms].date,
                            "end": first.index[terms:].date,
                            "balance": end,
                        }
                    )
                )
    raw = pd.concat(paths, ignore_index=True)
    keys = ["experiment", "fee_rate", "months"]
    benchmarks = raw.loc[raw.months.isin([0, 1])].set_index(
        ["experiment", "fee_rate", "start"]
    )
    paired = raw.join(
        benchmarks.balance.rename("base"), on=["experiment", "fee_rate", "start"]
    )
    paired["beat"] = paired.balance.round(12) > paired.base.round(12)
    paired["below_one"] = paired.balance < 1.0
    paired["empty"] = paired.balance == 0
    outcomes = paired.groupby(keys).agg(
        samples=("balance", "size"),
        minimum=("balance", "min"),
        p10=("balance", lambda x: x.quantile(0.1)),
        median=("balance", "median"),
        below_one=("below_one", "mean"),
        exhaustion=("empty", "mean"),
        win_rate=("beat", "mean"),
    )
    return raw, order, outcomes.reset_index()
