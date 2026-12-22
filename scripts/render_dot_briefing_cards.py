#!/usr/bin/env python3
"""Render two private Dot briefing cards from the existing dot-daily stdout.

Usage (do not rerun dot-daily just to render):
    python -B scripts/render_dot_briefing_cards.py < captured_stdout
One DOT_MESSAGE -> {"files": [market_png, risk_png], "vo_link": url}.
DOT_SKIP -> {"skip": true}. Invalid input -> nonzero exit, no JSON or cards.
Any accompanying delivery failure is displayed on both cards.
The caller uploads the images and removes them. No network, portfolio/account
access, order execution, or modification of the daily job.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BG, WHITE, TEXT, MUTED = "#f5f6f8", "#ffffff", "#191f28", "#6b7684"
DOWN, UP, GREEN, LINE = "#3182f6", "#f04452", "#00a67e", "#e5e8eb"
SYMBOLS = ("IXIC", "QQQ", "TQQQ", "SPY")
ASSETS = ("TQQQ", "SGOV", "현금")
PERCENT = r"[+-]?\d+(?:\.\d+)?%"
APPLE_FONT = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
FONT = os.environ.get("BRIEFING_FONT_PATH", APPLE_FONT)


def required(pattern: str, text: str, label: str) -> re.Match:
    matches = list(re.finditer(pattern, text, flags=re.MULTILINE))
    if len(matches) != 1:
        raise ValueError(f"Could not parse {label}")
    return matches[0]


def weights(text: str) -> dict[str, str]:
    match = re.fullmatch(r"TQQQ (\d{1,3})% · SGOV (\d{1,3})% · 현금 (\d{1,3})%", text)
    if not match or sum(map(int, match.groups())) != 100:
        raise ValueError("Invalid allocation")
    return {asset: value + "%" for asset, value in zip(ASSETS, match.groups())}


def check_actions(previous, allocation, action):
    # Only verify the displayed deltas. Never infer a trade from market prices.
    deltas = {}
    for asset in ("TQQQ", "SGOV"):
        delta = int(allocation[asset][:-1]) - int(previous[asset][:-1])
        if delta:
            deltas[asset] = delta
    for part in action.split(" · "):
        match = re.fullmatch(r"(TQQQ|SGOV) (\d{1,3})% (매수|매도)", part)
        if not match or deltas.pop(match[1], None) != int(match[2]) * (
            1 if match[3] == "매수" else -1
        ):
            raise ValueError("Inconsistent trade direction or size")
    if deltas:
        raise ValueError("Missing trade")


def parse(stdout: str) -> dict:
    lines = stdout.strip().splitlines()
    if lines == ["DOT_SKIP"]:
        return {"skip": True}
    if (
        not lines
        or lines[0] != "DOT_MESSAGE"
        or lines.count("DOT_MESSAGE") != 1
        or "DOT_SKIP" in lines
    ):
        raise ValueError("Expected exactly one DOT_MESSAGE or DOT_SKIP")
    body = "\n".join(lines[1:])
    date = required(r"(\d{4}\.\d{2}\.\d{2}) 미국 시장 마감$", body, "date")[1]
    datetime.strptime(date, "%Y.%m.%d")
    market = {}
    for symbol in SYMBOLS:
        price = r"(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2}"
        price = price + "pt" if symbol == "IXIC" else r"\$" + price
        match = required(rf"^• {symbol}: ({price}) \((?:🔴 |🔵 |⚪️? )?({PERCENT})\)$", body, symbol)
        market[symbol] = (match[1], match[2])
    vol = required(r"VO 변동성: (\d+(?:\.\d+)?%) \(([▲▼―]\d+(?:\.\d+)?%p)\)$", body, "volatility")
    allocation = weights(required(r"최종 권장 비중: (.+)$", body, "allocation")[1])
    action = None
    old = allocation.copy()
    if "다음 거래일 시가:" in body or "직전 비중:" in body:
        old = weights(required(r"직전 비중: (.+)$", body, "previous allocation")[1])
        action = required(r"^다음 거래일 시가: (.+)$", body, "trade")[1]
        if "오늘은 매매할 필요가 없습니다." in body or "직전 비중과 동일" in body:
            raise ValueError("Conflicting rebalance status")
        check_actions(old, allocation, action)
    elif "오늘은 매매할 필요가 없습니다." not in body or "매매가 필요합니다." in body:
        raise ValueError("Missing or conflicting rebalance status")
    stress = None
    if any(
        label in body
        for label in (
            "스트레스 · 전체",
            "현재 고점 대비",
            "고점 미회복",
            "같은 구간 TQQQ",
            "전체 최악",
        )
    ):
        stress = {
            "drawdown": required(r"현재 고점 대비 (" + PERCENT + ")", body, "drawdown")[1],
            "duration": required(
                r"고점 미회복 ([\d,]+일) \(([^)\n]+)\)", body, "duration"
            ).groups(),
            "tqqq": required(
                r"같은 구간 TQQQ 현재 (" + PERCENT + r") · 최대 (" + PERCENT + r")",
                body,
                "TQQQ stress",
            ).groups(),
            "history": required(
                r"전체 최악 (" + PERCENT + r") · 최장 ([\d,]+일)", body, "historic stress"
            ).groups(),
        }
    movement = None
    if "극단도" in body or "하락 속도" in body:
        movement = required(
            r"(\d+거래일) (" + PERCENT + r") · 극단도 (\d+(?:\.\d+)?)$", body, "movement"
        )
    link = required(r"^\[VO 상세 보기\]\((https://[^()\s]+)\)$", body, "VO link")[1]
    warning = None
    if lines[-1] != f"[VO 상세 보기]({link})":
        if lines[-2] != f"[VO 상세 보기]({link})" or lines[-1] not in (
            "⚠️ 원격 동기화 실패",
            "⚠️ 기존 브리핑 발송 실패",
            "⚠️ 원격 동기화 미확인",
            "⚠️ 기존 브리핑 발송 미확인",
        ):
            raise ValueError("Unexpected trailing message")
        warning = lines[-1].removeprefix("⚠️ ")
    core = re.search(r"^• 기본 VO (.+)$", body, re.MULTILINE)
    return {
        "skip": False,
        "date": date,
        "market": market,
        "volatility": vol[1],
        "volatility_change": vol[2],
        "allocation": allocation,
        "previous": old,
        "addon": required(r"활성 addon: (.+)$", body, "addon")[1],
        "wait": required(r"SGOV 대기: (.+)$", body, "SGOV wait")[1],
        "core": core[1] if core else None,
        "action": action,
        "warning": warning,
        "stress": stress,
        "movement": movement.groups() if movement else None,
        "link": link,
    }


def sign_color(value: str) -> str:
    n = float(value.rstrip("%"))
    return DOWN if n < 0 else UP if n > 0 else MUTED


def txt(d, x, y, value, size=24, color=TEXT, anchor="lt", width=None):
    index = 4 if FONT == APPLE_FONT and size >= 25 else 0
    font = ImageFont.truetype(FONT, size, index=index)
    if width:
        while d.textlength(value, font=font) > width and size > 14:
            size -= 1
            font = ImageFont.truetype(FONT, size, index=index)
        if d.textlength(value, font=font) > width:
            raise ValueError("Text too wide for card")
    d.text((x, y), value, font=font, fill=color, anchor=anchor)


def panel(d, box, fill="#f8fafc", outline=LINE):
    d.rounded_rectangle(box, radius=18, fill=fill, outline=outline, width=1)


def base(data, title, page):
    im = Image.new("RGB", (800, 800), BG)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((20, 20, 780, 780), radius=28, fill=WHITE, outline=LINE)
    txt(d, 48, 45, data["date"] + " 미국 시장 마감", 22, MUTED)
    txt(d, 48, 78, title, 34)
    if data["warning"]:
        txt(d, 660, 52, data["warning"], 21, "#b42318", "rt", width=300)
    panel(d, (681, 45, 752, 83), "#eef2f7")
    txt(d, 716, 64, page, 20, MUTED, "mm")
    return im, d


def market_card(data):
    im, d = base(data, "시장 및 매매 판단", "1 / 2")
    panel(d, (48, 130, 752, 310))
    for i, sym in enumerate(SYMBOLS):
        price, pct = data["market"][sym]
        x = 68 + i % 2 * 348
        y = 146 + i // 2 * 84
        txt(d, x, y, sym, 22, MUTED)
        txt(d, x, y + 29, price, 29, sign_color(pct), width=205)
        txt(d, x + 310, y + 32, pct, 24, sign_color(pct), "rt", width=100)
    d.line((66, 221, 734, 221), fill=LINE)
    d.line((400, 145, 400, 295), fill=LINE)
    panel(d, (48, 324, 752, 432))
    txt(d, 68, 343, "VO 변동성", 24, MUTED)
    txt(d, 68, 374, data["volatility"], 40, width=175)
    change = data["volatility_change"]
    chcol = DOWN if change.startswith("▼") else UP if change.startswith("▲") else MUTED
    txt(d, 250, 383, change[0] + " " + change[1:], 26, chcol, width=300)
    value = float(data["volatility"].rstrip("%"))
    cx, cy, r = 647, 397, 52
    for a, b, c in ((180, 270, "#6aa9f4"), (270, 315, "#f5b544"), (315, 360, "#ef5b67")):
        d.arc((cx - r, cy - r, cx + r, cy + r), a, b, fill=c, width=12)
    angle = math.radians(180 + min(120, max(0, value)) / 120 * 180)
    d.line(
        (cx, cy, cx + (r - 13) * math.cos(angle), cy + (r - 13) * math.sin(angle)),
        fill=TEXT,
        width=4,
    )
    d.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), fill=TEXT)
    label, color = (
        ("저변동", DOWN)
        if value <= 60
        else ("중변동", "#ad6800")
        if value <= 90
        else ("고변동", "#c62828")
    )
    txt(d, cx, 423, label, 17, color, "mb")
    panel(d, (48, 444, 752, 618))
    txt(d, 68, 460, "최종 권장 비중", 25)
    for j, asset in enumerate(ASSETS):
        y = 497 + j * 35
        current, previous = data["allocation"][asset], data["previous"][asset]
        txt(d, 70, y, asset, 23, MUTED)
        display = current if current == previous else previous + " → " + current
        txt(d, 388, y, display, 24, TEXT, "rt", width=235)
        d.rounded_rectangle((420, y + 5, 727, y + 21), radius=8, fill=LINE)
        n = min(100, max(0, float(current.rstrip("%"))))
        if n:
            bar_end = 420 + 307 * n / 100
            d.rounded_rectangle(
                (420, y + 5, bar_end, y + 21),
                radius=min(8, bar_end - 420),
                fill=(UP if asset == "TQQQ" else GREEN if asset == "SGOV" else MUTED),
            )
    txt(d, 70, 597, data["addon"], 17, MUTED, width=655)
    action = data["action"]
    panel(
        d,
        (48, 630, 752, 751),
        "#edf5ff" if action else "#eef8f4",
        "#d9e8ff" if action else "#c9e8da",
    )
    txt(d, 68, 642, "리밸런싱 필요 · 다음 거래일 시가" if action else "직전 비중과 동일", 24)
    d.rounded_rectangle((68, 681, 732, 735), radius=14, fill=DOWN if action else GREEN)
    txt(d, 400, 708, action or "오늘은 매매할 필요가 없습니다.", 29, WHITE, "mm", width=630)
    return im


def risk_card(data):
    im, d = base(data, "리스크 및 대기 현황", "2 / 2")
    p = data["stress"]
    panel(d, (48, 130, 752, 315), "#fff5e8", "#f7d19b")
    txt(d, 68, 147, "VO + 5/20 addon 스트레스 · 전체", 24)
    txt(d, 732, 150, "1999.03.10부터 합성 포함", 18, MUTED, "rt", width=255)
    if p:
        txt(d, 68, 186, "현재 고점 대비", 20, MUTED)
        txt(d, 68, 219, p["drawdown"], 42, sign_color(p["drawdown"]))
        d.line((400, 188, 400, 282), fill="#e6cfb1")
        txt(d, 425, 186, "고점 미회복", 20, MUTED)
        duration, rank = p["duration"]
        txt(d, 425, 219, duration, 42, width=170)
        txt(d, 732, 230, rank.replace("/", " / "), 24, TEXT, "rt", width=138)
        txt(d, 68, 285, "순위 기준: 30일 이상 미회복 사건", 18, MUTED)
    else:
        txt(d, 68, 219, "스트레스 정보 없음", 28, MUTED)
    panel(d, (48, 329, 752, 465))
    txt(d, 68, 346, "동일 스트레스 구간 TQQQ", 24)
    panel(d, (48, 477, 752, 554))
    if p:
        for x, label, n in ((68, "현재 낙폭", p["tqqq"][0]), (425, "최대 낙폭", p["tqqq"][1])):
            txt(d, x, 386, label, 20, MUTED)
            txt(d, x, 415, n, 30, sign_color(n))
        txt(d, 68, 492, "VO 전체 최악", 20, MUTED)
        txt(d, 68, 515, p["history"][0], 27, sign_color(p["history"][0]))
        txt(d, 425, 492, "전체 최장 미회복", 20, MUTED)
        txt(d, 425, 515, p["history"][1], 27)
    else:
        txt(d, 68, 405, "정보 없음", 24, MUTED)
        txt(d, 68, 507, "전체 이력 정보 없음", 24, MUTED)
    panel(d, (48, 566, 752, 647))
    move = data["movement"]
    if move:
        txt(d, 68, 582, "TQQQ " + move[0] + " 움직임", 22)
        txt(d, 68, 609, move[1], 27, sign_color(move[1]))
        txt(d, 732, 609, "극단도 " + move[2], 27, "#c47a03", "rt")
    else:
        txt(d, 68, 594, "TQQQ 움직임 정보 없음", 24, MUTED)
    panel(d, (48, 659, 752, 751))
    txt(d, 68, 673, "SGOV 대기일", 23)
    txt(d, 68, 700, data["wait"].replace(" · ", "  ·  "), 24, width=665)
    if data["core"]:
        txt(d, 68, 727, "기본 VO " + data["core"], 17, MUTED, width=665)
    return im


def main():
    data = parse(sys.stdin.read())
    if data["skip"]:
        print(json.dumps({"skip": True}))
        return
    directory = Path(tempfile.mkdtemp(prefix="dot-briefing-cards-"))
    paths = [directory / "01-market.png", directory / "02-risk.png"]
    try:
        for image, path in zip((market_card(data), risk_card(data)), paths):
            image.save(path, format="PNG", optimize=True)
            if image.size != (800, 800):
                raise ValueError("Unexpected size")
        print(
            json.dumps(
                {"files": [str(p) for p in paths], "vo_link": data["link"]}, ensure_ascii=False
            ),
            flush=True,
        )
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        sys.exit(f"Invalid Dot briefing: {exc}")
    except OSError:
        sys.exit("Cannot render Dot cards. Check the Korean font and temporary directory.")
