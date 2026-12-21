#!/usr/bin/env python3
"""Adds spots from official open-data sets to the per-tile files written by extract_country.py.

  import_official.py praha-ztp --out extra [--file ztp.geojson]

Run it after the country extraction: official points that lie within MERGE_RADIUS_M of an OpenStreetMap
accessible-parking spot in the same tile are dropped (OSM wins, it has more tags and is community-maintained);
the rest are added. Ids start at ID_BASE + the source's own object id so they cannot collide with OSM ids.
"""
import argparse, json, math, os, subprocess

from build_snapshots import UA, log
from extract_country import record_country, tile_id, write_tiles

MERGE_RADIUS_M = 25
ID_BASE = 1_000_000_000_000_000  # OSM ids are far below this

SOURCES = {
    "praha-ztp": {
        # IPR Praha / TSK: public disabled-parking spaces (ZTP/P) not tied to a registration plate. CC BY 4.0.
        "url": "https://lkod-iprpraha.hub.arcgis.com/api/download/v1/items/ab4a8cd8fc284b738ca806681559d694/geojson?layers=0",
        "country": "czech-republic",   # which region's manifest lists the resulting tiles
        "id_base": ID_BASE,
        "attribution": "© IPR Praha, CC BY 4.0",
    },
}


def dist_m(a, b, c, d):
    return math.hypot((a - c) * 111320, (b - d) * 111320 * math.cos(math.radians(a)))


def fetch(url, dest):
    subprocess.run(["curl", "-4", "-fL", "--retry", "6", "--retry-delay", "20", "--retry-all-errors", "-A", UA, "-o", dest, url], check=True)


def to_spots(geojson, id_base):
    spots = []
    for f in geojson["features"]:
        g, p = f.get("geometry") or {}, f.get("properties") or {}
        if g.get("type") != "Point":
            continue
        lon, lat = g["coordinates"][:2]
        count = p.get("pocet_ps")
        spots.append({"id": id_base + int(p["objectid"]), "category": "disabledParking", "latitude": round(lat, 6),
                      "longitude": round(lon, 6), "name": None, "street": None,
                      "capacity": int(count) if isinstance(count, (int, float)) and count > 0 else None})
    return spots


def add_to_tiles(spots, out_dir):
    """Merges `spots` into out_dir's tile files, skipping those next to an existing accessible-parking spot."""
    by_tile = {}
    for s in spots:
        by_tile.setdefault(tile_id(s["latitude"], s["longitude"]), []).append(s)
    added = skipped = 0
    for tid, items in by_tile.items():
        path = os.path.join(out_dir, f"{tid}.json")
        existing = json.load(open(path)) if os.path.exists(path) else []
        osm = [x for x in existing if x["category"] == "disabledParking" and x["id"] < ID_BASE]
        keep = []
        for s in items:
            if any(dist_m(s["latitude"], s["longitude"], o["latitude"], o["longitude"]) < MERGE_RADIUS_M for o in osm):
                skipped += 1
            else:
                keep.append(s)
        added += len(keep)
        if keep:
            write_tiles(keep, out_dir)
    return added, skipped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source", choices=sorted(SOURCES))
    ap.add_argument("--out", default="extra")
    ap.add_argument("--file", help="read this GeoJSON instead of downloading it")
    args = ap.parse_args()
    src = SOURCES[args.source]
    path = args.file
    if not path:
        path = os.path.join(args.out, f"_{args.source}.geojson.tmp")
        os.makedirs(args.out, exist_ok=True)
        fetch(src["url"], path)
    geo = json.load(open(path))
    if not args.file:
        os.remove(path)
    spots = to_spots(geo, src["id_base"])
    added, skipped = add_to_tiles(spots, args.out)
    record_country(src["country"], sorted({tile_id(s["latitude"], s["longitude"]) for s in spots}), args.out)
    log(f"{args.source}: {len(spots)} official points, {added} added, {skipped} already in OSM within {MERGE_RADIUS_M} m")


if __name__ == "__main__":
    main()
