"""
udot.py — talk to the UDOT Traffic API (udottraffic.utah.gov/developers/doc).

THE KEY IS SECRET: it comes from the UDOT_API_KEY environment variable,
which the workflow fills from a GitHub Secret. It's only ever put in the
request URL. Never print the URL, and never copy it into data.json: the
website and the Action logs are public.

RATE LIMIT: UDOT allows 10 calls every 60 seconds per key. A run makes 3
calls and runs are 10 minutes apart, so we're nowhere near it. Still,
get() keeps count and waits if a run would ever exceed MAX_CALLS.

TESTING WITHOUT A KEY: set UDOT_FIXTURES to a folder holding files named
after the endpoints (event.json, cameras.json, roadconditions.json), and
get() reads those instead of calling UDOT.
"""

import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://www.udottraffic.utah.gov/api"
# Road conditions moved to v3 of the API; the rest are still on v2.
ENDPOINTS = {"roadconditions": "v3", "event": "v2", "cameras": "v2"}

MAX_CALLS = 8          # per 60 seconds: under UDOT's 10, with room to spare
WINDOW_S = 60
_calls = []            # time.monotonic() of each recent call


def key():
    return os.environ.get("UDOT_API_KEY", "").strip()


def _wait_for_slot():
    """Sleep if MAX_CALLS calls already happened in the last WINDOW_S seconds."""
    now = time.monotonic()
    _calls[:] = [t for t in _calls if now - t < WINDOW_S]   # forget old calls
    if len(_calls) >= MAX_CALLS:
        pause = WINDOW_S - (now - _calls[0]) + 1
        print(f"  UDOT rate limit: waiting {pause:.0f}s")
        time.sleep(pause)
    _calls.append(time.monotonic())


def get(endpoint):
    """Fetch one endpoint as parsed JSON (a list of dicts)."""
    fixtures = os.environ.get("UDOT_FIXTURES")
    if fixtures:
        return json.loads((Path(fixtures) / f"{endpoint}.json").read_text())

    secret = key()
    if not secret:
        raise RuntimeError("UDOT_API_KEY is not set")
    _wait_for_slot()
    url = f"{BASE}/{ENDPOINTS[endpoint]}/get/{endpoint}?" + urllib.parse.urlencode(
        {"key": secret, "format": "json"})
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            return json.load(response)
    except Exception as err:
        # Re-raise with a message that can't contain the key, in case some
        # error type ever includes the URL in its text.
        message = str(err).replace(secret, "***")
        raise RuntimeError(f"UDOT {endpoint}: {type(err).__name__}: {message}") from None
