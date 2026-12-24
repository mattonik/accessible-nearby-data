#!/bin/bash
# Fails early, with the step output reachable=no, if this runner can't connect to Geofabrik.
# Runners in some places never can, so waiting doesn't help; the "retry" job then reruns the workflow on another one.
if [ "${GITHUB_RUN_ATTEMPT:-1}" -gt "${SIMULATED_OUTAGES:-0}" ] &&
   curl -4 -fsSIL --retry 3 --retry-delay 10 --retry-all-errors --connect-timeout 15 -o /dev/null https://download.geofabrik.de/europe/slovakia-latest.osm.pbf; then
  echo "reachable=yes" >> "$GITHUB_OUTPUT"
else
  echo "reachable=no" >> "$GITHUB_OUTPUT"
  echo "::error::This runner can't reach Geofabrik."
  exit 1
fi
