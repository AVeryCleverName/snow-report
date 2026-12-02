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
        "name": "Little Cottonwood",
        "stations": [
            # "triplet" is how NRCS identifies a station: ID:STATE:NETWORK
            {"triplet": "766:UT:SNTL", "name": "Snowbird", "elev_ft": 9170},
            {"triplet": "1308:UT:SNTL", "name": "Atwater (Alta)", "elev_ft": 8750},
        ],
    },
    {
        "id": "bcc",
        "name": "Big Cottonwood",
        "stations": [
            {"triplet": "366:UT:SNTL", "name": "Brighton", "elev_ft": 8790},
            {"triplet": "628:UT:SNTL", "name": "Mill-D North", "elev_ft": 8940},
        ],
    },
    {
        "id": "pc",
        "name": "Park City",
        "stations": [
            {"triplet": "814:UT:SNTL", "name": "Thaynes Canyon", "elev_ft": 9260},
            {"triplet": "856:UT:SNTL", "name": "Parleys Upper", "elev_ft": 8330},
        ],
    },
]

# Glitch-detection thresholds (inches). Tweak these if you get false alarms.
MAX_HOURLY_JUMP_IN = 8      # depth change bigger than this in 1 hour = suspicious
DEPTH_WITHOUT_SWE_IN = 4    # depth rose this much...
MIN_SWE_FOR_DEPTH_IN = 0.1  # ...but SWE (water content) rose less than this
