#!/usr/bin/env bash
# Writes the CycloneDX SBOM of the backend's production dependencies: the
# packages in uv.lock that ship in the Docker image, without the dev, test and
# docs groups. Each component carries its version, package URL and declared
# license, and the file includes the dependency graph.
#
# Usage: scripts/generate_sbom.sh [output file]   (default: sbom.cdx.json)
#
# The docs workflow publishes it with the documentation site
# (docs/compliance/sbom.md). CI runs it on every pull request so a change that
# breaks it is caught before it reaches develop.
set -euo pipefail

OUTPUT="$(realpath -m "${1:-sbom.cdx.json}")"
CYCLONEDX_BOM_VERSION="9.0.2"

mkdir -p "$(dirname "$OUTPUT")"
cd "$(dirname "$0")/.."
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# The exact production set from the lockfile, installed in a clean
# environment so cyclonedx-py reads each package's own metadata.
uv export --frozen --no-dev --no-emit-project --format requirements-txt -o "$WORK/requirements.txt" -q
uv venv -q "$WORK/env" --python 3.11
uv pip install -q --python "$WORK/env/bin/python" -r "$WORK/requirements.txt"

uvx --from "cyclonedx-bom==${CYCLONEDX_BOM_VERSION}" cyclonedx-py environment \
    "$WORK/env/bin/python" \
    --pyproject pyproject.toml \
    --spec-version 1.6 \
    --output-format JSON \
    --output-reproducible \
    --output-file "$OUTPUT"

echo "SBOM written to $OUTPUT"
