"""Risk overlays, fill-aware VO entries and paired checks."""

import numpy as np
import pandas as pd

from backtests.unlevered.engine import PathResult
from backtests.us_lab.common import CRISES, FEES, MAJOR, aggregate, observations
from backtests.us_lab.frontier import integer_path, resampling

from .signals import GRID


def addon(frame, base, cross, bad, mode, fee, *, initial=100000.0):
    """A blocked trigger is not an attempt. A filled trade anchors the stop."""
    ix = frame.index
    if mode not in ("gate", "exit") or not all(
        x.index.equals(ix) for x in [base, cross, bad]
    ):
        raise ValueError("unaligned order")
    prices = frame.Open.to_numpy()
    closes = frame.Close.to_numpy()
    core = base.to_numpy()
    triggers = cross.to_numpy()
    blocks = bad.to_numpy()
    cash = float(initial)
    qty = 0
    anchor = None
    attempted = False
    applied = -1.0
    target = 1.0
    pending = False
    values = np.zeros(len(ix))
    weights = values.copy()
    invested = values.copy()
    traded = np.zeros(len(ix), dtype=bool)
    entries = []
    for i, price in enumerate(prices):
        if i and target != applied:
            desired = int((cash + qty * price) * target / price)
            delta = min(desired - qty, int(max(cash, 0) / (price * (1 + fee))))
            if pending and delta <= 0:
                target = core[i - 1]
                desired = int((cash + qty * price) * target / price)
                delta = (
                    0
                    if applied == target
                    else min(desired - qty, int(max(cash, 0) / (price * (1 + fee))))
                )
            elif pending:
                anchor = price
                attempted = True
                entries.append(
                    dict(
                        signal=ix[i - 1].date(),
                        entry=ix[i].date(),
                        reason="open",
                    )
                )
            qty += delta
            cash -= (delta + fee * abs(delta)) * price
            traded[i] = delta != 0
            applied = target
        if cash < -1e-6 or qty < 0:
            raise ValueError("unfunded")
        invested[i] = qty * closes[i]
        values[i] = cash + invested[i]
        pending = False
        if anchor is not None:
            reason = (
                "reset"
                if core[i] == 1
                else "stop"
                if closes[i] < anchor
                else "filter"
                if mode == "exit" and blocks[i]
                else ""
            )
            if reason:
                if i + 1 < len(ix):
                    entries[-1].update(
                        end=ix[i + 1].date(),
                        reason=reason,
                        price_change=prices[i + 1] / anchor - 1,
                    )
                anchor = None
        if core[i] == 1:
            attempted = False
        elif (
            not attempted and triggers[i] and not blocks[i] and core[i] + 0.5 > applied
        ):
            pending = True
        target = core[i] + (0.5 if pending or anchor is not None else 0.0)
        weights[i] = target
    if entries and entries[-1]["reason"] == "open":
        entry_price = frame.at[pd.Timestamp(entries[-1]["entry"]), "Open"]
        entries[-1].update(end=ix[-1].date(), price_change=closes[-1] / entry_price - 1)
    return PathResult(values, traded, invested / values), weights, entries


def controls(t):
    vol = t.Close.pct_change().rolling(30).std() * np.sqrt(252)
    base = pd.Series(
        np.select([vol > 0.90, vol > 0.60], [0.0, 0.5], 1.0), index=t.index
    )
    bull = t.Close.rolling(5).mean() > t.Close.rolling(20).mean()
    return base, bull & ~bull.shift(fill_value=False)


def paths_for(frames, flags):
    paths = {}
    targets = {}
    records = []
    models = []
    t = frames["TQQQ"]
    ix = t.index
    base, signal = controls(t)
    off = pd.Series(False, index=ix)
    for rate in FEES:
        for asset in ("SPY", "QQQ", "TQQQ"):
            name = asset.lower() + "_hold"
            paths[rate, name] = integer_path(frames[asset], off.astype(float) + 1, rate)
            targets[name] = np.ones(len(t))
        paths[rate, "vo"] = integer_path(t, base, rate)
        path, w, tr = addon(t, base, signal, off, "gate", rate)
        paths[rate, "active"] = path
        targets["active"] = w
        if rate == FEES[0]:
            records.extend(dict(model="active", **x) for x in tr)
    for (family, k), flag in flags.items():
        risk = flag.eq(1)
        for mode in ["spy", "qqq", "gate", "exit"]:
            name = f"{mode}_{family}__{k}"
            control = mode + "_hold" if mode in ("spy", "qqq") else "active"
            models.append(
                dict(
                    model=name,
                    benchmark=control,
                    family=mode + "_" + family,
                    primary=k == GRID[family][1],
                    ready=flag.first_valid_index().date(),
                )
            )
            for rate in FEES:
                if mode in ("gate", "exit"):
                    path, w, tr = addon(t, base, signal, risk, mode, rate)
                    if rate == FEES[0]:
                        targets[name] = w
                        records.extend(dict(model=name, **x) for x in tr)
                else:
                    weights = 1 - risk * 0.5
                    path = integer_path(frames[mode.upper()], weights, rate)
                    targets[name] = weights.to_numpy()
                paths[rate, name] = path
    return (
        paths,
        targets,
        pd.DataFrame(records),
        pd.DataFrame(models).set_index("model"),
    )


def differences(ix, models, targets, paths):
    rows = []
    logs = {}
    for name, ref in models.benchmark.items():
        change = np.log(paths[0.001, name].equity) - np.log(paths[0.001, ref].equity)
        delta = np.diff(change, prepend=0)
        logs[name] = delta
        active = targets[name] != targets[ref]
        bounds = np.flatnonzero(np.diff(np.r_[False, active, False]))
        used = np.zeros(len(ix), bool)
        for i, j in bounds.reshape(-1, 2):
            if i == len(ix) - 1:
                continue
            stop = min(j + 2, len(ix))
            used[i + 1 : stop] = True
            rows.append(
                (
                    name,
                    ix[i].date(),
                    ix[stop - 1].date(),
                    "closed" if j + 1 < len(ix) else "open",
                    delta[i + 1 : stop].sum(),
                )
            )
        rows.append((name, ix[0].date(), ix[-1].date(), "residual", delta[~used].sum()))
    log = pd.DataFrame(logs, index=ix)
    ep = pd.DataFrame(rows, columns=["model", "signal", "end", "state", "relative_log"])
    np.testing.assert_allclose(
        ep.groupby("model").relative_log.sum().reindex(log.columns),
        log.sum(),
        atol=1e-10,
    )
    return log, ep


def compare(row, ref, slices, independent):
    a, b = slices
    cg = (a.cagr > b.cagr).sum() >= 2
    dd = (a.mdd > b.mdd).sum() >= 2
    common = row.annual_trades <= 20
    for t in ["r5", "r10"]:
        cg &= row[t + "_cagr_median"] > ref[t + "_cagr_median"]
        dd &= row[t + "_mdd_median"] > ref[t + "_mdd_median"]
    growth = (
        common
        and cg
        and row.cagr > ref.cagr
        and row.recent_cagr > ref.recent_cagr
        and row.longest_days <= ref.longest_days
        and all(row[c] >= ref[c] - 0.05 for c in ["mdd", *[x + "_mdd" for x in CRISES]])
    )
    defense = (
        common
        and dd
        and row.cagr >= 0.95 * ref.cagr
        and row.recent_cagr >= 0.95 * ref.recent_cagr
        and (row.mdd >= ref.mdd + 0.05 or row.longest_days <= 0.9 * ref.longest_days)
        and row.mdd >= 1.05 * ref.mdd
        and row.longest_days <= 1.05 * ref.longest_days
    )
    for k in ["r5_cagr_min", "r10_cagr_min"]:
        defense &= row[k] >= ref[k] - 0.1 * abs(ref[k])
        growth &= (
            row[k] >= ref[k]
            if independent
            else (row[k] > 0 and (k == "r5_cagr_min" or row[k] >= 0.9 * ref[k]))
        )
    return defense, growth


def evaluate(frames, flags):
    ix = frames["TQQQ"].index
    paths, targets, entries, models = paths_for(frames, flags)
    rows = observations(ix, paths, FEES[:2])
    stats = aggregate(rows)
    summary = stats.loc[0.001].copy()
    for rate, tag in [(0.002, "cost2"), (0.005, "cost5")]:
        summary[tag + "_cagr"] = stats.loc[rate].cagr
    logs, ep = differences(ix, models, targets, paths)
    annual = logs.groupby(logs.index.year).sum()
    fixed = (
        rows[rows.period.isin(MAJOR)]
        .set_index(["fee_rate", "model", "period"])
        .sort_index()
    )
    joint = pd.concat(
        [resampling(logs[group.index]) for _, group in models.groupby("benchmark")]
    )
    checks = models.join(joint)
    diff = ep[ep.state != "residual"].groupby("model").relative_log
    checks["episodes"] = diff.size().reindex(checks.index, fill_value=0)
    checks["wins"] = diff.agg(lambda x: (x > 0).sum()).reindex(
        checks.index, fill_value=0
    )
    checks["omit_best_episode"] = logs.sum() - diff.max().reindex(
        checks.index, fill_value=0
    ).clip(lower=0)
    checks["log_2014_on"] = logs.loc["2014":].sum()
    checks["defense"] = False
    checks["growth"] = False
    for name, row in checks.iterrows():
        independent = row.benchmark != "active"
        defense = True
        growth = row.omit_one_year_min_log > 0 and row.omit_best_episode > 0
        for rate in FEES[:2]:
            for ref in [row.benchmark] if independent else ["active", "vo"]:
                okd, okg = compare(
                    stats.loc[(rate, name)],
                    stats.loc[(rate, ref)],
                    (fixed.loc[rate, name, :], fixed.loc[rate, ref, :]),
                    independent,
                )
                defense &= okd
                growth &= okg
        checks.loc[name, ["defense", "growth"]] = [defense, growth]
    for key in ["defense", "growth"]:
        checks[key + "_family"] = (
            checks.primary
            & checks[key]
            & (checks.groupby("family")[key].transform("sum") >= 2)
        )
    extras = {
        "checks.csv": checks.reset_index(),
        "entries.csv.gz": entries,
        "episodes.csv.gz": ep,
        "annual-edge.csv.gz": annual.rename_axis("year")
        .reset_index()
        .melt(id_vars="year", var_name="model", value_name="relative_log"),
    }
    return rows, summary.reset_index(), extras
