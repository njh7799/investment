"""Read-only simulation of the next US open. Never submit or persist account data."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D, InvalidOperation, ROUND_DOWN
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
    entry_day: date | None = field(default=None, compare=False)
    cash_reference: D | None = field(default=None, compare=False)


def _targets(data):
    _, allocation, _, _ = build_active_vo_allocation(data)
    weights = allocation.loc[:, list(SYMBOLS)]
    before, after = (tuple(D(str(v)) for v in row) for row in weights.tail(2).to_numpy())
    entry_day = None
    if before == after and sum(w > 0 for w in after) == 1:
        # Use the first actual trading session after the most recent signal.
        changes = weights.ne(weights.shift()).any(axis=1)
        last = weights.index.get_loc(changes[changes].index[-1])
        entry_day = weights.index[last + 1].date()
    return Signal(before, after, entry_day)


def _history(client, symbol, count, earliest):
    page = client.get_candles(symbol, count=count)
    seen = set()
    while True:
        stamps = []
        for row in page["candles"]:
            stamp = datetime.fromisoformat(row["timestamp"])
            if stamp.tzinfo is None:
                raise ValueError
            day = stamp.astimezone(NY).date()
            stamps.append(day)
            yield day, row
        cursor = page.get("nextBefore")
        if not stamps or min(stamps) <= earliest or not cursor:
            return
        if cursor in seen:
            raise ValueError
        seen.add(cursor)
        page = client.get_candles(symbol, count=count, before=cursor)


def _settled_bars(client, recent, symbol="TQQQ", count=40):
    """Require a complete, unambiguous set of settled USD bars. Ignore today's candle."""
    rows = {}
    required = set(recent.date)
    try:
        for day, row in _history(client, symbol, count, min(required)):
            if day not in required:
                continue
            if day in rows or row["currency"] != "USD":
                raise ValueError
            values = tuple(D(str(row[key + "Price"])) for key in ("open", "high", "low", "close"))
            if not all(v.is_finite() and v > 0 for v in values):
                raise ValueError
            opening, high, low, close = values
            if not (low <= opening <= high and low <= close <= high):
                raise ValueError
            rows[day] = values
    except (InvalidOperation, KeyError, TypeError, ValueError, OverflowError) as error:
        raise Stop("토스 일봉 형식 또는 가격 오류") from error
    if rows.keys() != required:
        raise Stop("토스 확정 일봉 누락")
    return rows


def signal(root: Path, market: Session, client):
    data = load_market_data(root)
    end = pd.Timestamp(market.previous)
    recent = xcals.get_calendar("XNAS").sessions_in_range(end - pd.Timedelta(days=60), end)[-32:]
    for frame in (data.tqqq, data.qqq, data.ixic):
        if not frame.index[-32:].equals(recent) or frame.iloc[-32:].isna().any().any():
            raise Stop("직전 거래일 시세 누락")
    bars = _settled_bars(client, recent)
    decision = _targets(data)
    if any(abs(bars[d.date()][3] - D(str(close))) > D("0.00000001")
           for d, close in data.tqqq.Close.tail(32).items()):
        # Never alter the morning snapshot or feed a partial session into the strategy.
        confirmed = _settled_bars(client, recent)
        revised = data.tqqq.copy()
        revised.loc[recent, ["Open", "High", "Low", "Close"]] = [
            [float(value) for value in confirmed[d]] for d in recent.date
        ]
        data = replace(data, tqqq=revised)
        updated = _targets(data)
        if updated != decision:
            raise Stop("TQQQ 종가 재조회 후 매매 신호 변경")
        decision = updated

    if decision.entry_day is not None:
        # Freeze the cash/remainder distinction so falling prices do not turn change
        # left over from a whole-share buy into a new signal the following night.
        day = decision.entry_day
        if decision.after[1]:
            reference = D(str(data.tqqq.at[pd.Timestamp(day), "Open"]))
        else:
            index = pd.DatetimeIndex([day])
            reference = _settled_bars(client, index, "SGOV", 200)[day][0]
        return replace(decision, cash_reference=reference)
    return decision


@dataclass(frozen=True)
class Account:
    shares: dict[str, D]
    sellable: dict[str, int]
    usd: D
    fee: D


def account(client, seq):
    shares = dict.fromkeys(SYMBOLS, ZERO)
    for item in client.get_holdings(seq)["items"]:
        symbol = item["symbol"]
        if symbol in shares and item["currency"] == "USD":
            shares[symbol] += D(item["quantity"])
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


def _fee(gross, rate):
    return (gross * rate).quantize(CENTS, rounding=ROUND_DOWN) if gross > 10 else ZERO


def fill(symbol, side, requested, limit, quote, rate):
    qty = min(requested, limit, quote.size)
    gross = quote.price * qty
    return Fill(symbol, side, requested, qty, quote, _fee(gross, rate))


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


def _buy_quantity(budget, ask, rate):
    """Whole shares affordable before the depth cap, including cent-truncated fees."""
    ceiling = int(budget / ask.price)
    qty = int(budget / (ask.price * (1 + rate)))
    # Small trades have no fee. For larger trades verify the exact truncated fee.
    qty = max(qty, min(ceiling, int(D(10) / ask.price)))
    while qty < ceiling:
        gross = (qty + 1) * ask.price
        if gross + _fee(gross, rate) > budget:
            break
        qty += 1
    return qty


def _missed_leg(targets, wallet, bids, change):
    """Classify positions, not percentage drift. Treat sub-share USD as rounding cash."""
    for symbol, weight in targets.items():
        if weight and not wallet.shares[symbol]:
            return True
        if not weight and wallet.shares[symbol] >= 1:
            return True
    active = [s for s in SYMBOLS if targets[s]]
    if not active:
        return False
    if len(active) == 2:
        # Both sleeves already exist. Never trade their price drift on a hold day.
        # On a new signal only consider cash beyond both whole-share remainders.
        return change.before != change.after and wallet.usd >= sum(
            bids[s].price + _fee(bids[s].price, wallet.fee) for s in active
        )
    price = change.cash_reference or bids[active[0]].price
    cash_position = wallet.usd >= price + _fee(price, wallet.fee)
    return cash_position != (sum(targets.values()) < 1)


def simulate(market, change, wallet, get_quote):
    """Reconcile a new or missed signal with actual positions, never with yesterday's fills."""
    targets = dict(zip(SYMBOLS, change.after))
    if (wallet.usd < 0 or any(q < 0 for q in wallet.shares.values())
            or any(w < 0 for w in targets.values()) or sum(targets.values()) > 1):
        raise Stop("보유 수량·현금 또는 목표 비중 확인 필요")
    missed = change.before == change.after

    # Mark held assets at executable bids. Obtain all marks before simulating any sale.
    bids = {}
    values = dict.fromkeys(SYMBOLS, ZERO)
    for symbol in SYMBOLS:
        if wallet.shares[symbol]:
            bid = get_quote(symbol, "bids", market.opening)
            if not bid:
                return Result((), wallet.usd, "평가 호가 미확인 · 매매 생략")
            bids[symbol] = bid
            values[symbol] = wallet.shares[symbol] * bid.price
    earliest = max((bid.at for bid in bids.values()), default=market.opening)
    if any((earliest - bid.at).total_seconds() > 10 for bid in bids.values()):
        return Result((), wallet.usd, "평가 호가 시차 초과 · 매매 생략")

    if not _missed_leg(targets, wallet, bids, change):
        return Result((), wallet.usd, "목표 구성 일치 · 비중 변동은 조정 안 함")

    total = wallet.usd + sum(values.values())
    gaps = {s: total * targets[s] - values[s] for s in SYMBOLS}
    reserve = total * (1 - sum(targets.values()))
    remaining = wallet.usd
    fills = []
    for symbol, bid in bids.items():
        requested = int(max(ZERO, -gaps[symbol]) / bid.price)
        if not requested:
            continue
        limit = min(int(wallet.shares[symbol]), wallet.sellable[symbol])
        if limit <= 0:
            return Result(tuple(fills), remaining, "매도 가능 수량 부족 · 후속 매수 생략")
        # A decision using another asset's later mark cannot fill at the earlier price.
        if len(bids) > 1:
            bid = get_quote(symbol, "bids", earliest)
            if not bid or bid.at < earliest:
                return Result(tuple(fills), remaining, "매도 호가 미확인 · 후속 매수 생략")
        earliest = bid.at
        sale = fill(symbol, "매도", requested, limit, bid, wallet.fee)
        remaining += sale.gross - sale.fee
        fills.append(sale)

    # Each buy is limited by its own shortage and the cash left after actual simulated sales.
    needs = {s: gap for s, gap in gaps.items() if gap > 0}
    shortage = sum(needs.values())
    pool = min(shortage, max(ZERO, remaining - reserve))
    for symbol, gap in needs.items():
        budget = min(remaining - reserve, pool * gap / shortage)
        if budget <= 0:
            continue
        ask = get_quote(symbol, "asks", earliest)
        if not ask or ask.at < earliest:
            return Result(tuple(fills), remaining, "매수 호가 미확인 · 매수 생략")
        qty = _buy_quantity(budget, ask, wallet.fee)
        if not qty:
            continue
        purchase = fill(symbol, "매수", qty, qty, ask, wallet.fee)
        remaining -= purchase.gross + purchase.fee
        fills.append(purchase)

    if not fills:
        note = "목표 일치" if not any(gaps.values()) else "정수 1주 조정 불가"
        return Result((), remaining, note + " · 매매 없음")
    partial = any(f.quantity < f.requested for f in fills)
    prefix = "미실행 보완" if missed else "신호 변경"
    return Result(tuple(fills), remaining, prefix + " · " + ("부분체결" if partial else "모의 체결"))
