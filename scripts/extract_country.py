#!/usr/bin/env python3
"""Extracts the app's categories from a Geofabrik country extract into per-tile spot files.

  extract_country.py austria --out extra          # downloads austria-latest.osm.pbf, writes extra/<row>_<col>.json
  extract_country.py --pbf some.osm.pbf --out extra --prefiltered

Needs `osmium` (osmium-tool, for the tag pre-filter) and the `osmium` Python module (pyosmium).
Tile files already present in --out are merged (union by category+id), so several countries can share
border tiles. Spots use the same JSON shape and ids as build_snapshots.py (the OSM id of the node/way).
"""
import argparse, json, math, os, shutil, subprocess, sys, tempfile, time, urllib.request

from add_streets import ROAD_TYPES
from build_snapshots import ORIGIN_LAT, ORIGIN_LON, TILE, UA, dedupe, log, to_spot

# Geofabrik path of every country we can build, relative to https://download.geofabrik.de/
COUNTRIES = {
    "slovakia": "europe/slovakia",
    "austria": "europe/austria",
    "czech-republic": "europe/czech-republic",
    "hungary": "europe/hungary",
    "poland": "europe/poland",
    "liechtenstein": "europe/liechtenstein",  # tiny; handy for testing the pipeline
    "luxembourg": "europe/luxembourg",
}

# Tags that make an object interesting; only nodes and ways, like the Overpass queries.
FILTERS = ["leisure=playground", "amenity=toilets", "parking_space=disabled", "capacity:disabled"]


def download(country, dest):
    url = f"https://download.geofabrik.de/{COUNTRIES[country]}-latest.osm.pbf"
    log(f"downloading {url}")
    # curl over IPv4: the Actions runners sometimes fail to reach Geofabrik over IPv6 ("Network is unreachable").
    subprocess.run(["curl", "-4", "-fL", "--retry", "6", "--retry-delay", "20", "--retry-all-errors",
                    "-A", UA, "-o", dest, url], check=True)
    log(f"  {os.path.getsize(dest) / 1e6:.0f} MB")


def prefilter(src, dest):
    exprs = [f"{kind}/{f}" for f in FILTERS for kind in ("n", "w")]
    subprocess.run(["osmium", "tags-filter", src, *exprs, "-o", dest, "--overwrite"], check=True)


def extract_roads(src, dest):
    """Keeps the country's roads next to the tiles; add_streets.py takes the nearest street's name from them."""
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    subprocess.run(["osmium", "tags-filter", src, "w/highway=" + ",".join(ROAD_TYPES), "-o", dest, "--overwrite"], check=True)


def categories(tags):
    """Categories an object belongs to, mirroring the Overpass queries in build_snapshots.py."""
    out = []
    if tags.get("leisure") == "playground":
        out.append("playground")
    if tags.get("amenity") == "toilets":
        out.append("toilet")
    cap = tags.get("capacity:disabled", "")
    if tags.get("parking_space") == "disabled" or (cap.isdigit() and int(cap) > 0):
        out.append("disabledParking")
    return out


def extract(pbf):
    """All matching spots of a (pre-filtered) PBF. Ways get the centre of their bounding box, like `out center`."""
    import osmium
    spots = []
    for obj in osmium.FileProcessor(pbf).with_locations():
        if not obj.is_node() and not obj.is_way():
            continue
        tags = {t.k: t.v for t in obj.tags}
        cats = categories(tags)
        if not cats:
            continue
        if obj.is_node():
            if not obj.location.valid():
                continue
            lat, lon = obj.location.lat, obj.location.lon
        else:
            pts = [(n.location.lat, n.location.lon) for n in obj.nodes if n.location.valid()]
            if not pts:
                continue
            lat = (min(p[0] for p in pts) + max(p[0] for p in pts)) / 2
            lon = (min(p[1] for p in pts) + max(p[1] for p in pts)) / 2
        element = {"id": obj.id, "tags": tags, "lat": lat, "lon": lon}
        for cat in cats:
            spot = to_spot(cat, element)
            if spot:
                spots.append(spot)
    return spots


def tile_id(lat, lon):
    return f"{math.floor((lat - ORIGIN_LAT) / TILE)}_{math.floor((lon - ORIGIN_LON) / TILE)}"


def write_tiles(spots, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    buckets = {}
    for s in spots:
        buckets.setdefault(tile_id(s["latitude"], s["longitude"]), []).append(s)
    for tid, items in buckets.items():
        path = os.path.join(out_dir, f"{tid}.json")
        if os.path.exists(path):
            with open(path) as f:
                items = json.load(f) + items
        unique = {(s["category"], s["id"]): s for s in items}.values()
        with open(path, "w") as f:
            json.dump(sorted(unique, key=lambda s: s["id"]), f, ensure_ascii=False, separators=(",", ":"))
    return sorted(buckets)


def record_country(country, tile_ids, out_dir):
    """Remember which tiles a country touches (build_snapshots.py turns this into per-region manifests)."""
    path = os.path.join(out_dir, "_countries.json")
    known = json.load(open(path)) if os.path.exists(path) else {}
    known[country] = sorted(set(known.get(country, [])) | set(tile_ids))
    with open(path, "w") as f:
        json.dump(known, f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("country", nargs="?", choices=sorted(COUNTRIES))
    ap.add_argument("--pbf", help="use this file instead of downloading the country")
    ap.add_argument("--prefiltered", action="store_true", help="--pbf is already tag-filtered (skip osmium)")
    ap.add_argument("--out", default="extra")
    args = ap.parse_args()
    if not args.country and not args.pbf:
        ap.error("give a country or --pbf")

    with tempfile.TemporaryDirectory() as tmp:
        src = args.pbf
        if not src:
            src = os.path.join(tmp, "country.osm.pbf")
            download(args.country, src)
        filtered = src
        if not args.prefiltered:
            filtered = os.path.join(tmp, "filtered.osm.pbf")
            prefilter(src, filtered)
            if args.country:
                extract_roads(src, os.path.join(args.out, f"_roads_{args.country}.osm.pbf"))
        spots = dedupe(extract(filtered))
    tile_ids = write_tiles(spots, args.out)
    tiles = len(tile_ids)
    if args.country:
        record_country(args.country, tile_ids, args.out)
    counts = {}
    for s in spots:
        counts[s["category"]] = counts.get(s["category"], 0) + 1
    log(f"{args.country or args.pbf}: {len(spots)} spots in {tiles} tiles {counts}")


if __name__ == "__main__":
    main()
