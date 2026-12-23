#!/usr/bin/env python3
"""Fills in the nearest named street for spots without one, so the app can show "Medená" instead of "Parking Spot".

  add_streets.py --out extra            # uses the _roads_<country>.osm.pbf files extract_country.py left in --out
  add_streets.py --out extra --roads slovakia.osm.pbf

Run it last, after the official data was added. Spots that already have an `addr:street` keep it. All road files are
read in one go, because a spot near a border can lie in one country's tile and next to the other one's street.
Needs the `osmium` Python module (pyosmium).
"""
import argparse, glob, json, math, os, re

from build_snapshots import log

MAX_DISTANCE_M = 100  # further than this, the street says little about where the spot is
ROAD_TYPES = ["trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street",
              "pedestrian", "service", "road"]
CELL = 0.002  # degrees, roughly 220 x 150 m


def cells(south, west, north, east):
    for r in range(math.floor(south / CELL), math.floor(north / CELL) + 1):
        for c in range(math.floor(west / CELL), math.floor(east / CELL) + 1):
            yield r, c


def distance_to_segment(lat, lon, a, b):
    """Metres from a point to the segment a-b ((lat, lon) pairs), on a plane around the point."""
    kx, ky = 111320 * math.cos(math.radians(lat)), 111320
    ax, ay, bx, by = (a[1] - lon) * kx, (a[0] - lat) * ky, (b[1] - lon) * kx, (b[0] - lat) * ky
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = 0 if length2 == 0 else max(0, min(1, -(ax * dx + ay * dy) / length2))
    return math.hypot(ax + t * dx, ay + t * dy)


def assign_streets(spots, roads):
    """Sets `street` on every spot without one that has a named road within MAX_DISTANCE_M; returns how many.
    `roads` yields (name, [(lat, lon), ...])."""
    grid, best = {}, {}
    for i, s in enumerate(spots):
        if s.get("street"):
            continue
        dlat = MAX_DISTANCE_M / 111320
        dlon = dlat / math.cos(math.radians(s["latitude"]))
        for cell in cells(s["latitude"] - dlat, s["longitude"] - dlon, s["latitude"] + dlat, s["longitude"] + dlon):
            grid.setdefault(cell, []).append(i)
    for name, points in roads:
        for a, b in zip(points, points[1:]):
            near = set()
            for cell in cells(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])):
                near.update(grid.get(cell, ()))
            for i in near:
                d = distance_to_segment(spots[i]["latitude"], spots[i]["longitude"], a, b)
                # The name breaks ties, so a junction gives the same street every week.
                if d <= MAX_DISTANCE_M and (i not in best or (d, name) < best[i]):
                    best[i] = (d, name)
    for i, (_, name) in best.items():
        spots[i]["street"] = name
    return len(best)


def read_roads(paths):
    import osmium
    types = set(ROAD_TYPES)
    for path in paths:
        for way in osmium.FileProcessor(path).with_locations().with_filter(osmium.filter.KeyFilter("highway")):
            if not way.is_way() or way.tags.get("highway") not in types or not way.tags.get("name"):
                continue
            yield way.tags["name"], [(n.location.lat, n.location.lon) for n in way.nodes if n.location.valid()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="extra")
    ap.add_argument("--roads", nargs="*", help="road files to use instead of --out's _roads_*.osm.pbf")
    args = ap.parse_args()
    roads = args.roads or sorted(glob.glob(os.path.join(args.out, "_roads_*.osm.pbf")))
    if not roads:
        ap.error("no road files; run extract_country.py first or give --roads")

    tiles = {}
    for name in sorted(os.listdir(args.out)):
        if re.fullmatch(r"-?\d+_-?\d+\.json", name):
            with open(os.path.join(args.out, name)) as f:
                tiles[name] = json.load(f)
    spots = [s for items in tiles.values() for s in items]
    filled = assign_streets(spots, read_roads(roads))
    for name, items in tiles.items():
        with open(os.path.join(args.out, name), "w") as f:
            json.dump(items, f, ensure_ascii=False, separators=(",", ":"))
    log(f"streets: {filled} filled in, {sum(1 for s in spots if not s.get('street'))} of {len(spots)} spots without one")


if __name__ == "__main__":
    main()
