"""Cash-flow paths. All dates are scheduled before the investment period."""

from itertools import product

import numpy as np
import pandas as pd

from backtests.us_lab.flows import sequence


def entry(opens, parts, rate, fee):
    days = opens.shape[1] - 1
    units = np.mean(1 / opens[:, :parts], axis=1) / (1 + fee)
    # Unspent principal is paid in equal instalments. Its interest remains cash.
    growth = (1 + rate) ** (1 / 12)
    cash = 1.0
    for i in range(parts):
        cash = (cash - 1 / parts) * growth
    return opens[:, -1] * units * (1 - fee) + max(0, cash) * growth ** (days - parts)


def withdraw(opens, buffers, annual, inflation, rate, fee, prior_closes):
    """Each column is one policy, each row a historical start."""
    if prior_closes.shape != opens.shape:
        raise ValueError("missing prior close")
    n = opens.shape[1] - 1
    size = np.asarray([b for b, _ in buffers])
    rule = np.asarray([policy for _, policy in buffers])
    start = annual / 12
    cash = np.broadcast_to(start * size, (len(opens), len(size))).copy()
    units = (1 - cash) / opens[:, 0, None] / (1 + fee)
    for i in range(n):
        amount = start * (1 + inflation) ** (i / 12)
        price = opens[:, i, None] * (1 - fee)
        if i and i % 12 == 0:
            fill = (rule == "annual") | (
                (rule == "positive")
                & (prior_closes[:, i, None] > prior_closes[:, i - 12, None])
            )
            topup = np.maximum(amount * np.minimum(size, n - i) - cash, 0) * fill
            sold = np.minimum(topup / price, units)
            cash += sold * price
            units -= sold
        units = np.maximum(units - np.maximum(amount - cash, 0) / price, 0)
        cash = np.maximum(cash - amount, 0) * (1 + rate) ** (1 / 12)
    return (units * opens[:, -1, None] * (1 - fee) + cash) / (1 + inflation) ** (n / 12)


def stats(x, ref):
    return dict(
        samples=len(x),
        minimum=x.min(),
        p10=np.quantile(x, 0.1),
        median=np.median(x),
        below_one=(x < 1).mean(),
        exhausted=(x <= 1e-12).mean(),
        beat=(x > ref + 1e-12).mean(),
        paired_p10=np.quantile(x - ref, 0.1),
    )


def households(frames):
    rows = []
    orders = []
    detail = []
    schedules = [
        (0, "none"),
        *product([12, 24, 36, 60], ["never", "annual", "positive"]),
    ]
    for asset, frame in frames.items():
        first = frame.Open.groupby(frame.index.to_period("M")).nth(0).iloc[1:]
        for years in [1, 3, 5, 10, 20, 30]:
            months = years * 12
            if len(first) <= months:
                continue
            prices = np.lib.stride_tricks.sliding_window_view(
                first.to_numpy(), months + 1
            )
            starts = first.index[:-months].date
            prior = np.lib.stride_tricks.sliding_window_view(
                frame.Close.shift().loc[first.index].to_numpy(), months + 1
            )
            if years >= 10:
                seq = sequence(prices[:, 1:] / prices[:, :-1])
                orders.append(
                    pd.DataFrame(dict(asset=asset, years=years, start=starts, **seq))
                )
            for rate, fee in product([0.0, 0.03], [0.001, 0.002]):
                header = dict(asset=asset, years=years, cash_rate=rate, fee_rate=fee)
                if years <= 10:
                    ref = entry(prices, 1, rate, fee)
                    for n in [1, 3, 6, 12]:
                        x = entry(prices, n, rate, fee)
                        rows.append(
                            dict(
                                **header,
                                policy="entry",
                                months=n,
                                draw=0.0,
                                inflation=0.0,
                                **stats(x, ref),
                            )
                        )
                if years < 10:
                    continue
                for draw, inf in product([0.03, 0.04, 0.05, 0.06], [0.0, 0.02, 0.04]):
                    levels = withdraw(prices, schedules, draw, inf, rate, fee, prior)
                    for j, (size, policy) in enumerate(schedules):
                        x = levels[:, j]
                        rows.append(
                            dict(
                                **header,
                                policy=policy,
                                months=size,
                                draw=draw,
                                inflation=inf,
                                **stats(x, levels[:, 0]),
                            )
                        )
                        if fee == 0.001 and draw == 0.05 and inf == 0.02:
                            detail.append(
                                pd.DataFrame(
                                    dict(
                                        **header,
                                        policy=policy,
                                        months=size,
                                        start=starts,
                                        balance=x,
                                    )
                                )
                            )
    return {
        "households.csv": pd.DataFrame(rows),
        "order.csv": pd.concat(orders),
        "balances.csv.gz": pd.concat(detail),
    }
