"""
fetch_snow.py — pull SNOTEL data for the Utah zones and write site/data.json.

Run it from the project folder with:   python3 scripts/fetch_snow.py

PYTHON NOTE: A triple-quoted string at the top of a file is a "docstring" —
documentation for humans. Python ignores it when running.
"""

# --- Imports: pulling in code from elsewhere --------------------------------
# These all come with Python (the "standard library"), so nothing to install.
import json                      # convert between JSON text and Python dicts/lists
import statistics                # for median()
import urllib.parse              # build safe URLs (escapes spaces, commas, etc.)
import urllib.request            # make HTTP requests (download data)
from datetime import datetime, timedelta, timezone
from pathlib import Path         # nicer way to work with file paths

import config                    # our own config.py, sitting next to this file

AWDB_URL = "https://wcc.sc.egov.usda.gov/awdbRestApi/services/v1/data"

# SNOTEL reports times in local *standard* time all year (no daylight saving).
# Utah is UTC-7 (Mountain Standard Time).
MST = timezone(timedelta(hours=-7))

# Path(__file__) is this script's location; .parent.parent is the project root.
ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "site" / "data.json"


# --- Step 1: download ----------------------------------------------------------

def fetch_snotel(triplets, days=8):
    """Download hourly depth, SWE, and temperature for a list of stations.

    Returns a dict shaped like:
        {"766:UT:SNTL": {"SNWD": [(datetime, value), ...], "WTEQ": [...], ...}}
    """
    now = datetime.now(MST)
    params = {
        "stationTriplets": ",".join(triplets),   # join list into "a,b,c"
        "elements": "SNWD,WTEQ,TOBS",
        "duration": "HOURLY",
        # strftime formats a datetime as text, e.g. "2026-12-02 08:00"
        "beginDate": (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M"),
        "endDate": now.strftime("%Y-%m-%d %H:%M"),
    }
    url = AWDB_URL + "?" + urllib.parse.urlencode(params)

    # "with" automatically closes the connection when the block finishes.
    with urllib.request.urlopen(url, timeout=60) as response:
        raw = json.load(response)

    result = {}
    for station in raw:                          # loop over each station
        series = {}
        for element in station.get("data", []):
            code = element["stationElement"]["elementCode"]   # "SNWD", etc.
            points = []
            for v in element.get("values", []):
                # Some hours are missing a value — skip those.
                if v.get("value") is None:
                    continue
                when = datetime.strptime(v["date"], "%Y-%m-%d %H:%M").replace(tzinfo=MST)
                points.append((when, float(v["value"])))
            series[code] = points
        result[station["stationTriplet"]] = series
    return result


# --- Step 2: analyze one station ---------------------------------------------

def smooth(values):
    """Replace each value with the median of itself and its neighbors.

    Why: snow-depth sensors wobble ±1" and sometimes spike for a single hour
    (a bird, a blowing-snow plume). A 3-point median erases one-hour blips
    without blurring real snowfall, which builds over many hours.
    """
    out = []
    for i in range(len(values)):
        window = values[max(0, i - 1): i + 2]    # slice: the value and neighbors
        out.append(statistics.median(window))
    return out


def new_snow(depth_points, hours):
    """Estimate new snow over the last `hours` hours from snow-depth readings.

    We can't just do (depth now - depth 24h ago): new snow settles and
    compacts, so a 10" storm can leave depth only 6" higher. Instead we find
    the biggest *rise* in (smoothed) depth inside the window — the lowest
    point before the peak, up to the peak.
    """
    if not depth_points:
        return None
    latest = depth_points[-1][0]
    start = latest - timedelta(hours=hours)
    # List comprehension: build a list from another list, with a filter.
    window = [value for (when, value) in depth_points if when >= start]
    if len(window) < 2:
        return None

    smoothed = smooth(window)
    biggest_rise = 0
    lowest_so_far = smoothed[0]
    for value in smoothed:
        lowest_so_far = min(lowest_so_far, value)
        biggest_rise = max(biggest_rise, value - lowest_so_far)

    # Rises under 1" are sensor noise, not snow.
    return round(biggest_rise) if biggest_rise >= 1 else 0


def change_over(points, hours):
    """Simple difference: latest value minus the value `hours` ago."""
    if not points:
        return None
    latest_time, latest_value = points[-1]
    start = latest_time - timedelta(hours=hours)
    earlier = [value for (when, value) in points if when >= start]
    return round(latest_value - earlier[0], 2) if earlier else None


def find_glitches(depth_points, swe_points):
    """Return a list of human-readable warnings about suspicious data."""
    flags = []

    # Check 1: huge one-hour jumps in depth (up OR down).
    for (t1, d1), (t2, d2) in zip(depth_points, depth_points[1:]):
        # zip pairs each reading with the next one: (r0,r1), (r1,r2), ...
        if t2 - t1 <= timedelta(hours=1) and abs(d2 - d1) > config.MAX_HOURLY_JUMP_IN:
            flags.append(
                f'Depth jumped {d2 - d1:+.0f}" in one hour '
                f'({t2.strftime("%a %-I%p").lower()})'
            )

    # Check 2: depth went up a lot but the water content barely moved.
    # Real snow always adds *some* water; a depth rise without SWE is usually
    # a sensor problem (or just wind drifting snow onto the sensor).
    depth_gain = new_snow(depth_points, 24) or 0
    swe_gain = change_over(swe_points, 24)
    if (swe_gain is not None and depth_gain >= config.DEPTH_WITHOUT_SWE_IN
            and swe_gain < config.MIN_SWE_FOR_DEPTH_IN):
        flags.append(f'Depth +{depth_gain}" in 24h but SWE only +{swe_gain}"')

    return flags


def analyze_station(station, series):
    """Turn raw readings into the numbers the web page shows."""
    depth = series.get("SNWD", [])
    swe = series.get("WTEQ", [])
    temp = series.get("TOBS", [])

    # Conditional expression: X if condition else Y
    last_depth = depth[-1] if depth else None
    return {
        "name": station["name"],
        "triplet": station["triplet"],
        "elev_ft": station["elev_ft"],
        "updated": last_depth[0].isoformat() if last_depth else None,
        "depth_in": last_depth[1] if last_depth else None,
        "temp_f": temp[-1][1] if temp else None,
        "new_24h": new_snow(depth, 24),
        "new_48h": new_snow(depth, 48),
        "new_7d": new_snow(depth, 24 * 7),
        "swe_24h": change_over(swe, 24),
        "flags": find_glitches(depth, swe),
    }


# --- Step 3: combine stations into zones --------------------------------------

def average(stations, key):
    """Average one field across stations, skipping missing and flagged ones."""
    good = [s[key] for s in stations if s[key] is not None and not s["flags"]]
    if not good:   # every station flagged? fall back to using them anyway
        good = [s[key] for s in stations if s[key] is not None]
    return round(sum(good) / len(good), 1) if good else None


def build_report():
    # Gather every station triplet from every zone into one list,
    # so we can download them all in a single request.
    triplets = [s["triplet"] for zone in config.ZONES for s in zone["stations"]]
    raw = fetch_snotel(triplets)

    zones = []
    for zone in config.ZONES:
        stations = [analyze_station(s, raw.get(s["triplet"], {})) for s in zone["stations"]]
        zones.append({
            "id": zone["id"],
            "name": zone["name"],
            "new_24h": average(stations, "new_24h"),
            "new_48h": average(stations, "new_48h"),
            "new_7d": average(stations, "new_7d"),
            "depth_in": average(stations, "depth_in"),
            "temp_f": average(stations, "temp_f"),
            "stations": stations,
        })

    return {
        "generated": datetime.now(timezone.utc).isoformat(),
        "zones": zones,
    }


# This block only runs when you execute the file directly (not when another
# file imports it). It's the standard "main entry point" pattern in Python.
if __name__ == "__main__":
    report = build_report()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, indent=2))
    print(f"Wrote {OUTPUT}")
    for z in report["zones"]:
        print(f'  {z["name"]:<18} 24h {z["new_24h"]}"  48h {z["new_48h"]}"  '
              f'7d {z["new_7d"]}"  depth {z["depth_in"]}"  {z["temp_f"]}°F')
