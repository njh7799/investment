"""Follow-up experiment: prior five calendar years select next year's sleeves."""

import numpy as np
import pandas as pd

from .engine import metrics, score, simulate, windows
from .signals import single

MEMBERS = [
    "hold",
    "cash75",
    "faber10",
    "absolute12",
    "votes",
    "vol63-15",
    "variance",
    "near20",
    "green",
    "range",
    "band",
    "pullback",
]


def rank_rules(performance):
    growth = score(performance.cagr).rank(ascending=False, method="min")
    loss = score(performance.mdd).rank(ascending=False, method="min")
    return {
        "leader": growth.sort_values(kind="stable").index,
        "balanced": (growth + loss).sort_values(kind="stable").index,
    }


def blend(targets, history, days):
    """A new team is chosen only on a December close, using P&L through it."""
    signals = {"pool": targets.mean(axis=1), "median": targets.median(axis=1)}
    choices = []
    annual = {
        key: pd.Series(np.nan, index=targets.index)
        for key in ("leader1", "leader3", "balanced1", "balanced3")
    }
    index = targets.index
    for end in index[
        (index.month == 12) & (index.year >= 2005) & targets.notna().all(axis=1)
    ]:
        start = index.searchsorted(str(end.year - 4))
        stop = index.get_loc(end) + 1
        performance = pd.DataFrame(
            {key: metrics(path, days, start, stop) for key, path in history.items()}
        ).T
        active = (index >= end) & (index < pd.Timestamp(end.year + 1, 12, 1))
        for rule, ranking in rank_rules(performance).items():
            for size in (1, 3):
                key = rule + str(size)
                members = ranking[:size].tolist()
                choices.append(
                    {"signal": end.date(), "name": key, "members": " ".join(members)}
                )
                annual[key].loc[active] = targets.loc[active, members].mean(axis=1)
    return {**signals, **annual}, choices


def selection(frame, ends, symbol, audit):
    index = frame.index
    days = index.to_numpy(dtype="datetime64[D]").astype(int)
    start = index.searchsorted("2006") - 1
    assert ends[start] and index[start].month == 12
    periods = [(k, max(1, a), b) for k, a, b in windows(index[start:]) if b > 1]
    original = dict(single(frame, ends))
    targets = pd.DataFrame(
        {
            key: original[key]
            .sort_index()
            .astype(float)
            .reindex(index)
            .ffill()
            .fillna(0)
            for key in MEMBERS
        }
    ).where(pd.Series(ends, index=index), axis=0)
    opens, closes = frame[["Open"]].to_numpy(), frame[["Close"]].to_numpy()
    for fee in (0.001, 0.002, 0.005):
        history = {
            k: simulate(opens, closes, w.to_numpy()[:, None], fee)
            for k, w in targets.items()
        }
        combined, choices = blend(targets, history, days)
        audit.extend(dict(scope=symbol, fee=fee, **x) for x in choices)
        for k, w in {**dict(targets.items()), **combined}.items():
            path = simulate(
                opens[start:], closes[start:], w.to_numpy()[start:, None], fee
            )
            for label, a, b in periods if fee == 0.001 else periods[:1]:
                yield dict(
                    scope="walk-" + symbol,
                    name=k,
                    benchmark="hold",
                    fee=fee,
                    period=label,
                    start=index[start + a].date(),
                    end=index[start + b - 1].date(),
                    **metrics(path, days[start:], a, b),
                )
