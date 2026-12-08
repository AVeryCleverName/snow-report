# config.py — the "settings" for the snow report.
#
# PYTHON NOTE: This file just defines variables. Other files load it with
# `import config` and then read `config.ZONES`. Keeping settings separate from
# logic means you can add/remove a station without touching any real code.
#
# A list is written with [ ... ], a dictionary ("dict") with { key: value }.
# ZONES is a list of dicts, and each zone dict holds a list of station dicts.

ZONES = [
    {
        "id": "lcc",
        # "short" is the name in the comparison table's header on a phone,
        # where four full names don't fit.
        # NWS forecast location: the Snowbird station (the zone's base station).
        "forecast_point": {"lat": 40.5691, "lon": -111.6585},
        "name": "Little Cottonwood",
        # Lowest lift-served base in the zone, for the snow-level check
        # ("rain possible at base"). Snowbird; Alta's base is 8,530 ft.
        "resort_base_ft": 7760,
        "short": "LCC",
        "stations": [
            # "triplet" is how NRCS identifies a station: ID:STATE:NETWORK
            # "base": True marks the station whose depth is shown as the zone's base.
            {"triplet": "766:UT:SNTL", "name": "Snowbird", "elev_ft": 9170, "base": True},
            {"triplet": "1308:UT:SNTL", "name": "Atwater (Alta)", "elev_ft": 8750},
        ],
        # Ridge-top wind from Synoptic (synoptic.py): Snowbird's Hidden Peak, 11,000 ft.
        "synoptic_wind": "HDP",
        # Snow boards (Synoptic "snow_interval"): measured new snow, logged
        # beside the depth-based numbers (see SYNOPTIC_* below).
        "synoptic_board": ["CLN", "AGD"],     # Alta Collins 9,662 ft, Alta Guard House 8,799 ft
    },
    {
        "id": "bcc",
        # NWS forecast location: the Brighton station (the zone's base station).
        "forecast_point": {"lat": 40.5994, "lon": -111.5817},
        "name": "Big Cottonwood",
        "resort_base_ft": 7988,       # Solitude; Brighton's base is 8,755 ft
        "short": "BCC",
        "stations": [
            {"triplet": "366:UT:SNTL", "name": "Brighton", "elev_ft": 8790, "base": True},
            {"triplet": "628:UT:SNTL", "name": "Mill-D North", "elev_ft": 8940},
        ],
        "synoptic_wind": "BRW",       # Brighton Great Western, 10,565 ft
        # Solitude Summit 9,641 ft, Brighton Crest 9,577 ft, Solitude Base 8,200 ft
        "synoptic_board": ["SOLSM", "BRC", "SOLBS"],
    },
    {
        "id": "pc",
        # NWS forecast location: the Thaynes Canyon station (the zone's base station).
        "forecast_point": {"lat": 40.6235, "lon": -111.5332},
        "name": "Park City",
        "resort_base_ft": 6800,       # Park City Mountain (Mountain Village and Canyons Village)
        "short": "Park City",
        "stations": [
            {"triplet": "814:UT:SNTL", "name": "Thaynes Canyon", "elev_ft": 9260, "base": True},
            {"triplet": "856:UT:SNTL", "name": "Parleys Upper", "elev_ft": 8330},
        ],
        # On-mountain snow stations (Synoptic), compared with SNOTEL first;
        # see SYNOPTIC_MAIN_ZONES. "mi" = distance from the Park City
        # Mountain base area, for the page.
        "synoptic_snow": [
            {"stid": "PCT", "mi": 2.2},      # PC - Summit, 9,300 ft
            {"stid": "PCM06", "mi": 3.6},    # PC - Daybreak, 9,240 ft (Canyons side)
        ],
        "synoptic_wind": "PKC",       # PC - Jupiter, 10,015 ft
        "synoptic_board": ["PCT", "PCM06"],   # PC Summit 9,300 ft, PC Daybreak 9,240 ft
    },
    {
        "id": "snowbasin",
        # No SNOTEL station at Snowbasin itself (base 6,450 ft, summit 9,570),
        # so the forecast comes from the resort and the snow from the nearest
        # two stations on the same Wasatch crest, one north and one south.
        # "grid" pins the NWS forecast to one mid-mountain cell (7,598 ft,
        # around the Needles/John Paul lifts) instead of looking it up from
        # forecast_point. forecast_point is that cell's center, used for the
        # weather models.
        "grid": "SLC/104,195",
        "forecast_point": {"lat": 41.197, "lon": -111.857},
        "name": "Snowbasin",
        "resort_base_ft": 6450,
        # Shown under the zone's Snowpack heading.
        # Marked under the zone's name in the table header, so it's clear at a
        # glance that its snow numbers come from stations 12-17 miles away.
        # Hidden automatically once the zone's main number comes from its
        # on-mountain Synoptic stations (SYNOPTIC_MAIN_ZONES).
        "stations_away": "nearby stations",
        "note": "No SNOTEL station at Snowbasin: snow is from the nearest two, "
                "Ben Lomond Peak (11.9 mi north) and Farmington (16.9 mi south).",
        "short": "Snow\u00adbasin",   # \u00ad: may break as "Snow-basin" on the smallest phones
        "stations": [
            # 11.9 miles north, above North Ogden. Closest station at a
            # similar height, so it's the base.
            {"triplet": "332:UT:SNTL", "name": "Ben Lomond Peak", "elev_ft": 7690, "base": True},
            # 16.9 miles south, above Farmington.
            {"triplet": "474:UT:SNTL", "name": "Farmington", "elev_ft": 7920},
            # Not used: Powder Mountain (8,490 ft, 11.9 mi) sits east of the
            # crest and only started in 2021, so it has no 30-year median.
        ],
        # On-mountain snow stations (Synoptic). "mi" = from the base lodge.
        "synoptic_snow": [
            {"stid": "SNI", "mi": 1.1},      # Snowbasin - Mid Bowl, 7,402 ft
            {"stid": "SBBWK", "mi": 1.3},    # Snowbasin - Boardwalk, 7,993 ft
            {"stid": "UUSBP", "mi": 1.6},    # Snowbasin Study Plot (Univ. of Utah), 8,297 ft
        ],
        "synoptic_wind": "OGP",       # Mount Ogden, 9,570 ft (top of the resort)
        "synoptic_board": ["SBBWK"],          # Snowbasin Boardwalk 7,993 ft
    },
]


# Glitch-detection thresholds (inches). Tweak these if you get false alarms.
MAX_HOURLY_JUMP_IN = 8      # depth change bigger than this in 1 hour = suspicious
DEPTH_WITHOUT_SWE_IN = 4    # depth rose this much...
MIN_SWE_FOR_DEPTH_IN = 0.1  # ...but SWE (water content) rose less than this

# Snow-counting rules, shared by new snow (24h/48h/7d) and the season estimate.
SMOOTH_HOURS = 3      # median of this many hourly readings irons out sensor blips
MIN_RISE_IN = 2       # a depth rise smaller than this is treated as sensor noise
DENSITY_MIN_NEW_IN = 3  # only show snow density when at least this much fell in 24h

# --- Forecast ----------------------------------------------------------------
TIMEZONE = "America/Denver"   # for grouping forecast hours into local days
FORECAST_DAYS = 7
DAYTIME_HOURS = (9, 16)       # 9am-4pm local: the hours when sun can warm snow

# --- Snow quality tracker ------------------------------------------------------
# Question: since the last real snowfall, has the snow surface stayed cold and
# soft, or has it warmed enough to get wet and then refreeze into a crust?
#
# "Last snowfall" = the most recent depth rise of at least this much at the
# zone's base station (same counting rule as new snow).
QUALITY_SNOWFALL_MIN_IN = 2

# STAYED COLD: the air barely touched freezing. A couple of hours at 33°F is
# within sensor error and won't wet the snow, so we allow a little slack.
COLD_MAX_HOURS_ABOVE_32 = 2
COLD_MAX_HIGH_F = 34

# MELT-FREEZE LIKELY: about half a day above freezing, or any real warmth,
# melts the surface; the next cold night refreezes it into a crust.
MELT_FREEZE_MIN_HOURS_ABOVE_32 = 6
MELT_FREEZE_MIN_HIGH_F = 38

# Anything between those two = SOME WARMING (surface may be damp or slightly
# crusty, especially on sunny slopes).

# Outlook windows for the forecast (hours above freezing and cloud cover).
OUTLOOK_HOURS = (72, 120)     # next 3 and 5 days
# Daytime cloud cover below this = mostly sunny: sun can crust south-facing
# slopes even when the air stays below freezing.
SUNNY_MAX_CLOUD_PCT = 30

# --- Watch list (separate tab) ------------------------------------------------
# Each resort is pinned to one NWS grid cell (office/x,y) chosen near
# mid-mountain. Grid cells are ~2.5 km wide, so the cell's average
# elevation is what the forecast represents; base and summit can differ a
# lot (Mammoth spans 3,000 ft). Cells were picked by probing the API.
# lat/lon (inside that cell) is used for the Open-Meteo long-range model.
WATCH_DAYS = 5
WATCH_LIST = [
    {"id": "palisades", "name": "Palisades Tahoe", "region": "Tahoe, CA",
     "grid": "REV/27,94", "lat": 39.192, "lon": -120.25, "tz": "America/Los_Angeles",
     "base_ft": 6200, "summit_ft": 9050, "snow_ratio": 10},   # cell covers KT-22 / High Camp
    {"id": "mammoth", "name": "Mammoth", "region": "Eastern Sierra, CA",
     "grid": "REV/57,17", "lat": 37.633, "lon": -119.033, "tz": "America/Los_Angeles",
     "base_ft": 7953, "summit_ft": 11053, "snow_ratio": 10},
    {"id": "jackson", "name": "Jackson Hole", "region": "Wyoming",
     "grid": "RIW/39,144", "lat": 43.59, "lon": -110.855, "tz": "America/Denver",
     "base_ft": 6311, "summit_ft": 10450},       # next cell up is 9,669 ft (near summit)
    {"id": "bigsky", "name": "Big Sky", "region": "Montana",
     "grid": "TFX/81,41", "lat": 45.28, "lon": -111.435, "tz": "America/Denver",
     "base_ft": 7500, "summit_ft": 11166},
    {"id": "snowmass", "name": "Aspen Snowmass", "region": "Colorado",
     "grid": "GJT/152,102", "lat": 39.185, "lon": -106.941, "tz": "America/Denver",
     "base_ft": 8104, "summit_ft": 12510},       # Snowmass mountain; cell is 9,836 ft (next one up is 11,198)
    # NWS doesn't cover Canada. Instead of an NWS grid cell, "model" names
    # an Open-Meteo model to use as the main forecast: gem_seamless is
    # Environment Canada's own GEM model (the one its forecasters start
    # from), at elev_ft, near Sunshine Village. It's raw model output with
    # no forecaster review, and the page says so.
    {"id": "sunshine", "name": "Banff Sunshine", "region": "Alberta, Canada",
     "model": "gem_seamless", "model_label": "GEM", "source": "Environment Canada GEM model (via Open-Meteo)",
     "elev_ft": 7200, "lat": 51.078, "lon": -115.772, "tz": "America/Edmonton",
     "base_ft": 5440, "summit_ft": 8954,
     # Storm alerts (alerts.py) are opt-in here: a single raw model false-alarms
     # more than an NWS forecast. Set to True to get the 12"/3-day alert for it.
     # (Every other resort alerts unless it says "alerts": False.)
     "alerts": False},
]

# --- Alerts (ntfy push notifications) ----------------------------------------
ALERT_HOURS = 72            # look this far ahead...
ALERT_MIN_IN = 12           # ...and alert when a watch-list resort has this much
ALERT_REARM_BELOW_IN = 6    # re-arm (allow another alert) once it drops below this

# --- Temperature chart (zone details) -------------------------------------------
CHART_MAX_DAYS_BACK = 7     # observed temps start at the last 2"+ snowfall, at most this far back
CHART_DAYS_AHEAD = 5        # forecast temps this far ahead
CHART_SNOW_BIN_HOURS = 6    # snowfall bars: one bar per 6 hours (hourly bars are too thin on a phone)

# Long-range model snowfall on watch-list cards (Open-Meteo). Display only:
# never sorted on, never alerted on. Days are counted with today = day 1.
LONG_RANGE_DAYS = (4, 7)

# --- Future-snow chart (zone details + watch-list cards) ----------------------
# Daily NWS snowfall bars + a running total, with a shaded range showing what
# several independent weather models (via Open-Meteo) predict.
FUTURE_DAYS = 7               # today = day 1 (only the hours still to come)
FUTURE_CONFIDENT_DAYS = 3     # days after this are drawn faded: lower confidence
FUTURE_SUMMARY_HOURS = 72     # the chart's one-line summary: the same rolling
                              # window as the card's "Next 72h", so they match

# Open-Meteo model IDs: one per modeling center, so the range shows real
# disagreement instead of the same model counted twice. All were checked to
# return snowfall for Utah. Some stop early (UKMO ~6.5 days, ARPEGE ~4.5);
# a model only counts toward days it fully covers.
# Left out on purpose:
#   ncep_nbm_conus  - a statistical blend of these same models; NWS starts
#                     from it, so it would double-count the NWS bars
#   ncep_hrrr_conus - only 48 hours (gfs_seamless already uses it up front)
#   metno/knmi/dmi_seamless - European regional models; over Utah they
#                     silently fall back to ECMWF (identical numbers)
#   ncep_nam_conus, gfs_graphcast025, bom/kma/cma - no snowfall for Utah
FUTURE_MODELS = {
    "ecmwf_ifs":            "ECMWF",
    "ecmwf_aifs025_single": "ECMWF AI",
    "gfs_seamless":         "GFS",
    "icon_seamless":        "ICON",
    "gem_seamless":         "GEM",
    "jma_seamless":         "JMA",
    "ukmo_seamless":        "UKMO",
    "meteofrance_seamless": "ARPEGE",
}
FUTURE_MIN_MODELS = 3         # fewer models than this for a day = no range drawn

# Open-Meteo turns model precipitation into snowfall at a fixed ~7:1
# (7" of snow per 1" of water). That's heavy, wet snow; Wasatch storms
# average closer to 12:1 (about 8% water), so raw model snowfall reads about
# 40% low next to NWS. Model snow is rescaled to this ratio. Set it to 7 to
# see Open-Meteo's raw numbers. Watch-list resorts can override it with
# "snow_ratio" (Sierra snow is wetter).
FUTURE_SNOW_RATIO = 12
OPENMETEO_RAW_RATIO = 7

# Rolling forecast windows on each zone's main card ("Coming"), in hours.
NEXT_HOURS = (24, 72)         # must include FUTURE_SUMMARY_HOURS

# "Models agree" when the lowest model total is at least half the highest
# (10-16" agrees; 4-15" doesn't), or when all are within 3" of each other
# (0-2" agrees: nobody expects much).
AGREE_MIN_FRACTION = 0.5
AGREE_WITHIN_IN = 3

# --- Roads (UDOT Traffic API) ------------------------------------------------
# Per zone, the roads to report. roads.py explains the matching; in short a
# UDOT item counts for a road if its name matches `match` (a regular
# expression: \b = word boundary, [- ]? = optional dash or space) AND it's
# inside `bbox` = (south lat, west lon, north lat, east lon).
# `camera_near` picks the road's camera closest to that point.
ROADS = {
    "lcc": [
        {"id": "sr210", "name": "SR-210 Little Cottonwood",
         "match": r"\b(SR|UT|State Route)[- ]?210\b|Little Cottonwood",
         # Canyon mouth (Wasatch Blvd) up to Alta.
         "bbox": (40.555, -111.81, 40.625, -111.60),
         "camera_near": (40.585, -111.66)},           # upper canyon, near Snowbird
    ],
    "bcc": [
        {"id": "sr190", "name": "SR-190 Big Cottonwood",
         "match": r"\b(SR|UT|State Route)[- ]?190\b|Big Cottonwood",
         # Canyon mouth up to Brighton. Guardsman Pass (closed all winter)
         # is left out, or SR-190 would read "closed" from November to June.
         "bbox": (40.58, -111.81, 40.66, -111.575),
         "exclude": r"Guardsman",
         "camera_near": (40.62, -111.60)},            # Solitude
    ],
    "snowbasin": [
        # Snowbasin's own access road, from Trappers Loop up to the resort.
        {"id": "sr226", "name": "SR-226 Snowbasin Rd",
         "match": r"\b(SR|UT|State Route)[- ]?226\b|Snow ?basin",
         "bbox": (41.19, -111.88, 41.24, -111.80),
         "camera_near": (41.21, -111.84)},
        # Trappers Loop: I-84 at Mountain Green north to Huntsville. The way
        # in from Salt Lake.
        {"id": "sr167", "name": "SR-167 Trappers Loop",
         "match": r"\b(SR|UT|State Route)[- ]?167\b|Trappers? Loop",
         "bbox": (41.13, -111.84, 41.27, -111.74),
         "camera_near": (41.18, -111.79)},          # near the summit
        # Ogden Canyon: Ogden up to Pineview Reservoir. The box stops short
        # of Huntsville so SR-39 east toward Monte Cristo isn't counted.
        {"id": "sr39", "name": "SR-39 Ogden Canyon",
         "match": r"\b(SR|UT|State Route)[- ]?39\b|Ogden Canyon",
         "bbox": (41.21, -111.96, 41.28, -111.80),
         "camera_near": (41.245, -111.88)},
    ],
    "pc": [
        {"id": "i80", "name": "I-80 Parleys",
         "match": r"\bI[- ]?80\b|Interstate 80|Parleys",
         # I-215 junction up Parleys Canyon to Kimball Junction.
         "bbox": (40.68, -111.81, 40.78, -111.53),
         "camera_near": (40.744, -111.633)},          # Parleys Summit
        {"id": "sr224", "name": "SR-224 Kimball Jct–Park City",
         "match": r"\b(SR|UT|State Route)[- ]?224\b",
         "bbox": (40.62, -111.56, 40.75, -111.47),
         "camera_near": (40.69, -111.54)},
    ],
}

# Optional email when one of these roads closes (once per closure; re-arms
# when the road reopens). Uses the same Gmail secrets as the storm alerts.
# Set to False to turn off.
ROAD_CLOSURE_EMAIL = True
ROAD_CLOSURE_ROADS = ["sr210", "sr190", "sr226"]

# Stale-data emails (scripts/health.py): one email when the page's data is
# older than this, one more when it's fresh again. SNOW_STALE_HOURS matches
# STALE_HOURS in site/index.html, which shows the page's stale banner.
SNOW_STALE_HOURS = 3
ROAD_STALE_MINUTES = 30

# Snow level (NWS): the height where snow turns to rain. A forecast day is
# flagged "rain possible at base" when, during hours with at least this much
# precipitation forecast, the snow level is above the zone's resort_base_ft.
SNOW_LEVEL_MIN_QPF_IN = 0.001  # per hour: any precipitation (NWS spreads light snow thin, ~0.005"/h)

# --- Synoptic (synoptic.py): on-mountain snow and ridge-top wind -------------
# New snow from on-mountain stations (each zone's "synoptic_snow") is shown
# next to SNOTEL's and logged side by side in state/synoptic_compare.csv,
# but SNOTEL stays the main number until a zone is listed here, e.g.
# ["snowbasin"]. If Synoptic fails, those zones fall back to SNOTEL.
SYNOPTIC_MAIN_ZONES = []
SYNOPTIC_COMPARE_EVERY_HOURS = 6   # one log row per zone this often (each one is a commit)
SYNOPTIC_WIND_MAX_AGE_MIN = 90     # an older wind reading isn't shown
# "Lift holds possible" on a zone when its ridge-top station's highest gust
# in the last hour reaches this. Resorts slow or stop chairlifts for wind
# by their own rules (lift type, direction, exposure), commonly somewhere
# in the 40s-50s mph for gusts; 45 flags the start of that range. The
# station is at the summit, so lower lifts often keep running: the page
# says "possible", never "on hold".
LIFT_HOLD_GUST_MPH = 45
# Snow boards: a board's reading builds up during snowfall and drops to 0
# when it's cleared (usually daily). New snow = the sum of rises of at least
# this much (boards don't settle like a snowpack, so a smaller rise counts
# than MIN_RISE_IN for depth); clearings are ignored. Logged only for now.
BOARD_MIN_RISE_IN = 1

# --- Update schedule --------------------------------------------------------
# The workflow runs every 10 minutes in winter, but SNOTEL is hourly and the
# forecasts change slowly, so weather (SNOTEL, NWS, Open-Meteo) is fetched
# again only when the live site's copy is older than this. Roads refresh on
# every run.
WEATHER_MAX_AGE_MIN = 55
SITE_URL = "https://averyclevername.github.io/snow-report/"
