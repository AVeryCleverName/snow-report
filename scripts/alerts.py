"""
alerts.py — push a notification (ntfy) when a watch-list resort has a big
storm in the forecast. Runs in the GitHub Action right after fetch_snow.py.

    python3 scripts/alerts.py          # check site/data.json, alert if needed
    python3 scripts/alerts.py --test   # send a test notification

ONCE PER STORM — how state survives between runs:
Every Action run starts on a brand-new machine, so this script can't
"remember" anything in memory or on local disk. Instead it keeps a small
file, state/alerts.json, *in the git repo*. Each run reads it, updates it,
and the workflow commits it back only if it changed. The file looks like:

    {"jackson": {"alerted_at": "2026-12-05T14:17:00+00:00", "snow_in": 14.2}}

A resort listed there is "armed off": it already got its alert. It's
removed (re-armed) once its 3-day forecast drops below REARM_BELOW_IN,
meaning the storm has passed or fizzled. Using a lower re-arm number than
the alert number stops one storm hovering at 11.9" / 12.1" from alerting
again and again.

SECRET: the ntfy topic acts like a password (anyone who knows it can read
and send to it), and this repo is public, so it's never in the code. It
comes from the NTFY_TOPIC environment variable, which the workflow fills
from a GitHub Secret.
"""

import json
import os
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import config

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "site" / "data.json"
STATE = ROOT / "state" / "alerts.json"
PAGE_URL = "https://averyclevername.github.io/snow-report/#watch"


def send(title, message, tags="snowflake", priority="default"):
    """POST a notification to ntfy.sh. ntfy takes the message as the request
    body and extra options (title, emoji tags, click link) as headers."""
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        print(f"(no NTFY_TOPIC set; would send) {title}: {message}")
        return
    req = urllib.request.Request(
        f"https://ntfy.sh/{topic}",
        data=message.encode("utf-8"),        # the body must be bytes, not text
        headers={"Title": title, "Tags": tags, "Priority": priority, "Click": PAGE_URL},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        print(f"sent ({response.status}): {title}")


def three_day_total(resort):
    """Forecast snowfall in the next ALERT_HOURS hours, or None if no forecast."""
    f = resort.get("forecast")
    return f.get("alert_window_in") if f else None


def check(report, state):
    """Decide what to send. Returns the new state (a dict)."""
    now = datetime.now(timezone.utc).isoformat()
    new_state = dict(state)              # copy, so we can compare old vs new later
    for resort in report.get("watch", []):
        rid, total = resort["id"], three_day_total(resort)
        if total is None:
            continue                     # NWS down for this resort: change nothing
        already = rid in state
        if total >= config.ALERT_MIN_IN and not already:
            f = resort["forecast"]
            send(
                title=f'{resort["name"]}: {total:.0f}" in the next 3 days',
                message=(f'NWS forecasts {total:.1f}" at {f["grid_elev_ft"]:,} ft '
                         f'(mid-mountain). 5-day total {f["snow_total_in"]:.0f}".'),
                tags="snowflake,mountain", priority="high",
            )
            new_state[rid] = {"alerted_at": now, "snow_in": total}
        elif already and total < config.ALERT_REARM_BELOW_IN:
            print(f'{resort["name"]}: forecast down to {total:.1f}", re-armed')
            del new_state[rid]
        else:
            status = "already alerted" if already else "below threshold"
            print(f'{resort["name"]}: {total:.1f}" ({status})')
    return new_state


if __name__ == "__main__":
    # sys.argv is the list of words typed after "python3": ["scripts/alerts.py", "--test"]
    if "--test" in sys.argv:
        send("Snow report test", "If you can read this, alerts are working. ❄️",
             tags="white_check_mark")
        sys.exit(0)

    report = json.loads(DATA.read_text())
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    new_state = check(report, state)
    if new_state != state:
        STATE.parent.mkdir(exist_ok=True)
        STATE.write_text(json.dumps(new_state, indent=2) + "\n")
        print("state changed: state/alerts.json updated")
