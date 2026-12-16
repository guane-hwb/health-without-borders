#!/usr/bin/env bash
# Download the conformance resources of the RDA implementation guide
# (minsalud.fhir.co.rda, published at https://vulcano.ihcecol.gov.co) into a
# folder the HL7 validator loads with -ig.
#
# The guide is CC BY-NC-SA 4.0, which is not an open license the DPG Standard
# accepts, so it is downloaded here and never committed. Vulcano publishes no
# package.tgz: each resource is fetched as <Type>-<Id>.json from the list on
# its artifacts page. The version is checked against the one HWB targets.
#
#   scripts/rda_validation/fetch_guide.sh <out_dir> [expected_version]
set -euo pipefail

OUT="${1:?usage: fetch_guide.sh <out_dir> [expected_version]}"
EXPECTED="${2:-1.0.3}"
BASE="https://vulcano.ihcecol.gov.co"

mkdir -p "$OUT"
version="$(curl -fsSL --retry 3 "$BASE/package.manifest.json" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])')"
if [ "$version" != "$EXPECTED" ]; then
  echo "The guide online is $version; HWB targets $EXPECTED. Review the change, then update EXPECTED." >&2
  exit 1
fi

curl -fsSL --retry 3 "$BASE/artifacts.html" \
  | grep -oE 'href="(StructureDefinition|ValueSet|CodeSystem|NamingSystem|ConceptMap)-[^"#]+\.html"' \
  | sed -e 's/^href="//' -e 's/\.html"$//' | sort -u > "$OUT/.list"

count=0
while read -r name; do
  curl -fsSL --retry 3 -o "$OUT/$name.json" "$BASE/$name.json"
  # An unknown name answers 200 with the site's index page, not JSON.
  if [ "$(head -c 1 "$OUT/$name.json")" != "{" ]; then
    echo "$name.json is not JSON" >&2
    exit 1
  fi
  count=$((count + 1))
done < "$OUT/.list"
rm "$OUT/.list"
echo "RDA guide $version: $count conformance resources in $OUT"
if [ "$count" -lt 150 ]; then
  echo "Expected about 200 resources; the artifacts page may have changed." >&2
  exit 1
fi
