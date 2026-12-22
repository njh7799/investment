"""Read-only simulation of the next US open. Never submit or persist account data."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal as D, ROUND_DOWN
from pathlib import Path
import time
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd
import requests

from backtests import build_active_vo_allocation, load_market_data
from scripts.toss_api import BASE_URL, TossApiClient, TossApiError

KST = ZoneInfo("Asia/Seoul")
NY = ZoneInfo("America/New_York")
SYMBOLS = ("SGOV", "TQQQ")
CENTS = D("0.01")
ZERO = D(0)
WINDOW = timedelta(seconds=60)


class Stop(Exception):
    """Only fixed, non-sensitive reasons may appear in a user notification."""


class ReadOnlySession(requests.Session):
    """Deny even accidental order creation, modification, cancellation or redirects."""

    PATHS = {
        "/api/v1/" + name for name in (
            "accounts", "holdings", "buying-power", "sellable-quantity", "commissions",
            "market-calendar/US", "orderbook", "orders", "conditional-orders", "candles",
        )
    }

    def send(self, request, **kwargs):
        path = request.path_url.split("?")[0]
        if not (request.url == BASE_URL + request.path_url and (
            (request.method == "GET" and path in self.PATHS)
            or (request.method == "POST" and path == "/oauth2/token")
        )):
            raise Stop("허용되지 않은 API 차단")
        kwargs["allow_redirects"] = False
        kwargs["timeout"] = 5
        response = super().send(request, **kwargs)
        if 300 <= response.status_code < 400:
            raise Stop("API 주소 변경")
        return response


@dataclass(frozen=True)
class Session:
    opening: datetime
    previous: str


def session(day):
    cal = xcals.get_calendar("XNAS")
    if not cal.is_session(day):
        return None
    return Session(
        cal.session_open(day).tz_convert(KST).to_pydatetime(),
        str(cal.previous_session(day).date()),
    )


def now():
    return datetime.now(KST)


def verify_calendar(calendar, market):
    today = calendar["today"]
    regular = today.get("regularMarket")
    if (not regular or today["date"] != market.opening.date().isoformat()
            or datetime.fromisoformat(regular["startTime"]) != market.opening
            or calendar["previousBusinessDay"]["date"] != market.previous):
        raise Stop("거래일 또는 개장 시각 불일치")


@dataclass(frozen=True)
class Signal:
    before: tuple[D, D]
    after: tuple[D, D]


def signal(root: Path, market: Session, client):
    data = load_market_data(root)
    end = pd.Timestamp(market.previous)
    recent = xcals.get_calendar("XNAS").sessions_in_range(end - pd.Timedelta(days=60), end)[-32:]
    for frame in (data.tqqq, data.qqq, data.ixic):
        if not frame.index[-32:].equals(recent) or frame.iloc[-32:].isna().any().any():
            raise Stop("직전 거래일 시세 누락")
    candles = client.get_candles("TQQQ", count=40)["candles"]
    closes = {
        datetime.fromisoformat(row["timestamp"]).astimezone(NY).date(): D(row["closePrice"])
        for row in candles if row["currency"] == "USD"
    }
    for date, close in data.tqqq.Close.tail(32).items():
        if abs(closes.get(date.date(), ZERO) - D(str(close))) > D("0.00000001"):
            raise Stop("토스와 TQQQ 종가 불일치")
    _, allocation, _, _ = build_active_vo_allocation(data)
    return Signal(*(tuple(D(str(row[s])) for s in SYMBOLS)
                    for _, row in allocation.tail(2).iterrows()))


@dataclass(frozen=True)
class Account:
    shares: dict[str, int]
    sellable: dict[str, int]
    usd: D
    fee: D


def account(client, seq):
    shares = dict.fromkeys(SYMBOLS, 0)
    for item in client.get_holdings(seq)["items"]:
        symbol = item["symbol"]
        if symbol in shares and item["currency"] == "USD":
            shares[symbol] += int(D(item["quantity"]))
    sellable = {}
    for symbol in SYMBOLS:
        for path, field in (("orders", "orders"), ("conditional-orders", "conditionalOrders")):
            result = client._account_get("/api/v1/" + path, seq, params={"status": "OPEN", "symbol": symbol})
            if result[field] or result.get("hasNext"):
                raise Stop("기존 미체결 또는 조건주문 확인 필요")
        sellable[symbol] = 0
        if shares[symbol]:
            result = client._account_get("/api/v1/sellable-quantity", seq, params={"symbol": symbol})
            sellable[symbol] = int(D(result["sellableQuantity"]))
    fees = client._account_get("/api/v1/commissions", seq)
    rate, = [D(row["commissionRate"]) for row in fees if row["marketCountry"] == "US"]
    if not ZERO <= rate < 1:
        raise Stop("수수료 확인 필요")
    return Account(shares, sellable, D(client.get_buying_power(seq, "USD")["cashBuyingPower"]), rate)


@dataclass(frozen=True)
class Quote:
    at: datetime
    price: D
    size: int


def parse_quote(book, side, earliest, received):
    if book.get("currency") != "USD" or not book.get("timestamp") or not book.get(side):
        return None
    at = datetime.fromisoformat(book["timestamp"])
    if at.tzinfo is None or at < earliest or not -2 <= (received - at).total_seconds() <= 10:
        return None
    level = book[side][0]
    price, size = D(level["price"]), int(D(level["volume"]))
    return Quote(at, price, size) if price > 0 and size > 0 else None


def opening_quote(client, seq, market, symbol, side, earliest):
    deadline = market.opening + WINDOW
    refreshed = False
    while market.opening <= now() < deadline:
        try:
            book = client._account_get("/api/v1/orderbook", seq, params={"symbol": symbol})
            received = now()
            quote = parse_quote(book, side, earliest, received)
            if quote and received < deadline:
                return quote
        except TossApiError as error:
            if str(error).startswith("HTTP 401") and not refreshed:
                refreshed = True
                client.issue_access_token()
            elif not str(error).startswith(("HTTP 5", "HTTP 429")):
                return None
        except requests.RequestException:
            pass
        time.sleep(0.5)
    return None


def money(value):
    return f"{value.quantize(CENTS, rounding=ROUND_DOWN):,.2f}"


@dataclass(frozen=True)
class Fill:
    symbol: str
    side: str
    requested: int
    quantity: int
    quote: Quote
    fee: D

    @property
    def gross(self):
        return self.quantity * self.quote.price

    def line(self):
        qty = str(self.quantity) if self.quantity == self.requested else f"{self.quantity}/{self.requested}"
        return f"{self.quote.at.astimezone(KST):%H:%M:%S} {self.symbol} {self.side} {qty}주 × ${money(self.quote.price)}"


def fill(symbol, side, requested, limit, quote, rate):
    qty = min(requested, limit, quote.size)
    gross = quote.price * qty
    fee = (gross * rate).quantize(CENTS, rounding=ROUND_DOWN) if gross > 10 else ZERO
    return Fill(symbol, side, requested, qty, quote, fee)


@dataclass(frozen=True)
class Result:
    fills: tuple[Fill, ...]
    balance: D
    note: str

    def message(self, market):
        lines = [f"📋 {market.opening:%m/%d} 개장 모의 · 실주문 없음", self.note]
        lines.extend(f.line() for f in self.fills)
        if self.fills:
            proceeds = sum(f.gross - f.fee for f in self.fills if f.side == "매도")
            if proceeds:
                lines.append(f"매도 순액 ${money(proceeds)}")
            fees = sum(f.fee for f in self.fills)
            lines.append(f"수수료 ${money(fees)} · 잔액 ${money(self.balance)}")
        message = "\n".join(lines)
        if len(message) > 200:
            message = "\n".join(line for line in lines if not line.startswith("매도 순액"))
        return message


def simulate(market, change, wallet, get_quote):
    """Each run starts from the real account. Only simulated net proceeds fund a swap."""
    if change.before == change.after:
        return Result((), ZERO, "목표 유지 · 매매 없음")
    sells, buys = [], []
    for symbol, old, new in zip(SYMBOLS, change.before, change.after):
        if new < old:
            sells.append((symbol, int(wallet.shares[symbol] * (old - new) / old)))
        elif new > old:
            buys.append((symbol, new - old))
    available = ZERO
    fills = []
    earliest = market.opening
    for symbol, requested in sells:
        if not requested or not wallet.sellable[symbol]:
            return Result(tuple(fills), available, "매도 가능 수량 부족 · 후속 매수 생략")
        bid = get_quote(symbol, "bids", earliest)
        if not bid:
            return Result(tuple(fills), available, "매도 호가 미확인 · 후속 매수 생략")
        sale = fill(symbol, "매도", requested, wallet.sellable[symbol], bid, wallet.fee)
        fills.append(sale)
        available += sale.gross - sale.fee
        earliest = max(earliest, bid.at)
    # A pure switch cannot spend a cent of the pre-existing USD balance.
    cash_before = 1 - sum(change.before)
    cash_draw = max(ZERO, sum(change.after) - sum(change.before))
    cash_used = max(ZERO, wallet.usd) * cash_draw / cash_before if cash_draw else ZERO
    funding = available + cash_used
    base = sum(delta for _, delta in buys)
    if buys and (funding <= 0 or base <= 0):
        return Result(tuple(fills), available, "매수 재원 없음")
    remaining = funding
    # If only part of a sale is being rotated, reserve the new cash sleeve.
    buy_pool = funding
    if sum(change.after) < sum(change.before):
        buy_pool = available * base / (base + sum(change.before) - sum(change.after))
    for symbol, delta in buys:
        ask = get_quote(symbol, "asks", earliest)
        if not ask:
            return Result(tuple(fills), remaining, "매수 호가 미확인 · 매수 생략")
        budget = min(remaining, buy_pool * delta / base)
        qty = int(budget / (ask.price * (1 + wallet.fee)))
        extra = fill(symbol, "매수", qty + 1, qty + 1, ask, wallet.fee)
        if extra.quantity == qty + 1 and extra.gross + extra.fee <= budget:
            qty += 1
        if not qty:
            return Result(tuple(fills), remaining, "정수 1주 매수 재원 부족")
        purchase = fill(symbol, "매수", qty, qty, ask, wallet.fee)
        remaining -= purchase.gross + purchase.fee
        fills.append(purchase)
    partial = any(f.quantity < f.requested for f in fills)
    return Result(tuple(fills), remaining, "1호가 기준 · " + ("부분체결" if partial else "모의 체결"))
