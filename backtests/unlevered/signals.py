"""Signals on the index of the information date, never the execution date."""

from itertools import combinations

import numpy as np
import pandas as pd


def transitions(enter, exit_):
    return pd.Series(
        np.select([exit_, enter], [0.0, 1.0], default=np.nan), index=enter.index
    )


def wilder(series, n):
    x = series.dropna()
    seed = x.iloc[:n].mean()
    out = x.iloc[n - 1 :].copy()
    if len(out):
        out.iloc[0] = seed
    return out.ewm(alpha=1 / n, adjust=False).mean().reindex(series.index)


def tps(c, o, average):
    up = wilder(c.diff().clip(lower=0), 2)
    down = wilder(-c.diff().clip(upper=0), 2)
    rsi = (100 * up / (up + down)).mask((up + down) == 0, 50)
    start = (rsi < 25) & (rsi.shift() < 25)
    result = np.full(len(c), np.nan)
    level = 0
    frozen = False
    last = None
    for i, (price, opening, ma, oscillator, ready) in enumerate(
        zip(c, o, average, rsi, start)
    ):
        if i and result[i - 1] > 0:
            last = opening
        if level and oscillator > 70:
            result[i], level, frozen = 0, 0, False
        elif level and price < ma:
            frozen = True
        elif (
            price > ma
            and not frozen
            and level < 4
            and ((level == 0 and ready) or (level and price < last))
        ):
            result[i] = (0.1, 0.3, 0.6, 1.0)[level]
            level += 1
    return pd.Series(result, index=c.index)


def supertrend(c, h, low):
    tr = pd.concat(
        [h - low, (h - c.shift()).abs(), (low - c.shift()).abs()], axis=1
    ).max(axis=1)
    width = wilder(tr, 10) * 3
    upper = ((h + low) / 2 + width).to_numpy(copy=True)
    lower = ((h + low) / 2 - width).to_numpy(copy=True)
    bull = np.zeros(len(c), dtype=bool)
    for i in range(10, len(c)):
        if c.iloc[i - 1] <= upper[i - 1]:
            upper[i] = min(upper[i], upper[i - 1])
        if c.iloc[i - 1] >= lower[i - 1]:
            lower[i] = max(lower[i], lower[i - 1])
        if not bull[i - 1] or lower[i - 1] == upper[i - 1]:
            bull[i] = c.iloc[i] > upper[i]
        else:
            bull[i] = c.iloc[i] >= lower[i]
    return pd.Series(bull, index=c.index).iloc[9:]


def target(vol, budget):
    return (budget / vol).clip(upper=1)


def single(frame, ends):
    c, h, low, o = (frame[k] for k in ("Close", "High", "Low", "Open"))
    m = c.loc[ends]
    r = c.pct_change()
    ma = c.rolling(200).mean()
    fast = c.rolling(50).mean()
    trend = m > m.rolling(10).mean()
    initial = c.iloc[:1] * 0 + 1.0
    schedule = initial.index.union(m.index)
    yield "hold", initial
    for weight in (50, 75):
        yield f"cash{weight}", pd.Series(weight / 100, index=schedule)
    for n in (8, 10, 12):
        avg = m.rolling(n).mean()
        yield f"faber{n}", transitions(m > avg, m < avg)
    yield "tps", tps(c, o, ma)
    yield (
        "golden",
        transitions(
            (fast > ma) & (fast.shift() <= ma.shift()),
            (c < fast) & (c.shift() >= fast.shift()) & ma.shift().notna(),
        ),
    )
    yield "supertrend", supertrend(c, h, low)
    month = c.index.to_period("M")
    v = r.groupby(month).transform(lambda x: ((x - x.mean()) ** 2).sum())
    yield "variance", target(v.loc[ends].iloc[1:], 0.15**2 / 12)
    for n in (3, 6, 9, 12):
        yield f"absolute{n}", m.pct_change(n) > 0
    winter = pd.Series((m.index.month >= 10) | (m.index.month <= 3), index=m.index)
    if c.index[0] not in winter.index:
        winter.loc[c.index[0]] = c.index[0].month >= 11 or c.index[0].month <= 4
    yield "winter", winter
    for n in (20, 55, 100):
        yield (
            f"channel{n}",
            transitions(
                h >= h.shift().rolling(n).max(), low <= low.shift().rolling(n).min()
            ),
        )
    log2 = np.log(c / c.shift()) ** 2
    risk = pd.concat([np.sqrt(252 * log2.rolling(n).mean()) for n in (20, 40)], axis=1)
    yield "risk-control", target(risk.max(axis=1, skipna=False).shift(), 0.1)

    for n in (100, 150, 200, 250):
        yield f"daily{n}", c > c.rolling(n).mean()
    yield "monthly200", m > ma.loc[ends]
    yield "cross", fast.loc[ends] > ma.loc[ends]
    yield "band", transitions(m > ma.loc[ends] * 1.02, m < ma.loc[ends] * 0.98)
    votes = sum((m.pct_change(n) > 0).astype(int) for n in (3, 6, 9, 12)).iloc[12:]
    yield "votes", votes / 4
    yield "majority", votes >= 3
    for n in (21, 63, 126):
        for pct in (10, 15, 20):
            yield (
                f"vol{n}-{pct}",
                target(r.rolling(n).std().loc[ends] * np.sqrt(252), pct / 100),
            )
    yield (
        "downside",
        target(np.sqrt(252 * (r.clip(upper=0) ** 2).rolling(63).mean()).loc[ends], 0.1),
    )
    hl_var = (np.log(h / low) ** 2).rolling(63).mean() / (4 * np.log(2))
    yield "range", target(np.sqrt(252 * hl_var).loc[ends], 0.15)
    ratio = (m / c.rolling(252).max().loc[ends]).dropna()
    for pct in (10, 20, 30):
        yield f"near{pct}", ratio >= (100 - pct) / 100
    steps = (ratio <= 0.9).astype(int) + (ratio <= 0.8).astype(int)
    yield "cut", (3 - steps - (ratio <= 0.7).astype(int)) / 3
    yield "dip", (1 + steps) / 3
    for pct in (25, 50):
        yield f"floor{pct}", trend.iloc[9:] * (1 - pct / 100) + pct / 100
    yield (
        "trend-vol",
        trend * target(r.rolling(63).std().loc[ends] * np.sqrt(252), 0.15),
    )
    yield "green", (c > o).rolling(126).sum().loc[ends] > 63
    yield "gap", np.log(o / c.shift()).rolling(126).sum().loc[ends] > 0
    yield "intraday", np.log(c / o).rolling(126).sum().loc[ends] > 0
    for n in (6, 12):
        yield (
            f"stage{n}",
            pd.Series(np.arange(1, n + 1)[: len(schedule)] / n, index=schedule[:n]),
        )
    yield "skip", m.shift() > m.shift(12)
    yield "pullback", (m > m.shift(12)) * (0.5 + 0.5 * (m < m.shift()))


def min_variance(cov):
    """Enumerate simplex faces. At most five ETFs."""
    best = np.inf
    result = np.zeros(len(cov))
    for size in range(1, len(cov) + 1):
        for subset in combinations(range(len(cov)), size):
            a = cov[np.ix_(subset, subset)]
            try:
                x = np.linalg.solve(a, np.ones(size))
            except np.linalg.LinAlgError:
                # Duplicate or perfectly offsetting returns can make a face singular.
                system = np.ones((size + 1, size + 1))
                system[:-1, :-1], system[-1, -1] = a, 0
                rhs = np.zeros(size + 1)
                rhs[-1] = 1
                x = np.linalg.lstsq(system, rhs, rcond=None)[0][:-1]
            w = x / x.sum()
            if np.min(w) < 0:
                continue
            risk = w @ a @ w
            if risk < best:
                best = risk
                result[:] = 0
                result[list(subset)] = w
    return result


def group(c, ends, defense):
    """First column QQQ, second SPY. Defense contains symbols, not indexes."""
    m = c.loc[ends]
    r = c.pct_change()
    n = len(c.columns)
    q = pd.Series(0.0, index=c.columns)
    q.iloc[0] = 1.0
    d = q * 0
    d.loc[defense] = 1 / len(defense)
    dates = c.index[:1].union(m.index)
    yield "equal", pd.DataFrame(1 / n, index=dates, columns=c.columns)
    if n == 2:
        momentum = m.pct_change(12)
        pick = (momentum.QQQ > momentum.SPY).astype(float)
        yield (
            "gem",
            pd.DataFrame({"QQQ": pick, "SPY": 1 - pick}).mul(momentum.SPY > 0, axis=0),
        )
    for months in (3, 6, 12):
        mom = m.pct_change(months)
        rank = mom.rank(axis=1, method="first", ascending=False)
        for k in (1, 2):
            w = (rank <= k) / k
            if k < n:
                yield f"top{k}-{months}", w
            yield f"positive{k}-{months}", w * (mom > 0)
    ok = m > m.rolling(10).mean()
    yield "filtered", ok / n
    yield "survivors", ok.div(ok.sum(axis=1).clip(lower=1), axis=0)
    for days in (63, 252):
        inv = 1 / r.rolling(days).std().loc[ends].clip(lower=1e-12)
        yield f"inverse{days}", inv.div(inv.sum(axis=1), axis=0)
    minimum = pd.DataFrame(np.nan, index=m.index, columns=c.columns)
    decorrelated = minimum.copy()
    for i in np.flatnonzero(ends):
        if i < 126:
            continue
        block = r.iloc[i - 125 : i + 1]
        minimum.loc[c.index[i]] = min_variance(block.cov().to_numpy())
        j = block.corr().mean().iloc[1:].idxmin()
        w = q * 0.5
        w[j] = 0.5
        decorrelated.loc[c.index[i]] = w
    yield "minvar", minimum
    yield "lowcorr", decorrelated
    score = m.pct_change(6) / r.rolling(126).std().loc[ends].clip(lower=1e-12)
    yield "risk-rank", score.rank(axis=1, method="first", ascending=False) == 1

    def allocate(fraction, alt, when=m.index):
        return pd.DataFrame(
            np.outer(fraction, q) + np.outer(1 - fraction, alt),
            index=when,
            columns=c.columns,
        )

    breadth = ok.mean(axis=1)
    yield "breadth", allocate((breadth > 0.5).astype(float), q * 0)
    yield "participation", allocate(breadth, q * 0)
    switch = allocate(ok.QQQ.astype(float), d)
    yield "switch", switch.iloc[9:]
    yield "switch-filter", (switch * ok).iloc[9:]
    for pct in (60, 80):
        yield f"mix{pct}", allocate(np.full(len(dates), pct / 100), d, dates)
    if "GLD" in c:
        for ticker in defense:
            for pct in (50, 70, 80, 90):
                alt = q * 0
                alt[ticker] = 1
                yield (
                    f"{ticker}{100 - pct}",
                    allocate(np.full(len(dates), pct / 100), alt, dates),
                )
        yield "thirds", allocate(np.full(len(dates), 1 / 3), d, dates)
