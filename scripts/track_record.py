"""
track_record.py — how good were the forecasts? Compares each saved daily
forecast (state/forecasts/YYYY-MM-DD.json, from future_snow.save_snapshot)
with the snow SNOTEL measured, per zone and per source (NWS and each
Open-Meteo model).

WHAT FELL, PER DAY ("measured"): the zone's snow boards (Synoptic,
measured new snow, saved per day in state/board_daily.json) where they
have that day; otherwise the zone's SNOTEL stations, counted the same way
as the page's new-snow numbers (rises in smoothed depth of 2"+, so
settling doesn't cancel snow). Either way, split into local calendar days
by the hour each inch was added and averaged across the zone's stations.
Each storm is measured with ONE source: boards if they cover every day of
the storm, else SNOTEL for all of it; the page says which.

WHAT'S A STORM: a run of consecutive days with at least STORM_DAY_MIN_IN
measured each day, totaling at least STORM_MIN_IN. Only finished storms
count: the last day must be over (before today) and the storm must have
ended (today got less than STORM_DAY_MIN_IN so far).

WHICH FORECAST: the one saved the day BEFORE the storm's first day (about
a day ahead: snapshots are saved just after midnight). Its forecasts for
the storm's days are added up. A storm with no snapshot the day before, or
one that runs past the snapshot's 7 days, isn't scored.

ERROR, per source over the scored storms:
  typical miss = mean absolute error, |forecast - measured|, in inches
  bias         = mean of (forecast - measured): + means it forecast too
                 much on average, - too little
The section stays at "Not enough storms yet" until MIN_STORMS are scored.
"""

import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

STORM_MIN_IN = 4
STORM_DAY_MIN_IN = 1
MIN_STORMS = 3


def daily_measured(depth_series, rise_segments, tz):
    """{date: inches} averaged across the zone's stations.

    depth_series: one list of (time, depth) per station.
    rise_segments: fetch_snow.rise_segments (passed in to avoid an import loop).
    A station counts toward a day only if it reported that day.
    """
    per_station = []
    for depth in depth_series:
        days = {}
        reported = {t.astimezone(tz).date() for t, _ in depth}
        for d in reported:
            days[d] = 0.0
        for seg in rise_segments(depth):
            for t, inches in seg["hourly"]:
                days[t.astimezone(tz).date()] = days.get(t.astimezone(tz).date(), 0.0) + inches
        per_station.append(days)
    out = {}
    for d in sorted({d for days in per_station for d in days}):
        vals = [days[d] for days in per_station if d in days]
        out[d] = sum(vals) / len(vals)
    return out


def find_storms(daily, today):
    """Finished storms: [{"start": date, "end": date, "measured_in": x}, ...]."""
    storms, run = [], []
    for d in sorted(daily):
        if d >= today:
            break
        if daily[d] >= STORM_DAY_MIN_IN and (not run or d - run[-1] == timedelta(days=1)):
            run.append(d)
            continue
        if run:
            storms.append(run)
        run = [d] if daily[d] >= STORM_DAY_MIN_IN else []
    if run and daily.get(today, 0) < STORM_DAY_MIN_IN:
        storms.append(run)             # ended yesterday, and today is quiet so far
    return [{"start": r[0], "end": r[-1], "measured_in": sum(daily[d] for d in r)}
            for r in storms if sum(daily[d] for d in r) >= STORM_MIN_IN]


def load_snapshots(folder):
    """{date: snapshot dict} for every saved forecast."""
    snaps = {}
    for path in sorted(folder.glob("*.json")):
        try:
            snaps[date.fromisoformat(path.stem)] = json.loads(path.read_text())
        except (ValueError, json.JSONDecodeError):
            continue
    return snaps


def forecast_for(snapshot, zone_id, storm):
    """{source: inches} from one snapshot for the storm's days, or None."""
    z = snapshot.get("zones", {}).get(zone_id)
    if not z:
        return None
    by_date = {date.fromisoformat(d["date"]): d for d in z["days"]}
    days = [storm["start"] + timedelta(days=i) for i in range((storm["end"] - storm["start"]).days + 1)]
    if any(d not in by_date for d in days):
        return None                    # storm runs past the snapshot's 7 days
    totals = {}
    nws = [by_date[d]["nws_snow_in"] for d in days]
    if all(v is not None for v in nws):
        totals["NWS"] = sum(nws)
    for name in by_date[days[0]]["model_snow_in"]:
        vals = [by_date[d]["model_snow_in"].get(name) for d in days]
        if all(v is not None for v in vals):
            totals[name] = sum(vals)
    return totals


def build(zone_id, depth_series, rise_segments, snapshots, tz_name, now, board_daily=None):
    """The zone's track record for the page.

    board_daily: {"2026-12-04": inches, ...} from the zone's snow boards.
    """
    tz = ZoneInfo(tz_name)
    today = now.astimezone(tz).date()
    snotel = daily_measured(depth_series, rise_segments, tz)
    boards = {date.fromisoformat(d): v for d, v in (board_daily or {}).items()}
    daily = {**snotel, **boards}       # storms are found on boards where available, else SNOTEL
    first_snap = min(snapshots) if snapshots else None
    # Only storms we could have a forecast for (starting after the first snapshot).
    storms = [s for s in find_storms(daily, today) if first_snap and s["start"] > first_snap]
    scored = []
    for s in storms:
        days = [s["start"] + timedelta(days=i) for i in range((s["end"] - s["start"]).days + 1)]
        if all(d in boards for d in days):
            s["measured_in"], s["source"] = sum(boards[d] for d in days), "boards"
        else:
            s["measured_in"], s["source"] = sum(snotel.get(d, 0) for d in days), "SNOTEL"
        snap = snapshots.get(s["start"] - timedelta(days=1))
        fc = forecast_for(snap, zone_id, s) if snap else None
        scored.append({"start": s["start"].isoformat(), "end": s["end"].isoformat(),
                       "measured_in": round(s["measured_in"], 1), "measured_by": s["source"],
                       "forecast_in": {k: round(v, 1) for k, v in fc.items()} if fc else None})
    usable = [s for s in scored if s["forecast_in"]]
    sources = {}
    if len(usable) >= MIN_STORMS:
        names = sorted({k for s in usable for k in s["forecast_in"]}, key=lambda n: (n != "NWS", n))
        for name in names:
            errs = [s["forecast_in"][name] - s["measured_in"] for s in usable if name in s["forecast_in"]]
            if len(errs) >= MIN_STORMS:
                sources[name] = {"storms": len(errs),
                                 "mae_in": round(sum(abs(e) for e in errs) / len(errs), 1),
                                 "bias_in": round(sum(errs) / len(errs), 1)}
    return {"since": first_snap.isoformat() if first_snap else None,
            "min_storms": MIN_STORMS, "storm_min_in": STORM_MIN_IN,
            "storms": scored, "scored": len(usable), "sources": sources}
