"""
alerts.py — notify (ntfy push + email) when a watch-list resort has a big
storm in the forecast. Runs in the GitHub Action right after fetch_snow.py.

    python3 scripts/alerts.py          # check site/data.json, alert if needed
    python3 scripts/alerts.py --test   # send a test through every channel

CHANNELS — each is used only if its secrets are set:
  ntfy:  NTFY_TOPIC
  email: GMAIL_USER, GMAIL_APP_PASSWORD, ALERT_EMAIL
         (ALERT_EMAIL can be several addresses separated by commas)

ONCE PER STORM — how state survives between runs:
Every Action run starts on a brand-new machine, so this script can't
"remember" anything in memory or on local disk. Instead it keeps a small
file, state/alerts.json, *in the git repo*. Each run reads it, updates it,
and the workflow commits it back only if it changed. The file looks like:

    {"jackson": {"alerted_at": "2026-12-05T14:17:00+00:00", "snow_in": 14.2}}

A resort listed there already got its alert. It's removed (re-armed) once
its 3-day forecast drops below ALERT_REARM_BELOW_IN, meaning the storm has
passed or fizzled. Using a lower re-arm number than the alert number stops
one storm hovering at 11.9" / 12.1" from alerting again and again.

Delivery is tracked per channel ("channels": ["ntfy", "email"]). If one
channel fails (say Gmail rejects the password), the next hourly run retries
just that channel; the ones that worked aren't sent twice.

ROAD CLOSURES (optional, off unless ROAD_CLOSURE_EMAIL = True in config.py):
one email when SR-210 or SR-190 closes, kept in state/road_alerts.json
the same way, re-armed when the road reopens. Email only, no ntfy.

SECRETS: the ntfy topic and Gmail login come from environment variables
that the workflow fills from GitHub Secrets. They're never in the code,
because this repo is public.
"""

import json
import os
import smtplib                      # send email (SMTP is the protocol email servers speak)
import sys
import urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path

import config

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "site" / "data.json"
STATE = ROOT / "state" / "alerts.json"
ROAD_STATE = ROOT / "state" / "road_alerts.json"
PAGE_URL = config.SITE_URL + "#watch"


# --- Channels ----------------------------------------------------------------
# Each returns True (delivered), False (tried and failed), or None (not set up).

def send_ntfy(title, message, tags, priority):
    """POST to ntfy.sh. ntfy takes the message as the request body and extra
    options (title, emoji tags, click link) as headers."""
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return None
    try:
        req = urllib.request.Request(
            f"https://ntfy.sh/{topic}",
            data=message.encode("utf-8"),        # the body must be bytes, not text
            headers={"Title": title, "Tags": tags, "Priority": priority, "Click": PAGE_URL},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as response:
            print(f"  ntfy: sent ({response.status})")
        return True
    except Exception as err:
        print(f"  ntfy: FAILED: {err}")
        return False


def send_email(subject, body, to=None):
    """Send through Gmail's SMTP server, to `to` or, if not given, ALERT_EMAIL.

    Gmail won't accept your normal password from a script; it needs an "app
    password" (a separate 16-character password just for this). Port 465
    with SMTP_SSL means the connection is encrypted from the first byte.
    """
    user = os.environ.get("GMAIL_USER", "").strip()
    password = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "")  # Google shows it with spaces
    to = (to if to is not None else os.environ.get("ALERT_EMAIL", "")).strip()
    if not (user and password and to):
        return None
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"Snow Report <{user}>"
    msg["To"] = to                      # "a@x.com, b@y.com" works for several people
    msg.set_content(body)
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as server:
            server.login(user, password)
            server.send_message(msg)
        print(f"  email: sent to {len(to.split(','))} recipient(s)")
        return True
    except Exception as err:
        # Print the error type and message only; never print the password.
        print(f"  email: FAILED: {type(err).__name__}: {err}")
        return False


def configured_channels():
    """Names of the channels whose secrets are set, e.g. {"ntfy", "email"}."""
    channels = set()
    if os.environ.get("NTFY_TOPIC", "").strip():
        channels.add("ntfy")
    if all(os.environ.get(k, "").strip() for k in ("GMAIL_USER", "GMAIL_APP_PASSWORD", "ALERT_EMAIL")):
        channels.add("email")
    return channels


def notify(title, message, channels, tags="snowflake", priority="default"):
    """Send through the given channels. Returns the set that delivered."""
    if not channels:
        print(f"  (no channels configured; would send) {title}: {message}")
    delivered = set()
    if "ntfy" in channels and send_ntfy(title, message, tags, priority):
        delivered.add("ntfy")
    if "email" in channels and send_email(f"❄️ {title}", f"{message}\n\nWatch list: {PAGE_URL}\n"):
        delivered.add("email")
    return delivered


# --- Alert logic ----------------------------------------------------------------

def three_day_total(resort):
    """Forecast snowfall in the next ALERT_HOURS hours, or None if no forecast."""
    f = resort.get("forecast")
    return f.get("alert_window_in") if f else None


def forecaster(resort):
    """Who made the forecast, for the alert text. Outside the US (Banff) it's
    a raw model with no forecaster, so the alert says so."""
    source = resort.get("source", "NWS")
    if source == "NWS":
        return "NWS"
    return f'{resort.get("source_long", source)}, raw model output with no forecaster review,'


def check(report, state):
    """Decide what to send. Returns the new state (a dict).

    Delivery is tracked per channel: the state records which channels got
    this storm's alert, e.g. "channels": ["ntfy"]. If email failed, the
    next run sends *only* the email, without repeating the ntfy push.
    """
    now = datetime.now(timezone.utc).isoformat()
    configured = configured_channels()
    new_state = dict(state)              # copy, so we can compare old vs new later
    for resort in report.get("watch", []):
        rid, total = resort["id"], three_day_total(resort)
        if resort.get("alerts") is False:
            print(f'{resort["name"]}: alerts off in config.py, skipping')
            continue
        if total is None:
            continue                     # forecast down for this resort: change nothing
        entry = state.get(rid)
        # Older entries (before per-channel tracking) count as fully delivered.
        done = set(entry.get("channels", configured)) if entry else set()

        if total >= config.ALERT_MIN_IN:
            pending = configured - done          # set difference: configured but not yet sent
            if not pending and entry:
                print(f'{resort["name"]}: {total:.1f}" (already alerted)')
                continue
            f = resort["forecast"]
            print(f'{resort["name"]}: {total:.1f}" — ALERT via {sorted(pending) or "nothing"}')
            delivered = notify(
                title=f'{resort["name"]}: {total:.0f}" in the next 3 days',
                message=(f'{forecaster(resort)} forecasts {total:.1f}" at {f["grid_elev_ft"]:,} ft '
                         f'(mid-mountain) in the next 3 days. '
                         f'5-day total: {f["snow_total_in"]:.0f}".'),
                channels=pending, tags="snowflake,mountain", priority="high",
            )
            if delivered:
                new_state[rid] = {"alerted_at": entry["alerted_at"] if entry else now,
                                  "snow_in": total, "channels": sorted(done | delivered)}
            if pending - delivered:
                print(f"  not delivered via {sorted(pending - delivered)}; will retry next run")
        elif entry and total < config.ALERT_REARM_BELOW_IN:
            print(f'{resort["name"]}: forecast down to {total:.1f}", re-armed')
            del new_state[rid]
        else:
            status = "already alerted" if entry else "below threshold"
            print(f'{resort["name"]}: {total:.1f}" ({status})')
    return new_state


def check_roads(report, state):
    """Email once when a road in ROAD_CLOSURE_ROADS closes. Returns new state.

    State looks like {"sr210": {"closed_at": "...", "label": "Closed"}}.
    A road is listed once its closure email went out; it's removed (re-armed)
    when UDOT shows it open again. If this run's road data is missing or
    stale (UDOT unreachable), nothing changes.
    """
    roads = report.get("roads")
    if not roads or roads.get("stale"):
        print("Roads: no fresh UDOT data, skipping closure check")
        return state
    by_id = {r["id"]: r for rs in roads["zones"].values() for r in rs}
    new_state = dict(state)
    for road_id in config.ROAD_CLOSURE_ROADS:
        road = by_id.get(road_id)
        if not road:
            continue
        closed = road["status"] == "closed"
        print(f'{road["name"]}: {road["label"]}{" (closure email already sent)" if road_id in state else ""}')
        if closed and road_id not in state:
            reason = next((e["text"] for e in road["events"] if e["full_closure"]), "")
            print(f'{road["name"]}: CLOSED, emailing')
            sent = send_email(f'🚧 {road["name"]} is closed',
                              f'UDOT shows {road["name"]} closed.\n{reason}\n\n'
                              f'Road status: {config.SITE_URL}\n')
            if sent:
                new_state[road_id] = {"closed_at": roads["generated"], "label": road["label"]}
            elif sent is None:
                print("  email isn't set up (GMAIL_* / ALERT_EMAIL secrets)")
        elif not closed and road_id in state:
            print(f'{road["name"]}: reopened ({road["label"]}), re-armed')
            del new_state[road_id]
    return new_state


if __name__ == "__main__":
    # sys.argv is the list of words typed after "python3": ["scripts/alerts.py", "--test"]
    if "--test" in sys.argv:
        channels = configured_channels()
        print(f"Sending test notification via {sorted(channels)}:")
        delivered = notify("Snow report test",
                           "If you can read this, alerts are working.",
                           channels, tags="white_check_mark")
        # Exit code 1 = some channel failed, so the workflow shows a warning.
        sys.exit(0 if delivered == channels and channels else 1)

    report = json.loads(DATA.read_text())
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    new_state = check(report, state)
    if new_state != state:
        STATE.parent.mkdir(exist_ok=True)
        STATE.write_text(json.dumps(new_state, indent=2) + "\n")
        print("state changed: state/alerts.json updated")

    if config.ROAD_CLOSURE_EMAIL:
        road_state = json.loads(ROAD_STATE.read_text()) if ROAD_STATE.exists() else {}
        new_road_state = check_roads(report, road_state)
        if new_road_state != road_state:
            ROAD_STATE.write_text(json.dumps(new_road_state, indent=2) + "\n")
            print("state changed: state/road_alerts.json updated")
