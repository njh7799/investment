from datetime import date, timedelta
import json
from pathlib import Path
import subprocess
import tempfile
import time
from types import SimpleNamespace

import pandas as pd
import pytest

from scripts import dot_alerts as dot, install_paper_open as installer
from scripts import render_dot_briefing_cards as cards
from scripts import paper_open as paper, run_paper_open as runner, send_daily_briefing as briefing

OPEN = paper.session(date(2026, 12, 22)).opening
CLOSE = OPEN + timedelta(hours=9)


def test_dot_daily_only_reads_current_completed_session(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(dot, "now", lambda: CLOSE)
    state = tmp_path / ".daily-routine-state.json"
    state.write_text(json.dumps({"market_date": "2026-12-21", "pushed": True}))
    monkeypatch.setattr(briefing, "load_prices", lambda root: pytest.fail("stale"))
    assert dot.daily(tmp_path, 1) == 1
    assert "확인 실패" in capsys.readouterr().out
    state.write_text(json.dumps({"market_date": "2026-12-22", "pushed": True}))
    frames = {s: pd.DataFrame(index=[pd.Timestamp("2026-12-22")]) for s in briefing.SYMBOLS}
    monkeypatch.setattr(briefing, "load_prices", lambda root: frames)
    monkeypatch.setattr(briefing, "build_briefing", lambda data: "마감 결과")
    monkeypatch.setattr(briefing, "format_briefing", str)
    assert dot.daily(tmp_path, 1) == 0
    assert capsys.readouterr().out == f"DOT_MESSAGE\n마감 결과\n[VO 상세 보기]({briefing.VO_DETAIL_URL})\n"
    frames["QQQ"] = pd.DataFrame(index=[pd.Timestamp("2026-12-21")])
    assert dot.daily(tmp_path, 1) == 1
    assert "마감 결과" not in capsys.readouterr().out


@pytest.mark.parametrize("progress", [None, [], {"market_date": "2026-12-22", "pushed": "false"}])
def test_invalid_state_cannot_confirm_a_daily_result(monkeypatch, tmp_path, capsys, progress):
    monkeypatch.setattr(dot, "now", lambda: CLOSE)
    monkeypatch.setattr(briefing, "load_prices", lambda root: pytest.fail("invalid state"))
    (tmp_path / ".daily-routine-state.json").write_text(json.dumps(progress))
    assert dot.daily(tmp_path, 1) == 1
    assert capsys.readouterr().out.startswith("DOT_MESSAGE\n📭 2026-12-22")


@pytest.mark.parametrize("sent,stage", [(False, "기존 브리핑 발송"), (True, "원격 동기화")])
@pytest.mark.parametrize("notified,outcome", [(False, "미확인"), (True, "실패")])
def test_current_daily_result_survives_kakao_failure(
    monkeypatch, tmp_path, capsys, sent, stage, notified, outcome,
):
    waits = []
    monkeypatch.setattr(dot, "now", lambda: CLOSE)
    monkeypatch.setattr(dot, "time", SimpleNamespace(sleep=waits.append))
    (tmp_path / ".daily-routine-state.json").write_text(json.dumps({
        "market_date": "2026-12-22", "pushed": False,
        "briefing_sent": sent, "failure_notified": notified,
    }))
    target = pd.Timestamp("2026-12-22")
    frames = {s: pd.DataFrame(index=[target]) for s in briefing.SYMBOLS}
    monkeypatch.setattr(briefing, "load_prices", lambda root: frames)
    monkeypatch.setattr(briefing, "build_briefing", lambda data: briefing.Briefing(
        target, dict.fromkeys(data, 100.0), dict.fromkeys(data, 0.01), 0.7, 0.5, 0.5,
    ))
    assert dot.daily(tmp_path) == 0
    assert waits == ([] if notified else [5] * 96)
    assert cards.parse(capsys.readouterr().out)["warning"] == f"{stage} {outcome}"
    frames["SPY"] = pd.DataFrame(index=[target - timedelta(days=1)])
    assert dot.daily(tmp_path, 1) == 1
    assert "시장 마감" not in capsys.readouterr().out


def test_no_alerts_on_holiday_and_missing_open_report(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(dot, "now", lambda: CLOSE + timedelta(days=3))
    assert dot.daily(tmp_path, 1) == dot.read_open(tmp_path, 1) == 0
    assert capsys.readouterr().out == "DOT_SKIP\nDOT_SKIP\n"
    monkeypatch.setattr(dot, "now", lambda: OPEN + timedelta(minutes=1))
    assert dot.read_open(tmp_path, 1) == 1
    assert "결과 수신 실패" in capsys.readouterr().out


@pytest.mark.parametrize("stopped", [False, True])
@pytest.mark.parametrize("kakao_failure", [None, False, True])
def test_one_simulation_kakao_first_then_dot_no_body_on_disk(
    monkeypatch, capsys, stopped, kakao_failure,
):
    if kakao_failure is not None:
        monkeypatch.setattr(runner, "KAKAO_ENABLED", True)
    sent = []
    shared = []
    workers = []

    def notify(root, message):
        sent.append(message)
        if kakao_failure:
            raise TimeoutError

    def share(state, day, message):
        shared.append(message)
        assert sent == ([] if kakao_failure is None else [message])
        workers.append(dot.share_open(state, day, message))

    monkeypatch.setattr(runner, "now", lambda: OPEN)
    monkeypatch.setattr(dot, "now", lambda: OPEN + timedelta(minutes=1))
    monkeypatch.setattr(runner, "notify", notify)
    monkeypatch.setattr(runner, "share_open", share)
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a: SimpleNamespace(
        terminate=lambda: None, wait=lambda timeout: None))

    def simulate(*args):
        if stopped:
            raise paper.Stop("개장 1분 경과")
        return paper.Result((), paper.ZERO, "목표 유지")

    monkeypatch.setattr(runner, "run", simulate)
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        state = Path(folder)
        (state / "dot-open").touch()
        if kakao_failure:
            with pytest.raises(SystemExit, match="1"):
                runner.main(state, state)
        else:
            runner.main(state, state)
        status = "delivery-unknown" if kakao_failure else "stopped-sent" if stopped else "sent"
        if kakao_failure is None:
            status = "stopped-dot-ready" if stopped else "dot-ready"
        assert (state / "2026-12-22.status").read_text().split()[-1] == status
        assert dot.read_open(state, 5) == 0
        workers[0].join(timeout=5)
        assert not workers[0].is_alive()
        assert len(shared) == 1 and ("중단" in shared[0]) == stopped
        assert capsys.readouterr().out == f"DOT_MESSAGE\n{shared[0]}\n"
        assert all("실주문 없음" not in f.read_text() for f in state.iterdir())
        runner.main(state, state)
        assert len(shared) == len(workers) == 1
        assert dot.read_open(state, 1) == 0
        assert capsys.readouterr().out == "DOT_SKIP\n"


@pytest.mark.parametrize("delay", [81, 920])
def test_open_reader_waits_for_slow_kakao_or_late_stop(monkeypatch, capsys, delay):
    current = OPEN + timedelta(minutes=1)
    workers = []
    message = "개장 모의 중단" if delay > 900 else "개장 모의 결과"
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        state = Path(folder)

        def advance(seconds):
            nonlocal current
            current += timedelta(seconds=seconds)
            if current == OPEN + timedelta(seconds=60 + delay):
                workers.append(dot.share_open(state, "2026-12-22", message))
            if workers and workers[0].is_alive():
                time.sleep(0.01)

        monkeypatch.setattr(dot, "time", SimpleNamespace(sleep=advance))
        monkeypatch.setattr(dot, "now", lambda: current)
        assert dot.read_open(state) == 0
        workers[0].join(timeout=5)
        assert capsys.readouterr().out == f"DOT_MESSAGE\n{message}\n"
        (state / "2026-12-22.collected").unlink()
        assert dot.read_open(state) == 1
        assert current == OPEN + timedelta(minutes=17)


def test_dot_unavailable_preserves_kakao_status(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "KAKAO_ENABLED", True)
    (tmp_path / "dot-open").touch()
    monkeypatch.setattr(runner, "now", lambda: OPEN + timedelta(minutes=14))
    monkeypatch.setattr(runner, "run", lambda *args: pytest.fail("late simulation"))
    monkeypatch.setattr(runner, "notify", lambda root, message: None)
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a: SimpleNamespace(
        terminate=lambda: None, wait=lambda timeout: None))

    def unavailable(*args):
        raise OSError

    monkeypatch.setattr(runner, "share_open", unavailable)
    runner.main(tmp_path, tmp_path)
    assert (tmp_path / "2026-12-22.status").read_text().split()[-1] == "stopped-sent"


def test_readers_test_mode_never_runs_live_commands(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "HOME", tmp_path)
    monkeypatch.setattr(installer, "ROOT", tmp_path)
    installer.install_readers(tmp_path)
    for name in ("dot-daily", "dot-open"):
        output = subprocess.check_output([tmp_path / name, "--test"], text=True)
        assert output == f"DOT_MESSAGE\n🔔 투자 알림 수신 테스트 · {name} · 실주문 없음\n"
        assert subprocess.run([tmp_path / name, "--typo"]).returncode == 2


def test_dot_only_failures_do_not_wait_for_kakao(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(dot, "now", lambda: CLOSE)
    monkeypatch.setattr(dot, "time", SimpleNamespace(sleep=lambda _: pytest.fail("wait")))
    state = tmp_path / ".daily-routine-state.json"
    progress = {"market_date": "2026-12-22", "data_ready": False, "failed_stage": "update"}
    state.write_text(json.dumps(progress))
    assert dot.daily(tmp_path) == 1
    assert "확인 실패" in capsys.readouterr().out
    progress.update(data_ready=True, failed_stage="push")
    state.write_text(json.dumps(progress))
    frames = {s: pd.DataFrame(index=[pd.Timestamp("2026-12-22")]) for s in briefing.SYMBOLS}
    monkeypatch.setattr(briefing, "load_prices", lambda root: frames)
    monkeypatch.setattr(briefing, "build_briefing", lambda data: "마감 결과")
    monkeypatch.setattr(briefing, "format_briefing", str)
    assert dot.daily(tmp_path) == 0
    assert "원격 동기화 실패" in capsys.readouterr().out
