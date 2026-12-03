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
