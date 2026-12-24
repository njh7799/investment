"""Reproduce batch 20 without querying any service."""

from pathlib import Path

import pandas as pd

from .common import HERE, REG, RESULTS, START, aggregate, observations, read, write
from .flows import cohorts
from .industry import SECTORS, portfolios, review
from .questions import diagnostics, industry_tests


def run():
    spy = read("SPY", "1993-01-29")
    raw, order, flows = cohorts(spy)
    questions = diagnostics(spy)
    inputs = {"SPY": spy, **{k: read(k) for k in SECTORS}}
    paths, c = portfolios({**inputs, "SPY": spy.loc[START:]})
    questions.extend(industry_tests(c))
    rows = observations(c.index, paths, [0.001])
    summary = review(aggregate(rows), rows)
    sources = [
        HERE / f
        for f in (
            "industry.py",
            "flows.py",
            "questions.py",
            "study.py",
            "bls.csv",
            "fomc.csv",
            "context.csv",
        )
    ]
    sources += [
        REG / "us-lab.yaml",
        Path("scripts/prepare_us_context.py"),
        Path("scripts/fetch_unlevered.py"),
    ]
    write(
        RESULTS / "us-lab",
        rows,
        summary,
        inputs,
        sources,
        {
            "diagnostics.csv": pd.DataFrame(questions),
            "flows.csv": flows,
            "sequence.csv": order,
            "cohorts.csv.gz": raw,
        },
    )
    print(summary.loc[summary.screen.astype(bool), ["model", "cagr", "mdd"]])


if __name__ == "__main__":
    run()
