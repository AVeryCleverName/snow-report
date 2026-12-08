"""
nws.py — fetch and summarize the National Weather Service hourly forecast.

PYTHON NOTE: This is a "module": a file of functions other files import with
`import nws`. fetch_snow.py uses it for Utah; the watch list will reuse it.

How the NWS API works (two steps):
  1. /points/{lat},{lon} tells you which 2.5 km forecast grid cell covers
     that spot, and gives the URL for that cell's raw forecast data.
  2. That URL (/gridpoints/...) returns every forecast element (temperature,
     snowfall, sky cover, ...) as a list of time ranges, like:
        {"validTime": "2026-12-02T18:00:00+00:00/PT6H", "value": 12.7}
     meaning "12.7 for the 6 hours starting at 18:00 UTC".
"""

import json
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo     # time zones with daylight saving, e.g. America/Denver

# NWS asks every client to identify itself with a User-Agent header.
HEADERS = {"User-Agent": "personal-snow-report/1.0", "Accept": "application/geo+json"}
M_TO_FT = 3.28084
MM_TO_IN = 1 / 25.4


def get(url, tries=3):
    """GET a URL and parse the JSON. NWS sometimes returns a 500 error for a
    moment, so try a few times, waiting a little longer each time."""
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=60) as response:
                return json.load(response)
        except Exception:
            if attempt == tries - 1:
                raise              # out of tries: let the caller see the error
            time.sleep(5 * (attempt + 1))


def parse_duration(text):
    """Turn an ISO 8601 duration like 'PT6H' or 'P1DT12H' into hours (6, 36)."""
    match = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?)?", text)
    days, hours = match.groups()          # each is a string, or None if absent
    return int(days or 0) * 24 + int(hours or 0)


def to_hourly(values, spread=False):
    """Expand NWS time ranges into one value per hour: {utc_datetime: value}.

    spread=False: the value applies to every hour (temperature, sky cover).
    spread=True:  the value is a total for the whole range (snowfall), so
                  divide it evenly across the hours.
    """
    hourly = {}
    for item in values:
        if item["value"] is None:
            continue
        start_text, duration = item["validTime"].split("/")
        start = datetime.fromisoformat(start_text)
        hours = max(parse_duration(duration), 1)
        value = item["value"] / hours if spread else item["value"]
        for h in range(hours):
            hourly[start + timedelta(hours=h)] = value
    return hourly


def c_to_f(c):
    return c * 9 / 5 + 32


def fetch_forecast(lat, lon):
    """Forecast for a lat/lon: look up its grid cell, then fetch that cell."""
    point = get(f"https://api.weather.gov/points/{lat},{lon}")["properties"]
    return fetch_grid_url(point["forecastGridData"])


def fetch_grid(grid):
    """Forecast for an exact grid cell, written like "REV/27,94" (office/x,y).

    Use this when you've picked a specific cell, e.g. mid-mountain, and don't
    want a lat/lon near an office boundary to land in a different one.
    """
    return fetch_grid_url(f"https://api.weather.gov/gridpoints/{grid}")


def fetch_grid_url(url):
    """Return a forecast grid cell as hourly series in °F, inches, %."""
    grid = get(url)["properties"]
    temps_c = to_hourly(grid["temperature"]["values"])
    return {
        "grid_elev_ft": round(grid["elevation"]["value"] * M_TO_FT),
        "updated": grid["updateTime"],
        # Dict comprehension: like a list comprehension, but builds a dict.
        "temp_f": {t: c_to_f(c) for t, c in temps_c.items()},
        "snow_in": {t: mm * MM_TO_IN for t, mm in
                    to_hourly(grid["snowfallAmount"]["values"], spread=True).items()},
        # Liquid precipitation (QPF), used to sanity-check the snowfall grid.
        "qpf_in": {t: mm * MM_TO_IN for t, mm in
                   to_hourly(grid["quantitativePrecipitation"]["values"], spread=True).items()},
        "sky_pct": to_hourly(grid["skyCover"]["values"]),
        # Snow level: the height (m -> ft) where snow turns to rain.
        "snow_level_ft": {t: m * M_TO_FT for t, m in
                          to_hourly((grid.get("snowLevel") or {}).get("values", [])).items()},
    }


def snow_horizon(fc):
    """How far out does the snowfall forecast really go?

    The snowfall grid always *extends* ~7 days, but NWS's official national
    snowfall product only covers 3 days, so later hours might be filler
    zeros. Test: count hours past day 3 where NWS forecasts precipitation
    while it's well below freezing, yet snowfall says 0. That can only
    happen if snowfall isn't really being forecast that far out.
    """
    now = datetime.now(timezone.utc)
    day3 = now + timedelta(hours=72)
    days_out = lambda t: round((t - now).total_seconds() / 86400, 1)
    snowy = [t for t, v in fc["snow_in"].items() if v > 0 and t >= now]
    suspect = [t for t, q in fc["qpf_in"].items()
               if t > day3 and q > 0.002 and fc["temp_f"].get(t, 99) < 28
               and fc["snow_in"].get(t, 0) == 0]
    return {
        "grid_days": days_out(max(fc["snow_in"])) if fc["snow_in"] else None,
        "last_snow_days": days_out(max(snowy)) if snowy else None,
        "suspect_hours": len(suspect),
    }


def daytime_cloud(sky, hours_list, tz, daytime):
    """Average sky cover during daylight hours. Clouds at night don't affect
    whether the sun bakes the snow, so we only look at daytime."""
    first, last = daytime
    vals = [sky[t] for t in hours_list if t in sky and first <= t.astimezone(tz).hour <= last]
    return round(sum(vals) / len(vals)) if vals else None


def snow_level_day(fc, hours, base_ft, min_qpf):
    """Snow level on one day, judged only in hours with precipitation.

    Returns {"wet_max_ft", "wet_min_ft", "rain_at_base"}, or None when NWS
    gives no snow level for that day. With no wet hours the heights are None
    and nothing is flagged: a high snow level only matters if it's
    precipitating.
    """
    levels = fc.get("snow_level_ft", {})
    have = [t for t in hours if t in levels]
    if not have:
        return None
    wet = [levels[t] for t in have if fc["qpf_in"].get(t, 0) >= min_qpf]
    top = round(max(wet), -2) if wet else None
    return {"wet_max_ft": top, "wet_min_ft": round(min(wet), -2) if wet else None,
            "rain_at_base": bool(wet) and base_ft is not None and max(wet) > base_ft}


def daily_summary(fc, tz_name, days, daytime, base_ft=None, min_qpf=0.01):
    """One row per local calendar day: high, low, snowfall, daytime cloud cover."""
    tz = ZoneInfo(tz_name)
    today = datetime.now(tz).date()
    rows = []
    for i in range(days):
        day = today + timedelta(days=i)
        hours = [t for t in fc["temp_f"] if t.astimezone(tz).date() == day]
        if not hours:
            break                      # forecast doesn't reach this far
        temps = [fc["temp_f"][t] for t in hours]
        snow_hours = [t for t in fc["snow_in"] if t.astimezone(tz).date() == day]
        rows.append({
            "date": day.isoformat(),
            "high_f": round(max(temps)),
            "low_f": round(min(temps)),
            # None (not 0) when NWS has no snowfall forecast that far out.
            "snow_in": round(sum(fc["snow_in"][t] for t in snow_hours), 1) if snow_hours else None,
            "cloud_pct": daytime_cloud(fc["sky_pct"], hours, tz, daytime),
            "snow_level": snow_level_day(fc, hours, base_ft, min_qpf),
        })
    return rows


def last_fresh_snow(fc, hours, min_snow_in):
    """The last forecast hour that ends a 2"+ snowfall (24-hour running total).

    Warmth *before* a storm doesn't matter for the surface you'll ski: the
    new snow buries it. So the outlook only judges warmth after this hour.
    """
    last = None
    for t in hours:
        recent = sum(fc["snow_in"].get(t - timedelta(hours=h), 0) for h in range(24))
        if recent >= min_snow_in and fc["snow_in"].get(t, 0) > 0:
            last = t
    return last


def window(fc, hours_ahead, tz_name, daytime, min_snow_in):
    """Forecast for the next N hours: snow, hours above 32°F, daytime cloud.

    hours_above_32 counts the whole window. after_snow repeats the warmth
    numbers for only the hours after the last forecast 2"+ snowfall (or the
    whole window if none is forecast); that's what the outlook label uses.
    """
    now = datetime.now(timezone.utc)
    end = now + timedelta(hours=hours_ahead)
    hours = sorted(t for t in fc["temp_f"] if now <= t < end)
    fresh = last_fresh_snow(fc, hours, min_snow_in)
    after = [t for t in hours if fresh is None or t > fresh]
    return {
        "hours": hours_ahead,
        "snow_in": round(sum(v for t, v in fc["snow_in"].items() if now <= t < end), 1),
        "hours_above_32": sum(1 for t in hours if fc["temp_f"][t] > 32),
        "cloud_pct": daytime_cloud(fc["sky_pct"], hours, ZoneInfo(tz_name), daytime),
        "fresh_snow_ends": fresh.isoformat() if fresh else None,
        "after_snow": {
            "hours_above_32": sum(1 for t in after if fc["temp_f"][t] > 32),
            "high_f": round(max(fc["temp_f"][t] for t in after)) if after else None,
            "cloud_pct": daytime_cloud(fc["sky_pct"], after, ZoneInfo(tz_name), daytime),
        },
    }
