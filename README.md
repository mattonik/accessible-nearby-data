# Accessible Nearby data

Weekly data snapshots for the Accessible Nearby iOS app: accessible parking, playgrounds and public toilets in Slovakia, Austria, Czechia and Hungary (more countries are added step by step),
cut into 0.5° tiles and published with GitHub Pages (`manifest.json` + `tiles/*.json`).

A GitHub Action (`.github/workflows/update-data.yml`) republishes everything every Sunday. Run it by hand from the Actions tab if needed.

Two sources feed the tiles:
- **Geofabrik country extracts** (`scripts/extract_country.py`): the Action downloads `<country>-latest.osm.pbf`, keeps the relevant tags with `osmium tags-filter`, and writes per-tile JSON. Fast and gentle on public servers; this is the way to add a country (add it to `COUNTRIES` in the script and to the default list in the workflow).
- **Overpass API** (`scripts/build_snapshots.py`, `REGIONS`): still used for Slovakia, with the old `--seed-dir` / `--reuse-previous` shortcuts. It can move to Geofabrik later.

To test a change without touching the live data, run the workflow with *publish* switched off (for example `countries=liechtenstein,luxembourg`, `regions=none`).

Data © OpenStreetMap contributors, available under the [ODbL](https://www.openstreetmap.org/copyright).

## Published files
- `index.json` – list of regions (id, name, bounding box, tile and spot counts, manifest path). Apps read this first.
- `regions/<id>.json` – manifest of one region's tiles (`id`, bounds, `count`, `sha256`, `path`). Tiles on a border appear in both regions.
- `tiles/<row>_<col>.json` – the spots of one 0.5° tile.
- `manifest.json` – every tile in one file; kept for app builds that predate `index.json`.
