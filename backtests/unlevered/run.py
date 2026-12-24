"""Run with python -m backtests.unlevered.run after the isolated fetch."""

import json
from hashlib import sha256
from pathlib import Path
from tempfile import mkdtemp

import numpy as np
import pandas as pd

from scripts.fetch_unlevered import CACHE, EXTRA, calendar, read_prices
from scripts.update_market_data import DataValidationError

from .engine import metrics, score, simulate, windows
from .selection import selection
from .signals import group, single

REG = Path("docs/research/preregistrations/unlevered-toss.yaml")
OUT = Path("results/research/unlevered-toss")
GROUPS = {
    "pair": (["QQQ", "SPY"], ["SPY"]),
    "div": (["QQQ", "SPY", "GLD", "TLT"], ["GLD", "TLT"]),
    "sector": (["QQQ", "SPY", "XLP", "XLV", "XLE"], ["XLP", "XLV"]),
}


def panels(data, calendar):
    for name, (symbols, defense) in GROUPS.items():
        symbols = [s for s in symbols if s in data]
        if not symbols or (name != "pair" and symbols != GROUPS[name][0]):
            continue
        start = max(data[s].index[0] for s in symbols)
        frames = {s: data[s].loc[start:] for s in symbols}
        c = pd.DataFrame({s: f.Close for s, f in frames.items()})
        o = pd.DataFrame({s: f.Open for s, f in frames.items()})
        sessions = calendar.sessions
        next_day = sessions[sessions.get_indexer(c.index) + 1]
        ends = c.index.month != next_day.month
        if name == "pair":
            for symbol in symbols:
                for key, orders in single(frames[symbol], ends):
                    signal = orders.reindex(c.index).to_numpy(
                        dtype=float, na_value=np.nan
                    )[:, None]
                    yield symbol, key, "hold", o[[symbol]], c[[symbol]], signal
        else:
            hold = np.full(c.shape, np.nan)
            hold[0] = 0.0
            hold[0, 0] = 1.0
            yield name, "QQQ", "equal", o, c, hold
        if len(symbols) < 2:
            continue
        for key, orders in group(c, ends, defense):
            signal = orders.reindex(c.index).to_numpy(dtype=float)
            yield name, key, "equal", o, c, signal


def assess(scope, name, benchmark, o, c, signal, periods):
    dates = c.index
    days = dates.to_numpy(dtype="datetime64[D]").astype(int)
    for fee in (0.001, 0.002, 0.005):
        path = simulate(o.to_numpy(), c.to_numpy(), signal, fee)
        for period, a, b in periods if fee == 0.001 else periods[:1]:
            yield dict(
                scope=scope,
                name=name,
                benchmark=benchmark,
                fee=fee,
                period=period,
                start=dates[a].date(),
                end=dates[b - 1].date(),
                **metrics(path, days, a, b),
            )


def summarize(raw):
    base = raw.loc[raw.fee == 0.001]
    keys = ["scope", "name"]
    full = base.loc[base.period == "full"].set_index(keys).copy()
    for fee, col in [(0.002, "cost2"), (0.005, "cost5")]:
        full[col] = raw.loc[raw.fee == fee].set_index(keys).cagr
    for period in ["r5", "r10", "fixed"]:
        if period == "fixed":
            part = base.loc[
                base.period.isin(
                    ["fixed-2001", "fixed-2007", "fixed-2013", "fixed-2019"]
                )
            ]
        else:
            part = base.loc[base.period == period]
        stats = part.groupby(keys)[["cagr", "mdd"]].agg(["mean", "median", "min"])
        stats.columns = [f"{period}_{k}_{v}" for k, v in stats.columns]
        full = full.join(stats)
        ref = part.loc[part.name == part.benchmark].set_index(["scope", "start"])
        paired = part.join(ref[["cagr", "mdd"]], on=["scope", "start"], rsuffix="_ref")
        for k in ["cagr", "mdd"]:
            paired[k + "_win"] = score(paired[k]) > score(paired[k + "_ref"])
        paired["both"] = paired.cagr_win & paired.mdd_win
        wins = paired.groupby(keys)[["cagr_win", "mdd_win", "both"]].sum()
        full = full.join(wins.add_prefix(period + "_"))
        full[period + "_count"] = paired.groupby(keys).size()
    ref = full.reset_index()
    ref = ref.loc[ref.name == ref.benchmark].set_index("scope")

    def better(col, equal=False):
        baseline = ref.loc[full.index.get_level_values("scope"), col].to_numpy()
        actual, expected = score(full[col]), score(baseline)
        return actual >= expected if equal else actual > expected

    growth = full.index.get_level_values("name").str.match(
        r"^(golden|channel|dip|green|gap|intraday|gem|top|risk-rank)"
    )
    screen = (
        better("cagr", True)
        & better("cost2", True)
        & better("mdd")
        & (full.annual_trades <= 20)
        & (full.fixed_cagr_win >= 2)
        & (growth | (full.fixed_both >= 2))
        & (
            full.longest_days
            <= ref.loc[full.index.get_level_values("scope"), "longest_days"].to_numpy()
        )
    )
    for p in ("r5", "r10"):
        for stat in ("median", "min"):
            screen &= better(f"{p}_cagr_{stat}") & (growth | better(f"{p}_mdd_{stat}"))
    full["screen"] = screen
    return full.reset_index()


def run():
    cal = calendar()
    data, hashes, errors = {}, {}, {}
    for s in ("QQQ", "SPY", *EXTRA):
        source = Path("assets") if s in ("QQQ", "SPY") else CACHE
        try:
            f = read_prices(source / f"{s}.csv", s, cal)
        except (OSError, ValueError, DataValidationError) as exc:
            errors[s] = type(exc).__name__
            print(f"Skipping {s} and dependent groups: {exc}")
            continue
        data[s] = f
        hashes[s] = sha256(f.to_csv(date_format="%Y-%m-%d").encode()).hexdigest()
    if not any(s in data for s in ("QQQ", "SPY")):
        raise ValueError("no valid single-asset sample")
    code = sorted(Path("backtests/unlevered").glob("*.py"))
    provenance = {
        str(p): sha256(p.read_bytes()).hexdigest()
        for p in [
            REG,
            REG.with_name("unlevered-selection.yaml"),
            *code,
            Path("scripts/fetch_unlevered.py"),
            Path("scripts/update_market_data.py"),
            Path("scripts/toss_api.py"),
        ]
    }
    rows = []
    periods = {}
    for scope, key, benchmark, o, c, signal in panels(data, cal):
        if scope not in periods:
            periods[scope] = list(windows(c.index))
        rows.extend(assess(scope, key, benchmark, o, c, signal, periods[scope]))
    audit = []
    for symbol in ("QQQ", "SPY"):
        if symbol not in data:
            continue
        frame = data[symbol]
        sessions = cal.sessions
        ends = (
            frame.index.month != sessions[sessions.get_indexer(frame.index) + 1].month
        )
        rows.extend(selection(frame, ends, symbol, audit))
    raw = pd.DataFrame(rows)
    summary = summarize(raw)
    if errors:
        CACHE.mkdir(exist_ok=True)
        output = Path(mkdtemp(prefix="partial-", dir=CACHE))
        print(
            f"Incomplete sample. Official results untouched. Partial results: {output}"
        )
    else:
        output = OUT
        output.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(audit).to_csv(output / "selection.csv", index=False)
    for filename, frame in [
        ("summary.csv", summary),
        ("periods.csv", raw[~raw.period.isin(["r5", "r10"])]),
    ]:
        frame.to_csv(output / filename, index=False)
    raw[raw.period.isin(["r5", "r10"])].to_csv(
        output / "rolling.csv.gz",
        index=False,
        compression={"method": "gzip", "mtime": 0},
    )
    (output / "manifest.json").write_text(
        json.dumps(
            {"inputs": hashes, "source": provenance, "unavailable": errors},
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    print(summary.groupby("scope").size())
    print(summary.loc[summary.screen, ["scope", "name", "cagr", "mdd"]])


if __name__ == "__main__":
    run()
