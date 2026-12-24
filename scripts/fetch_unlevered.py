"""Fetch the isolated research sample slowly, without replacing market assets."""

from pathlib import Path

import exchange_calendars as xcals
import pandas as pd

from scripts.toss_api import TossApiClient
from scripts.update_market_data import (
    DataValidationError,
    RequestThrottle,
    download_toss_symbol,
    validate_ohlc,
)

END = "2026-12-23"
CACHE = Path(".toss-research")
EXTRA = ("GLD", "TLT", "XLP", "XLV", "XLE")


START = "1999-03-10"
LAUNCH = {"GLD": "2004-11-18", "TLT": "2002-07-26"}


def calendar():
    return xcals.get_calendar("XNAS", start="1999-03-01", end="2027-01-31")


def read_prices(file, symbol, calendar):
    frame = pd.read_csv(file, index_col="Date", float_precision="round_trip")
    frame.index = pd.to_datetime(frame.index, format="%Y.%m.%d")
    validate_ohlc(frame, symbol)
    start = LAUNCH.get(symbol, START)
    frame = frame.loc[start:END]
    expected = calendar.sessions_in_range(start, END)
    if not frame.index.equals(expected.as_unit(frame.index.unit)):
        raise ValueError(
            f"{symbol}: session mismatch {frame.index.symmetric_difference(expected)[:5]}"
        )
    return frame


class ResearchClient(TossApiClient):
    def get_candles(self, symbol, **kwargs):
        kwargs.update(count=100, rate_limit_retries=0, transient_retries=0)
        return super().get_candles(symbol, **kwargs)


def fetch():
    CACHE.mkdir(exist_ok=True)
    cal = calendar()
    client = None
    throttle = RequestThrottle(0.5)
    for symbol in EXTRA:
        path = CACHE / f"{symbol}.csv"
        if path.exists():
            try:
                read_prices(path, symbol, cal)
            except (ValueError, DataValidationError):
                print(f"{symbol}: invalid cache, requesting replacement", flush=True)
            else:
                continue
        if client is None:
            client = ResearchClient.from_env()
        data = download_toss_symbol(
            client, symbol, pd.Timestamp(END), throttle=throttle
        )
        temp = path.with_suffix(".tmp")
        try:
            data.to_csv(temp, date_format="%Y.%m.%d")
            read_prices(temp, symbol, cal)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
        print(symbol, len(data), data.index[0], data.index[-1], flush=True)


if __name__ == "__main__":
    fetch()
