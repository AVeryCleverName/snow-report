"""
roads.py — road status for each zone from UDOT: open/closed, restrictions
(traction law, chains), active events, and a camera link.

    python3 scripts/roads.py     # print what it finds (needs UDOT_API_KEY)

HOW A ROAD IS MATCHED: UDOT data covers the whole state, and a road's
name isn't consistent ("SR-210", "SR 210", "Little Cottonwood Canyon Rd").
So an item counts for a road only if BOTH:
  1. its road name matches the road's `match` pattern (config.py), and
  2. it's inside the road's box on the map (`bbox`), if it has a location.
The box keeps out the same route elsewhere (I-80 in Wendover isn't
Parleys) and the `exclude` pattern drops parts we don't care about
(Guardsman Pass, the closed-all-winter top of SR-190).

HOW STATUS IS DECIDED (worst wins):
  closed      - a current FULL closure: UDOT marks the event IsFullClosure
                and nothing in it says it's only part of the road (see
                SIDE and LANE), or a road condition that says "closed" (same test)
  restricted  - a road-condition restriction other than "none", or a
                current event that mentions traction devices or chains
  open        - none of the above
The page always shows UDOT's own words next to the label, so if a rule
here misreads something, you can see it.
"""

import re
from datetime import datetime, timezone

import config
import udot

TRACTION = re.compile(r"traction|chain|4wd|awd|four[- ]wheel|all[- ]wheel", re.I)
CLOSED = re.compile(r"\bclosed\b|\bclosures?\b", re.I)
# Text that means only PART of the road is closed.
# A ramp, exit or side road is always partial, even when UDOT says "all
# lanes" (that's all the ramp's lanes). Kept narrow on purpose: a real
# canyon closure may say "closed above the White Pine trailhead", which
# must still count as full.
SIDE = re.compile(r"\b(on-|off-)?ramps?\b|\bexit\b|picnic area road|parking lot|trailhead parking", re.I)
# A lane or shoulder is partial unless the text says every lane is closed.
LANE = re.compile(r"\blanes?\b|\bshoulders?\b", re.I)
ALL_LANES = re.compile(r"\ball lanes\b|\bboth lanes\b|\bboth directions\b|\broad closed\b|"
                       r"\bclosed to (all )?traffic\b", re.I)


def partial(text):
    """True if `text` describes closing only part of the road."""
    return bool(SIDE.search(text)) or (bool(LANE.search(text)) and not ALL_LANES.search(text))


# --- Map helpers ---------------------------------------------------------------

def decode_polyline(text):
    """Google's "encoded polyline" format -> [(lat, lon), ...].

    UDOT draws road segments as polylines. Each number is stored as a
    difference from the previous point, packed 5 bits per character.
    (Format spec: developers.google.com/maps/documentation/utilities/polylinealgorithm)
    """
    points, index, lat, lon = [], 0, 0, 0
    while index < len(text):
        deltas = []
        for _ in range(2):                    # one number for lat, one for lon
            shift = result = 0
            while True:
                b = ord(text[index]) - 63
                index += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:                  # no "more bits" flag: number done
                    break
            deltas.append(~(result >> 1) if result & 1 else result >> 1)
        lat += deltas[0]
        lon += deltas[1]
        points.append((lat / 1e5, lon / 1e5))
    return points


def in_box(lat, lon, box):
    south, west, north, east = box
    return south <= lat <= north and west <= lon <= east


def item_points(item):
    """Every known location of a UDOT item, as (lat, lon) pairs."""
    pts = []
    for la, lo in (("Latitude", "Longitude"), ("LatitudeSecondary", "LongitudeSecondary")):
        if item.get(la) is not None and item.get(lo) is not None:
            pts.append((item[la], item[lo]))
    poly = item.get("EncodedPolyline") or []
    for text in (poly if isinstance(poly, list) else [poly]):
        try:
            pts += decode_polyline(text)
        except (IndexError, TypeError):
            pass                              # a malformed polyline: ignore it
    return pts


def belongs(item, road, name_fields):
    """Does this UDOT item belong to this road? (rules in the docstring above)"""
    name = " ".join(str(item.get(f) or "") for f in name_fields)
    if not re.search(road["match"], name, re.I):
        return False
    text = name + " " + str(item.get("Description") or "")
    if road.get("exclude") and re.search(road["exclude"], text, re.I):
        return False
    pts = item_points(item)
    return not pts or any(in_box(la, lo, road["bbox"]) for la, lo in pts)


# --- Events ---------------------------------------------------------------------

def is_current(event, now_ts):
    """Started already, and not past its planned end."""
    start, end = event.get("StartDate"), event.get("PlannedEndDate")
    return (start is None or start <= now_ts) and (end is None or end > now_ts)


def first_line(text, limit=220):
    """The first non-empty line of a description, shortened if long."""
    line = next((l.strip() for l in (text or "").splitlines() if l.strip() and l.strip("-")), "")
    return line if len(line) <= limit else line[:limit - 1].rstrip() + "…"


def closure_kind(event):
    """"full", "partial" (lane, shoulder, ramp, side area) or None.

    Only "full" makes a road Closed. UDOT's IsFullClosure flag is required,
    and the event's own words must not say it's only part of the road;
    lanes affected fewer than total lanes also means partial.
    """
    fields = ("Description", "Location", "LanesAffected", "EventSubType")
    text = " ".join(str(event.get(k) or "") for k in fields)
    total, affected = event.get("NumberOfTotalLanes"), event.get("NumberOfAffectedLanes")
    some_lanes = total is not None and affected is not None and affected < total
    if event.get("IsFullClosure") and not partial(text) and not some_lanes:
        return "full"
    if event.get("IsFullClosure") or event.get("EventType") == "closures" or CLOSED.search(text):
        return "partial"
    return None


def summarize_event(event):
    kind = closure_kind(event)
    return {
        "type": event.get("EventType") or "",
        "subtype": event.get("EventSubType") or "",
        "text": first_line(event.get("Description")),
        "location": event.get("Location") or "",
        "direction": event.get("DirectionOfTravel") or "",
        "closure": kind,                     # "full", "partial" or None
        "full_closure": kind == "full",
        # UDOT's raw fields, kept so a wrong label can be traced.
        "udot_full_closure_flag": bool(event.get("IsFullClosure")),
        "lanes": event.get("LanesAffected") or "",
        "updated": event.get("LastUpdated"),
    }


# --- Cameras --------------------------------------------------------------------

def pick_camera(cameras, road):
    """The road's camera closest to the road's `camera_near` point."""
    on_road = [c for c in cameras if belongs(c, road, ("Roadway", "Location"))]
    near_lat, near_lon = road["camera_near"]
    best = None
    for cam in on_road:
        views = [v for v in cam.get("Views") or [] if v.get("Url") and v.get("Status") != "Disabled"]
        if not views or cam.get("Latitude") is None:
            continue
        # Squared distance in degrees is fine for "which is closest".
        dist = (cam["Latitude"] - near_lat) ** 2 + (cam["Longitude"] - near_lon) ** 2
        if best is None or dist < best[0]:
            best = (dist, {"name": cam.get("Location") or cam.get("Roadway") or "Camera",
                           "url": views[0]["Url"]})
    return best[1] if best else None


# --- One road ---------------------------------------------------------------------

def road_status(road, conditions, events, cameras, now_ts):
    conds = [c for c in conditions if belongs(c, road, ("RoadwayName",))]
    evs = [e for e in events if is_current(e, now_ts) and belongs(e, road, ("RoadwayName", "Name"))]

    restrictions = sorted({c["Restriction"].strip() for c in conds
                           if (c.get("Restriction") or "").strip().lower() not in ("", "none", "no restrictions")})
    # UDOT mixes "Dry" and "wet"; .capitalize() makes duplicates match.
    surface = sorted({c["RoadCondition"].strip().capitalize() for c in conds if (c.get("RoadCondition") or "").strip()})
    weather = sorted({c["WeatherCondition"].strip().capitalize() for c in conds if (c.get("WeatherCondition") or "").strip()})
    summaries = [summarize_event(e) for e in evs]
    traction_events = [s["text"] for s in summaries if TRACTION.search(s["text"] + " " + s["subtype"])]

    closed = (any(s["full_closure"] for s in summaries)
              or any(CLOSED.search(c.get("RoadCondition") or "") and not partial(c.get("RoadCondition") or "")
                     for c in conds))
    if closed:
        status = "closed"
    elif restrictions or traction_events:
        status = "restricted"
    else:
        status = "open"

    # A short label for the chip: name the restriction when we can.
    all_text = " ".join(restrictions + traction_events)
    if status == "closed":
        label = "Closed"
    elif re.search(r"traction", all_text, re.I):
        label = "Traction law"
    elif re.search(r"chain", all_text, re.I):
        label = "Chains required"
    elif status == "restricted":
        label = "Restrictions"
    else:
        label = "Open"

    return {
        "id": road["id"],
        "name": road["name"],
        "status": status,
        "label": label,
        "restrictions": restrictions,
        "surface": surface,
        "weather": weather,
        "events": summaries,
        "camera": pick_camera(cameras, road),
        "segments": len(conds),     # how many UDOT condition segments matched
    }


def build(previous=None):
    """Road status for every zone. Returns a dict for data.json, or None.

    If UDOT can't be reached this run, the previous run's road data is kept
    (marked stale) so the page still shows something, with its own time.
    """
    try:
        conditions = udot.get("roadconditions")
        events = udot.get("event")
        cameras = udot.get("cameras")
    except Exception as err:
        print(f"  ! UDOT failed: {err}")
        if previous:
            return dict(previous, stale=True, error=str(err))
        return None

    now = datetime.now(timezone.utc)
    zones = {}
    for zone_id, roads in config.ROADS.items():
        zones[zone_id] = [road_status(r, conditions, events, cameras, now.timestamp()) for r in roads]
    return {"generated": now.isoformat(), "stale": False, "zones": zones}


if __name__ == "__main__":
    data = build()
    if not data:
        raise SystemExit("no road data")
    for zone_id, roads in data["zones"].items():
        for r in roads:
            cam = r["camera"]["name"] if r["camera"] else "no camera"
            print(f'{zone_id:4} {r["name"]:28} {r["label"]:16} segments={r["segments"]} '
                  f'events={len(r["events"])} restrictions={r["restrictions"]} camera={cam}')
            for e in r["events"]:
                print(f'       - [{e["type"]}{" FULL CLOSURE" if e["full_closure"] else ""}] {e["text"]}')
