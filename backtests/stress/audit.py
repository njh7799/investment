"""Falsification of two findings on the same historical sample."""

from itertools import product

import numpy as np
import pandas as pd

from backtests.us_lab.common import FEES, aggregate, month_ends, observations

from .trades import addon, controls


def perturbations(q, s):
    body = q.Close / q.Open - 1
    for days in [84, 105, 116, 121, 125, 126, 127, 131, 136, 147, 168]:
        yield f"window{days}", (body > 0).rolling(days).mean() <= 0.5
    count = (body > 0).rolling(126).sum()
    for threshold in [61, 62, 64, 65]:
        yield f"cut{threshold}", count <= threshold
    for lag in [1, 2, 5]:
        yield f"lag{lag}", count.shift(lag) <= 63
    for name, flag in [
        ("plus5bp", body > 0.0005),
        ("minus5bp", body > -0.0005),
        ("spy_body", s.Close > s.Open),
        ("close_up", q.Close.diff() > 0),
    ]:
        yield name, flag.rolling(126).sum() <= 63


def entry_audit(market):
    t = market["TQQQ"]
    ix = t.index
    base, cross = controls(t)
    off = pd.Series(False, index=ix)
    guards = {"active": off, **dict(perturbations(market["QQQ"], market["SPY"]))}
    results = {}
    attempts = []
    for name, bad in guards.items():
        for rate in FEES:
            path, _, orders = addon(t, base, cross, bad, "gate", rate)
            results[rate, name] = path
            if rate == 0.001:
                attempts.extend(dict(model=name, **row) for row in orders)
    rows = observations(ix, results, FEES[:1])
    stats = aggregate(rows)
    summary = stats.loc[0.001].copy()
    for rate, key in [(0.002, "cost2_cagr"), (0.005, "cost5_cagr")]:
        summary[key] = stats.loc[rate].cagr
    log = pd.DataFrame({k: np.log(results[0.001, k].equity) for k in guards}, index=ix)
    diff = log.diff().sub(log.active.diff(), axis=0)
    by_year = diff.groupby(ix.year).sum()
    summary["log_gap"] = diff.sum()
    summary["omit_year"] = diff.sum() - by_year.max()
    summary["log_2014_on"] = diff.loc["2014":].sum()
    probe = guards["window126"]
    slots = np.flatnonzero(
        ((base < 1) & cross & (base + 0.5 > base.shift())).to_numpy()[:-1]
    )
    placebo = []
    for shift in range(len(slots)):
        mask = off.copy()
        mask.iloc[slots] = np.roll(probe.iloc[slots].to_numpy(), shift)
        path, _, entries = addon(t, base, cross, mask, "gate", 0.001)
        if shift == 0:
            np.testing.assert_allclose(path.equity, results[0.001, "window126"].equity)
        placebo.append(
            dict(
                shift=shift,
                count=len(entries),
                relative_log=np.log(
                    path.equity[-1] / results[0.001, "active"].equity[-1]
                ),
            )
        )
    size = []
    for initial in [10000, 100000, 1000000]:
        for name in ["active", "window126"]:
            path, _, entries = addon(
                t, base, cross, guards[name], "gate", 0.001, initial=initial
            )
            size.append(
                dict(
                    initial=initial,
                    model=name,
                    count=len(entries),
                    cagr=(path.equity[-1] / initial)
                    ** (365.2425 / (ix[-1] - ix[0]).days)
                    - 1,
                    mdd=np.min(path.equity / np.maximum.accumulate(path.equity)) - 1,
                )
            )
    return {
        "sensitivity.csv": summary.reset_index(),
        "sensitivity-periods.csv.gz": rows,
        "sensitivity-entries.csv.gz": pd.DataFrame(attempts),
        "placebo.csv": pd.DataFrame(placebo),
        "capital.csv": pd.DataFrame(size),
    }


def risk_audit(market):
    q = market["QQQ"].Close
    ends = q.index[month_ends(q.index)]
    errors = {}
    for asset in ["SPY", "QQQ"]:
        px = market[asset].Close
        risk = np.log(px).diff().pow(2).groupby(px.index.to_period("M")).mean()
        z = np.log(risk.iloc[1:-1]).set_axis(ends[1:])
        for n, window, model in product(
            [63, 126, 252], [36, 60, 120], ["simple", "extended"]
        ):
            avg = q.rolling(n).mean()
            signal = (q < avg).where(avg.notna()).loc[z.index].astype(float)
            x = pd.DataFrame(dict(y=z.shift(-1), one=1.0, past=z))
            if model == "extended":
                x["quarter"] = z.rolling(3).mean()
                x["year"] = z.rolling(12).mean()
            x["signal"] = signal
            x = x.dropna()
            scores = []
            for i in range(window, len(x)):
                block = x.iloc[i - window : i + 1].to_numpy()
                y = block[:-1, 0]

                def error(end):
                    beta = np.linalg.lstsq(block[:-1, 1:end], y, rcond=None)[0]
                    return (block[-1, 0] - block[-1, 1:end] @ beta) ** 2

                orig = error(-1)
                scores.append((orig, error(None) if np.ptp(block[:-1, -1]) else orig))
            idx = (asset, n, window, model)
            errors[idx] = pd.DataFrame(
                scores, index=x.index[window:], columns=["base", "plus"]
            )
    common = max(a.index[0] for a in errors.values())
    length = len(next(iter(errors.values())).loc[common:])
    rng = np.random.default_rng(20261225)
    start = rng.integers(length, size=(5000, (length + 11) // 12))
    loc = ((start[:, :, None] + np.arange(12)) % length).reshape(5000, -1)[:, :length]
    out = []
    for (asset, n, window, model), data in errors.items():
        part = data.loc[common:]
        if len(part) != length:
            raise ValueError("missing forecast")

        def gain(df):
            return 1 - df.plus.sum() / df.base.sum()

        delta = part.base - part.plus
        lo, hi = np.quantile(delta.to_numpy()[loc].mean(axis=1), [0.025, 0.975])
        out.append(
            dict(
                asset=asset,
                lookback=n,
                train=window,
                baseline=model,
                start=common.date(),
                end=part.index[-1].date(),
                months=length,
                gain=gain(part),
                early=gain(part.iloc[: length // 2]),
                late=gain(part.iloc[length // 2 :]),
                omit_year_min=min(
                    gain(part[part.index.year != y]) for y in part.index.year.unique()
                ),
                mse_gap=delta.mean(),
                lower=lo,
                upper=hi,
            )
        )
    return pd.DataFrame(out)
