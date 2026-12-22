"""Install a per-user, read-only US opening simulator on this Mac."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import plistlib
import shlex
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home() / "Library/Application Support/InvestmentPaper"
LABEL = "local.investment.paper-open"


def install_readers(runtime):
    # Run pinned code, even while the checkout is on an older version.
    for name, call in (
        ("dot-daily", "daily(Path.cwd())"),
        ("dot-open", "read_open()"),
    ):
        path = HOME / name
        code = (
            "import sys; "
            f"sys.path.insert(0, {str(runtime)!r}); "
            "from pathlib import Path; from scripts.dot_alerts import daily, read_open; "
            f"sys.exit({call})"
        )
        commands = [
            "#!/bin/sh", "set -eu", "umask 077",
            f"cd {shlex.quote(str(ROOT))}",
            'if [ "$#" -eq 1 ] && [ "$1" = --test ]; then',
            f"  echo 'DOT_MESSAGE'; echo '🔔 투자 알림 수신 테스트 · {name} · 실주문 없음'; exit 0",
            "fi",
            '[ "$#" -eq 0 ] || exit 2',
        ]
        commands.append('exec ".venv/bin/python" -IB -c ' + shlex.quote(code))
        path.write_text("\n".join(commands) + "\n")
        path.chmod(0o700)


def install(check=False):
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    runtime = HOME / "runtime"
    runtime.mkdir(mode=0o700, exist_ok=True)
    # Code stays available when a work branch changes. No account files or keys copied.
    for package in ("scripts", "backtests"):
        dest = runtime / package
        dest.mkdir(exist_ok=True)
        files = list((ROOT / package).glob("*.py")) if package == "backtests" else [
            ROOT / package / name for name in (
                "paper_open.py", "run_paper_open.py", "toss_api.py",
                "render_briefing_card.py", "send_daily_briefing.py",
                "dot_alerts.py", "update_market_data.py",
            )
        ]
        for f in files:
            shutil.copy2(f, dest / f.name)
    (runtime / "scripts/__init__.py").touch()
    suffix = "-check" if check else ""
    label = LABEL + suffix
    plist = Path.home() / "Library/LaunchAgents" / f"{label}.plist"
    function = "check" if check else "serve"
    lib = ROOT / f".venv/lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages"
    interpreter = Path("/opt/homebrew/bin/python3")
    if not lib.is_dir() or not interpreter.exists():
        raise RuntimeError("Use the project virtual environment on macOS with Homebrew Python")
    if not check:
        install_readers(runtime)
    code = (
        "import sys, pathlib; "
        f"sys.path[:0]=[{str(runtime)!r},{str(lib)!r}]; "
        f"from scripts.run_paper_open import {function}; "
        f"{function}(pathlib.Path({str(ROOT)!r}))"
    )
    job = dict(Label=label, ProgramArguments=[str(interpreter), "-I", "-B", "-c", code],
               ProcessType="Interactive", RunAtLoad=True, EnvironmentVariables={"TZ": "Asia/Seoul"})
    if check:
        job["ProgramArguments"][-1] = (
            "import traceback, sys\ntry:\n " + code + "\nexcept Exception as e:\n"
            " print(type(e).__name__, [(f.name,f.lineno) for f in traceback.extract_tb(e.__traceback__)],"
            " str(e) if type(e).__name__=='Stop' else '')\n sys.exit(1)"
        )
        job["StandardOutPath"] = str(HOME / "check.status")
        (HOME / "check.status").unlink(missing_ok=True)
    else:
        # Local calendar triggers have fired hours early on this Mac. Let the
        # worker evaluate the exchange clock itself and restart it after a crash.
        job["KeepAlive"] = True
    domain = f"gui/{os.getuid()}"
    bootout = subprocess.run(["/bin/launchctl", "bootout", f"{domain}/{label}"], capture_output=True)
    if not bootout.returncode:
        # launchd can still be unloading the previous worker when bootstrap starts.
        for _ in range(50):
            if subprocess.run(["/bin/launchctl", "print", f"{domain}/{label}"], capture_output=True).returncode:
                break
            time.sleep(0.1)
    plist.write_bytes(plistlib.dumps(job))
    subprocess.run(["/bin/launchctl", "bootstrap", domain, str(plist)], check=True)
    if check:
        try:
            for _ in range(240):
                status = HOME / "check.status"
                if status.exists() and status.stat().st_size:
                    report = status.read_text()
                    print(report.strip())
                    if not report.startswith("checked "):
                        raise SystemExit(1)
                    return
                time.sleep(1)
            raise SystemExit("launchd preflight timed out")
        finally:
            subprocess.run(["/bin/launchctl", "bootout", f"{domain}/{label}"], capture_output=True)
            plist.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    install(args.check)
