from __future__ import annotations

import json
from datetime import datetime

import pandas as pd
import pytest

from scripts import run_daily_routine as routine


def test_target_session_uses_previous_session_before_settlement():
    assert routine.target_session(pd.Timestamp("2026-10-28 21:59:00Z")) == pd.Timestamp(
        "2026-10-27"
    )
    assert routine.target_session(pd.Timestamp("2026-10-29 00:00:00Z")) == pd.Timestamp(
        "2026-10-28"
    )


def test_target_session_uses_latest_settled_session_on_weekends():
    assert routine.target_session(pd.Timestamp("2026-11-01 00:00:00Z")) == pd.Timestamp(
        "2026-10-30"
    )


def test_routine_state_round_trips_and_invalid_state_is_ignored(tmp_path):
    path = tmp_path / "state.json"
    state = {"market_date": "2026-10-28", "briefing_sent": True, "pushed": False}

    routine.save_state(state, path)

    assert routine.load_state(path) == state
    assert json.loads(path.read_text()) == state
    path.write_text("not-json")
    assert routine.load_state(path) == {}


def test_completed_session_is_not_replayed(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    target = pd.Timestamp("2026-10-28")
    routine.save_state(
        {"market_date": "2026-10-28", "briefing_sent": True, "pushed": True},
        path,
    )
    monkeypatch.setattr(
        routine,
        "update_market_data",
        lambda _: (_ for _ in ()).throw(AssertionError("update replayed")),
    )

    routine.execute(target, path)


def test_failed_push_resumes_without_resending_briefing(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    target = pd.Timestamp("2026-10-28")
    routine.save_state(
        {"market_date": "2026-10-28", "briefing_sent": True, "pushed": False},
        path,
    )
    calls = []
    monkeypatch.setattr(routine, "update_market_data", lambda value: calls.append(("update", value)))
    monkeypatch.setattr(
        routine,
        "send_briefing",
        lambda: (_ for _ in ()).throw(AssertionError("briefing resent")),
    )
    monkeypatch.setattr(routine, "commit_and_push", lambda value: calls.append(("push", value)))

    routine.execute(target, path)

    assert [name for name, _ in calls] == ["update", "push"]
    assert routine.load_state(path)["pushed"] is True


@pytest.mark.parametrize("failure", [None, "update", "push"])
def test_dot_only_routine(tmp_path, monkeypatch, failure):
    target = pd.Timestamp("2026-12-22")
    path = tmp_path / "state"
    calls = []

    def step(name):
        calls.append(name)
        if name == failure:
            raise RuntimeError(name)

    execute = routine.execute
    monkeypatch.setattr(routine, "target_session", lambda: target)
    monkeypatch.setattr(routine, "execute", lambda date: execute(date, path))
    monkeypatch.setattr(routine, "update_market_data", lambda date: step("update"))
    monkeypatch.setattr(routine, "commit_and_push", lambda date: step("push"))
    monkeypatch.setattr(routine, "send_briefing", lambda: pytest.fail("Kakao"))
    monkeypatch.setattr(routine, "notify_failure_once", lambda date: pytest.fail("Kakao"))
    if failure:
        with pytest.raises(RuntimeError, match=failure):
            routine.main()
    else:
        assert routine.main() == 0
    state = routine.load_state(path)
    assert calls == (["update"] if failure == "update" else ["update", "push"])
    assert state.get("failed_stage") == failure
    assert state["data_ready"] == (failure != "update")
    assert state["pushed"] == (failure is None)
    assert not state["briefing_sent"] and not state["failure_notified"]


def test_market_update_retries_a_failed_full_refresh(monkeypatch):
    target = pd.Timestamp("2026-10-28")
    dates = iter(
        [
            {
                symbol: target - pd.Timedelta(days=1)
                for symbol in routine.DAILY_SYMBOLS
            },
            {symbol: target for symbol in routine.DAILY_SYMBOLS},
        ]
    )
    commands = []
    monkeypatch.setattr(routine, "latest_asset_dates", lambda: next(dates))
    monkeypatch.setattr(routine, "run_checked", commands.append)

    routine.update_market_data(target)

    assert commands == [
        [
            routine.sys.executable,
            "scripts/update_market_data.py",
            "--mode",
            "daily",
            "--session",
            target.date().isoformat(),
            "--attempts",
            str(routine.MARKET_UPDATE_ATTEMPTS),
            "--retry-delay",
            str(routine.MARKET_UPDATE_RETRY_DELAY_SECONDS),
        ]
    ]


def test_failure_notice_is_friendly_and_hides_error_details(monkeypatch):
    sent = []
    monkeypatch.setattr(
        routine,
        "refresh_access_token",
        lambda *_: ("access-token", None),
    )
    monkeypatch.setattr(routine, "send_text_to_kakao", lambda *args: sent.append(args))
    monkeypatch.setenv("KAKAO_REST_API_KEY", "rest-api-key")
    monkeypatch.setenv("KAKAO_REFRESH_TOKEN", "refresh-token")

    routine.notify_failure(pd.Timestamp("2026-10-28"))

    message = sent[0][1]
    assert "오늘 아침 브리핑을 보내지 못했어요" in message
    assert "자동으로 다시 시도" in message
    assert "오류:" not in message
    assert "ConnectionError" not in message


def test_failure_notice_is_sent_only_once_per_market_date(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    target = pd.Timestamp("2026-10-28")
    routine.save_state(
        {
            "market_date": "2026-10-28",
            "briefing_sent": False,
            "pushed": False,
            "failure_notified": False,
        },
        path,
    )
    calls = []
    monkeypatch.setattr(routine, "notify_failure", lambda value: calls.append(value))

    routine.notify_failure_once(target, path)
    routine.notify_failure_once(target, path)

    assert calls == [target]
    state = routine.load_state(path)
    assert state["failure_notified"] is True
    datetime.fromisoformat(state["failure_notified_at"])
