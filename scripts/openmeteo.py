"""
openmeteo.py — long-range daily snowfall from Open-Meteo (free, no API key).

Open-Meteo serves raw weather-model output (it blends models like GFS and
ECMWF). Unlike NWS, no forecaster reviews it, and model snowfall 4+ days
out is often off by a lot, so the page labels it "low confidence" and
alerts never use it.

We pass `elevation` so the model's temperature and snowfall are adjusted
to the same mid-mountain height as the NWS grid cell, not the model's own
(coarser, often lower) terrain.
"""

import json
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

URL = "https://api.open-meteo.com/v1/forecast"
FT_TO_M = 0.3048


def daily_snowfall(lat, lon, tz, elev_ft=None, days=8):
    """Return [{"date": "2026-12-05", "snow_in": 2.7}, ...], today first."""
    params = {
        "latitude": lat,
        "longitude": lon,
        "daily": "snowfall_sum",
        "timezone": tz,
        "forecast_days": days,
        "precipitation_unit": "inch",      # makes snowfall come back in inches
    }
    if elev_ft:
        params["elevation"] = round(elev_ft * FT_TO_M)
    url = URL + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=60) as response:
        daily = json.load(response)["daily"]
    # zip walks two lists side by side: (date0, snow0), (date1, snow1), ...
    return [{"date": d, "snow_in": None if s is None else round(s, 1)}
            for d, s in zip(daily["time"], daily["snowfall_sum"])]


def hourly_snowfall_by_model(lat, lon, tz, models, elev_ft=None, days=8):
    """Hourly snowfall from several models in one request.

    Returns {"gfs_seamless": [("2026-12-03T14:00", 0.2), ...], ...}.
    Times are local (in `tz`), and each value is the snow that fell in the
    hour *ending* at that time. None means the model has no data for that
    hour (it doesn't reach that far out).

    With several models, Open-Meteo names each series after its model:
    "snowfall_gfs_seamless", "snowfall_ecmwf_ifs", ...
    """
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "snowfall",
        "models": ",".join(models),
        "timezone": tz,
        "forecast_days": days,
        "precipitation_unit": "inch",
    }
    if elev_ft:
        params["elevation"] = round(elev_ft * FT_TO_M)
    url = URL + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=60) as response:
        hourly = json.load(response)["hourly"]
    return {m: list(zip(hourly["time"], hourly.get(f"snowfall_{m}", [])))
            for m in models}


def hourly_forecast(lat, lon, model, elev_ft, ratio, days=8):
    """One model's hourly forecast, shaped like nws.fetch_grid's result, so
    the rest of the code (daily rows, outlooks, alerts, the future-snow
    chart) can't tell the difference. Used where NWS doesn't reach (Canada).

    Times are UTC. Open-Meteo labels snowfall and precipitation by the END of
    their hour; NWS (and so this dict) keys an hour by its START, so those
    move back an hour. Temperature and cloud cover are instant readings and
    stay put. Snowfall is rescaled from Open-Meteo's fixed 7:1 to `ratio`
    (same as the model range; see FUTURE_SNOW_RATIO in config.py).
    """
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "temperature_2m,snowfall,precipitation,cloud_cover",
        "models": model,
        "timezone": "GMT",
        "forecast_days": days,
        "temperature_unit": "fahrenheit",
        "precipitation_unit": "inch",
        "elevation": round(elev_ft * FT_TO_M),
    }
    url = URL + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=60) as response:
        hourly = json.load(response)["hourly"]
    times = [datetime.fromisoformat(t).replace(tzinfo=timezone.utc) for t in hourly["time"]]
    hour = timedelta(hours=1)
    scale = ratio / 7      # Open-Meteo's raw snow ratio (OPENMETEO_RAW_RATIO)

    def series(name, shift=False, factor=1):
        return {t - hour if shift else t: v * factor
                for t, v in zip(times, hourly[name]) if v is not None}

    return {
        "grid_elev_ft": elev_ft,
        "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "temp_f": series("temperature_2m"),
        "snow_in": series("snowfall", shift=True, factor=scale),
        "qpf_in": series("precipitation", shift=True),
        "sky_pct": series("cloud_cover"),
    }
