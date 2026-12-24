"""Close signals, next-open fills. A row of NaNs means no order."""

from dataclasses import dataclass

import numpy as np
import pandas as pd


def score(values):
    """Tie comparisons only. Preserve unrounded paths, costs and reported metrics."""
    return values.astype(float).round(12)


@dataclass
class PathResult:
    equity: np.ndarray
    traded: np.ndarray
    exposure: np.ndarray


def simulate(opens, closes, signals, fee=0.001, lag=1):
    """Hold shares between instructions, targeting weights net of both legs' fees."""
    if opens.shape != closes.shape or signals.shape != opens.shape or lag < 1:
        raise ValueError("inconsistent shape or lag")
    if not 0 <= fee <= 0.005:
        raise ValueError("unsupported fee")
    n = len(opens)
    orders = np.flatnonzero(~np.isnan(signals).all(axis=1))
    weights = signals[orders]
    if (
        not np.isfinite(weights).all()
        or weights.min(initial=0) < 0
        or (weights.sum(axis=1) > 1 + 1e-12).any()
    ):
        raise ValueError("invalid portfolio")
    fills = orders[orders + lag < n] + lag
    traded = np.zeros(n, dtype=bool)
    quantities = np.zeros((len(fills) + 1, opens.shape[1]))
    cash = np.ones(len(fills) + 1)
    for i, day in enumerate(fills):
        held = quantities[i] * opens[day]
        gross = held.sum() + cash[i]
        w = weights[i]
        if np.abs(gross * w - held).sum() < gross * 1e-12:
            quantities[i + 1], cash[i + 1] = quantities[i], cash[i]
            continue
        traded[day] = True
        net = gross
        # Contraction factor <= fee since long-only weights sum to <= 1.
        for _ in range(8):
            net = gross - fee * np.abs(net * w - held).sum()
        quantities[i + 1] = net * w / opens[day]
        cash[i + 1] = net * max(0.0, 1 - w.sum())
    state = np.searchsorted(fills, np.arange(n), side="right")
    invested = (quantities[state] * closes).sum(axis=1)
    equity = cash[state] + invested
    return PathResult(equity, traded, invested / equity)


def metrics(path, days, start, stop):
    """Subperiods inherit the previous close, with month windows [start, stop)."""
    base = max(0, start - 1)
    values = path.equity[base:stop]
    elapsed = days[base:stop] - days[base]
    years = elapsed[-1] / 365.2425
    peaks = np.maximum.accumulate(values)
    highs = np.flatnonzero(values == peaks)
    trough = int(np.argmin(values / peaks))
    peak = highs[np.searchsorted(highs, trough, side="right") - 1]
    recovery = np.searchsorted(highs, trough)
    recovered = recovery < len(highs)
    end = highs[recovery] if recovered else len(values) - 1
    spans = np.diff(np.append(elapsed[highs], elapsed[-1]))
    # Successive highs with no intervening loss are not an underwater episode.
    spans[:-1][np.diff(highs) == 1] = 0
    longest = spans.argmax()
    multiple = values[-1] / values[0]
    count = path.traded[start:stop].sum()
    return {
        "total": multiple - 1,
        "cagr": multiple ** (1 / years) - 1,
        "mdd": values[trough] / values[peak] - 1,
        "fall_days": elapsed[trough] - elapsed[peak],
        "recovery_days": elapsed[end] - elapsed[trough],
        "tuw_days": elapsed[end] - elapsed[peak],
        "recovered": bool(recovered),
        "longest_days": spans[longest],
        "longest_open": bool(longest == len(spans) - 1 and spans[longest] > 0),
        "trades": count,
        "annual_trades": count / years,
        "exposure": path.exposure[start:stop].mean(),
    }


def windows(index):
    yield "full", 0, len(index)
    for start, end in [
        ("2001", "2007"),
        ("2007", "2013"),
        ("2013", "2019"),
        ("2019", "2027"),
        ("2006", "2027"),
        ("2016-12-24", "2027"),
    ]:
        if index[0] <= pd.Timestamp(start):
            yield f"fixed-{start}", index.searchsorted(start), index.searchsorted(end)
    for label, start, end in [
        ("dotcom", "2000-03-10", "2002-10-10"),
        ("gfc", "2007-10-09", "2009-03-10"),
        ("covid", "2020-02-19", "2020-03-24"),
        ("rates", "2022-01-01", "2023-01-01"),
        ("rebound", "2020-03-24", "2021-01-01"),
        ("rally", "2023-01-01", "2024-01-01"),
    ]:
        if index[0] <= pd.Timestamp(start):
            yield label, index.searchsorted(start), index.searchsorted(end)
    for year in index.year.unique():
        yield "year", index.searchsorted(str(year)), index.searchsorted(str(year + 1))
    for years in (5, 10):
        for month in pd.date_range(index[0], index[-1], freq="MS"):
            end = month + pd.DateOffset(years=years)
            if end > index[-1]:
                break
            yield f"r{years}", index.searchsorted(month), index.searchsorted(end)
