"""Ex-post diagnostics. No strategy in this module can trade on the outcome."""

import numpy as np
import pandas as pd

from .common import HERE, month_ends


def conditional(outcome, group):
    """Use index alignment to exclude unavailable conditioning information."""
    sample = pd.concat({"y": outcome, "a": group}, axis=1).dropna()
    return sample.y[sample.a.astype(bool)], sample.y[~sample.a.astype(bool)]


def compare(name, a, b=None):
    """Report point differences and a chronological split, not independent trials."""
    if b is None:
        b = pd.Series(0.0, index=a.index)
    dates = a.index.union(b.index).sort_values()
    split = dates[len(dates) // 2]
    result = []
    for section, lo, hi in [
        ("all", dates[0], dates[-1]),
        ("early", dates[0], dates[len(dates) // 2 - 1]),
        ("late", split, dates[-1]),
    ]:
        left, right = a.loc[lo:hi], b.loc[lo:hi]
        result.append(
            {
                "question": name,
                "section": section,
                "start": lo.date(),
                "end": hi.date(),
                "n_a": len(left),
                "n_b": len(right),
                "mean_a": left.mean() if len(left) else "NA",
                "mean_b": right.mean() if len(right) else "NA",
                "difference": left.mean() - right.mean()
                if len(left) and len(right)
                else "NA",
            }
        )
    return result


def matched(series, events):
    dates = pd.DatetimeIndex(events)
    delta = pd.Timedelta(days=7)
    valid = (
        dates.isin(series.index)
        & (dates - delta).isin(series.index)
        & (dates + delta).isin(series.index)
    )
    sample = dates[valid & ~(dates - delta).isin(dates) & ~(dates + delta).isin(dates)]
    return series.loc[sample], pd.Series(
        (series.loc[sample - delta].to_numpy() + series.loc[sample + delta].to_numpy())
        / 2,
        index=sample,
    )


def monthly(frame):
    """Exclude the first partial month, and the last month until it is complete."""
    labels = frame.index.to_period("M")
    finished = labels[month_ends(frame.index)]
    return frame.loc[labels.isin(finished) & (labels != labels[0])]


def industry_tests(close):
    r = close.loc[month_ends(close.index)].pct_change().iloc[1:]
    avg = r.mean(axis=1)
    spread = r.std(axis=1, ddof=0)
    history = spread.shift().rolling(60).median()
    negative = (avg.shift(-1).dropna() < 0).astype(float)
    narrow = (r.gt(0).sum(axis=1) <= 4).loc[avg > 0]
    worst = (-r.min(axis=1)).clip(lower=0).shift(-1)
    return compare("11_breadth", *conditional(negative, narrow)) + compare(
        "12_dispersion", *conditional(worst, (spread > history)[history.notna()])
    )


def block_test(r):
    r = r.dropna()
    blocks = np.arange(len(r)) // 21
    sample = r.iloc[: len(r) // 21 * 21]
    g = blocks[: len(sample)]
    loss = (-sample).clip(lower=0).groupby(g)
    total = sample.groupby(g).sum()
    concentrated = (loss.max() / loss.sum() > 0.5).loc[total < 0]
    a, b = conditional(total.shift(-1), concentrated)
    return compare(
        "04_concentration",
        pd.Series(a.to_numpy(), index=sample.index[20::21][a.index]),
        pd.Series(b.to_numpy(), index=sample.index[20::21][b.index]),
    )


def diagnostics(spy):
    price = spy.Close
    gap = np.log(spy.Open / price.shift())
    day = np.log(price / spy.Open)
    r = gap + day
    days = spy.index.to_series().diff().dt.days
    valid = monthly(spy)
    month = valid.index.to_period("M")
    end = valid.index[month_ends(valid.index)]
    overnight = gap.loc[valid.index].groupby(month).sum().set_axis(end)
    intraday = day.loc[valid.index].groupby(month).sum().set_axis(end)
    out = []
    cutoff = gap.abs().shift().rolling(252).quantile(0.95, interpolation="higher")
    for sensitivity in (False, True):
        tag = "_nonquarter" if sensitivity else ""
        use = gap.index.month % 3 != 0 if sensitivity else np.ones(len(gap), dtype=bool)
        x = overnight.loc[overnight.index.month % 3 != 0] if sensitivity else overnight
        out += compare("01_overnight" + tag, x, intraday.loc[x.index])
        square = gap.pow(2) / days
        out += compare(
            "02_closure" + tag,
            square.loc[use & (days >= 3)],
            square.loc[use & (days == 1)],
        )
        reversal = -np.sign(gap) * day
        large = (gap.abs() > cutoff).loc[use & cutoff.notna() & gap.ne(0)]
        out += compare("03_reversal" + tag, *conditional(reversal, large))
    out += block_test(r)
    bls = pd.read_csv(HERE / "bls.csv", parse_dates=["date"])
    fomc = pd.read_csv(HERE / "fomc.csv", parse_dates=["date"])
    for kind, events in bls.groupby("event"):
        out += compare("07_" + kind, *matched(gap.abs(), events.date))
    out += compare("08_FOMC", *matched(day.abs(), fomc.date))

    ctx = pd.read_csv(HERE / "context.csv", parse_dates=["month_end", "observation"])
    if (ctx.observation >= ctx.month_end).any() or ctx.duplicated(
        ["month_end", "indicator"]
    ).any():
        raise ValueError("invalid context dates")
    flags = ctx.pivot(index="month_end", columns="indicator", values="flag")
    flags.index = flags.index.to_period("M")
    starts = spy.Open.groupby(spy.index.to_period("M")).first()
    next_year = starts.shift(-13) / starts.shift(-1) - 1
    vol = r.loc[valid.index].pow(2).groupby(month).mean().shift(-1)
    for key, signal, y in [
        ("09_inversion", flags.inverted, (next_year.dropna() < 0).astype(float)),
        ("10_vol_term", flags.short_vol_high, vol),
    ]:
        a, b = conditional(y, signal)
        out += compare(key, a.to_timestamp(), b.to_timestamp())

    u = np.expm1(r.loc[valid.index])
    base = (1 + u).groupby(month).prod()
    double = (1 + 2 * u).clip(lower=0).groupby(month).prod()
    if (double > base**2 + 1e-12).any():
        raise ValueError("daily compounding identity failed")
    risk = u.pow(2).groupby(month).sum()
    hist = risk.shift().rolling(60).median()
    flag = (risk > hist).loc[hist.notna() & (base > 1)]
    a, b = conditional((double <= 1).astype(float), flag)
    out += compare("13_daily_reset", a.to_timestamp(), b.to_timestamp())

    first = valid.Open.groupby(month).nth(0).to_numpy()
    delay = {
        i: pd.Series(1 - first / valid.Open.groupby(month).nth(i).to_numpy(), index=end)
        for i in [1, 5]
    }
    out += compare("14_shortfall", delay[5].clip(lower=0), delay[1].clip(lower=0))
    out += compare("14_signed", delay[5], delay[1])
    ratio = (1 + u).groupby(month).cumprod()
    depth = 1 - ratio / ratio.groupby(month).cummax().clip(lower=1)
    maximum = depth.groupby(month).max()
    threshold = maximum.shift().rolling(60).median()
    flag = (maximum > threshold).loc[threshold.notna() & (maximum > 0)]
    a, b = conditional(depth.groupby(month).last() / maximum, flag)
    out += compare("15_unrecovered", a.to_timestamp(), b.to_timestamp())
    return out
