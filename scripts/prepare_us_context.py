"""Optional reconstruction of the frozen, non-traded research indicators."""

import re
import time
from pathlib import Path

import pandas as pd
import requests
from bs4 import BeautifulSoup

from backtests.us_lab.common import HERE, month_ends, read

CACHE = Path(".toss-research")
FED = "https://www.federalreserve.gov/monetarypolicy/"
CBOE = "https://cdn.cboe.com/api/global/us_indices/daily_prices/"
UST = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"


def cached(name, url):
    path = CACHE / name
    if not path.exists():
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        path.write_bytes(response.content)
        time.sleep(1.2)
    return path


def statement_date(title, url_date):
    # The Fed release at monetary20070618a.htm is dated June 28 in its text.
    date = "20070628" if url_date == "20070618" else url_date
    final_day = re.search(r"(\d+)\s+Meeting", title)
    if final_day is None or int(final_day[1]) != int(date[-2:]):
        raise ValueError(f"verify Fed statement date for {title}")
    return date


def meetings():
    dates = set()
    for year in range(2000, 2021):
        page = cached(f"fed{year}.htm", FED + f"fomchistorical{year}.htm")
        for a in BeautifulSoup(page.read_bytes(), "html.parser").select("a[href]"):
            if a.text.strip() != "Statement":
                continue
            title = a.find_previous(["h3", "h4", "h5"]).get_text()
            match = re.search(r"(20\d{6})", a["href"])
            if match and "Meeting" in title and "(" not in title:
                dates.add(statement_date(title, match[1]))
    page = cached("fed.htm", FED + "fomccalendars.htm")
    for a in BeautifulSoup(page.read_bytes(), "html.parser").select("a[href]"):
        match = re.search(r"pressreleases/monetary(202[1-6]\d{4})a.htm$", a["href"])
        if match and a.get_text(strip=True) == "HTML":
            dates.add(match[1])
    series = pd.Series(pd.to_datetime(sorted(dates), format="%Y%m%d"), name="date")
    if series.dt.year.value_counts().to_dict() != {
        y: 7 if y == 2020 else 8 for y in range(2000, 2027)
    }:
        raise ValueError("Fed archive changed. Verify statement dates manually.")
    return series


def states(series, index, kind):
    if series.index.has_duplicates or series.isna().any():
        raise ValueError("invalid context series")
    data = series.sort_index()
    observations = []
    for end in index[month_ends(index)]:
        if end == index[0]:
            continue
        current = data.loc[end.replace(day=1) : index[index.get_loc(end) - 1]]
        if not current.empty:
            observations.append(
                (kind, end.date(), current.index[-1].date(), int(current.iloc[-1]))
            )
    return pd.DataFrame(
        observations, columns=["indicator", "month_end", "observation", "flag"]
    )


def prepare():
    CACHE.mkdir(exist_ok=True)
    index = read("SPY", "1993-01-29").index
    curves = []
    for y in range(1993, 2027):
        path = cached(
            f"yield{y}.txt",
            UST
            + f"{y}/all?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv",
        )
        curves.append(
            pd.read_csv(
                path, index_col="Date", parse_dates=["Date"], date_format="%m/%d/%Y"
            )[["10 Yr", "3 Mo"]]
        )
    yields = pd.concat(curves).dropna()
    vix = {}
    for symbol in ["VIX", "VIX3M"]:
        path = cached(f"{symbol}.txt", CBOE + symbol + "_History.csv")
        vix[symbol] = pd.read_csv(
            path, index_col="DATE", parse_dates=["DATE"], date_format="%m/%d/%Y"
        ).CLOSE
    vol = pd.DataFrame(vix).dropna()
    context = pd.concat(
        [
            states(yields["10 Yr"] < yields["3 Mo"], index, "inverted"),
            states(vol.VIX > vol.VIX3M, index, "short_vol_high"),
        ]
    )
    for key, frame in [("fomc.csv", meetings()), ("context.csv", context)]:
        dest = CACHE / key
        frame.to_csv(dest, index=False)
        print(
            dest,
            len(frame),
            "matches frozen snapshot"
            if (HERE / key).exists() and dest.read_bytes() == (HERE / key).read_bytes()
            else "check vintage",
        )


if __name__ == "__main__":
    prepare()
