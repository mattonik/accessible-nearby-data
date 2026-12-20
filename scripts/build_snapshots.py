#!/usr/bin/env python3
"""Builds the data snapshots the Accessible Nearby app downloads.

Output (in --out, default ./site), published via GitHub Pages:
  manifest.json            {"version", "generated", "tileSize", "tiles": [{"id","south","west","north","east","count","sha256","path"}]}
  tiles/<row>_<col>.json   array of spots in the app's Spot JSON format

Data: OpenStreetMap contributors (ODbL), downloaded from the public Overpass API in 0.5-degree tiles, one query
per category. A tile whose download keeps failing falls back to its copy from the previously published
snapshot (--previous-url), so one bad Overpass day doesn't empty a tile.
"""
import argparse, hashlib, json, math, os, sys, time, urllib.error, urllib.parse, urllib.request

OVERPASS = ["https://overpass-api.de/api/interpreter"]
UA = "AccessibleNearbyData/1.0 (GitHub Actions snapshot build)"
TILE = 0.5
# Tile ids are "<row>_<col>" counted from this origin and may be negative (west of 16.5 E / south of 47.5 N).
ORIGIN_LAT, ORIGIN_LON = 47.5, 16.5
# Regions to cover (south, west, north, east); every 0.5-degree tile touching one of them is built.
REGIONS = {
    "Slovakia": (47.73, 16.83, 49.61, 22.57),
    "Vienna": (48.10, 16.18, 48.33, 16.58),
    "Brno": (49.13, 16.50, 49.27, 16.72),
    "Prague": (49.94, 14.22, 50.18, 14.71),
}

CATEGORIES = {
    "disabledParking": [
        'node["amenity"="parking_space"]["parking_space"="disabled"]',
        'way["amenity"="parking_space"]["parking_space"="disabled"]',
        'node["amenity"="parking"]["capacity:disabled"~"^[1-9]"]',
        'way["amenity"="parking"]["capacity:disabled"~"^[1-9]"]',
        'node["capacity:disabled"~"^[1-9]"]',
        'way["capacity:disabled"~"^[1-9]"]',
    ],
    "playground": ['node["leisure"="playground"]', 'way["leisure"="playground"]'],
    "toilet": ['node["amenity"="toilets"]', 'way["amenity"="toilets"]'],
}


def tiles_for_regions():
    """(row, col) of every tile intersecting a region, sorted."""
    out = set()
    for south, west, north, east in REGIONS.values():
        for r in range(math.floor((south - ORIGIN_LAT) / TILE), math.floor((north - ORIGIN_LAT) / TILE) + 1):
            for c in range(math.floor((west - ORIGIN_LON) / TILE), math.floor((east - ORIGIN_LON) / TILE) + 1):
                out.add((r, c))
    return sorted(out)


def log(*a):
    print(*a, flush=True)


def query(bbox, clauses, attempts):
    q = "[out:json][timeout:180];\n(\n" + "\n".join(f"  {c}({bbox});" for c in clauses) + "\n);\nout center;"
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(
                OVERPASS[attempt % len(OVERPASS)] + "?" + urllib.parse.urlencode({"data": q}),
                headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=240) as r:
                d = json.load(r)
            if "runtime error" in d.get("remark", ""):
                raise RuntimeError(d["remark"][:80])
            return d["elements"]
        except Exception as e:  # noqa: BLE001 - any failure is retried
            log(f"    retry {attempt + 1}/{attempts}: {str(e)[:80]}")
            time.sleep(min(20 + 15 * attempt, 120))
    return None


def dist_m(a, b, c, d):
    return math.hypot((a - c) * 111320, (b - d) * 111320 * math.cos(math.radians(a)))


def to_spot(category, e):
    t = e.get("tags", {})
    lat = e.get("lat", e.get("center", {}).get("lat"))
    lon = e.get("lon", e.get("center", {}).get("lon"))
    if lat is None or lon is None:
        return None
    cap = t.get("capacity:disabled", "")
    if category == "disabledParking" and not (t.get("parking_space") == "disabled" or (cap.isdigit() and int(cap) > 0)):
        return None
    s = {"id": e["id"], "category": category, "latitude": round(lat, 6), "longitude": round(lon, 6),
         "name": t.get("name"), "capacity": int(cap) if cap.isdigit() else None, "street": t.get("addr:street")}
    if t.get("wheelchair") in ("yes", "limited", "no"):
        s["wheelchairAccessible"] = t["wheelchair"]
    if "changing_table" in t:
        s["hasChangingTable"] = t["changing_table"] == "yes"
    return s


def dedupe(spots):
    """Individually mapped parking spaces within 8 m of each other collapse to one entry."""
    out, grid = [], {}
    for s in sorted(spots, key=lambda s: s["id"]):
        key = (int(s["latitude"] * 200), int(s["longitude"] * 200))
        if s["category"] == "disabledParking":
            near = any(o["category"] == "disabledParking" and dist_m(s["latitude"], s["longitude"], o["latitude"], o["longitude"]) < 8
                       for dx in (-1, 0, 1) for dy in (-1, 0, 1) for o in grid.get((key[0] + dx, key[1] + dy), []))
            if near:
                continue
        out.append(s)
        grid.setdefault(key, []).append(s)
    return out


def previous_tile(prev_url, path):
    if not prev_url:
        return None
    try:
        with urllib.request.urlopen(f"{prev_url.rstrip('/')}/{path}", timeout=60) as r:
            return json.load(r)
    except Exception:  # noqa: BLE001
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="site")
    ap.add_argument("--previous-url", default="")
    ap.add_argument("--attempts", type=int, default=3)
    ap.add_argument("--reuse-previous", action="store_true", help="reuse tiles from the previously published snapshot instead of downloading them again; only tiles missing there are downloaded")
    ap.add_argument("--seed-dir", default="", help="directory with ready-made tile files (<row>_<col>.json); those tiles are reused instead of downloaded")
    args = ap.parse_args()

    os.makedirs(os.path.join(args.out, "tiles"), exist_ok=True)
    tiles, failed = [], []
    for r, c in tiles_for_regions():
        s, w = round(ORIGIN_LAT + r * TILE, 4), round(ORIGIN_LON + c * TILE, 4)
        n, e = round(s + TILE, 4), round(w + TILE, 4)
        tid = f"{r}_{c}"
        path = f"tiles/{tid}.json"
        bbox = f"{s},{w},{n},{e}"
        log(f"tile {tid} ({bbox})")
        seed_file = os.path.join(args.seed_dir, f"{tid}.json") if args.seed_dir else ""
        spots, ok = [], True
        seeded = bool(seed_file) and os.path.exists(seed_file)
        if seeded:
            with open(seed_file) as f:
                spots = json.load(f)
            log("  reusing seed tile")
        elif args.reuse_previous:
            prev = previous_tile(args.previous_url, path)
            if prev is not None:
                spots, seeded = prev, True
                log("  reusing previously published tile")
        for cat, clauses in ({} if seeded else CATEGORIES).items():
            els = query(bbox, clauses, args.attempts)
            if els is None:
                ok = False
                break
            spots += [x for x in (to_spot(cat, el) for el in els) if x]
        if not ok:
            prev = previous_tile(args.previous_url, path)
            failed.append(tid)
            if prev is None:
                log(f"  tile {tid}: failed and no previous copy, skipped")
                continue
            log(f"  tile {tid}: failed, reusing previous snapshot")
            spots = prev
        spots = dedupe(spots)
        if not spots:
            continue
        body = json.dumps(spots, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
        with open(os.path.join(args.out, path), "wb") as f:
            f.write(body)
        tiles.append({"id": tid, "south": round(s, 4), "west": round(w, 4), "north": round(n, 4), "east": round(e, 4),
                      "count": len(spots), "sha256": hashlib.sha256(body).hexdigest(), "path": path})
        log(f"  {len(spots)} spots")

    manifest = {"version": 1, "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "tileSize": TILE,
                "attribution": "© OpenStreetMap contributors (ODbL)", "tiles": tiles}
    with open(os.path.join(args.out, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=1)
    with open(os.path.join(args.out, "index.html"), "w") as f:
        f.write("<!doctype html><title>Accessible Nearby data</title><p>Data snapshots for the Accessible Nearby app. "
                "<a href='manifest.json'>manifest.json</a>. © OpenStreetMap contributors (ODbL).")
    log(f"{len(tiles)} tiles, {sum(t['count'] for t in tiles)} spots, failed tiles: {failed or 'none'}")
    if len(failed) > len(tiles) // 2:
        sys.exit("too many failed tiles, not publishing")


if __name__ == "__main__":
    main()
