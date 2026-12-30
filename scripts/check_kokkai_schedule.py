"""Read-only schedule check for a monitor running outside GitHub Actions."""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
WORKFLOW = "repos/YutoEgawa/ushigaa/actions/workflows/kokkai-weekly-import.yml"


def run_time(value):
    # GitHub emits UTC with a trailing Z, unsupported by Python 3.9/3.10.
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    return datetime.fromisoformat(value)


def check(state, runs, now):
    if state == "disabled_inactivity":
        return "disabled_inactivity"
    if state != "active":
        return "disabled_manually" if state == "disabled_manually" else "unavailable"
    now = now.astimezone(JST)
    due = now.replace(day=2, hour=3, minute=0, second=0, microsecond=0)
    if now < due:
        due = (due - timedelta(days=2)).replace(day=2)
    scheduled = [r for r in runs if r["event"] == "schedule" and r["head_branch"] == "main"
                 and due <= run_time(r["created_at"]) <= now]
    if scheduled:
        latest = max(scheduled, key=lambda r: run_time(r["created_at"]))
        if latest["status"] == "completed":
            return "ok" if latest["conclusion"] == "success" else "failed"
    if now < due + timedelta(hours=7):
        return "waiting"
    return "overdue" if scheduled else "missing"


def read_api(path):
    result = subprocess.run(["gh", "api", path], capture_output=True, timeout=30, check=True)
    return json.loads(result.stdout)


def main():
    try:
        state = read_api(WORKFLOW)["state"]
        runs = read_api(WORKFLOW + "/runs?event=schedule&branch=main&per_page=5")["workflow_runs"] if state == "active" else []
        status = check(state, runs, datetime.now(JST))
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError):
        status = "unavailable"
    print("Kokkai monthly import:", status)
    return 0 if status in ("ok", "waiting") else 1


if __name__ == "__main__":
    sys.exit(main())
