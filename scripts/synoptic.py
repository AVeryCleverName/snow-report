"""
synoptic.py — weather-station data from the Synoptic Data API
(api.synopticdata.com), which collects ski-area, UDOT, NWS and university
stations, many of them right on the resorts, unlike SNOTEL.

    python3 scripts/synoptic.py find 41.216 -111.857 6   # stations near a point
    python3 scripts/synoptic.py show SBDU1,OGP           # latest readings

Used by fetch_snow.py for two things:
  * on-site snow depth (new snow), compared against SNOTEL for a week
    before any zone's main number switches over (see SYNOPTIC_* in config.py)
  * ridge-top wind (speed, gust, direction) for each zone

THE TOKEN IS SECRET: it comes from the SYNOPTIC_TOKEN environment variable
(a GitHub Secret in the workflow). It's only put in the request URL; never
print the URL. Errors are re-raised with the token blanked out.

ONE REQUEST AT A TIME: the free academic plan allows 1 simultaneous request.
This file only ever makes one call at a time (no threads), and several
stations go in one call ("stid=A,B,C") instead of one call each.

QUALITY CONTROL: every data request asks Synoptic to run all its QC checks
(qc_checks=all, which includes the advanced ones on our plan) and to drop
any reading a check flags (qc_remove_data=on), so a flagged value arrives
as a gap (None), never as a number.
"""

import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BASE = "https://api.synopticdata.com/v2/"
QC = {"qc": "on", "qc_checks": "all", "qc_remove_data": "on"}
COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
           "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


def token():
    return os.environ.get("SYNOPTIC_TOKEN", "").strip()


def get(path, params, tries=2):
    """One API call, parsed. Raises RuntimeError (token blanked) on failure."""
    secret = token()
    if not secret:
        raise RuntimeError("SYNOPTIC_TOKEN is not set")
    url = BASE + path + "?" + urllib.parse.urlencode(dict(params, token=secret))
    for attempt in range(1, tries + 1):
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                data = json.load(response)
            summary = data.get("SUMMARY", {})
            if summary.get("RESPONSE_CODE") != 1:
                raise RuntimeError(f'API said: {summary.get("RESPONSE_MESSAGE")}')
            return data
        except Exception as err:
            message = str(err).replace(secret, "***")
            if attempt == tries:
                raise RuntimeError(f"Synoptic {path}: {type(err).__name__}: {message}") from None
            print(f"  Synoptic: {message}, retrying")
            time.sleep(10)


def compass(deg):
    """225 -> "SW"."""
    return None if deg is None else COMPASS[round(deg / 22.5) % 16]


def num(v):
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def timeseries(stids, variables, minutes):
    """Recent readings for several stations, in ONE request.

    Returns {stid: {"name", "elev_ft", "lat", "lon",
                    "series": {"snow_depth": [(utc datetime, value), ...], ...}}}
    in English units (inches, °F, mph). QC-flagged readings are left out.
    A station that's offline is simply missing from the result.
    """
    data = get("stations/timeseries", dict(
        QC, stid=",".join(stids), vars=",".join(variables), recent=minutes,
        units="english,speed|mph", obtimezone="utc"))
    out = {}
    for st in data.get("STATION", []):
        obs = st.get("OBSERVATIONS", {})
        times = [datetime.fromisoformat(t.replace("Z", "+00:00")) for t in obs.get("date_time", [])]
        series = {}
        for var in variables:
            values = obs.get(f"{var}_set_1")
            if values:
                series[var] = [(t, num(v)) for t, v in zip(times, values) if num(v) is not None]
        out[st["STID"]] = {"name": st.get("NAME", st["STID"]).title(),
                           "elev_ft": round(num(st.get("ELEVATION")) or 0),
                           "lat": num(st.get("LATITUDE")), "lon": num(st.get("LONGITUDE")),
                           "series": series}
    return out


def hourly(points):
    """Sub-hourly readings -> one per hour (the last in each hour), so the
    same counting rules as SNOTEL's hourly data apply (smoothing, 2" rises)."""
    by_hour = {}
    for t, v in points:
        by_hour[t.replace(minute=0, second=0, microsecond=0)] = v
    return sorted(by_hour.items())


def despike(points, jump):
    """Drop single-hour spikes QC let through: a reading more than `jump`
    inches away from BOTH neighbors, in the same direction (e.g. 28, 15, 30
    when something passes under the sensor). Real snowfall doesn't go up
    and come straight back down."""
    keep = []
    for i, (t, v) in enumerate(points):
        if 0 < i < len(points) - 1:
            a, b = points[i - 1][1], points[i + 1][1]
            if (v - a > jump and v - b > jump) or (a - v > jump and b - v > jump):
                continue
        keep.append((t, v))
    return keep


def latest_wind(series, now, max_age_min=90):
    """Latest wind reading, plus the peak gust over the last 24 hours, or None.

    The gust shown with the reading is the highest in the last hour: one
    10-minute report can miss the gust that matters.
    """
    speeds = series.get("wind_speed", [])
    if not speeds or (now - speeds[-1][0]).total_seconds() / 60 > max_age_min:
        return None
    when, speed = speeds[-1]
    gusts = series.get("wind_gust", [])
    hour = [g for t, g in gusts if (when - t).total_seconds() <= 3600]
    day = [(g, t) for t, g in gusts if (when - t).total_seconds() <= 86400]
    dirs = series.get("wind_direction", [])
    direction = dirs[-1][1] if dirs and (when - dirs[-1][0]).total_seconds() <= 3600 else None
    peak = max(day) if day else None
    return {"time": when.isoformat(), "speed_mph": round(speed),
            "gust_mph": round(max(hour)) if hour else None,
            "dir_deg": None if direction is None else round(direction), "dir": compass(direction),
            "peak_gust_24h_mph": round(peak[0]) if peak else None,
            "peak_gust_24h_time": peak[1].isoformat() if peak else None}


# --- Command line: find stations, show readings --------------------------------

def find(lat, lon, miles):
    """Print active stations within `miles` that report snow depth or wind."""
    for var in ("snow_depth", "wind_speed"):
        data = get("stations/metadata", {"radius": f"{lat},{lon},{miles}", "vars": var,
                                          "status": "active", "complete": 1})
        print(f"\n{var} — within {miles} mi of {lat},{lon}")
        rows = sorted(data.get("STATION", []), key=lambda s: num(s.get("DISTANCE")) or 0)
        for s in rows:
            end = (s.get("PERIOD_OF_RECORD") or {}).get("end", "")[:10]
            print(f'  {s["STID"]:<8} {num(s.get("DISTANCE")):5.1f} mi  {num(s.get("ELEVATION")) or 0:6.0f} ft  '
                  f'net {s.get("MNET_ID", "?"):>4}  last {end}  {s.get("NAME", "")}')


if __name__ == "__main__":
    if len(sys.argv) >= 5 and sys.argv[1] == "find":
        find(float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4]))
    elif len(sys.argv) == 3 and sys.argv[1] == "show":
        now = datetime.now(timezone.utc)
        res = timeseries(sys.argv[2].split(","), ["snow_depth", "air_temp", "wind_speed",
                                                  "wind_gust", "wind_direction"], 24 * 60)
        for stid, st in res.items():
            print(f'{stid} {st["name"]} {st["elev_ft"]} ft')
            for var, pts in st["series"].items():
                print(f"  {var}: {len(pts)} readings, last {pts[-1] if pts else None}")
            print("  wind:", latest_wind(st["series"], now))
    else:
        print(__doc__)
