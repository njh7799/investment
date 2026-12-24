"""Fixed research vintages and comparable reporting periods for batches 19 and 20."""

import json
from hashlib import sha256
from pathlib import Path

import exchange_calendars as xc
import numpy as np
import pandas as pd

from backtests.unlevered.engine import metrics, windows
from scripts.update_market_data import validate_ohlc

END = "2026-12-23"
START = "1999-03-10"
FEES = (0.001, 0.002, 0.005)
MAJOR = ["fixed-2001", "fixed-2007", "fixed-2013", "fixed-2019"]
RECENT = "fixed-2016-12-24"
CRISES = ["dotcom", "gfc", "covid", "rates"]
HERE = Path("backtests/us_lab")
REG = Path("docs/research/preregistrations")
RESULTS = Path("results/research")


def calendar():
    return xc.get_calendar("XNYS", start="1993-01-01", end="2027-01-31")


def read(symbol, start=START):
    source = (
        Path("assets") if symbol in ("TQQQ", "QQQ", "SPY") else Path(".toss-research")
    )
    f = pd.read_csv(
        source / f"{symbol}.csv", index_col="Date", float_precision="round_trip"
    )
    f.index = pd.to_datetime(f.index, format="%Y.%m.%d")
    validate_ohlc(f, symbol)
    f = f.loc[start:END]
    if (
        not calendar()
        .sessions_in_range(start, END)
        .as_unit(f.index.unit)
        .equals(f.index)
    ):
        raise ValueError(f"{symbol}: missing or unexpected session")
    return f


def month_ends(index):
    days = calendar().sessions
    return pd.Series(
        days[days.get_indexer(index) + 1].month != index.month, index=index
    )


def observations(index, paths, fees):
    days = index.to_numpy(dtype="datetime64[D]").astype(int)
    periods = list(windows(index))
    rows = []
    for (fee, name), path in paths.items():
        for p, a, b in periods if fee in fees else periods[:1]:
            rows.append(
                dict(
                    model=name,
                    fee_rate=fee,
                    period=p,
                    start=index[a].date(),
                    end=index[b - 1].date(),
                    **metrics(path, days, a, b),
                )
            )
    return pd.DataFrame(rows)


def aggregate(rows):
    keys = ["fee_rate", "model"]
    full = rows.loc[rows.period == "full"].set_index(keys).copy()
    for label in ["fixed", "r5", "r10"]:
        part = rows.loc[
            rows.period.isin(MAJOR) if label == "fixed" else rows.period == label
        ]
        stats = part.groupby(keys)[["cagr", "mdd"]].agg(["mean", "median", "min"])
        stats.columns = ["_".join([label, *col]) for col in stats.columns]
        full = full.join(stats)
    for period in [*CRISES, RECENT]:
        z = rows.loc[rows.period == period].set_index(keys)
        if period == RECENT:
            full["recent_cagr"] = z.cagr
        else:
            full[period + "_mdd"] = z.mdd
    return full


def write(out, rows, summary, inputs, sources, extras):
    out.mkdir(exist_ok=True, parents=True)
    rolling = rows.period.isin(["r5", "r10"])
    tables = {
        "summary.csv": summary,
        "periods.csv": rows[~rolling],
        "rolling.csv.gz": rows[rolling],
        **extras,
    }
    for name, df in tables.items():
        if (
            df.isna().any().any()
            or not np.isfinite(df.select_dtypes(include="number")).all().all()
        ):
            raise ValueError(f"{name}: incomplete result")
        compress = {"method": "gzip", "mtime": 0} if name.endswith(".gz") else None
        df.to_csv(out / name, index=False, compression=compress)
    common = [
        HERE / "common.py",
        Path("backtests/unlevered/engine.py"),
        Path("scripts/update_market_data.py"),
    ]
    manifest = {
        "generated_through": END,
        "inputs": {
            s: sha256(f.to_csv(date_format="%Y-%m-%d").encode()).hexdigest()
            for s, f in inputs.items()
        },
        "source": {
            str(f): sha256(f.read_bytes()).hexdigest() for f in [*common, *sources]
        },
    }
    (out / "metadata.json").write_text(
        json.dumps(manifest, sort_keys=True, indent=2) + "\n"
    )
