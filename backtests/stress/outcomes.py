"""Signals on the month end, outcomes starting in the following month."""

import numpy as np
import pandas as pd

from backtests.us_lab.common import month_ends

from .signals import GRID, curve


def forecast(sample):
    """Rolling one-step log risk prediction, refit on 60 already known pairs."""
    x = np.log(sample.current.to_numpy())
    y = np.log(sample.risk.to_numpy())
    z = sample.flag.to_numpy()
    base = np.column_stack([np.ones(len(y)), x])
    extra = np.column_stack([base, z])

    def predict(m, i):
        fit = slice(i - 60, i)
        return m[i] @ np.linalg.lstsq(m[fit], y[fit], rcond=None)[0]

    scores = []
    for i in range(60, len(y)):
        a = predict(base, i)
        b = predict(extra, i) if np.ptp(z[i - 60 : i]) else a
        scores.append(((y[i] - a) ** 2, (y[i] - b) ** 2))
    return pd.DataFrame(
        scores, index=sample.index[60:], columns=["baseline", "augmented"]
    )


def shift_stats(sample):
    on = sample.flag.eq(1)
    a = sample[on]
    b = sample[~on]
    if not len(a) or not len(b):
        raise ValueError("empty risk group")
    ratios = []
    for year in sample.index.year.unique():
        ratios.append(
            a.risk[a.index.year != year].mean() / b.risk[b.index.year != year].mean()
        )
    cut = len(sample) // 2

    def ratio(part):
        return part.risk[part.flag.eq(1)].mean() / part.risk[part.flag.eq(0)].mean()

    score = forecast(sample)

    def gain(data):
        return 1 - data.augmented.mean() / data.baseline.mean()

    table = dict(
        start=sample.index[0].date(),
        end=sample.index[-1].date(),
        n_on=len(a),
        n_off=len(b),
        runs=int((on & ~on.shift(fill_value=False)).sum()),
        risk_ratio=ratio(sample),
        early=ratio(sample.iloc[:cut]),
        late=ratio(sample.iloc[cut:]),
        omit_year_min=min(ratios),
        omit_year_max=max(ratios),
        forecasts=len(score),
        gain=gain(score),
        gain_early=gain(score.iloc[: len(score) // 2]),
        gain_late=gain(score.iloc[len(score) // 2 :]),
    )
    for suffix, part in [("on", a), ("off", b)]:
        for key, value in dict(
            risk=part.risk.mean(),
            median_risk=part.risk.median(),
            tail_risk=part.risk.quantile(0.9),
            mean_return=part.future.mean(),
            down=(part.future < 0).mean(),
            large_loss=(part.future <= -0.05).mean(),
            worst_sector=part.worst.mean(),
        ).items():
            table[key + "_" + suffix] = value
    return table, score


def monthly_risk(frames, c, flags):
    ends = c.index[month_ends(c.index)]
    worst = (-c.loc[ends].pct_change().min(axis=1)).clip(lower=0).shift(-1)
    result = []
    errors = []
    for name in ["SPY", "QQQ"]:
        frame = frames[name]
        ix = frame.index.to_period("M")
        groups = frame.Open.groupby(ix).first()
        future = groups.shift(-2) / groups.shift(-1) - 1
        risk = np.log(frame.Close).diff().pow(2).groupby(ix).mean()
        info = pd.DataFrame({"current": risk, "risk": risk.shift(-1), "future": future})
        info = info.loc[ends.to_period("M")].set_axis(ends)
        # Both the past month and the outcome month must be complete.
        info = info.iloc[1:-1].copy()
        info["worst"] = worst
        for f, grid in GRID.items():
            if f in ["daily", "green_day"]:
                continue
            sample = info.join(flags[f, grid[1]].rename("flag")).dropna()
            record, score = shift_stats(sample)
            result.append(dict(asset=name, family=f, **record))
            errors.append(score.assign(asset=name, family=f, signal=score.index.date))
    return {"risk.csv": pd.DataFrame(result), "forecasts.csv.gz": pd.concat(errors)}


def spaced(mask, days):
    """Keep the first eligible exposure, then do not overlap its horizon."""
    last = -days
    for i in np.flatnonzero(mask):
        if i >= last + days:
            yield i
            last = i


def horizons(frames, flags):
    records = []
    for asset, frame in frames.items():
        ix = frame.index
        opens = frame.Open.groupby(ix.to_period("M")).first()
        ends = ix[month_ends(ix)][1:]
        inv = curve(ends)
        prior = inv.shift()
        cases = {
            "inverted": inv.eq(1),
            "new_inversion": (inv == 1) & (prior == 0),
            "released": (inv == 0) & (prior == 1),
        }
        for name, mask in cases.items():
            for n in [1, 3, 6, 12, 24]:
                y = (
                    (opens.shift(-1 - n) / opens.shift(-1) - 1)
                    .reindex(ends.to_period("M"))
                    .set_axis(ends)
                )
                valid = y.notna()
                if name != "inverted":
                    valid &= prior.notna()
                for kind, vals in [
                    ("all", y[valid & mask]),
                    ("spaced", y.iloc[list(spaced(valid & mask, n))]),
                    ("other", y[valid & ~mask]),
                ]:
                    records.append(
                        dict(
                            asset=asset,
                            signal=name,
                            unit="month",
                            horizon=n,
                            selection=kind,
                            n=len(vals),
                            down=(vals < 0).mean(),
                            average=vals.mean(),
                            median=vals.median(),
                            worst=vals.min(),
                        )
                    )
        flag = flags["daily", 100].reindex(ix)
        starts = flag.eq(1) & flag.shift().eq(0)
        for n in [1, 5, 21, 63]:
            y = frame.Open.shift(-1 - n) / frame.Open.shift(-1) - 1
            valid = flag.shift().notna() & y.notna()
            for kind, vals in [
                ("all", y[valid & starts]),
                ("spaced", y.iloc[list(spaced(valid & starts, n))]),
                ("other", y[valid & ~starts]),
            ]:
                records.append(
                    dict(
                        asset=asset,
                        signal="term_onset",
                        unit="session",
                        horizon=n,
                        selection=kind,
                        n=len(vals),
                        down=(vals < 0).mean(),
                        average=vals.mean(),
                        median=vals.median(),
                        worst=vals.min(),
                    )
                )
    return pd.DataFrame(records)
