from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
from PIL import Image, ImageColor, ImageFont

import scripts.render_briefing_card as briefing_card_renderer
from scripts.render_briefing_card import (
    ALLOCATION_BAR_HEIGHT,
    ALLOCATION_BAR_WIDTH,
    ALLOCATION_BAR_X,
    ALLOCATION_ICON_BOX,
    ALLOCATION_LABEL_FONT_SIZE,
    ALLOCATION_PANEL,
    ALLOCATION_ROW_Y,
    ALLOCATION_TITLE_POSITION,
    ALLOCATION_VALUE_FONT_SIZE,
    CARD_SIZE,
    DEFENSIVE_BREAKDOWN_POSITION,
    SGOV_WAIT_POSITION,
    allocation_display_values,
    defensive_breakdown_display,
    render_briefing_card,
    sgov_wait_display,
    trade_action_display,
    volatility_gauge_angle,
    volatility_state,
)
from scripts.send_daily_briefing import (
    Briefing,
    StressContext,
    format_briefing,
    send_to_kakao,
    send_text_to_kakao,
    upload_card_to_kakao,
)


def briefing(
    *,
    volatility: float,
    stock_weight: float,
    previous_stock_weight: float,
    volatility_change: float = 0.0,
    sgov_weight: float = 0.0,
    previous_sgov_weight: float = 0.0,
    lower_sessions: int = 0,
    upper_sessions: int = 0,
) -> Briefing:
    return Briefing(
        market_date=pd.Timestamp("2026-08-06"),
        closes={"IXIC": 23412.28, "QQQ": 621.47, "TQQQ": 57.82, "SPY": 689.21},
        changes={"IXIC": 0.0112, "QQQ": 0.0135, "TQQQ": 0.0408, "SPY": -0.0026},
        volatility=volatility,
        stock_weight=stock_weight,
        previous_stock_weight=previous_stock_weight,
        volatility_change=volatility_change,
        sgov_weight=sgov_weight,
        previous_sgov_weight=previous_sgov_weight,
        sgov_lower_sessions=lower_sessions,
        sgov_upper_sessions=upper_sessions,
        stress_context=StressContext(
            episode_start=pd.Timestamp("2026-06-02"),
            vo_current_drawdown=-0.2184,
            vo_episode_mdd=-0.2697,
            tqqq_current_drawdown=-0.2889,
            tqqq_episode_mdd=-0.3378,
            underwater_days=150,
            depth_rank=21,
            duration_rank=16,
            mdd_qualifying_episodes=48,
            duration_qualifying_episodes=45,
            historical_worst_mdd=-0.5315,
            historical_longest_underwater_days=891,
        ),
    )


def test_volatility_state_labels_match_vo_thresholds():
    assert volatility_state(0.60)[0] == "저변동"
    assert volatility_state(0.61)[0] == "중변동"
    assert volatility_state(0.90)[0] == "중변동"
    assert volatility_state(0.91)[0] == "고변동"


def test_stress_summary_uses_current_drawdown_instead_of_episode_mdd():
    state = briefing(volatility=0.70, stock_weight=0.5, previous_stock_weight=0.5)

    message = format_briefing(state)

    assert "현재 고점 대비 -21.84%" in message
    assert "구간 MDD" not in message
    assert "-26.97%" not in message


def test_stress_card_severity_uses_current_drawdown(tmp_path: Path, monkeypatch):
    observed: list[float] = []
    monkeypatch.setattr(
        briefing_card_renderer,
        "_stress_colors",
        lambda drawdown: (observed.append(drawdown) or ("#f4f6f8", "#8b95a1")),
    )
    monkeypatch.setattr(
        briefing_card_renderer,
        "_font",
        lambda size, **_: ImageFont.load_default(size=size),
    )

    render_briefing_card(
        briefing(volatility=0.70, stock_weight=0.5, previous_stock_weight=0.5),
        tmp_path / "briefing.png",
    )

    assert observed == [-0.2184]


def test_volatility_gauge_marks_thresholds_and_clamps_extremes():
    assert volatility_gauge_angle(-0.1) == 180.0
    assert volatility_gauge_angle(0.60) == 270.0
    assert volatility_gauge_angle(0.90) == 315.0
    assert volatility_gauge_angle(1.20) == 360.0
    assert volatility_gauge_angle(1.50) == 360.0


def test_allocation_rows_group_sgov_and_cash_as_defensive_assets():
    unchanged = briefing(volatility=0.246, stock_weight=1.0, previous_stock_weight=1.0)
    changed = briefing(volatility=0.246, stock_weight=1.0, previous_stock_weight=0.5)
    sgov_only = briefing(
        volatility=0.70,
        stock_weight=0.5,
        previous_stock_weight=0.5,
        sgov_weight=0.5,
        previous_sgov_weight=0.0,
    )

    assert allocation_display_values(unchanged) == ("100%", "0%")
    assert allocation_display_values(changed) == ("50% → 100%", "50% → 0%")
    assert allocation_display_values(sgov_only) == ("50%", "50%")
    assert defensive_breakdown_display(sgov_only) == "SGOV 0% → 50% · 현금 50% → 0%"
    assert trade_action_display(sgov_only) == "SGOV 50% 매수"


def test_sgov_wait_is_a_compact_capped_single_line():
    active = briefing(
        volatility=0.95,
        stock_weight=0.0,
        previous_stock_weight=0.0,
        lower_sessions=18,
        upper_sessions=3,
    )
    inactive = briefing(volatility=0.50, stock_weight=1.0, previous_stock_weight=1.0)

    assert sgov_wait_display(active) == "SGOV 대기  60% 현금 15/15 · 90% 현금 3/15"
    assert sgov_wait_display(inactive) == "SGOV 대기  없음"


def test_all_card_states_share_one_allocation_layout(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        "scripts.render_briefing_card._font",
        lambda size, **_: ImageFont.load_default(size=size),
    )
    states = {
        "low": briefing(volatility=0.246, stock_weight=1.0, previous_stock_weight=1.0),
        "high": briefing(volatility=0.952, stock_weight=0.0, previous_stock_weight=0.0),
        "trade": briefing(volatility=0.246, stock_weight=1.0, previous_stock_weight=0.5),
    }
    rendered: dict[str, Image.Image] = {}
    for name, state in states.items():
        path = tmp_path / f"{name}.png"
        render_briefing_card(state, path)
        rendered[name] = Image.open(path).copy()
        assert rendered[name].size == CARD_SIZE
        assert path.stat().st_size < 5 * 1024 * 1024

    assert ALLOCATION_PANEL == (60, 675, 740, 864)
    assert ALLOCATION_ICON_BOX == (86, 696, 126, 736)
    assert ALLOCATION_TITLE_POSITION == (142, 692)
    assert ALLOCATION_ROW_Y == (756, 808)
    assert (ALLOCATION_BAR_X, ALLOCATION_BAR_WIDTH, ALLOCATION_BAR_HEIGHT) == (420, 290, 16)
    assert ALLOCATION_LABEL_FONT_SIZE == ALLOCATION_VALUE_FONT_SIZE == 22
    assert DEFENSIVE_BREAKDOWN_POSITION == (710, 830)
    assert SGOV_WAIT_POSITION == (710, 852)

    fixed_header = (75, 685, 310, 735)
    assert rendered["low"].crop(fixed_header).tobytes() == rendered["high"].crop(
        fixed_header
    ).tobytes()
    assert rendered["low"].crop(fixed_header).tobytes() == rendered["trade"].crop(
        fixed_header
    ).tobytes()


def test_allocation_bars_use_color_only_for_increases(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        "scripts.render_briefing_card._font",
        lambda size, **_: ImageFont.load_default(size=size),
    )
    states = {
        "unchanged": briefing(
            volatility=0.763, stock_weight=0.5, previous_stock_weight=0.5
        ),
        "stock_increase": briefing(
            volatility=0.763, stock_weight=1.0, previous_stock_weight=0.5
        ),
        "cash_increase": briefing(
            volatility=0.763, stock_weight=0.0, previous_stock_weight=0.5
        ),
    }
    rendered = {}
    for name, state in states.items():
        path = tmp_path / f"{name}.png"
        render_briefing_card(state, path)
        rendered[name] = Image.open(path).convert("RGB")

    quarter = ALLOCATION_BAR_X + ALLOCATION_BAR_WIDTH // 4
    three_quarters = ALLOCATION_BAR_X + ALLOCATION_BAR_WIDTH * 3 // 4
    stock_y, defensive_y = ALLOCATION_ROW_Y
    gray = ImageColor.getrgb("#8b95a1")
    empty = ImageColor.getrgb("#edf0f3")
    red = ImageColor.getrgb("#f04452")
    blue = ImageColor.getrgb("#3182f6")

    assert rendered["unchanged"].getpixel((quarter, stock_y)) == gray
    assert rendered["unchanged"].getpixel((quarter, defensive_y)) == gray
    assert rendered["unchanged"].getpixel((three_quarters, stock_y)) == empty
    assert rendered["unchanged"].getpixel((three_quarters, defensive_y)) == empty

    assert rendered["stock_increase"].getpixel((quarter, stock_y)) == gray
    assert rendered["stock_increase"].getpixel((three_quarters, stock_y)) == red
    assert rendered["stock_increase"].getpixel((quarter, defensive_y)) == empty

    assert rendered["cash_increase"].getpixel((quarter, stock_y)) == empty
    assert rendered["cash_increase"].getpixel((quarter, defensive_y)) == gray
    assert rendered["cash_increase"].getpixel((three_quarters, defensive_y)) == blue


class FakeResponse:
    def __init__(self, body: dict[str, object]):
        self.body = body

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, object]:
        return self.body


def test_kakao_upload_uses_app_key_and_returns_temporary_image_url(
    tmp_path: Path, monkeypatch
):
    image_path = tmp_path / "briefing.png"
    Image.new("RGB", (200, 200), "white").save(image_path)
    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse(
            {"infos": {"original": {"url": "https://example.kakao/briefing.png"}}}
        )

    monkeypatch.setattr("scripts.send_daily_briefing.requests.post", fake_post)

    result = upload_card_to_kakao("rest-key", image_path)

    assert result == "https://example.kakao/briefing.png"
    assert captured["headers"] == {"Authorization": "KakaoAK rest-key"}
    assert captured["files"]["file"][2] == "image/png"


def test_kakao_message_uses_feed_template_with_card(monkeypatch):
    monkeypatch.setattr("scripts.send_daily_briefing.KAKAO_ENABLED", True)
    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse({"result_code": 0})

    monkeypatch.setattr("scripts.send_daily_briefing.requests.post", fake_post)
    state = briefing(volatility=0.246, stock_weight=1.0, previous_stock_weight=1.0)

    send_to_kakao("access-token", state, "https://example.kakao/briefing.png")

    template = json.loads(captured["data"]["template_object"])
    assert template["object_type"] == "feed"
    assert template["content"]["image_url"] == "https://example.kakao/briefing.png"
    assert template["content"]["image_width"] == 800
    assert template["content"]["image_height"] == 1067
    assert template["content"]["link"] == {
        "web_url": "https://njh7799.github.io/investment/strategies/volatility-allocation",
        "mobile_web_url": "https://njh7799.github.io/investment/strategies/volatility-allocation",
    }
    assert template["buttons"] == [
        {
            "title": "VO 상세 보기",
            "link": {
                "web_url": "https://njh7799.github.io/investment/strategies/volatility-allocation",
                "mobile_web_url": "https://njh7799.github.io/investment/strategies/volatility-allocation",
            },
        }
    ]
    assert "button_title" not in template
    assert "description" not in template["content"]


def test_kakao_text_message_links_to_repository(monkeypatch):
    monkeypatch.setattr("scripts.send_daily_briefing.KAKAO_ENABLED", True)
    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse({"result_code": 0})

    monkeypatch.setattr("scripts.send_daily_briefing.requests.post", fake_post)

    send_text_to_kakao("access-token", "routine failed", "https://example.com/run")

    template = json.loads(captured["data"]["template_object"])
    assert template["object_type"] == "text"
    assert template["text"] == "routine failed"
    assert template["link"]["web_url"] == "https://example.com/run"
