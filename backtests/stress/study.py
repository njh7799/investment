"""Run the frozen follow-up. All inputs are local."""

from pathlib import Path

import pandas as pd

from backtests.us_lab.common import HERE, REG, RESULTS, START, read, write
from backtests.us_lab.industry import SECTORS

from .accounts import households
from .audit import entry_audit, risk_audit
from .events import by_risk, event_table
from .outcomes import horizons, monthly_risk
from .signals import signals, term
from .trades import evaluate


def run():
    frames = {"SPY": read("SPY", "1993-01-29"), "QQQ": read("QQQ")}
    sector = {k: read(k) for k in SECTORS}
    close = pd.DataFrame({k: x.Close for k, x in sector.items()})
    inputs = {**frames, "TQQQ": read("TQQQ")}
    raw = term(close.index)
    market = {k: x.loc[START:] for k, x in inputs.items()}
    flags = signals(market["QQQ"], market["SPY"], close, raw)
    diagnostics = monthly_risk(market, close, flags)
    diagnostics["horizons.csv"] = horizons(frames, flags)
    diagnostics["events.csv"] = event_table(frames)
    diagnostics["conditional.csv"] = pd.concat(
        [by_risk(x).assign(asset=k) for k, x in frames.items()]
    )
    diagnostics.update(households(frames))
    for name, x in diagnostics.items():
        if x.isna().any().any():
            raise ValueError((name, x[x.isna().any(axis=1)].to_string()))
    rows, summary, extras = evaluate(market, flags)
    extras.update(entry_audit(market))
    extras["risk-audit.csv"] = risk_audit(market)
    sources = [
        REG / "us-stress-timing.yaml",
        REG / "us-stress-audit.yaml",
        REG / "us-stress.yaml",
        *sorted(Path("backtests/stress").glob("*.py")),
        *[
            HERE / f
            for f in (
                "industry.py",
                "flows.py",
                "questions.py",
                "frontier.py",
                "context.csv",
                "fomc.csv",
                "bls.csv",
            )
        ],
    ]
    write(
        RESULTS / "us-stress",
        rows,
        summary,
        {**inputs, **sector, "Cboe": raw},
        sources,
        {**diagnostics, **extras},
    )


if __name__ == "__main__":
    run()
