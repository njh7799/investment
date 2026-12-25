"""Only ETF prices come from Toss. External series are prior-day information."""

from pathlib import Path

import numpy as np
import pandas as pd

from backtests.us_lab.common import HERE, month_ends

CACHE = Path(".toss-research")
GRID = {
    "term": (95, 100, 105),
    "daily": (95, 100, 105),
    "modern": (95, 100, 105),
    "persist": (1, 3, 5),
    "curve": (3, 6, 12),
    "green": (84, 126, 168),
    "green_day": (84, 126, 168),
    "trend": (63, 126, 252),
    "breadth": (1, 3, 6),
    "dispersion": (36, 60, 84),
    "sync": (21, 63, 126),
    "crash": (4, 5, 6),
    "realized": (21, 63, 126),
    "vote": (2, 3, 4),
}


def term(index):
    values = []
    for symbol in ["VIX", "VIX3M"]:
        data = pd.read_csv(
            CACHE / f"{symbol}.txt",
            index_col="DATE",
            parse_dates=["DATE"],
            date_format="%m/%d/%Y",
        ).CLOSE
        if not data.index.is_unique:
            raise ValueError(symbol)
        values.append(data.reindex(index))
    raw = pd.concat(values, axis=1, keys=["VIX", "VIX3M"]).loc["2009-09-18":]
    if not (raw > 0).all().all() or not np.isfinite(raw).all().all():
        raise ValueError("incomplete options history")
    return raw


def option_flags(raw, index):
    ratio = (raw.VIX / raw.VIX3M).reindex(index).shift(1)
    f = pd.DataFrame(index=index)
    for threshold in GRID["term"]:
        f[threshold] = (ratio > threshold / 100).where(ratio.notna()).astype(float)
    return f


def curve(index):
    ctx = pd.read_csv(HERE / "context.csv", parse_dates=["month_end", "observation"])
    ctx = ctx[ctx.indicator == "inverted"].set_index("month_end")
    if not (ctx.observation < ctx.index).all():
        raise ValueError("late observation")
    return ctx.flag.loc[index].astype(float)


def above_median(x, n):
    past = x.shift().rolling(n).median()
    return (x > past).where(x.notna() & past.notna()).astype(float)


def synchrony(r, n):
    # With common sessions the average pairwise correlation follows from
    # the variance of the sum of the nine standardized returns.
    corr = r.rolling(n).corr(pairwise=True)
    k = len(r.columns)
    return (corr.sum(axis=1, min_count=k).groupby(level=0).sum(min_count=k) - k) / (
        k * (k - 1)
    )


def signals(q, s, c, raw):
    ix = c.index
    if not (s.index.equals(ix) and q.index.equals(ix)):
        raise ValueError("misaligned prices")
    ends = ix[month_ends(ix)]
    out = {}
    flags = option_flags(raw, ix)
    for k in GRID["term"]:
        out["daily", k] = flags[k]
        out["term", k] = flags[k].loc[ends]
        out["modern", k] = flags[k].loc[ends].where(ends.year >= 2014)
    counts = flags[100].rolling(5).sum().loc[ends]
    for n in GRID["persist"]:
        out["persist", n] = (counts >= n).where(counts.notna())
    inverted = curve(ends)
    for n in GRID["curve"]:
        out["curve", n] = inverted.rolling(n).max()
    for n in GRID["green"]:
        green = (q.Close > q.Open).rolling(n).mean()
        bad = (green <= 0.5).where(green.notna())
        out["green_day", n] = bad
        out["green", n] = bad.loc[ends]
    for n in GRID["trend"]:
        avg = q.Close.rolling(n).mean()
        out["trend", n] = (q.Close < avg).where(avg.notna()).loc[ends]
    monthly = c.loc[ends]
    for n in GRID["breadth"]:
        mom = monthly.pct_change(n)
        out["breadth", n] = (mom.gt(0).sum(axis=1) <= 4).where(mom.notna().all(axis=1))
    spread = monthly.pct_change().std(axis=1, ddof=0)
    for n in GRID["dispersion"]:
        out["dispersion", n] = above_median(spread, n)
    r = c.pct_change()
    for n in GRID["sync"]:
        out["sync", n] = above_median(synchrony(r, n).loc[ends], 36)
    worst = r.iloc[1:].groupby(ix[1:].to_period("M")).idxmin()
    ties = (
        worst.apply(lambda row: row.value_counts().max(), axis=1)
        .loc[ends.to_period("M")]
        .set_axis(ends)
    )
    for k in GRID["crash"]:
        out["crash", k] = (ties >= k).where(ends != ends[0])
    for n in GRID["realized"]:
        vol = s.Close.pct_change().rolling(n).std() * np.sqrt(252)
        out["realized", n] = (vol > 0.2).where(vol.notna()).loc[ends]
    vote = pd.concat(
        [
            out[k, GRID[k][1]].astype(float)
            for k in ["term", "dispersion", "sync", "breadth", "realized"]
        ],
        axis=1,
    ).sum(axis=1, min_count=5)
    for k in GRID["vote"]:
        out["vote", k] = (vote >= k).where(vote.notna())
    return {
        key: out[key].astype(float).reindex(ix).ffill()
        for key in [(f, k) for f, grid in GRID.items() for k in grid]
    }
