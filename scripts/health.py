"""
health.py — email when the page's data goes stale, and again when it recovers.
Runs in the GitHub Action after the other steps, even when fetch_snow.py fails.

    python3 scripts/health.py

TWO CHECKS, each with its own threshold:
  snow:   the weather/SNOTEL data ("generated" in data.json) is more than
          SNOW_STALE_HOURS old. Same 3 hours as the page's stale banner.
  roads:  UDOT road status ("roads.generated") is more than
          ROAD_STALE_MINUTES old.

ONE EMAIL PER OUTAGE: like alerts.py, memory lives in a file in the repo,
state/health.json, which the workflow commits back when it changes:

    {"snow": {"alerted_at": "...", "last_good": "2026-12-07T09:30:00+00:00"}}

A check listed there already got its "stale" email. When the data is fresh
again, a "recovered" email goes out and the entry is removed. If an email
fails to send, nothing is recorded, so the next run tries again.

WHICH DATA: what the site will show after this run. If the fetch step
succeeded, that's the site/data.json it just wrote. If it crashed, nothing
new gets deployed, so it's the live site's data.json. (The workflow passes
the fetch step's result in FETCH_OUTCOME.)

Email only, never ntfy, and only to ADMIN_EMAIL (the site's admin), not to
the storm-alert list in ALERT_EMAIL. Sent with the same Gmail login
(GMAIL_USER, GMAIL_APP_PASSWORD). If ADMIN_EMAIL isn't set, nothing is sent.

TEST MODE: HEALTH_TEST=1 treats any data as stale (thresholds of 0), so a
forced-failure run sends real "stale" emails; the next normal run then
sends "fresh again". Used once to check the whole path end to end.
"""

import json
import os
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import config
from alerts import send_email      # reuse the Gmail sender from alerts.py

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "site" / "data.json"
STATE = ROOT / "state" / "health.json"


def load_report():
    """The data.json the site will show after this run, or None if unknown."""
    if os.environ.get("FETCH_OUTCOME", "success") == "success" and DATA.exists():
        print("Checking this run's site/data.json")
        return json.loads(DATA.read_text())
    print("Fetch step didn't finish: checking the live site's data.json")
    url = f"{config.SITE_URL}data.json?t={int(datetime.now().timestamp())}"
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return json.load(response)
    except Exception as err:
        print(f"  couldn't load it ({err}); skipping the freshness check")
        return None


def age_text(minutes):
    """90 -> "1 h 30 min", 45 -> "45 min"."""
    hours, mins = divmod(int(minutes), 60)
    return f"{hours} h {mins} min" if hours else f"{mins} min"


def email_admin(subject, body):
    """Email ADMIN_EMAIL. True/False like send_email, None if not set up."""
    admin = os.environ.get("ADMIN_EMAIL", "").strip()
    if not admin:
        return None
    return send_email(subject, body, to=admin)


def check(name, label, generated, limit_min, state, now):
    """Update one check's entry in state (a dict), emailing if it changed.

    generated: ISO time the data was made, or None if it's missing.
    limit_min: how many minutes old counts as stale.
    """
    entry = state.get(name)
    if generated:
        when = datetime.fromisoformat(generated)
        age = (now - when).total_seconds() / 60
    else:
        when, age = None, None
    stale = age is None or age > limit_min
    shown = "missing" if age is None else f"{age_text(age)} old"
    print(f"{label}: {shown} (stale after {age_text(limit_min)})"
          f"{' — stale email already sent' if stale and entry else ''}")

    if stale and not entry:
        since = when.strftime("%b %-d %H:%M UTC") if when else "unknown"
        sent = email_admin(
            f"⚠️ Snow report: {label} is stale",
            f"The page's {label} is {shown}. Last update: {since}.\n\n"
            f"Check the latest run: https://github.com/{os.environ.get('GITHUB_REPOSITORY', '')}/actions\n"
            f"Page: {config.SITE_URL}\n\n"
            f"You'll get one more email when it's fresh again.\n")
        if sent:
            state[name] = {"alerted_at": now.isoformat(), "last_good": generated}
        elif sent is None:
            print("  email isn't set up (GMAIL_* / ADMIN_EMAIL secrets)")
    elif not stale and entry:
        last = entry.get("last_good")
        gap = age_text((when - datetime.fromisoformat(last)).total_seconds() / 60) if last else "unknown"
        sent = email_admin(
            f"✅ Snow report: {label} is fresh again",
            f"The page's {label} updated {age_text(age)} ago. "
            f"It had gone {gap} without updating.\n\nPage: {config.SITE_URL}\n")
        if sent:
            del state[name]
        elif sent is None:
            print("  email isn't set up (GMAIL_* / ADMIN_EMAIL secrets)")


def main():
    """Check both kinds of data and save state/health.json if it changed."""
    report = load_report()
    if report is None:
        return
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    new_state = dict(state)
    now = datetime.now(timezone.utc)
    test = os.environ.get("HEALTH_TEST") == "1"
    if test:
        print("TEST MODE: treating all data as stale")
    check("snow", "snow data", report.get("generated"),
          0 if test else config.SNOW_STALE_HOURS * 60, new_state, now)
    check("roads", "road status", (report.get("roads") or {}).get("generated"),
          0 if test else config.ROAD_STALE_MINUTES, new_state, now)
    if new_state != state:
        STATE.parent.mkdir(exist_ok=True)
        STATE.write_text(json.dumps(new_state, indent=2) + "\n")
        print("state changed: state/health.json updated")


if __name__ == "__main__":
    main()
