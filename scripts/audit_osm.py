#!/usr/bin/env python3
"""Lists OpenStreetMap accessible-parking places that deserve a look by a person. It never changes the app's data.

  audit_osm.py --pbf slovakia-latest.osm.pbf --out report             # full report, including the comparison with cities
  audit_osm.py --pbf slovakia-latest.osm.pbf --out report --no-cities # OpenStreetMap only

Writes report.html (to click through), places.csv and summary.md. Two kinds of checks:
- against a city's own parking layer: is there a public accessible space, something else, or no record at all?
  "No record" is not an error, cities mostly record only the parking they manage.
- without city data: long rows of accessible spaces, car parks reserved mostly for disabled people, old edits.
City layers have no licence for reuse yet, so keep a report made with them private. Needs pyosmium.
"""
import argparse, csv, html, json, math, os, random, time, urllib.parse, urllib.request
from collections import Counter
from datetime import date, datetime, timezone

from build_snapshots import UA, log, to_spot

NEAR_M = 15           # a city space this close to the mapped place counts as the same place
OVERLAP_M = 3         # other parking contradicts OSM only if it practically lies on the mapped place
MISSING_M = 25        # same distance import_official.py uses to tell new places from known ones
ROW_GAP_M, ROW_MIN = 6, 8
RESERVED_MIN = 5
STALE_DAYS = 3 * 365

# Only the category field and the shape are requested: some layers also hold plates, names or notes.
# `public` = accessible and open to anyone, `assigned` = accessible but private or tied to a person, the rest = other.
CITIES = {
    "Trenčín": [
        {"url": "https://services3.arcgis.com/goZLUACRDSDrf4xu/arcgis/rest/services/Vyhradené_parkovanie/FeatureServer/0",
         "field": "DOVOD_VYHR", "public": ["ZŤP - verejné"], "assigned": ["ZŤP - individuálne"]},
        {"url": "https://services3.arcgis.com/goZLUACRDSDrf4xu/arcgis/rest/services/Platené_parkovanie/FeatureServer/0"},
    ],
    "Bratislava-Dúbravka": [
        {"url": "https://services-eu1.arcgis.com/sF2W5owmzDfZHYpi/arcgis/rest/services/Parkovací_box_verejná/FeatureServer/10",
         "field": "Typ_park", "public": ["V-tzp"], "assigned": ["S-tzp", "S-market-tzp"]},
    ],
    "Bratislava-Podunajské Biskupice": [
        {"url": "https://services-eu1.arcgis.com/2u0lIlBimpDzGmeV/arcgis/rest/services/ParkovacieMiestaNEW_f99d983fe74b44f4b01da850e260ed6f/FeatureServer/0",
         "field": "Kategoria", "public": [3], "assigned": [4]},
    ],
}

GROUPS = {  # in the order a person should go through them
    "conflict": "Mesto tam eviduje iné parkovanie",
    "assigned": "Mesto tam eviduje súkromné alebo pridelené miesto pre ŤZP",
    "row": f"Rad {ROW_MIN} a viac susedných miest",
    "reserved": f"Aspoň {RESERVED_MIN} miest pre ŤZP, ktoré tvoria polovicu parkoviska alebo viac",
    "stale": "Bez úpravy viac ako 3 roky",
    "sample": "Náhodná vzorka na odhad spoľahlivosti",
}


# --- geometry; a shape is a list of (lat, lon), closed when it is an area ---

def to_plane(shape, lat, lon):
    kx = 111320 * math.cos(math.radians(lat))
    return [((p[1] - lon) * kx, (p[0] - lat) * 111320) for p in shape]


def point_to_shape(p, shape):
    """Metres from a plane point to a shape; 0 inside a closed one."""
    if len(shape) == 1:
        return math.hypot(shape[0][0] - p[0], shape[0][1] - p[1])
    best, inside = math.inf, False
    for (ax, ay), (bx, by) in zip(shape, shape[1:]):
        ax, ay, bx, by = ax - p[0], ay - p[1], bx - p[0], by - p[1]
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        t = 0 if length2 == 0 else max(0, min(1, -(ax * dx + ay * dy) / length2))
        best = min(best, math.hypot(ax + t * dx, ay + t * dy))
        if (ay > 0) != (by > 0) and ax - ay * dx / dy > 0:
            inside = not inside
    return 0 if inside and shape[0] == shape[-1] else best


def crosses(a, b, c, d):
    side = lambda p, q, r: (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0


def distance(a, b):
    """Metres between two shapes, 0 if they touch or overlap."""
    lat, lon = a[0]
    a, b = to_plane(a, lat, lon), to_plane(b, lat, lon)
    if any(crosses(p, q, r, s) for p, q in zip(a, a[1:]) for r, s in zip(b, b[1:])):
        return 0
    return min(min(point_to_shape(p, b) for p in a), min(point_to_shape(p, a) for p in b))


def center(shape):
    lats, lons = [p[0] for p in shape], [p[1] for p in shape]
    return (min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2


def bounds(shape, margin_m=0):
    lats, lons = [p[0] for p in shape], [p[1] for p in shape]
    dlat = margin_m / 111320
    dlon = dlat / math.cos(math.radians(lats[0]))
    return min(lats) - dlat, min(lons) - dlon, max(lats) + dlat, max(lons) + dlon


def overlap(a, b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


# --- OpenStreetMap ---

def read_osm(pbf):
    """Accessible-parking places the app would show, with their shape and date of the last edit."""
    import osmium
    places = []
    for obj in osmium.FileProcessor(pbf).with_locations().with_filter(osmium.filter.KeyFilter("parking_space", "capacity:disabled")):
        if obj.is_node():
            shape = [(obj.location.lat, obj.location.lon)]
        elif obj.is_way():
            shape = [(n.location.lat, n.location.lon) for n in obj.nodes if n.location.valid()]
        else:
            continue
        if not shape:
            continue
        lat, lon = center(shape)
        tags = {t.k: t.v for t in obj.tags}
        # The same rules as the app's data, so private places are not reviewed for nothing.
        if to_spot("disabledParking", {"id": obj.id, "lat": lat, "lon": lon, "tags": tags}):
            places.append({"kind": "node" if obj.is_node() else "way", "id": obj.id, "shape": shape, "tags": tags,
                           "edited": obj.timestamp.date()})
    return places


# --- cities ---

def get_json(url, params):
    full = urllib.parse.quote(url, safe=":/") + "?" + urllib.parse.urlencode({**params, "f": "json"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(full, headers={"User-Agent": UA}), timeout=60) as r:
                data = json.load(r)
            if "error" not in data:
                return data
            problem = data["error"].get("message")
        except Exception as e:  # noqa: BLE001
            problem = e
        if attempt < 3:
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"{url}: {problem}")


def kind_of(layer, value):
    return "public" if value in layer.get("public", ()) else "assigned" if value in layer.get("assigned", ()) else "other"


def read_layer(layer):
    """Every feature of a city layer as (kind, shape). Fails rather than return part of the layer."""
    query, features, empty = layer["url"] + "/query", [], 0
    expected = get_json(query, {"where": "1=1", "returnCountOnly": "true"})["count"]
    while len(features) + empty < expected:
        page = get_json(query, {"where": "1=1", "outFields": layer.get("field", ""), "outSR": 4326, "returnGeometry": "true",
                                "resultOffset": len(features) + empty, "resultRecordCount": 1000})["features"]
        if not page:
            raise RuntimeError(f"{layer['url']}: got {len(features) + empty} of {expected} features")
        for f in page:
            g = f.get("geometry") or {}
            rings = g.get("rings") or ([[(g["x"], g["y"])]] if isinstance(g.get("x"), (int, float)) else [])
            if not rings:
                empty += 1
                continue
            outer = max(rings, key=len)
            features.append((kind_of(layer, f["attributes"].get(layer.get("field"))), [(y, x) for x, y, *_ in outer]))
    if layer.get("public") and not any(k == "public" for k, _ in features):
        raise RuntimeError(f"{layer['url']}: no public accessible space, the categories probably changed")
    return features


def compare(places, features):
    """Sets `city` on places inside the city's area; returns the city's public spaces OpenStreetMap lacks."""
    boxes = [(kind, shape, bounds(shape)) for kind, shape in features]
    area = (min(b[0] for *_, b in boxes), min(b[1] for *_, b in boxes), max(b[2] for *_, b in boxes), max(b[3] for *_, b in boxes))
    local = [p for p in places if overlap(area, bounds(p["shape"]))]
    for p in local:
        reach = bounds(p["shape"], NEAR_M)
        best = {}
        for kind, shape, box in boxes:
            if overlap(reach, box):
                best[kind] = min(best.get(kind, math.inf), distance(p["shape"], shape))
        if best.get("public", math.inf) <= NEAR_M:
            p["city"] = "confirmed"
        elif best.get("assigned", math.inf) <= OVERLAP_M:
            p["city"] = "assigned"
        elif best.get("other", math.inf) <= OVERLAP_M:
            p["city"] = "conflict"
        else:
            p["city"] = "unrecorded"
    return [shape for kind, shape in features if kind == "public"
            and not any(overlap(bounds(shape, MISSING_M), bounds(p["shape"])) and distance(shape, p["shape"]) <= MISSING_M for p in local)], local


# --- checks that need no city data ---

def number(value):
    return int(value) if value and value.isdigit() else None


def rows(places):
    """Groups of at least ROW_MIN single accessible spaces, each within ROW_GAP_M of the next."""
    singles = [(p, center(p["shape"])) for p in places if p["tags"].get("parking_space") == "disabled"]
    cell = lambda c: (math.floor(c[0] * 5000), math.floor(c[1] * 5000))  # about 22 x 15 m
    grid = {}
    for i, (_, c) in enumerate(singles):
        grid.setdefault(cell(c), []).append(i)
    seen, found = set(), []
    for start in range(len(singles)):
        if start in seen:
            continue
        seen.add(start)
        todo, group = [start], []
        while todo:
            i = todo.pop()
            group.append(singles[i][0])
            r, c = cell(singles[i][1])
            for j in [j for dr in (-1, 0, 1) for dc in (-1, 0, 1) for j in grid.get((r + dr, c + dc), ())]:
                if j not in seen and distance([singles[i][1]], [singles[j][1]]) <= ROW_GAP_M:
                    seen.add(j)
                    todo.append(j)
        if len(group) >= ROW_MIN:
            found.append(group)
    return found


def flag(places, today, sample_size, seed):
    for p in places:
        p["flags"] = [p["city"]] if p.get("city") in ("conflict", "assigned") else []
    for group in rows(places):
        for p in group:
            p["flags"].append("row")
            p["row"] = (min(q["id"] for q in group), len(group))
    for p in places:
        tags = p["tags"]
        reserved, total = number(tags.get("capacity:disabled")), number(tags.get("capacity"))
        if reserved and total and reserved >= RESERVED_MIN and reserved * 2 >= total:
            p["flags"].append("reserved")
        checked = p["edited"]
        try:
            checked = max(checked, date.fromisoformat(tags.get("check_date", "")))
        except ValueError:
            pass
        if (today - checked).days > STALE_DAYS:
            p["flags"].append("stale")
    # Sorted first, so the same seed gives the same places as long as OpenStreetMap doesn't change.
    ordered = sorted(places, key=lambda p: (p["kind"], p["id"]))
    for p in random.Random(seed).sample(ordered, min(sample_size, len(ordered))):
        p["flags"].append("sample")


# --- report ---

def links(p):
    lat, lon = center(p["shape"])
    return {"osm": f"https://www.openstreetmap.org/{p['kind']}/{p['id']}",
            "satellite": f"https://www.google.com/maps/@?api=1&map_action=map&center={lat:.6f},{lon:.6f}&zoom=20&basemap=satellite",
            "street": f"https://www.google.com/maps/@?api=1&map_action=pano&viewpoint={lat:.6f},{lon:.6f}"}


def describe(p):
    t = p["tags"]
    parts = [t.get("name") or t.get("operator"), t.get("addr:street")]
    if "row" in p:
        parts.append(f"rad {p['row'][1]} miest")
    if t.get("capacity:disabled"):
        parts.append(f"ŤZP {t['capacity:disabled']}" + (f" z {t['capacity']}" if t.get("capacity") else ""))
    if t.get("access") == "customers":
        parts.append("len pre zákazníkov")
    return " · ".join(x for x in parts if x) or "jedno miesto"


def review_list(places, group):
    """Places of a group; a row is one line, because one look settles all of it."""
    out, seen = [], set()
    for p in sorted((p for p in places if group in p["flags"]), key=lambda p: (p["edited"], p["id"])):
        if group == "row":
            if p["row"][0] in seen:
                continue
            seen.add(p["row"][0])
        out.append(p)
    return out


def summarize(places, cities, today):
    lines = [f"# Kontrola miest pre ŤZP v OpenStreetMap, {today}", "", f"Miest, ktoré appka zobrazuje: {len(places)}", "",
             "| Na kontrolu | Položiek | Miest |", "|---|---|---|"]
    for g, title in GROUPS.items():
        lines.append(f"| {title} | {len(review_list(places, g))} | {sum(g in p['flags'] for p in places)} |")
    if cities:
        lines += ["", "| Mesto | V OSM | Potvrdené | Iné parkovanie | Súkromné/pridelené | Mesto neeviduje | Verejné miesta mesta | Z nich chýba v OSM |",
                  "|---|---|---|---|---|---|---|---|"]
        for name, c in cities.items():
            if "error" in c:
                lines.append(f"| {name} | nepodarilo sa načítať | | | | | | |")
            else:
                n = c["counts"]
                lines.append(f"| {name} | {sum(n.values())} | {n['confirmed']} | {n['conflict']} | {n['assigned']} | {n['unrecorded']} | {c['public']} | {len(c['missing'])} |")
    return "\n".join(lines) + "\n"


def write_report(places, cities, today, out):
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "summary.md"), "w") as f:
        f.write(summarize(places, cities, today))
    with open(os.path.join(out, "places.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["flags", "city", "osm", "latitude", "longitude", "edited", "description", "satellite", "street_view"])
        for p in sorted((p for p in places if p["flags"]), key=lambda p: (p["kind"], p["id"])):
            lat, lon = center(p["shape"])
            u = links(p)
            w.writerow([" ".join(p["flags"]), p.get("city", ""), u["osm"], f"{lat:.6f}", f"{lon:.6f}", p["edited"], describe(p), u["satellite"], u["street"]])
    e = html.escape
    body = []
    for g, title in GROUPS.items():
        items = review_list(places, g)
        if not items:
            continue
        body.append(f"<details{' open' if g in ('conflict', 'assigned', 'row') else ''}><summary>{e(title)} ({len(items)})</summary><table>"
                    "<tr><th>Miesto</th><th>Upravené</th><th>Pozrieť</th></tr>")
        for p in items:
            u = links(p)
            body.append(f"<tr><td>{e(describe(p))}</td><td>{p['edited']}</td><td>" + " ".join(
                f'<a href="{e(u[k])}" target="_blank" rel="noopener">{label}</a>' for k, label in
                (("satellite", "Satelit"), ("street", "Ulica"), ("osm", "OSM"))) + "</td></tr>")
        body.append("</table></details>")
    for name, c in cities.items():
        if c.get("missing"):
            body.append(f"<details><summary>{e(name)}: v OSM chýba {len(c['missing'])} verejných miest</summary><table>")
            for shape in c["missing"]:
                p = {"shape": shape, "kind": "node", "id": 0}
                lat, lon = center(shape)
                u = links(p)
                body.append(f'<tr><td>{lat:.5f}, {lon:.5f}</td><td><a href="{e(u["satellite"])}" target="_blank" rel="noopener">Satelit</a> '
                            f'<a href="{e(u["street"])}" target="_blank" rel="noopener">Ulica</a></td></tr>')
            body.append("</table></details>")
    with open(os.path.join(out, "report.html"), "w") as f:
        f.write(f"""<!doctype html><html lang="sk"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Kontrola miest pre ŤZP</title><style>:root{{color-scheme:light dark}}body{{font:16px/1.5 system-ui;max-width:56rem;margin:2rem auto;padding:0 1rem}}
summary{{font-weight:600;padding:.6rem 0;cursor:pointer}}table{{width:100%;border-collapse:collapse}}td,th{{text-align:left;padding:.45rem .6rem .45rem 0;border-bottom:1px solid #8885;vertical-align:top}}
a{{margin-right:.8rem;white-space:nowrap}}</style><h1>Kontrola miest pre ŤZP</h1>
<p>{today}. Miesta v zozname nie sú automaticky chybné, treba ich pozrieť. V appke sa nič nezmenilo.</p>{''.join(body)}</html>""")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pbf", required=True, help="Geofabrik country extract")
    ap.add_argument("--out", default="report")
    ap.add_argument("--no-cities", action="store_true", help="skip the comparison with city layers")
    ap.add_argument("--sample", type=int, default=100)
    ap.add_argument("--seed", type=int, default=1, help="change it to get another random sample")
    args = ap.parse_args()
    today = datetime.now(timezone.utc).date()
    places = read_osm(args.pbf)
    if not places:
        raise SystemExit("no accessible parking in the PBF")
    cities = {}
    for name, layers in ({} if args.no_cities else CITIES).items():
        try:
            features = [f for layer in layers for f in read_layer(layer)]
        except Exception as e:  # noqa: BLE001  one city being down must not hide the others
            log(f"{name}: {e}")
            cities[name] = {"error": str(e)}
            continue
        missing, local = compare(places, features)
        cities[name] = {"missing": missing, "public": sum(k == "public" for k, _ in features), "counts": Counter(p["city"] for p in local)}
    flag(places, today, args.sample, args.seed)
    write_report(places, cities, today, args.out)
    print(summarize(places, cities, today))


if __name__ == "__main__":
    main()
