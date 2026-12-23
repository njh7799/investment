"""One read-only opening simulation per US session. No broker order API."""

from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import subprocess
import time
from datetime import timedelta

from dotenv import dotenv_values, set_key
import requests

from scripts.dot_alerts import share_open
from scripts.paper_open import (
    NY, WINDOW, ReadOnlySession, Stop, TossApiClient, account, now, parse_quote,
    opening_quote, session, signal, simulate, verify_calendar,
)
from scripts.toss_api import TossApiError
from scripts.send_daily_briefing import KAKAO_ENABLED, KAKAO_MEMO_URL, VO_DETAIL_URL, refresh_access_token

STATE = Path.home() / "Library/Application Support/InvestmentPaper"


def kakao_token(root):
    env_path = root / ".env"
    env = dotenv_values(env_path)
    token, rotated = refresh_access_token(
        env["KAKAO_REST_API_KEY"], env.get("KAKAO_CLIENT_SECRET", ""), env["KAKAO_REFRESH_TOKEN"],
    )
    if rotated:
        set_key(str(env_path), "KAKAO_REFRESH_TOKEN", rotated, quote_mode="never")
    return token


def notify(root, message):
    if not KAKAO_ENABLED:
        raise Stop("카카오 발송 비활성화")
    for attempt in range(3):
        try:
            token = kakao_token(root)
            break
        except requests.RequestException:
            if attempt == 2:
                raise
            time.sleep(3)
    if len(message) > 200:
        raise Stop("알림 길이 초과")
    template = {
        "object_type": "text", "text": message,
        "link": {"web_url": VO_DETAIL_URL, "mobile_web_url": VO_DETAIL_URL},
        "button_title": "VO 상세 보기",
    }
    response = requests.post(
        KAKAO_MEMO_URL, headers={"Authorization": f"Bearer {token}"},
        data={"template_object": json.dumps(template, ensure_ascii=False)}, timeout=15,
    )
    response.raise_for_status()
    if response.json().get("result_code") != 0:
        raise Stop("카카오 전송 실패")


def connect(root, market):
    env = dotenv_values(root / ".env")
    client = TossApiClient(env["TOSS_CLIENT_ID"], env["TOSS_CLIENT_SECRET"], session=ReadOnlySession())
    accounts = client.get_accounts()
    if len(accounts) != 1 or accounts[0]["accountType"] != "BROKERAGE":
        raise Stop("단일 위탁계좌 확인 필요")
    seq = accounts[0]["accountSeq"]
    verify_calendar(client._account_get("/api/v1/market-calendar/US", seq), market)
    return client, seq


def wait_until(when):
    while (delay := (when - now()).total_seconds()) > 0:
        time.sleep(min(delay, 5))


def run(root, market, mark):
    mark("preflight")
    for attempt in range(3):
        try:
            client, seq = connect(root, market)
            change = signal(root, market, client)
            break
        except (requests.RequestException, TossApiError):
            if attempt == 2 or now() >= market.opening:
                raise
            time.sleep(5)
    mark("signal-ready")
    wait_until(market.opening - timedelta(seconds=18))
    mark("account")
    try:
        wallet = account(client, seq)
    except (requests.RequestException, TossApiError):
        client, seq = connect(root, market)
        wallet = account(client, seq)
    mark("ready")
    wait_until(market.opening)
    if now() >= market.opening + WINDOW:
        raise Stop("개장 1분 경과")
    mark("quoting")
    return simulate(
        market, change, wallet,
        lambda symbol, side, earliest: opening_quote(client, seq, market, symbol, side, earliest),
    )


def check(root):
    """Exercise live read access without sending any memo."""
    market = session(now().date())
    if not market:
        raise Stop("휴장일")
    client, seq = connect(root, market)
    change = signal(root, market, client)
    wallet = account(client, seq)

    def sample(symbol, side, earliest):
        for _ in range(90):
            book = client._account_get("/api/v1/orderbook", seq, params={"symbol": symbol})
            quote = parse_quote(book, side, now() - timedelta(seconds=10), now())
            if quote:
                return quote
            time.sleep(1)
        raise Stop("점검 호가 없음")

    result = simulate(market, change, wallet, sample)
    if len(result.message(market)) > 200:
        raise Stop("알림 길이 초과")
    if not KAKAO_ENABLED:
        print("checked", market.opening.isoformat(), result.note, len(result.fills))
        return
    token = kakao_token(root)
    auth = requests.get("https://kapi.kakao.com/v1/user/access_token_info",
                        headers={"Authorization": f"Bearer {token}"}, timeout=10)
    auth.raise_for_status()
    if auth.json()["expires_in"] <= 0:
        raise Stop("카카오 인증 만료")
    print("checked", market.opening.isoformat(), result.note, len(result.fills), "Kakao OK")


def serve(root, state=STATE):
    """Recheck the wall clock after sleep. launchd need not interpret local hours."""
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    heartbeat = state / "clock.status"
    checked_day = None
    completed_day = None
    previous_minute = None
    while True:
        current = now()
        day = current.astimezone(NY).date()
        if checked_day != day:
            market = session(day)
            checked_day = day
        start = market.opening - timedelta(minutes=10) if market else None
        minute = current.replace(second=0, microsecond=0)
        if previous_minute != minute:
            due = start.isoformat() if start else "closed"
            tmp = heartbeat.with_suffix(".tmp")
            tmp.write_text(f"{current.isoformat(timespec='seconds')} NY={day} start={due}\n")
            tmp.replace(heartbeat)
            previous_minute = minute
        if (market and completed_day != day
                and start <= current < market.opening + timedelta(minutes=15)):
            main(root, state)
            completed_day = day
        time.sleep(10)


def main(root, state=STATE):
    current = now()
    market = session(current.astimezone(NY).date())
    if not market or not market.opening - timedelta(minutes=12) <= current < market.opening + timedelta(minutes=15):
        return
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    day = market.opening.date().isoformat()
    status = state / f"{day}.status"

    stage = "start"

    def mark(next_stage):
        nonlocal stage
        stage = next_stage
        tmp = status.with_suffix(".tmp")
        tmp.write_text(f"{now().isoformat(timespec='seconds')} {stage}\n")
        tmp.replace(status)

    with (state / "session.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        if status.exists() and status.read_text().split()[-1] in {
            "sent", "stopped-sent", "sending", "delivery-unknown", "dot-ready", "stopped-dot-ready",
        }:
            return
        guard = subprocess.Popen(["/usr/bin/caffeinate", "-is", "-w", str(os.getpid())])
        try:
            stopped = False
            reason_file = state / f"{day}.reason"
            reason_file.unlink(missing_ok=True)
            try:
                if current >= market.opening + WINDOW:
                    raise Stop("개장 1분 경과")
                result = run(root, market, mark)
                message = result.message(market)
            except Exception as error:
                stopped = True
                reason = str(error) if isinstance(error, Stop) else "계좌·시세·연결 확인 필요"
                # Only Stop carries a fixed public reason. Never log API payloads or tracebacks.
                reason_file.write_text(f"{now().isoformat(timespec='seconds')} {stage} {reason}\n")
                message = f"⚠️ {day} 개장 모의 중단 · 실주문 없음\n{reason}"
            try:
                if not KAKAO_ENABLED:
                    mark("stopped-dot-ready" if stopped else "dot-ready")
                    return
                mark("sending")
                notify(root, message)
            except Exception:
                mark("delivery-unknown")
                raise SystemExit(1) from None
            else:
                mark("stopped-sent" if stopped else "sent")
            finally:
                if (state / "dot-open").is_file():
                    try:
                        share_open(state, day, message)
                    except (OSError, RuntimeError):
                        # Reader unavailable. Keep the original Kakao outcome intact.
                        pass
        finally:
            guard.terminate()
            guard.wait(timeout=5)
