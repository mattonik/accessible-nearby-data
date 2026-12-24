# Accessible Nearby data

Data snapshots, updated twice a week, for the Accessible Nearby iOS app: accessible parking, playgrounds and public toilets in Slovakia, Austria, Czechia, Hungary and Poland (more countries are added step by step),
cut into 0.5° tiles and published with GitHub Pages (`manifest.json` + `tiles/*.json`).

A GitHub Action (`.github/workflows/update-data.yml`) republishes everything every Sunday and Wednesday. Run it by hand from the Actions tab if needed.

The tiles come from:
- **Geofabrik country extracts** (`scripts/extract_country.py`): the Action downloads `<country>-latest.osm.pbf`, keeps the relevant tags with `osmium tags-filter`, and writes per-tile JSON. Fast and gentle on public servers; this is the way to add a country (add it to `COUNTRIES` in the script and to the default list in the workflow).
- **Overpass API** (`scripts/build_snapshots.py`, `REGIONS`): no longer used by default. It can still build Slovakia (`regions=all`), which takes about two hours.

To test a change without touching the live data, run the workflow with *publish* switched off (for example `countries=liechtenstein,luxembourg`, `regions=none`).

Data © OpenStreetMap contributors, available under the [ODbL](https://www.openstreetmap.org/copyright).

## When Geofabrik is unreachable
Some GitHub runners can't connect to Geofabrik, and waiting doesn't help. Both workflows check the connection first (`scripts/check_geofabrik.sh`). If it fails, `rerun.yml` reruns the failed jobs on a new runner, at most five times. If every attempt fails, the last published data stays online. To test this, run the audit by hand with `simulated_outages=2`.

## Access rules
Objects tagged `access=private`, `no` or `residents` are left out: the public can't use them. A parking space is kept if it also says `disabled=yes|designated` or `access:disabled=yes|designated`. `access=customers` places are kept and marked with `"access": "customers"`. The app applies the same rules when it falls back to Overpass.

After changing these rules, publish with a full run (`reuse_previous` off): reused tiles keep whatever was published before.

## Published files
- `street` in a spot is its mapped address, or else the nearest named street within 100 m (`scripts/add_streets.py`).
- `index.json` – list of regions (id, name, bounding box, tile and spot counts, manifest path). Apps read this first.
- `regions/<id>.json` – manifest of one region's tiles (`id`, bounds, `count`, `sha256`, `path`). Tiles on a border appear in both regions.
- `tiles/<row>_<col>.json` – the spots of one 0.5° tile.
- `manifest.json` – every tile in one file; kept for app builds that predate `index.json`.

## Official open data
`scripts/import_official.py` adds points from official open-data sets on top of the OSM tiles. Currently: **Praha-ztp**, the public ZTP/P parking spaces published by IPR Praha / TSK (CC BY 4.0, shown in the app as "© IPR Praha"). Points within 25 m of an OSM accessible-parking spot are dropped (OSM wins); the rest are added with ids from 10^15 upwards so they never collide with OSM ids.

## Checking OpenStreetMap places
`scripts/audit_osm.py` lists accessible-parking places in Slovakia that a person should look at; it never changes the published data. `.github/workflows/audit.yml` runs it every Monday without city data (summary in the run, `report.html` in its artifact).

The comparison with city parking layers (Trenčín, Bratislava-Dúbravka, Podunajské Biskupice) runs only locally, because those cities haven't agreed to reuse yet: `python scripts/audit_osm.py --pbf slovakia-latest.osm.pbf --out report`. Don't commit or publish that report.
