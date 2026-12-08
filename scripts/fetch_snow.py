"""
fetch_snow.py — pull SNOTEL data for the Utah zones and write site/data.json.

Run it from the project folder with:   python3 scripts/fetch_snow.py

PYTHON NOTE: A triple-quoted string at the top of a file is a "docstring" —
documentation for humans. Python ignores it when running.
"""

# --- Imports: pulling in code from elsewhere --------------------------------
# These all come with Python (the "standard library"), so nothing to install.
import json                      # convert between JSON text and Python dicts/lists
import math                      # for floor()
import os                        # read environment variables
import statistics                # for median()
import time                      # sleep() between retries
import urllib.error              # the errors urllib raises (HTTPError, URLError)
import urllib.parse              # build safe URLs (escapes spaces, commas, etc.)
import urllib.request            # make HTTP requests (download data)
from datetime import datetime, timedelta, timezone
from pathlib import Path         # nicer way to work with file paths
from zoneinfo import ZoneInfo    # local days (America/Denver) for the track record

import config                    # our own config.py, sitting next to this file
import future_snow               # our own future_snow.py: the future-snow chart
import nws                       # our own nws.py: National Weather Service forecasts
import openmeteo                 # our own openmeteo.py: long-range model snowfall
import roads                     # our own roads.py: UDOT road status
import synoptic                  # our own synoptic.py: on-mountain snow and ridge wind
import track_record              # our own track_record.py: forecast vs. what fell

AWDB_URL = "https://wcc.sc.egov.usda.gov/awdbRestApi/services/v1/data"

# SNOTEL reports times in local *standard* time all year (no daylight saving).
# Utah is UTC-7 (Mountain Standard Time).
MST = timezone(timedelta(hours=-7))

# Path(__file__) is this script's location; .parent.parent is the project root.
ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "site" / "data.json"
SNAPSHOTS = ROOT / "state" / "forecasts"   # one saved forecast per day
COMPARE_LOG = ROOT / "state" / "synoptic_compare.csv"   # Synoptic vs SNOTEL new snow
BOARD_DAILY = ROOT / "state" / "board_daily.json"        # measured board snow per zone per day

# Bump this whenever the weather part of data.json changes shape, so a run
# never reuses an old-format copy from the live site.
DATA_VERSION = 6


# --- Step 1: download ----------------------------------------------------------

def season_start(now):
    """Oct 1 of the current snow season (the 'water year' starts Oct 1)."""
    year = now.year if now.month >= 10 else now.year - 1
    return datetime(year, 10, 1, tzinfo=MST)


def get_json(params, attempts=3):
    """Call the AWDB API with the given query parameters and return parsed JSON.

    AWDB has frequent short outages (504 Gateway Time-out, 502, 500, or no
    answer at all), so a failed call is tried up to `attempts` times, waiting
    a little longer each time. A 4xx error (a bad request) is never retried:
    trying again wouldn't change the answer.
    """
    url = AWDB_URL + "?" + urllib.parse.urlencode(params)
    for attempt in range(1, attempts + 1):
        try:
            # "with" automatically closes the connection when the block finishes.
            with urllib.request.urlopen(url, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as err:
            if err.code < 500 or attempt == attempts:
                raise
            print(f"  AWDB: HTTP {err.code}, retrying (attempt {attempt} of {attempts})")
        except (urllib.error.URLError, TimeoutError) as err:
            if attempt == attempts:
                raise
            print(f"  AWDB: {err}, retrying (attempt {attempt} of {attempts})")
        time.sleep(10 * attempt)       # wait 10s, then 20s


def fetch_hourly(triplets, since, now):
    """Download hourly depth, SWE, and temperature for a list of stations.

    Returns a dict shaped like:
        {"766:UT:SNTL": {"SNWD": [(datetime, value), ...], "WTEQ": [...], ...}}
    """
    raw = get_json({
        "stationTriplets": ",".join(triplets),   # join list into "a,b,c"
        "elements": "SNWD,WTEQ,TOBS",
        "duration": "HOURLY",
        # strftime formats a datetime as text, e.g. "2026-12-02 08:00"
        "beginDate": since.strftime("%Y-%m-%d %H:%M"),
        "endDate": now.strftime("%Y-%m-%d %H:%M"),
    })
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


def fetch_swe_medians(triplets, now):
    """Latest daily SWE and its 1991-2020 median for each station.

    Adding centralTendencyType=MEDIAN makes AWDB include a "median" next to
    each daily value: the median SWE for that calendar day over 30 years.
    Returns {"766:UT:SNTL": (swe_today, median_today), ...}
    """
    raw = get_json({
        "stationTriplets": ",".join(triplets),
        "elements": "WTEQ",
        "duration": "DAILY",
        "beginDate": (now - timedelta(days=5)).strftime("%Y-%m-%d"),
        "endDate": now.strftime("%Y-%m-%d"),
        "centralTendencyType": "MEDIAN",
    })
    result = {}
    for station in raw:
        for element in station.get("data", []):
            # Keep the most recent day that has both a value and a median.
            for v in element.get("values", []):
                if v.get("value") is not None and v.get("median") is not None:
                    result[station["stationTriplet"]] = (v["value"], v["median"])
    return result


# --- Step 2: analyze one station ---------------------------------------------

def smooth(values):
    """Replace each value with the median of itself and its neighbors.

    Why: snow-depth sensors wobble ±1" and sometimes spike for a single hour
    (a bird, a blowing-snow plume). A rolling median erases short blips
    without blurring real snowfall, which builds over many hours.
    """
    half = config.SMOOTH_HOURS // 2     # // is whole-number division: 3 // 2 == 1
    out = []
    for i in range(len(values)):
        window = values[max(0, i - half): i + half + 1]   # the value and neighbors
        out.append(statistics.median(window))
    return out


def rise_segments(points):
    """Find every rise in (smoothed) depth that is at least MIN_RISE_IN.

    Picture the depth line going up during a storm, then sagging as snow
    settles, then going up again in the next storm. We follow the line and,
    every time it stops rising, record the climb from its low point to its
    peak, and when the peak happened (= when that snowfall ended).
    Settling and melt (the downhill parts) are ignored, which is why this
    estimates *snowfall*, not change in depth.

    Returns a list, oldest first, like:
        [{"start": datetime, "end": datetime, "inches": 6.0,
          "hourly": [(datetime, 0.5), (datetime, 1.0), ...]}, ...]
    "hourly" is how much each hour added during the climb (for chart bars).
    """
    if len(points) < 2:
        return []
    times = [when for (when, value) in points]
    values = smooth([value for (when, value) in points])
    segments = []

    def record():
        if high - low >= config.MIN_RISE_IN:
            segments.append({"start": low_time, "end": peak_time,
                             "inches": high - low, "hourly": climb})

    low = high = values[0]
    low_time = peak_time = times[0]
    climb = []                             # (time, inches added) during this climb
    for when, v in zip(times[1:], values[1:]):
        if v > high:
            climb.append((when, v - high))
            high, peak_time = v, when      # still climbing: new peak
        elif v < high:
            record()                       # the climb just ended: keep it if big enough
            low = high = v                 # start watching for the next climb
            low_time = peak_time = when
            climb = []
        # v == high: flat, keep watching
    record()                               # a climb still in progress (still snowing)
    return segments


def sum_of_rises(points):
    """Total snowfall estimate: add up all the rises."""
    return round(sum(seg["inches"] for seg in rise_segments(points)))


def since(points, hours):
    """Only the readings from the last `hours` hours (counted from the newest)."""
    if not points:
        return []
    start = points[-1][0] - timedelta(hours=hours)
    # List comprehension: build a list from another list, with a filter.
    return [(when, value) for (when, value) in points if when >= start]


def new_snow(depth_points, hours):
    """New snow over the last `hours` hours: the sum of rises in that window."""
    window = since(depth_points, hours)
    if len(window) < 2:
        return None
    return sum_of_rises(window)


def change_over(points, hours):
    """Simple difference: latest value minus the value `hours` ago."""
    window = since(points, hours)
    return round(window[-1][1] - window[0][1], 2) if window else None


def density(new_in, swe_in):
    """Snow-to-liquid ratio: how many inches of snow per inch of water.

    Only meaningful when enough snow fell; with 1" of snow, a 0.1" SWE sensor
    wobble would swing the ratio from 10:1 to infinity.
    """
    if new_in is None or swe_in is None or new_in < config.DENSITY_MIN_NEW_IN or swe_in <= 0:
        return None
    return {
        "ratio": round(new_in / swe_in),            # e.g. 15 means 15:1
        "pct": round(swe_in / new_in * 100, 1),     # same thing as % water
    }


def find_glitches(depth_points, swe_points):
    """Return a list of human-readable warnings about suspicious data this week."""
    flags = []
    recent = since(depth_points, 24 * 7)

    # Check 1: huge one-hour jumps in depth (up OR down).
    for (t1, d1), (t2, d2) in zip(recent, recent[1:]):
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


def since_last_snow(depth, temps, now):
    """What has the air done since the last snowfall of 2"+?

    Finds the most recent qualifying rise in depth, then looks at every
    hourly SNOTEL temperature reading after it ended.
    """
    storms = [seg for seg in rise_segments(depth)
              if seg["inches"] >= config.QUALITY_SNOWFALL_MIN_IN]
    if not storms:
        return None
    last = storms[-1]                       # [-1] = the last item in a list
    after = [temp for (when, temp) in temps if when > last["end"]]
    return {
        "ended": last["end"].isoformat(),
        "inches": round(last["inches"]),
        "days_since": round((now - last["end"]).total_seconds() / 86400, 1),
        "high_f": round(max(after)) if after else None,
        "hours_above_32": sum(1 for temp in after if temp > 32),
    }


def classify(hours_above_32, high_f):
    """Turn warmth into one of three labels, using thresholds from config.py."""
    if hours_above_32 is None:
        return None
    if (hours_above_32 <= config.COLD_MAX_HOURS_ABOVE_32
            and (high_f is None or high_f <= config.COLD_MAX_HIGH_F)):
        return "Stayed cold"
    if (hours_above_32 >= config.MELT_FREEZE_MIN_HOURS_ABOVE_32
            or (high_f is not None and high_f >= config.MELT_FREEZE_MIN_HIGH_F)):
        return "Melt-freeze likely"
    return "Some warming"


def analyze_station(station, series, swe_median, now):
    """Turn raw readings into the numbers the web page shows."""
    depth = series.get("SNWD", [])
    swe = series.get("WTEQ", [])
    temp = series.get("TOBS", [])

    new_24h = new_snow(depth, 24)
    swe_24h = change_over(swe, 24)

    # swe_median is a (today, median) pair, or None if the API had none.
    swe_now, median = swe_median if swe_median else (None, None)
    pct = round(swe_now / median * 100) if swe_now is not None and median else None

    # Conditional expression: X if condition else Y
    last_depth = depth[-1] if depth else None
    return {
        "name": station["name"],
        "triplet": station["triplet"],
        "elev_ft": station["elev_ft"],
        "base": station.get("base", False),     # .get returns False if key missing
        "updated": last_depth[0].isoformat() if last_depth else None,
        "depth_in": last_depth[1] if last_depth else None,
        "temp_f": temp[-1][1] if temp else None,
        "new_24h": new_24h,
        "new_48h": new_snow(depth, 48),
        "new_7d": new_snow(depth, 24 * 7),
        "season_est_in": sum_of_rises(depth),
        "since_snow": since_last_snow(depth, temp, now),
        "swe_in": swe_now,
        "swe_median_in": median,
        "pct_median": pct,
        "swe_24h": swe_24h,
        "density": density(new_24h, swe_24h),
        "flags": find_glitches(depth, swe),
        # Keep the raw week of depth for the zone sparkline (removed before saving).
        "_week": since(depth, 24 * 7),
        "_depth": depth,     # raw series for the temperature chart (removed before saving)
        "_temp": temp,
    }


# --- Step 3: combine stations into zones --------------------------------------

def trusted(stations, key):
    """Stations with a value for `key`, skipping flagged ones when possible."""
    good = [s for s in stations if s[key] is not None and not s["flags"]]
    return good or [s for s in stations if s[key] is not None]


def average(stations, key):
    """Average one field across stations, skipping missing and flagged ones."""
    good = [s[key] for s in trusted(stations, key)]
    return round(sum(good) / len(good), 1) if good else None


def best(stations, key):
    """The station with the most of `key`, e.g. the most new snow in 24h."""
    good = trusted(stations, key)
    if not good:
        return None
    # max() with key=... picks the item whose s[key] is largest.
    top = max(good, key=lambda s: s[key])
    return {"value": top[key], "station": top["name"]}


def zone_pct_median(stations):
    """% of median for the zone = total SWE / total median SWE across stations.

    Summing first (instead of averaging each station's %) stops a station
    with a tiny early-season median, where 0.2" vs 0.1" = 200%, from
    dominating the zone number.

    Returns (percent, [names of stations used]) so the page can say
    "Snowbird only" when just one station has a 30-year median.
    """
    used = [s for s in stations if s["swe_in"] is not None and s["swe_median_in"]]
    total_median = sum(s["swe_median_in"] for s in used)
    if not total_median:
        return None, []
    pct = round(sum(s["swe_in"] for s in used) / total_median * 100)
    return pct, [s["name"] for s in used]


def fetch_zone_forecast(zone):
    """Raw hourly NWS forecast for the zone, or None if NWS is down (it happens).

    try/except means: attempt this, and if anything goes wrong, run the
    except block instead of crashing. That way an NWS outage still lets the
    SNOTEL part of the page update.
    """
    point = zone["forecast_point"]
    try:
        if zone.get("grid"):                 # pinned to one grid cell (Snowbasin)
            return nws.fetch_grid(zone["grid"])
        return nws.fetch_forecast(point["lat"], point["lon"])
    except Exception as err:
        print(f'  ! NWS forecast failed for {zone["name"]}: {err}')
        return None


def summarize_zone_forecast(fc, base_ft=None):
    """Daily rows, outlooks, and horizon check from the raw forecast.
    base_ft: the zone's resort base, for the snow-level flag."""
    if fc is None:
        return None
    days = nws.daily_summary(fc, config.TIMEZONE, config.FORECAST_DAYS, config.DAYTIME_HOURS,
                             base_ft, config.SNOW_LEVEL_MIN_QPF_IN)
    return {
        "grid_elev_ft": fc["grid_elev_ft"],
        "updated": fc["updated"],
        "days": days,
        "outlook": [outlook(fc, hours, config.TIMEZONE) for hours in config.OUTLOOK_HOURS],
        "horizon": nws.snow_horizon(fc),
    }


def outlook(fc, hours, tz):
    """Forecast snow-quality outlook for the next `hours` hours.

    Shared by the Utah zones and the watch list so both use the same rules.
    """
    w = nws.window(fc, hours, tz, config.DAYTIME_HOURS, config.QUALITY_SNOWFALL_MIN_IN)
    after = w["after_snow"]
    if w["fresh_snow_ends"] and after["high_f"] is None:
        w["label"] = "Fresh snow"      # still snowing at the end of the window
    else:
        w["label"] = classify(after["hours_above_32"], after["high_f"])
    w["sunny"] = after["cloud_pct"] is not None and after["cloud_pct"] < config.SUNNY_MAX_CLOUD_PCT
    return w


def long_range(resort, elev_ft):
    """Open-Meteo model snowfall for days 4-7 (today = day 1), or None.

    Display only. It's a separate try/except so a failure here never
    hides the NWS forecast, which matters more.
    """
    first, last = config.LONG_RANGE_DAYS
    try:
        days = openmeteo.daily_snowfall(resort["lat"], resort["lon"], resort["tz"],
                                        elev_ft=elev_ft, days=last)
    except Exception as err:
        print(f'  ! Open-Meteo failed for {resort["name"]}: {err}')
        return None
    days = days[first - 1:last]          # list slice: day 4 is index 3
    known = [d["snow_in"] for d in days if d["snow_in"] is not None]
    return {"days": days, "total_in": round(sum(known), 1) if known else None,
            "source": "Open-Meteo", "elev_ft": elev_ft}


def fetch_resort_forecast(r):
    """A watch-list resort's hourly forecast: its NWS grid cell, or, outside
    the US, the Open-Meteo model named in config ("model"). Same shape
    either way, so everything after this treats them alike."""
    if r.get("model"):
        return openmeteo.hourly_forecast(r["lat"], r["lon"], r["model"], r["elev_ft"],
                                         r.get("snow_ratio") or config.FUTURE_SNOW_RATIO)
    return nws.fetch_grid(r["grid"])


def build_watch_list():
    """Forecast summary for each watch-list resort, most forecast snow first."""
    resorts = []
    for r in config.WATCH_LIST:
        entry = {key: r.get(key) for key in ("id", "name", "region", "grid", "base_ft", "summit_ft")}
        # Where the main forecast comes from: "NWS", or a model ("GEM") with
        # a longer description for the card.
        entry["source"] = r.get("model_label", "NWS")
        entry["source_long"] = r.get("source", "National Weather Service")
        entry["alerts"] = r.get("alerts", True)     # storm alerts on (see config.py)
        try:
            fc = fetch_resort_forecast(r)
        except Exception as err:
            print(f'  ! {entry["source"]} forecast failed for {r["name"]}: {err}')
            entry["forecast"] = None
            resorts.append(entry)
            continue                       # skip to the next resort
        window = outlook(fc, config.WATCH_DAYS * 24, r["tz"])
        entry["forecast"] = {
            "grid_elev_ft": fc["grid_elev_ft"],
            "updated": fc["updated"],
            "snow_total_in": window["snow_in"],
            # Next 3 days (ALERT_HOURS) snowfall, what alerts.py checks.
            "alert_window_in": nws.window(fc, config.ALERT_HOURS, r["tz"], config.DAYTIME_HOURS,
                                          config.QUALITY_SNOWFALL_MIN_IN)["snow_in"],
            "days": nws.daily_summary(fc, r["tz"], config.WATCH_DAYS, config.DAYTIME_HOURS),
            "outlook": window,
            # The horizon check looks for NWS filler zeros; a model has none.
            "horizon": nws.snow_horizon(fc) if not r.get("model") else {"suspect_hours": 0},
        }
        entry["long_range"] = long_range(r, fc["grid_elev_ft"])
        # No station here, so models are adjusted to the NWS grid cell's height.
        entry["future"] = future_snow.build(fc, r["lat"], r["lon"], r["tz"], fc["grid_elev_ft"],
                                            "NWS grid height" if not r.get("model") else "mid-mountain",
                                            r.get("snow_ratio"), source=entry["source"])
        resorts.append(entry)

    # Sort: most forecast snow on top. Resorts with no forecast go last (-1).
    # sort(key=...) sorts by whatever the key function returns for each item.
    resorts.sort(key=lambda e: e["forecast"]["snow_total_in"] if e["forecast"] else -1,
                 reverse=True)
    return resorts


def sparkline(stations, step_hours=3):
    """Average depth across the zone's stations, one point every 3 hours.

    Stations report at the same hourly timestamps, so we group readings by
    time, average each group, smooth, and keep every 3rd hour to keep the
    file small.
    """
    by_time = {}                                   # {datetime: [depths]}
    for s in stations:
        for when, value in s["_week"]:
            by_time.setdefault(when, []).append(value)
    times = sorted(by_time)
    if not times:
        return None
    # Only use hours where every station reported, so the line doesn't jump
    # when one station drops out.
    full = [t for t in times if len(by_time[t]) == len(stations)] or times
    avg = smooth([sum(by_time[t]) / len(by_time[t]) for t in full])
    keep = range(0, len(full), step_hours)
    # Each point's real time, for the page's readout. Counting 3 hours per
    # point from the start would drift wherever a reading is missing.
    return {"start": full[0].isoformat(), "step_hours": step_hours,
            "times": [full[i].isoformat() for i in keep],
            "depth_in": [round(avg[i], 1) for i in keep]}


def bin_snow(hourly, now, bin_hours):
    """Group (time, inches) into fixed bins (e.g. 6 hours) for chart bars.

    Bins are counted in hours from now: -6 means "6 to 0 hours ago",
    0 means "the next 6 hours". math.floor rounds down, even for negatives
    (-0.5 -> -1), so every hour lands in exactly one bin.
    """
    bins = {}
    for when, inches in hourly:
        start = math.floor((when - now).total_seconds() / 3600 / bin_hours) * bin_hours
        bins[start] = bins.get(start, 0) + inches
    return [[start, round(total, 1)] for start, total in sorted(bins.items()) if total >= 0.1]


def chart_data(base, fc, now):
    """Data for the zone's temperature chart, in hours relative to now.

    Observed: SNOTEL hourly temps at the base station, starting 6 hours
    before the last 2"+ snowfall began (so its bars show), but never more
    than CHART_MAX_DAYS_BACK. Forecast: NWS hourly temps and snowfall for
    the next CHART_DAYS_AHEAD days.
    """
    hours_from_now = lambda t: round((t - now).total_seconds() / 3600, 1)
    storms = [seg for seg in rise_segments(base["_depth"])
              if seg["inches"] >= config.QUALITY_SNOWFALL_MIN_IN]
    earliest = now - timedelta(days=config.CHART_MAX_DAYS_BACK)
    start = max(earliest, storms[-1]["start"] - timedelta(hours=6)) if storms else earliest

    observed_snow = [(t, inches) for seg in storms for (t, inches) in seg["hourly"] if t >= start]
    chart = {
        "now": now.isoformat(),
        "start_h": hours_from_now(start),
        "end_h": config.CHART_DAYS_AHEAD * 24,
        "station": base["name"],
        "bin_hours": config.CHART_SNOW_BIN_HOURS,
        "obs_temp": [[hours_from_now(t), round(v, 1)] for t, v in base["_temp"] if t >= start],
        "obs_snow": bin_snow(observed_snow, now, config.CHART_SNOW_BIN_HOURS),
        "fc_temp": [],
        "fc_snow": [],
    }
    if fc:
        end = now + timedelta(days=config.CHART_DAYS_AHEAD)
        chart["fc_temp"] = [[hours_from_now(t), round(v, 1)]
                            for t, v in sorted(fc["temp_f"].items()) if now <= t <= end]
        chart["fc_snow"] = bin_snow([(t, v) for t, v in fc["snow_in"].items() if now <= t < end],
                                    now, config.CHART_SNOW_BIN_HOURS)
        chart["grid_elev_ft"] = fc["grid_elev_ft"]
    return chart


def build_zone(zone, stations, now):
    base = next((s for s in stations if s["base"]), stations[0])   # first match
    fc = fetch_zone_forecast(zone)
    zone_24h = average(stations, "new_24h")
    pct, pct_from = zone_pct_median(stations)

    # Snow quality is judged at the base station, the same one the base
    # depth comes from, so the numbers on the card all describe one place.
    since = base["since_snow"]
    quality = None
    if since:
        quality = dict(since, station=base["name"],
                       label=classify(since["hours_above_32"], since["high_f"]))
    return {
        "id": zone["id"],
        "name": zone["name"],
        "short": zone.get("short", zone["name"]),
        "note": zone.get("note"),
        "stations_away": zone.get("stations_away"),
        "new_24h": zone_24h,
        "new_48h": average(stations, "new_48h"),
        "new_7d": average(stations, "new_7d"),
        "best": {key: best(stations, key) for key in ("new_24h", "new_48h", "new_7d")},
        "base": {"depth_in": base["depth_in"], "station": base["name"], "elev_ft": base["elev_ft"]},
        "pct_median": pct,
        "pct_from": pct_from,
        "quality": quality,
        "forecast": summarize_zone_forecast(fc, zone.get("resort_base_ft")),
        "resort_base_ft": zone.get("resort_base_ft"),
        "chart": chart_data(base, fc, now),
        # Models are adjusted to the base station's height, at its location.
        "future": future_snow.build(fc, zone["forecast_point"]["lat"], zone["forecast_point"]["lon"],
                                    config.TIMEZONE, base["elev_ft"], f'{base["name"]} station'),
        "season_est_in": average(stations, "season_est_in"),
        "density": density(zone_24h, average(stations, "swe_24h")),
        "temp_f": average(stations, "temp_f"),
        "spark": sparkline(stations),
        "flagged": any(s["flags"] for s in stations),
        "stations": stations,
    }


def synoptic_station(stid, info, mi):
    """New snow at one Synoptic station, with the same counting rules as SNOTEL."""
    depth = synoptic.despike(synoptic.hourly(info["series"].get("snow_depth", [])) if info else [],
                             config.MAX_HOURLY_JUMP_IN)
    last = depth[-1] if depth else None
    return {"stid": stid, "name": info["name"] if info else stid,
            "elev_ft": info["elev_ft"] if info else None, "mi": mi,
            "updated": last[0].isoformat() if last else None,
            "depth_in": round(last[1], 1) if last else None,
            "new_24h": new_snow(depth, 24), "new_48h": new_snow(depth, 48),
            "new_7d": new_snow(depth, 24 * 7),
            "flags": find_glitches(depth, [])}


def board_rises(points):
    """rise_segments for a snow board: rises of BOARD_MIN_RISE_IN count."""
    saved, config.MIN_RISE_IN = config.MIN_RISE_IN, config.BOARD_MIN_RISE_IN
    try:
        return rise_segments(points)
    finally:
        config.MIN_RISE_IN = saved


def board_series(info):
    """A board's readings, one per hour, single-hour spikes removed."""
    return synoptic.despike(synoptic.hourly(info["series"].get("snow_interval", [])) if info else [],
                            config.MAX_HOURLY_JUMP_IN)


def board_daily(series_list, tz, today):
    """Measured board snow per complete local day, averaged across boards.

    Only whole days: a board's first (partial) day in the fetched window and
    today are left out. {date: inches}, for the forecast track record.
    """
    full = []
    for pts in series_list:
        if not pts:
            continue
        first = pts[0][0].astimezone(tz).date()
        days = track_record.daily_measured([pts], board_rises, tz)
        full.append({d: v for d, v in days.items() if first < d < today})
    out = {}
    for d in sorted({d for days in full for d in days}):
        vals = [days[d] for days in full if d in days]
        out[d.isoformat()] = round(sum(vals) / len(vals), 1)
    return out


def board_station(stid, info):
    """Measured new snow from one snow board (Synoptic "snow_interval").

    The board's reading rises as snow falls and drops back to ~0 when it's
    cleared. Summing its rises (despiked, smoothed, at least
    BOARD_MIN_RISE_IN each) counts the snow and skips the clearings.
    """
    board = board_series(info)
    totals = {f"new_{h}": (round(sum(seg["inches"] for seg in board_rises(since(board, hours))), 1)
                           if len(since(board, hours)) >= 2 else None)
              for h, hours in (("24h", 24), ("48h", 48), ("7d", 168))}
    return {"stid": stid, "name": info["name"] if info else stid,
            "elev_ft": info["elev_ft"] if info else None,
            "updated": board[-1][0].isoformat() if board else None, "flags": [], **totals}


def add_synoptic(zones, now):
    """Add on-mountain snow ("synoptic") and ridge wind ("wind") to each zone.

    Two requests in all, one after the other (the plan allows one at a
    time): a week of snow depth for every snow station, then a day of wind.
    If Synoptic fails, zones keep SNOTEL only and wind is left out.
    Returns {zone_id: {date: board inches}} for the complete days in the
    fetched week, for the track record ({} if Synoptic failed).
    For zones in SYNOPTIC_MAIN_ZONES, the main new-snow numbers switch to
    Synoptic (SNOTEL's are kept under "snotel" for the page).
    """
    by_id = {z["id"]: z for z in zones}
    snow_ids = [st["stid"] for zc in config.ZONES for st in zc.get("synoptic_snow", [])]
    snow_ids += [b for zc in config.ZONES for b in zc.get("synoptic_board", []) if b not in snow_ids]
    wind_ids = [zc["synoptic_wind"] for zc in config.ZONES if zc.get("synoptic_wind")]
    for z in zones:
        z["synoptic"], z["board"], z["wind"], z["main_source"] = None, None, None, "SNOTEL"
    daily = {}
    if not synoptic.token():
        print("Synoptic: SYNOPTIC_TOKEN not set, SNOTEL only")
        return daily
    try:
        snow = synoptic.timeseries(snow_ids, ["snow_depth", "snow_interval"], 7 * 24 * 60) if snow_ids else {}
        wind = synoptic.timeseries(wind_ids, ["wind_speed", "wind_gust", "wind_direction"], 24 * 60)
    except Exception as err:
        print(f"::warning::Synoptic failed ({err}); SNOTEL only, no wind")
        return daily
    for zc in config.ZONES:
        z = by_id[zc["id"]]
        if zc.get("synoptic_snow"):
            stations = [synoptic_station(st["stid"], snow.get(st["stid"]), st["mi"])
                        for st in zc["synoptic_snow"]]
            z["synoptic"] = {"stations": stations,
                             **{k: average(stations, k) for k in ("new_24h", "new_48h", "new_7d")}}
            if zc["id"] in config.SYNOPTIC_MAIN_ZONES and z["synoptic"]["new_24h"] is not None:
                z["snotel"] = {k: z[k] for k in ("new_24h", "new_48h", "new_7d")}
                z.update({k: z["synoptic"][k] for k in ("new_24h", "new_48h", "new_7d")})
                z["main_source"] = "Synoptic"
                z["stations_away"] = None     # on-mountain now: no "nearby stations" marker
        if zc.get("synoptic_board"):
            boards = [board_station(b, snow.get(b)) for b in zc["synoptic_board"]]
            tz = ZoneInfo(config.TIMEZONE)
            daily[zc["id"]] = board_daily([board_series(snow.get(b)) for b in zc["synoptic_board"]],
                                          tz, now.astimezone(tz).date())
            z["board"] = {"stations": boards,
                          **{k: average(boards, k) for k in ("new_24h", "new_48h", "new_7d")}}
        stid = zc.get("synoptic_wind")
        if stid and stid in wind:
            w = synoptic.latest_wind(wind[stid]["series"], now, config.SYNOPTIC_WIND_MAX_AGE_MIN)
            if w:
                z["wind"] = dict(w, stid=stid, station=wind[stid]["name"], elev_ft=wind[stid]["elev_ft"],
                                 # Lift holds possible: summit gusts at or above the config threshold.
                                 hold_threshold_mph=config.LIFT_HOLD_GUST_MPH,
                                 hold_possible=(w["gust_mph"] or 0) >= config.LIFT_HOLD_GUST_MPH)
        print(f'  Synoptic {z["name"]}: wind {z["wind"] and (z["wind"]["speed_mph"], z["wind"]["gust_mph"], z["wind"]["dir"])}'
              + (f', new snow 24h {z["synoptic"]["new_24h"]}" vs SNOTEL {z.get("snotel", z)["new_24h"]}"' if z["synoptic"] else "")
              + (f', boards 24h/7d {z["board"]["new_24h"]}"/{z["board"]["new_7d"]}"' if z["board"] else ""))
    return daily


COMPARE_COLUMNS = ("time_utc,zone,snotel_24h,synoptic_24h,snotel_48h,synoptic_48h,"
                   "snotel_7d,synoptic_7d,synoptic_stations_reporting,"
                   "board_24h,board_48h,board_7d,boards_reporting")


def log_comparison(zones, path, now):
    """Append new-snow numbers from every source to a CSV, at most every
    SYNOPTIC_COMPARE_EVERY_HOURS, for deciding whether to switch a zone:
    SNOTEL (depth), Synoptic on-mountain depth, and Synoptic snow boards
    (measured new snow). A blank cell = that source has nothing for the zone.
    Returns True if rows were added.
    """
    rows = [z for z in zones if z.get("synoptic") or z.get("board")]
    if not rows:
        return False
    if path.exists():
        lines = path.read_text().strip().splitlines()
        if lines[0] != COMPARE_COLUMNS:
            # Older file with fewer columns: pad its rows so the CSV stays rectangular.
            extra = COMPARE_COLUMNS.count(",") - lines[0].count(",")
            path.write_text("\n".join([COMPARE_COLUMNS] + [l + "," * extra for l in lines[1:]]) + "\n")
            lines = path.read_text().strip().splitlines()
        last = lines[-1].split(",")[0]
        if last != "time_utc" and (now - datetime.fromisoformat(last)).total_seconds() < \
                config.SYNOPTIC_COMPARE_EVERY_HOURS * 3600 - 600:   # 10 min slack for run timing
            return False
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(COMPARE_COLUMNS + "\n")
    show = lambda v: "" if v is None else v
    with path.open("a") as f:
        for z in rows:
            sn, sy, bd = z.get("snotel", z), z.get("synoptic") or {}, z.get("board") or {}
            cells = [now.isoformat(timespec="minutes"), z["id"]]
            for k in ("new_24h", "new_48h", "new_7d"):
                cells += [show(sn[k]), show(sy.get(k))]
            cells.append(f'{sum(1 for st in sy["stations"] if st["new_24h"] is not None)}/{len(sy["stations"])}'
                         if sy else "")
            cells += [show(bd.get(k)) for k in ("new_24h", "new_48h", "new_7d")]
            cells.append(f'{sum(1 for st in bd["stations"] if st["new_24h"] is not None)}/{len(bd["stations"])}'
                         if bd else "")
            f.write(",".join(str(c) for c in cells) + "\n")
    return True


def build_report():
    now = datetime.now(MST)
    start = season_start(now)
    # Gather every station triplet from every zone into one list,
    # so we can download them all in a single request.
    triplets = [s["triplet"] for zone in config.ZONES for s in zone["stations"]]
    hourly = fetch_hourly(triplets, start, now)
    medians = fetch_swe_medians(triplets, now)

    zones, depths = [], {}
    for zone in config.ZONES:
        stations = [
            analyze_station(s, hourly.get(s["triplet"], {}), medians.get(s["triplet"]), now)
            for s in zone["stations"]
        ]
        zones.append(build_zone(zone, stations, now))
        depths[zone["id"]] = [s["_depth"] for s in stations]
        for s in stations:
            for key in ("_week", "_depth", "_temp"):
                del s[key]      # internal only; don't put it in data.json

    fresh = add_synoptic(zones, datetime.now(timezone.utc))

    # Forecast track record. "Measured" = snow-board totals where saved,
    # else SNOTEL depth-based. Complete board days are kept in
    # state/board_daily.json, since each run only fetches the last 7 days.
    boards = json.loads(BOARD_DAILY.read_text()) if BOARD_DAILY.exists() else {}
    for zid, days in fresh.items():
        boards.setdefault(zid, {}).update(days)
    snapshots = track_record.load_snapshots(SNAPSHOTS)
    for z in zones:
        z["track"] = track_record.build(z["id"], depths[z["id"]], rise_segments, snapshots,
                                        config.TIMEZONE, now, boards.get(z["id"], {}))

    return {
        "_board_daily": boards,      # saved to state/ by the main block, not to data.json
        "generated": datetime.now(timezone.utc).isoformat(),
        "season_start": start.date().isoformat(),
        "zones": zones,
        "watch": build_watch_list(),
    }


def load_live():
    """The data.json currently on the website, or None.

    Every Action run starts on a fresh machine with no data.json, so the
    live site is our memory of the last run. "?t=" asks the CDN for a fresh
    copy instead of a cached one.
    """
    url = f"{config.SITE_URL}data.json?t={int(datetime.now().timestamp())}"
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return json.load(response)
    except Exception as err:
        print(f"  (couldn't load the live data.json: {err})")
        return None


def weather_age_min(report):
    """Minutes since that report's weather was fetched."""
    generated = datetime.fromisoformat(report["generated"])
    return (datetime.now(timezone.utc) - generated).total_seconds() / 60


def reusable(live):
    """Can this run reuse the live site's weather instead of fetching it?

    No if: WEATHER_REFRESH=1 is set (the workflow sets it on pushes and
    manual runs, so new code always produces fresh data), the live copy is
    from an older version of this script, or it's more than
    WEATHER_MAX_AGE_MIN old.
    """
    if os.environ.get("WEATHER_REFRESH") == "1" or not live:
        return False
    if live.get("version") != DATA_VERSION or "generated" not in live:
        return False
    return weather_age_min(live) < config.WEATHER_MAX_AGE_MIN


# This block only runs when you execute the file directly (not when another
# file imports it). It's the standard "main entry point" pattern in Python.
if __name__ == "__main__":
    live = load_live()
    if reusable(live):
        print(f"Weather: reusing the live site's copy ({weather_age_min(live):.0f} min old)")
        report = live
    else:
        print("Weather: fetching SNOTEL, NWS and Open-Meteo")
        try:
            report = build_report()
        except OSError as err:
            # A network failure (SNOTEL down even after retries). Rather than
            # failing the whole run, which would also stop road status and
            # alerts from updating, keep the live site's weather. Its
            # "generated" time stays old, so the page's stale-data banner
            # still appears if this goes on for hours. If there's no usable
            # live copy, there's nothing to fall back to, so fail as before.
            # (Only network errors: a bug in the code still fails the run.)
            if not live or live.get("version") != DATA_VERSION or "generated" not in live:
                raise
            print(f"::warning::Weather fetch failed ({err}); keeping the live site's weather "
                  f"from {weather_age_min(live):.0f} min ago")
            report = live
        else:
            report["version"] = DATA_VERSION
            if log_comparison(report["zones"], COMPARE_LOG, datetime.now(timezone.utc)):
                print(f"Logged Synoptic vs SNOTEL to {COMPARE_LOG.relative_to(ROOT)}")
            saved = future_snow.save_snapshot(report["zones"], SNAPSHOTS)
            print(f"Saved today's forecast to {saved.relative_to(ROOT)}" if saved
                  else "Today's forecast snapshot already saved")

    # Roads: every run. If UDOT fails, roads.build keeps the live copy (marked stale).
    if roads.udot.key() or os.environ.get("UDOT_FIXTURES"):
        report["roads"] = roads.build(previous=live.get("roads") if live else None)
    else:
        print("Roads: UDOT_API_KEY not set, keeping the previous road data")
        report["roads"] = live.get("roads") if live else None
    if report["roads"]:
        for rs in report["roads"]["zones"].values():
            for r in rs:
                # Matched counts in the log make it easy to spot a road that
                # matched nothing (a sign the name pattern or box is off).
                print(f'  {r["name"]}: {r["label"]} ({r["segments"]} condition segments, '
                      f'{len(r["events"])} events, camera: {r["camera"]["name"] if r["camera"] else "none"})')

    boards = report.pop("_board_daily", None)
    if boards is not None:
        text = json.dumps({z: dict(sorted(d.items())) for z, d in sorted(boards.items())}, indent=1) + "\n"
        if not BOARD_DAILY.exists() or BOARD_DAILY.read_text() != text:
            BOARD_DAILY.write_text(text)
            print(f"Updated {BOARD_DAILY.relative_to(ROOT)}")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, indent=2))
    print(f"Wrote {OUTPUT} ({OUTPUT.stat().st_size // 1024} KB)")
    for z in report["zones"]:
        print(f'  {z["name"]:<18} 24h {z["new_24h"]}"  7d {z["new_7d"]}"  '
              f'base {z["base"]["depth_in"]}" ({z["base"]["station"]})  '
              f'{z["pct_median"]}% of median  season est. {z["season_est_in"]}"')
