# Accessible Nearby data

Weekly data snapshots for the Accessible Nearby iOS app: accessible parking, playgrounds and public toilets in Slovakia,
cut into 0.5° tiles and published with GitHub Pages (`manifest.json` + `tiles/*.json`).

A GitHub Action (`.github/workflows/update-data.yml`) downloads the data from the OpenStreetMap Overpass API and republishes it every Sunday.
Run it by hand from the Actions tab if needed.

Data © OpenStreetMap contributors, available under the [ODbL](https://www.openstreetmap.org/copyright).
