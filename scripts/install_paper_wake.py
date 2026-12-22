"""Install a root-owned macOS wake calendar without executing project files as root."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta
import plistlib
import subprocess
from zoneinfo import ZoneInfo

import exchange_calendars as xcals

LABEL = "local.investment.paper-wake"
KST = ZoneInfo("Asia/Seoul")


def wake_times(start, end):
    cal = xcals.get_calendar("XNAS", start=start, end=end)
    return [cal.session_open(d).tz_convert(KST).to_pydatetime() - timedelta(minutes=10)
            for d in cal.sessions_in_range(start, end)]


def daemon(times):
    # Only generated numbers and fixed system commands are embedded in the root job.
    rows = "\n".join(f"{int(t.timestamp())} {t:%m/%d/%y} {t:%H:%M:%S}" for t in times)
    command = f"""set -eu
export TZ=Asia/Seoul
now=$(/bin/date +%s)
end=$((now + 604800))
scheduled=$(/usr/bin/pmset -g sched)
while read -r epoch day hour; do
    [ "$epoch" -gt "$now" ] || continue
    [ "$epoch" -le "$end" ] || break
    owner="{LABEL}.$epoch"
    case "$scheduled" in
        *"$owner"*) continue ;;
    esac
    /usr/bin/pmset schedule wake "$day $hour" "$owner"
    /usr/bin/pmset -g sched | /usr/bin/grep -Fq "$owner"
done <<'SESSIONS'
{rows}
SESSIONS
"""
    return dict(Label=LABEL, ProgramArguments=["/bin/sh", "-c", command],
                RunAtLoad=True, StartCalendarInterval={"Hour": 8, "Minute": 12})


def install():
    today = datetime.now(KST).date()
    times = wake_times(today, today + timedelta(days=1095))
    payload = base64.b64encode(plistlib.dumps(daemon(times))).decode("ascii")
    dest = f"/Library/LaunchDaemons/{LABEL}.plist"
    command = f"""set -eu
umask 022
tmp=$(/usr/bin/mktemp /Library/LaunchDaemons/.paper-wake.XXXXXX)
echo '{payload}' | /usr/bin/base64 -D > "$tmp"
/usr/bin/plutil -lint "$tmp"
/bin/chmod 644 "$tmp"
/bin/launchctl bootout system/{LABEL} 2>/dev/null || true
/bin/mv -f "$tmp" {dest}
/bin/launchctl bootstrap system {dest}
"""
    subprocess.run(
        ["/usr/bin/osascript", "-e", "on run argv", "-e",
         'do shell script (item 1 of argv) with administrator privileges with prompt '
         '"미국 거래일 개장 10분 전 Mac 깨우기 예약을 설치합니다. 기존 아침 예약은 유지됩니다."',
         "-e", "end run", command], check=True,
    )


if __name__ == "__main__":
    install()
