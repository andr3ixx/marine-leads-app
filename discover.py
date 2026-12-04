#!/usr/bin/env python3
"""
Lead discovery from OpenStreetMap (free, no API key).

Queries the Overpass API tile by tile along US coasts and the Great Lakes for
marine businesses that list a website (fishing/boat charters, boat rentals,
dive shops, marinas, boat dealers, tackle shops, tours), cleans and dedupes
them by domain, and writes a CSV the app can ingest directly
(Company Name + Website, plus extra context columns).

    python3 discover.py --output raw_leads.csv
    python3 discover.py --regions FL,GULF --output fl_gulf.csv

Responses are cached per tile in .discover_cache/ so reruns resume instead of
re-querying. Stdlib only. OSM data is (c) OpenStreetMap contributors, ODbL.
"""

import argparse
import csv
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

SERVERS = [
    "https://overpass.openstreetmap.fr/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
USER_AGENT = "marine-leads-discovery/0.1"
CACHE_DIR = Path(__file__).resolve().parent / ".discover_cache"
TILE_DEG = 2.0
PAUSE_S = 4

# (south, west, north, east) — ordered by priority for charter outreach.
REGIONS = {
    "FL":     (24.3, -87.7, 31.0, -79.8),
    "GULF":   (25.8, -97.6, 31.0, -87.7),
    "SE":     (31.0, -82.0, 36.6, -75.3),
    "MIDATL": (36.6, -78.0, 41.5, -71.8),
    "NE":     (41.0, -74.0, 45.3, -66.9),
    "WEST":   (32.5, -124.8, 49.0, -117.0),
    "LAKES":  (41.3, -92.2, 47.5, -75.8),
    "HI":     (18.8, -160.3, 22.3, -154.7),
}

NAME_RE = ("charter|sportfish|fishing|boat tour|boat rental|sailing|yacht|"
           "scuba|dive|diving|kayak|paddle|dolphin|snorkel|marina|parasail|"
           "jet ski|pontoon|sunset cruise|eco tour")

QUERY = """[out:json][timeout:90];
(
  nwr["leisure"="marina"]["website"]({b});
  nwr["amenity"~"^(boat_rental|dive_centre)$"]["website"]({b});
  nwr["shop"~"^(boat|fishing|water_sports|scuba_diving)$"]["website"]({b});
  nwr["name"~"{name_re}",i]["website"]({b});
  nwr["leisure"="marina"]["contact:website"]({b});
  nwr["amenity"~"^(boat_rental|dive_centre)$"]["contact:website"]({b});
);
out tags center;"""

# Things the name regex catches that aren't businesses we'd pitch.
EXCLUDE_TAGS = {
    "leisure": {"park", "fishing", "nature_reserve", "slipway", "pitch",
                "sports_centre", "swimming_pool", "playground", "garden"},
    "amenity": {"restaurant", "bar", "cafe", "fast_food", "pub", "parking",
                "school", "college", "university", "townhall", "place_of_worship",
                "fuel", "toilets", "library", "police", "fire_station"},
    "tourism": {"hotel", "motel", "camp_site", "caravan_site", "museum",
                "viewpoint", "picnic_site", "guest_house"},
    "boundary": None, "highway": None, "railway": None, "natural": None,
    "waterway": None, "man_made": None, "building": {"house", "residential", "apartments"},
}
EXCLUDE_DOMAINS = re.compile(
    r"\.(gov|mil|org|edu|us)\.$|(^|\.)(omnihotels|marriott|hilton|hyatt|"
    r"ihg|wyndham|choicehotels|capecoral|facebook|instagram|twitter|x|tiktok|youtube|yelp|tripadvisor|google|"
    r"wikipedia|linktr|westmarine|basspro|cabelas|walmart|dickssportinggoods|"
    r"academy|marinemax|onewatermarine|suntex|safeharbor|nps|fws|usace|"
    r"myfwc|state\.\w\w\.us|business\.site)\.",
    re.I,
)
EXCLUDE_NAME = re.compile(r"\b(yacht club|sailing club|boat club|ramp|launch|"
                          r"park|state park|county|city of|pier$|fishing pier|"
                          r"fish house|seafood|grill|restaurant|hotel|inn|school|elementary|"
                          r"library|church)\b", re.I)


def tiles(box):
    s, w, n, e = box
    lat = s
    while lat < n:
        lon = w
        while lon < e:
            yield (round(lat, 2), round(lon, 2),
                   round(min(lat + TILE_DEG, n), 2), round(min(lon + TILE_DEG, e), 2))
            lon += TILE_DEG
        lat += TILE_DEG


def fetch(bbox):
    key = "_".join(str(x) for x in bbox)
    cache = CACHE_DIR / f"{key}.json"
    if cache.exists():
        return json.loads(cache.read_text())["elements"]
    q = QUERY.format(b=",".join(str(x) for x in bbox), name_re=NAME_RE)
    data = urllib.parse.urlencode({"data": q}).encode()
    delay = 10
    for attempt in range(8):
        url = SERVERS[attempt % len(SERVERS)]
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=150) as r:
                body = json.loads(r.read())
            if body.get("remark") and "error" in body["remark"].lower():
                raise RuntimeError(body["remark"][:120])
            CACHE_DIR.mkdir(exist_ok=True)
            cache.write_text(json.dumps(body))
            return body["elements"]
        except Exception as exc:
            print(f"    retry {attempt + 1} ({url.split('/')[2]}): {str(exc)[:90]}", flush=True)
            time.sleep(delay)
            delay = min(delay * 2, 120)
    print(f"    GAVE UP on tile {bbox}", flush=True)
    return []


def category(t):
    name = t.get("name", "").lower()
    desc = (name + " " + t.get("description", "")).lower()
    if re.search(r"charter|sportfish|fishing guide|guide service|fishing trip|deep sea", desc) or \
            (re.search(r"fishing", name) and t.get("shop") != "fishing"):
        return "Fishing / boat charter"
    if t.get("amenity") == "dive_centre" or t.get("shop") == "scuba_diving" or re.search(r"scuba|dive|diving|snorkel", name):
        return "Dive / snorkel"
    if t.get("amenity") == "boat_rental" or re.search(r"rental|jet ski|pontoon|kayak|paddle", name):
        return "Boat / watersport rental"
    if re.search(r"tour|cruise|dolphin|eco|sunset|parasail|sailing", name):
        return "Boat tour / cruise"
    if t.get("leisure") == "marina" or "marina" in name:
        return "Marina"
    if t.get("shop") == "boat" or re.search(r"yacht|boat", name):
        return "Boat dealer / service"
    if t.get("shop") == "fishing":
        return "Tackle / bait shop"
    return "Other marine"


def clean_url(u):
    u = u.strip().split(";")[0].strip()
    if not u:
        return ""
    if not re.match(r"https?://", u, re.I):
        u = "https://" + u
    p = urllib.parse.urlparse(u)
    if not p.netloc or "." not in p.netloc:
        return ""
    return f"{p.scheme.lower()}://{p.netloc.lower()}/"


def domain(u):
    return re.sub(r"^www\.", "", urllib.parse.urlparse(u).netloc)


def excluded(t):
    if t.get("brand") or t.get("brand:wikidata"):
        return True
    for k, vals in EXCLUDE_TAGS.items():
        if k in t and (vals is None or t[k] in vals):
            # a marina/rental tagged alongside e.g. building=yes is fine
            if not (t.get("leisure") == "marina" or t.get("amenity") in ("boat_rental", "dive_centre")):
                return True
    if EXCLUDE_NAME.search(t.get("name", "")):
        return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", default="raw_leads.csv")
    ap.add_argument("--regions", default=",".join(REGIONS))
    args = ap.parse_args()

    regions = [r.strip().upper() for r in args.regions.split(",") if r.strip()]
    all_tiles = [(r, b) for r in regions for b in tiles(REGIONS[r])]
    print(f"{len(all_tiles)} tiles across {', '.join(regions)}", flush=True)

    seen, rows = set(), []
    stats = {"raw": 0, "excluded": 0, "bad_url": 0, "dupe": 0}
    for i, (region, bbox) in enumerate(all_tiles, 1):
        was_cached = (CACHE_DIR / ("_".join(str(x) for x in bbox) + ".json")).exists()
        elements = fetch(bbox)
        stats["raw"] += len(elements)
        added = 0
        for el in elements:
            t = el.get("tags", {})
            name = t.get("name", "").strip()
            if not name or excluded(t):
                stats["excluded"] += 1
                continue
            url = clean_url(t.get("website") or t.get("contact:website") or "")
            if not url or EXCLUDE_DOMAINS.search(domain(url) + "."):
                stats["bad_url"] += 1
                continue
            d = domain(url)
            if d in seen:
                stats["dupe"] += 1
                continue
            seen.add(d)
            c = el.get("center") or {"lat": el.get("lat"), "lon": el.get("lon")}
            rows.append({
                "Company Name": name,
                "Website": url,
                "Category": category(t),
                "City": t.get("addr:city", ""),
                "State": t.get("addr:state", ""),
                "Region": region,
                "Phone": t.get("phone") or t.get("contact:phone", ""),
                "Email (OSM)": t.get("email") or t.get("contact:email", ""),
                "Lat": c.get("lat", ""),
                "Lon": c.get("lon", ""),
                "Source": f"OpenStreetMap {el['type']}/{el['id']}",
            })
            added += 1
        print(f"[{i}/{len(all_tiles)}] {region} {bbox}: {len(elements)} found, +{added} new (total {len(rows)})", flush=True)
        if not was_cached:
            time.sleep(PAUSE_S)

    fields = list(rows[0].keys()) if rows else ["Company Name", "Website"]
    with open(args.output, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"\nDone: {len(rows)} leads -> {args.output}  {stats}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
