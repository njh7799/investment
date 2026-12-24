"""Evaluate all fixed variants against both VO controls without selecting on realized returns."""

from pathlib import Path

import numpy as np
import pandas as pd

from backtests.core import MarketData
from backtests.unlevered.engine import PathResult
from backtests.vo_frontier import REPRESENTATIVES, build

from .common import (
    CRISES,
    FEES,
    HERE,
    REG,
    RESULTS,
    aggregate,
    month_ends,
    observations,
    read,
    write,
)


def integer_path(prices, weights, fee):
    if not prices.index.equals(weights.index) or not weights.between(0, 1).all():
        raise ValueError("invalid targets")
    targets = weights.to_numpy()
    opens = prices.Open.to_numpy()
    closes = prices.Close.to_numpy()
    # Changes at close i fill at open i+1. Day zero starts with cash.
    changes = np.flatnonzero(np.r_[True, np.diff(targets) != 0][:-1]) + 1
    qty = np.zeros(len(changes) + 1, dtype=np.int64)
    cash = np.zeros(len(changes) + 1)
    cash[0] = 100000.0
    traded = np.zeros(len(prices), dtype=bool)
    for k, i in enumerate(changes):
        old = qty[k]
        price = opens[i]
        desired = int((cash[k] + old * price) * targets[i - 1] / price)
        delta = min(desired - old, int(max(0, cash[k]) / (price * (1 + fee))))
        qty[k + 1] = old + delta
        cash[k + 1] = cash[k] - (delta + fee * abs(delta)) * price
        traded[i] = delta != 0
    if cash.min() < -1e-6 or qty.min() < 0:
        raise ValueError("unfunded portfolio")
    state = np.searchsorted(changes, np.arange(len(prices)), side="right")
    invested = qty[state] * closes
    value = invested + cash[state]
    return PathResult(value, traded, invested / value)


def resampling(logs, count=5000):
    """Resample identical consecutive months across all candidate-control pairs."""
    months = logs.groupby(logs.index.to_period("M")).sum().iloc[1:-1].to_numpy()
    mean = months.mean(axis=0)
    centered = months - mean
    result = pd.DataFrame({"annual_log_edge": mean * 12}, index=logs.columns)
    for length in (12, 24, 36):
        rng = np.random.default_rng(20261225 + length)
        n = len(months)
        starts = rng.integers(n, size=(count, (n + length - 1) // length))
        loc = ((starts[:, :, None] + np.arange(length)) % n).reshape(count, -1)[:, :n]
        counts = np.zeros((count, n), dtype=float)
        np.add.at(counts, (np.arange(count)[:, None], loc), 1)
        error = (counts @ centered) * (12 / n)
        result[f"lower_{length}"] = 12 * mean - np.quantile(error.max(axis=1), 0.95)
    annual = logs.groupby(logs.index.year).sum()
    result["omit_one_year_min_log"] = annual.sum() - annual.max()
    return result


def episodes(weights, paths):
    active = weights["active"]
    index = active.index
    ref = np.log(paths[0.001, "active"].equity)
    logs = {}
    records = []
    for name, w in weights.items():
        if "__" not in name:
            continue
        delta = np.diff(np.log(paths[0.001, name].equity) - ref, prepend=0)
        logs[name] = delta
        different = w.to_numpy() != active.to_numpy()
        boundaries = np.flatnonzero(np.diff(np.r_[False, different, False]))
        included = np.zeros(len(index), dtype=bool)
        for a, b in boundaries.reshape(-1, 2):
            if a == len(index) - 1:
                continue
            stop = min(b + 2, len(index))
            included[a + 1 : stop] = True
            records.append(
                (
                    name,
                    "episode",
                    index[a].date(),
                    index[stop - 1].date(),
                    delta[a + 1 : stop].sum(),
                )
            )
        records.append(
            (
                name,
                "residual",
                index[0].date(),
                index[-1].date(),
                delta[~included].sum(),
            )
        )
    logs = pd.DataFrame(logs, index=index)
    return logs, pd.DataFrame(
        records, columns=["model", "kind", "signal", "end", "relative_log"]
    )


def screens(stats, names):
    results = []
    for name in names:
        family, setting = name.split("__")
        defense = growth = True
        for fee in FEES[:2]:
            row = stats.loc[(fee, name)]
            for control in ("vo", "active"):
                ref = stats.loc[(fee, control)]
                ok = row.annual_trades <= 20
                defense &= (
                    ok
                    and row.cagr >= 0.95 * ref.cagr
                    and row.recent_cagr >= 0.95 * ref.recent_cagr
                    and (
                        row.mdd >= ref.mdd + 0.05
                        or row.longest_days <= 0.9 * ref.longest_days
                    )
                    and row.mdd >= 1.05 * ref.mdd
                    and row.longest_days <= 1.05 * ref.longest_days
                    and row.r5_cagr_min >= 0.9 * ref.r5_cagr_min
                    and row.r10_cagr_min >= 0.9 * ref.r10_cagr_min
                )
                growth &= (
                    ok
                    and row.cagr > ref.cagr
                    and row.recent_cagr > ref.recent_cagr
                    and row.mdd >= ref.mdd - 0.05
                    and row.longest_days <= ref.longest_days
                    and all(row[p + "_mdd"] >= ref[p + "_mdd"] - 0.05 for p in CRISES)
                    and row.r5_cagr_min > 0
                    and row.r10_cagr_min > 0
                    and row.r10_cagr_min >= 0.9 * ref.r10_cagr_min
                )
        results.append(
            {
                "model": name,
                "family": family,
                "primary": REPRESENTATIVES[family] == setting,
                "defense": defense,
                "growth": growth,
            }
        )
    checks = pd.DataFrame(results).set_index("model")
    for field in ("defense", "growth"):
        checks[field + "_family"] = (
            checks.primary
            & checks[field]
            & (checks.groupby("family")[field].transform("sum") >= 2)
        )
    return checks


def run():
    q, t = read("QQQ"), read("TQQQ")
    # IXIC is not a signal here. MarketData uses its calendar for alignment.
    data = MarketData(pd.DataFrame(index=q.index), q, t)
    weights = build(data, month_ends(t.index))
    paths = {}
    for fee in FEES:
        for key, w in weights.items():
            paths[fee, key] = integer_path(t, w, fee)
        for key, frame in [("tqqq_hold", t), ("qqq_hold", q)]:
            paths[fee, key] = integer_path(frame, pd.Series(1.0, index=t.index), fee)
    rows = observations(t.index, paths, FEES[:2])
    stats = aggregate(rows)
    table = stats.loc[0.001].copy()
    table["cost2_cagr"] = stats.loc[0.002].cagr
    table["cost5_cagr"] = stats.loc[0.005].cagr
    logs, events = episodes(weights, paths)
    checks = screens(stats, logs.columns).join(resampling(logs))
    yearly = (
        logs.groupby(logs.index.year)
        .sum()
        .rename_axis("year")
        .reset_index()
        .melt(id_vars="year", var_name="model", value_name="relative_log")
    )
    write(
        RESULTS / "vo-frontier",
        rows,
        table.reset_index(),
        {"QQQ": q, "TQQQ": t},
        [
            REG / "vo-frontier.yaml",
            REG / "vo-frontier-evaluation.yaml",
            HERE / "frontier.py",
            *[
                Path("backtests") / f
                for f in (
                    "vo_frontier.py",
                    "vo_v_recovery.py",
                    "vo_consecutive.py",
                    "models.py",
                    "core.py",
                )
            ],
        ],
        {
            "checks.csv": checks.reset_index(),
            "episodes.csv.gz": events,
            "annual-edge.csv": yearly,
        },
    )
    print(checks[["defense", "growth", "defense_family", "growth_family"]].sum())


if __name__ == "__main__":
    run()
