"""
future_snow.py — the "future snow" chart data: NWS daily snowfall for the
next 7 days, a running total, and the range several weather models predict.

Used for both the Utah zones and the watch-list resorts (fetch_snow.py
calls build()), and for the daily forecast snapshot (save_snapshot()).

HOW DAYS ARE COUNTED: day 1 is today, but only the hours still to come,
so at 8pm "today" is just the last 4 hours. That way NWS and the models
cover exactly the same hours, and the snapshot never counts snow that
already fell as "forecast".
"""

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import config
import openmeteo


def local_days(tz, n):
    """The next n local calendar dates, today first."""
    today = datetime.now(tz).date()
    return [today + timedelta(days=i) for i in range(n)]


def nws_daily(fc, tz, days, now):
    """NWS snowfall per local day, counting only hours that haven't ended.

    NWS hours are keyed by their *start* time, so an hour is still to come
    if it ends (start + 1h) after now. A day with no snowfall values at all
    is None: NWS isn't forecasting snow that far out.
    """
    totals = {d: None for d in days}
    for start, inches in fc["snow_in"].items():
        if start + timedelta(hours=1) <= now:
            continue
        day = start.astimezone(tz).date()
        if day in totals:
            totals[day] = (totals[day] or 0) + inches
    return [totals[d] for d in days]


def model_daily(series, tz, days, now, scale):
    """One model's snowfall per local day (same counting rule as NWS).

    Open-Meteo times are local and mark the *end* of each hour, so the
    hour labeled 00:00 belongs to the day before. A day with any missing
    hour is None: the model doesn't fully reach that day.
    """
    totals = {d: 0.0 for d in days}
    missing = set()
    for label, inches in series:
        end = datetime.fromisoformat(label).replace(tzinfo=tz)
        if end <= now:
            continue
        day = (end - timedelta(hours=1)).date()
        if day not in totals:
            continue
        if inches is None:
            missing.add(day)
        else:
            totals[day] += inches * scale
    return [None if d in missing else totals[d] for d in days]


def nws_window(fc, now, hours):
    """NWS snowfall in the next `hours` hours, or None if NWS doesn't reach that far.

    Counts the hours that haven't ended yet and start before now + hours.
    (The hour already under way counts in full: the closest NWS can do.)
    """
    if not fc or not fc["snow_in"]:
        return None
    end = now + timedelta(hours=hours)
    if max(fc["snow_in"]) + timedelta(hours=1) < end:
        return None
    return sum(v for t, v in fc["snow_in"].items() if t + timedelta(hours=1) > now and t < end)


def model_window(series, tz, now, hours, scale):
    """One model's snowfall in the next `hours` hours, or None if it has gaps.

    Open-Meteo labels each hour by its end time, so count the hours ending
    after now and no later than now + hours (plus the one under way).
    """
    end = now + timedelta(hours=hours)
    total, count = 0.0, 0
    for label, inches in series:
        t = datetime.fromisoformat(label).replace(tzinfo=tz)
        if now < t <= end + timedelta(hours=1):
            if inches is None:
                return None
            total += inches * scale
            count += 1
    return total if count >= hours else None


def running_total(daily):
    """[2, 3, None, 1] -> [2, 5, None, None]: stops at the first gap."""
    out, total = [], 0
    for v in daily:
        if v is None or total is None:
            total = None
        else:
            total += v
        out.append(total)
    return out


def agree(lo, hi):
    """Do the models agree? (rules and reasons in config.py)"""
    return lo >= config.AGREE_MIN_FRACTION * hi or hi - lo <= config.AGREE_WITHIN_IN


def r1(v):
    return None if v is None else round(v, 1)


def build(fc, lat, lon, tz_name, elev_ft, place, ratio=None, source="NWS"):
    """Chart data for one place.

    fc:      the raw NWS forecast from nws.py (or None if NWS is down), or a
             model forecast in the same shape (openmeteo.hourly_forecast)
    source:  what fc is, for the page's labels: "NWS", or e.g. "GEM"
    elev_ft: height the models are adjusted to (station or grid elevation)
    place:   what that height is, e.g. "Snowbird station"
    """
    tz = ZoneInfo(tz_name)
    now = datetime.now(timezone.utc)
    days = local_days(tz, config.FUTURE_DAYS)
    ratio = ratio or config.FUTURE_SNOW_RATIO

    try:
        raw = openmeteo.hourly_snowfall_by_model(
            lat, lon, tz_name, list(config.FUTURE_MODELS), elev_ft=elev_ft,
            days=config.FUTURE_DAYS + 1)    # +1: the last day's midnight hour
    except Exception as err:
        print(f"  ! Open-Meteo models failed for {place}: {err}")
        raw = {}
    scale = ratio / config.OPENMETEO_RAW_RATIO
    models = {m: model_daily(series, tz, days, now, scale) for m, series in raw.items()}

    # Rolling windows from now (next 24h / 72h) for the zone's main card.
    # Unlike the chart's calendar days, these don't depend on the time of day.
    windows = {}
    for hours in config.NEXT_HOURS:
        vals = [v for v in (model_window(series, tz, now, hours, scale) for series in raw.values())
                if v is not None]
        enough = len(vals) >= config.FUTURE_MIN_MODELS
        lo, hi = (min(vals), max(vals)) if enough else (None, None)
        windows[str(hours)] = {
            "nws_in": r1(nws_window(fc, now, hours)),
            "lo_in": r1(lo), "hi_in": r1(hi), "models": len(vals),
            "agree": agree(lo, hi) if enough else None,
        }
    # A model with no data at all (not even day 1) isn't shown or counted.
    models = {m: d for m, d in models.items() if d[0] is not None}

    nws = nws_daily(fc, tz, days, now) if fc else [None] * len(days)
    nws_cum = running_total(nws)

    # Range of the models' running totals, day by day. Only models that
    # fully cover the day count, and fewer than FUTURE_MIN_MODELS = no range.
    model_cum = {m: running_total(d) for m, d in models.items()}
    lo, hi, count = [], [], []
    for i in range(len(days)):
        vals = [c[i] for c in model_cum.values() if c[i] is not None]
        enough = len(vals) >= config.FUTURE_MIN_MODELS
        lo.append(r1(min(vals)) if enough else None)
        hi.append(r1(max(vals)) if enough else None)
        count.append(len(vals))

    # The summary line reuses the card's rolling window, so the chart and
    # the card always show the same numbers.
    w = windows[str(config.FUTURE_SUMMARY_HOURS)]
    summary = dict(w, hours=config.FUTURE_SUMMARY_HOURS,
                   through=(now + timedelta(hours=config.FUTURE_SUMMARY_HOURS)).isoformat())
    return {
        "dates": [d.isoformat() for d in days],
        "nws_in": [r1(v) for v in nws],
        "nws_cum": [r1(v) for v in nws_cum],
        "model_lo_cum": lo,
        "model_hi_cum": hi,
        "model_count": count,
        # Each model's daily snow, for the tap-a-day readout and the snapshot.
        "models": {m: [r1(v) for v in d] for m, d in models.items()},
        "model_names": {m: config.FUTURE_MODELS[m] for m in models},
        "confident_days": config.FUTURE_CONFIDENT_DAYS,
        "summary": summary,
        "elev_ft": elev_ft,
        "place": place,
        "source": source,      # the "nws_*" numbers come from this
        "ratio": ratio,
        "nws_grid_elev_ft": fc["grid_elev_ft"] if fc else None,
        "counted_from": now.isoformat(),
        "next": windows,          # {"24": {...}, "72": {...}}
    }


def save_snapshot(zones, folder):
    """Save today's zone forecasts to state/forecasts/YYYY-MM-DD.json.

    Only the first run of each (Utah) day writes the file; later runs leave
    it alone. That keeps one forecast per day to compare with what actually
    fell, and stops the workflow from making a commit every hour.

    Model numbers are saved both rescaled (what the page shows) and as
    inches of water, so you can later test which snow ratio fits best.
    """
    today = datetime.now(ZoneInfo(config.TIMEZONE)).date().isoformat()
    path = folder / f"{today}.json"
    if path.exists():
        return None
    snap = {"saved_at": datetime.now(timezone.utc).isoformat(), "zones": {}}
    for z in zones:
        f = z.get("future")
        if not f:
            continue
        water = 1 / f["ratio"]
        snap["zones"][z["id"]] = {
            "name": z["name"],
            "place": f["place"],
            "elev_ft": f["elev_ft"],
            "nws_grid_elev_ft": f["nws_grid_elev_ft"],
            "counted_from": f["counted_from"],
            "snow_ratio": f["ratio"],
            "summary": f["summary"],
            "days": [{
                "date": date,
                "nws_snow_in": f["nws_in"][i],
                "model_snow_in": {f["model_names"][m]: d[i] for m, d in f["models"].items()},
                "model_water_in": {f["model_names"][m]: None if d[i] is None else round(d[i] * water, 2)
                                   for m, d in f["models"].items()},
            } for i, date in enumerate(f["dates"])],
        }
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snap, indent=2) + "\n")
    return path
