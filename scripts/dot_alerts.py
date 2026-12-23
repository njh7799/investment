"""Read the existing morning and paper-open results for a private Dot schedule."""

from __future__ import annotations

import json
import os
import socket
import time
from datetime import timedelta
from pathlib import Path
from threading import Thread

from scripts.paper_open import NY, now, session

STATE = Path.home() / "Library/Application Support/InvestmentPaper"


def daily(root: Path, attempts=97):
    """Wait for the original routine. Never start an update, push or Kakao send."""
    from scripts.send_daily_briefing import (
        SYMBOLS, VO_DETAIL_URL, build_briefing, format_briefing, load_prices,
    )
    from scripts.update_market_data import latest_settled_session

    current = now()
    target = latest_settled_session(current)
    if target.date() != current.astimezone(NY).date():
        print("DOT_SKIP")
        return 0
    day = target.date().isoformat()
    for attempt in range(attempts):
        if attempt:
            time.sleep(5)
        try:
            progress = json.loads((root / ".daily-routine-state.json").read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(progress, dict) or progress.get("market_date") != day:
            continue
        flags = ("data_ready", "pushed", "briefing_sent", "failure_notified")
        if any(not isinstance(progress.get(flag, False), bool) for flag in flags):
            continue
        stage_failed = progress.get("failed_stage")
        if stage_failed == "update":
            break
        failed = stage_failed == "push" or progress.get("failure_notified") is True
        pushed = progress.get("pushed") is True
        # A Kakao outage can also prevent the failure notice from being recorded.
        if not (pushed or failed) and attempt < attempts - 1:
            continue
        if progress.get("data_ready") is False:
            break
        try:
            frames = load_prices(root)
            if any(frames[symbol].index[-1] != target for symbol in SYMBOLS):
                break
            message = format_briefing(build_briefing(frames))
        except Exception:
            break
        print("DOT_MESSAGE", message, f"[VO 상세 보기]({VO_DETAIL_URL})", sep="\n")
        if not pushed:
            stage = "원격 동기화" if progress.get("data_ready") or progress.get("briefing_sent") else "기존 브리핑 발송"
            outcome = "실패" if failed else "미확인"
            print(f"⚠️ {stage} {outcome}")
        return 0
    print(f"DOT_MESSAGE\n📭 {day} 시장 갱신 또는 브리핑 결과 확인 실패")
    return 1


def _private_directory(state):
    info = state.stat()
    return info.st_uid == os.getuid() and not info.st_mode & 0o077


def _serve_open(state, day, message):
    path = state / f"{day}.sock"
    try:
        if not _private_directory(state):
            return
        if path.is_socket():
            path.unlink()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(str(path))
            try:
                path.chmod(0o600)
                server.listen(1)
                server.settimeout(15 * 60)
                conn, _ = server.accept()
                with conn:
                    conn.settimeout(5)
                    conn.sendall(json.dumps(message, ensure_ascii=False).encode())
            finally:
                path.unlink(missing_ok=True)
    except OSError:
        # Missing reader or unavailable socket must not affect the Kakao outcome.
        return


def share_open(state, day, message):
    """Release the session lock and clock loop while Dot waits for one result."""
    worker = Thread(target=_serve_open, args=(state, day, message), daemon=False)
    worker.start()
    return worker


def read_open(state=STATE, attempts=17 * 60):
    current = now()
    market = session(current.astimezone(NY).date())
    if not market or current < market.opening:
        print("DOT_SKIP")
        return 0
    day = market.opening.date().isoformat()
    # The simulator can wake up to 15 minutes late. Allow Kakao retries after that.
    deadline = market.opening + timedelta(minutes=17)
    collected = state / f"{day}.collected"
    path = state / f"{day}.sock"
    for attempt in range(attempts):
        if attempt:
            time.sleep(1)
        if collected.exists():
            print("DOT_SKIP")
            return 0
        if now() >= deadline:
            break
        try:
            if not path.is_socket():
                continue
            if not _private_directory(state):
                break
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(5)
                client.connect(str(path))
                with client.makefile("r", encoding="utf-8") as stream:
                    message = json.load(stream)
        except (ConnectionRefusedError, FileNotFoundError):
            continue
        except (OSError, ValueError):
            break
        if not isinstance(message, str) or not message:
            break
        print("DOT_MESSAGE", message, sep="\n", flush=True)
        try:
            collected.touch(mode=0o600)
        except OSError:
            # The one-shot socket is already consumed. Do not repeat the output.
            pass
        return 0
    print(f"DOT_MESSAGE\n⚠️ {day} 개장 모의 결과 수신 실패 · 실주문 없음")
    return 1
