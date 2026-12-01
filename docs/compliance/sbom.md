# Software Bill of Materials (SBOM)

An SBOM lists every third-party component that ships with the software. The backend's is published
with this documentation site:

**[backend.cdx.json](https://guane-hwb.github.io/health-without-borders/sbom/backend.cdx.json)**
(CycloneDX 1.6, JSON)

It is generated each time the documentation is published, so it follows the code on `develop`. It
supports DPG indicator 4 (see [Platform Independence](platform-independence.md)) and the license
review of indicator 2.

## What it contains

- **Scope:** the backend's production dependencies, the packages in `uv.lock` that the Docker image
  installs. The `dev` and `docs` groups are left out, as in the image.
- **For each package:** name, exact version, package URL (for example `pkg:pypi/fastapi@0.141.1`),
  the license the package declares, and links to its project.
- **The dependency graph:** which package requires which.

The licenses come from each package's own metadata. Some packages declare a classifier
("OSI Approved :: BSD License") instead of an SPDX identifier, and `passlib` declares none: it is
under the BSD license. The reviewed license summary is in
[THIRD_PARTY_NOTICES.md](https://github.com/guane-hwb/health-without-borders/blob/develop/THIRD_PARTY_NOTICES.md).

## What it does not contain

- **The operating system packages of the Docker image** (Debian, from `python:3.11-slim`). A tool
  that scans container images, such as Syft, can list them.
- **The ICD-10 and ICD-11 catalogs** in `app/data/`. They are data, not packages; their terms are in
  THIRD_PARTY_NOTICES.md.
- **The mobile and web app.** It is a separate repository with its own dependencies.

## How it is generated

[`scripts/generate_sbom.sh`](https://github.com/guane-hwb/health-without-borders/blob/develop/scripts/generate_sbom.sh)
installs the production set from `uv.lock` in a clean environment and runs
[cyclonedx-py](https://github.com/CycloneDX/cyclonedx-python) (Apache-2.0) on it. The *Publish
Docs* workflow runs it before building the site. CI runs it on every pull request, so a change that
breaks it fails before it reaches `develop`.

To generate it locally:

```bash
scripts/generate_sbom.sh sbom.cdx.json
```

Known vulnerabilities in the same set of packages are checked separately: CI runs `pip-audit` on
every pull request and fails on any finding.
