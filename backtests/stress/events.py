"""Calendar comparisons are descriptive and never feed positions."""

import numpy as np
import pandas as pd

from backtests.us_lab.common import HERE
from backtests.us_lab.questions import monthly


def matched(series, events, others, days, *, first_year=None):
    offset = pd.Timedelta(days=days)
    dates = pd.DatetimeIndex(events)
    good = series.dropna().index.difference(others)
    # Coverage is defined in calendar years, not by the first scheduled event.
    if first_year is not None:
        good = good[(good.year >= first_year) & (good.year <= 2026)]
    allowed = good.difference(dates)
    use = dates[
        dates.isin(good)
        & (dates - offset).isin(allowed)
        & (dates + offset).isin(allowed)
    ]
    a = series.loc[use]
    b = (series.loc[use - offset].to_numpy() + series.loc[use + offset].to_numpy()) / 2
    return a, pd.Series(b, index=use)


def event_effect(a, b, rng):
    delta = a - b
    annual = delta.groupby(delta.index.year).agg(["sum", "count"])
    omit = (delta.sum() - annual["sum"]) / (len(delta) - annual["count"])
    signs = rng.choice([-1, 1], size=(10000, len(annual)))
    hits = (np.abs(signs @ annual["sum"].to_numpy()) >= abs(delta.sum()) - 1e-12).sum()
    return dict(
        pairs=len(delta),
        years=len(annual),
        event=a.mean(),
        control=b.mean(),
        difference=delta.mean(),
        early=delta.iloc[: len(delta) // 2].mean(),
        late=delta.iloc[len(delta) // 2 :].mean(),
        omit_year_min=omit.min(),
        omit_year_max=omit.max(),
        p_value=(1 + hits) / 10001,
    )


def event_table(frames):
    bls = pd.read_csv(HERE / "bls.csv", parse_dates=["date"])
    events = {k: x.date for k, x in bls.groupby("event")}
    events["FOMC"] = pd.read_csv(HERE / "fomc.csv", parse_dates=["date"]).date
    rng = np.random.default_rng(20261225)
    rows = []
    for asset, frame in frames.items():
        for event, dates in events.items():
            effect = (
                np.log(frame.Close / frame.Open)
                if event == "FOMC"
                else np.log(frame.Open / frame.Close.shift())
            )
            metrics = {"abs": effect.abs(), "signed": effect}
            for n in [1, 5, 21]:
                metrics[f"forward{n}"] = np.log(
                    frame.Open.shift(-1 - n) / frame.Open.shift(-1)
                )
            for size in [7, 14]:
                for clean in [False, True]:
                    others = (
                        pd.concat([x for k, x in events.items() if k != event])
                        if clean
                        else []
                    )
                    for metric, series in metrics.items():
                        a, b = matched(
                            series,
                            dates,
                            others,
                            size,
                            first_year=2015 if clean or event != "FOMC" else 2000,
                        )
                        rows.append(
                            dict(
                                asset=asset,
                                event_type=event,
                                days=size,
                                isolated=clean,
                                first_event=a.index[0].date(),
                                last_event=a.index[-1].date(),
                                metric=metric,
                                **event_effect(a, b, rng),
                            )
                        )
    table = pd.DataFrame(rows).sort_values("p_value", kind="stable")
    table["holm"] = (
        (table.p_value * np.arange(len(table), 0, -1)).cummax().clip(upper=1)
    )
    return table


def by_risk(frame):
    index = monthly(frame).index
    m = index.to_period("M")
    gap = np.log(frame.Open / frame.Close.shift())
    day = np.log(frame.Close / frame.Open)
    r = gap.loc[index] + day.loc[index]
    u = np.expm1(r)
    risk = r.pow(2).groupby(m).mean()
    hist = risk.shift().rolling(60).median()
    results = {
        "overnight": gap.loc[index].groupby(m).sum(),
        "day": day.loc[index].groupby(m).sum(),
    }
    days = gap.index.to_series().diff().dt.days
    cutoff = gap.abs().shift().rolling(252).quantile(0.95, interpolation="higher")
    reversal = -np.sign(gap) * day
    for name, flag, z in [
        ("closure", days >= 3, gap**2 / days),
        ("adjacent", days == 1, gap**2 / days),
        ("large", gap.abs() > cutoff, reversal),
        ("small", (gap.abs() <= cutoff) & gap.ne(0), reversal),
    ]:
        results[name] = z.where(flag).loc[index].groupby(m).mean()
    price = frame.Open.loc[index].groupby(m)
    first = price.first()
    for i in [1, 5]:
        short = 1 - first / price.nth(i).set_axis(first.index)
        results[f"delay{i + 1}"] = short
        results[f"shortfall{i + 1}"] = short.clip(lower=0)
    gross = (1 + u).groupby(m).prod()
    double = (1 + 2 * u).clip(lower=0).groupby(m).prod()
    results["double_loss"] = double.le(1).astype(float).where(gross > 1)
    path = (1 + u).groupby(m).cumprod()
    depth = 1 - path / path.groupby(m).cummax().clip(lower=1)
    results["unrecovered"] = depth.groupby(m).last() / depth.groupby(m).max().replace(
        0, np.nan
    )
    losses = (-r).clip(lower=0).groupby(m)
    ratio = losses.max() / losses.sum().replace(0, np.nan)
    for label, cond in [("concentrated", ratio > 1 / 3), ("diffuse", ratio <= 1 / 3)]:
        results[label] = (gross.shift(-1) - 1).where((gross < 1) & cond)
    rows = []
    for band, mask in [("high", risk > hist), ("low", risk <= hist)]:
        for metric, z in results.items():
            x = z.loc[mask].dropna()
            rows.append(
                dict(
                    band=band,
                    metric=metric,
                    n=len(x),
                    average=x.mean() if len(x) else "NA",
                    median=x.median() if len(x) else "NA",
                )
            )
    return pd.DataFrame(rows)
