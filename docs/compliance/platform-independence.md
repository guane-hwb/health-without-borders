# Platform Independence (DPG indicator 4)

**Status on 2026-11-30: not met.** Two closed components are mandatory in practice: the Google
Cloud Healthcare API FHIR store and Vertex AI (Gemini). HWB has no working open alternative for
either yet. The rest of the stack is open source, and the Google Cloud hosting services can be
replaced without changing code.

The [DPG Standard](https://github.com/DPGAlliance/DPG-Standard/blob/main/standard.md) asks
solutions with mandatory closed dependencies to show "functional, open alternatives that can be used
without significant changes to the core product". The
[evidence guidance](https://github.com/DPGAlliance/dpg-resources/wiki/4.-Platform-Independence)
asks for a list of core dependencies, the open alternative to each closed one, and a dependency
graph (SBOM).

## Core dependencies

Every dependency needed to install and run HWB is open source.

| Component | Role | License |
|---|---|---|
| Python 3.11 | Backend language | PSF-2.0 |
| FastAPI, Pydantic, Uvicorn | API framework, validation, ASGI server | MIT, MIT, BSD-3-Clause |
| SQLAlchemy 2.0, Alembic | ORM and migrations | MIT |
| PostgreSQL 15 | Database | PostgreSQL License |
| psycopg2 | PostgreSQL driver | LGPL |
| Docker image `python:3.11-slim` | Runtime image | Open source (Debian and Python licenses) |
| uv | Package manager | MIT / Apache-2.0 |
| Flutter and Dart | Mobile and web client ([separate repository](https://github.com/guane-hwb/health-without-borders-frontend)) | BSD-3-Clause |

Redis is optional. With `REDIS_URL` set, the login rate limiter uses it; without it, the limiter keeps
its counters in memory. Redis 7.4 and later are not under an OSI-approved license (Redis 8 adds
AGPLv3), so an open deployment should use Valkey (BSD-3-Clause) or a Redis release before 7.4.

The complete, pinned list of backend packages is `uv.lock`; their licenses are summarized in
[THIRD_PARTY_NOTICES.md](https://github.com/guane-hwb/health-without-borders/blob/develop/THIRD_PARTY_NOTICES.md).

## Closed components and their open alternatives

| Component | Used for | Mandatory today? | Open alternative | Status |
|---|---|---|---|---|
| Google Cloud Healthcare API (FHIR store) | Storing the RDA bundles built on every sync | **Yes.** It is the default (`FHIR_BACKEND=gcp`); the only other backend, `noop`, discards the bundles | Any FHIR R4 server, e.g. [HAPI FHIR](https://hapifhir.io/) (Apache-2.0) | Not implemented. The code goes through a vendor-neutral interface ([`fhir/base.py`](https://github.com/guane-hwb/health-without-borders/blob/develop/app/services/fhir/base.py)), and the GCP backend is a plain FHIR REST call |
| Vertex AI, Gemini | Coding clinical notes, family history and chronic conditions to ICD-10/ICD-11 | **Yes, in practice.** The default is `LLM_BACKEND=gemini`. With `noop` every AI-coded diagnosis becomes R69, and the app has no way to pick a code by hand | An open-weights model behind an OpenAI-compatible server (Ollama, vLLM, llama.cpp), or manual ICD coding in the app | Not implemented. The code goes through a vendor-neutral interface ([`llm/base.py`](https://github.com/guane-hwb/health-without-borders/blob/develop/app/services/llm/base.py)) |
| Cloud Run | Running the container | No | Any Docker host or Kubernetes | Works: [`Dockerfile`](https://github.com/guane-hwb/health-without-borders/blob/develop/Dockerfile), [`docker-compose.yml`](https://github.com/guane-hwb/health-without-borders/blob/develop/docker-compose.yml) |
| Cloud SQL | PostgreSQL 15 | No | Any PostgreSQL 15 | Works: CI runs the integration suite on the `postgres:15` image |
| Secret Manager | Database password, signing key, NFC key-encryption key | No | Any secret store that sets environment variables | Works: the application reads its secrets only from environment variables |
| Cloud Build, Artifact Registry | Building and deploying the GCP environment | No | Any CI/CD | Works: tests and checks run on GitHub Actions; only `cloudbuild.yaml` is GCP-specific |
| Cloud Logging | Log collection on Cloud Run | No | Any collector that reads stdout | Works: logs go to stdout, as JSON on Cloud Run and as plain text elsewhere |

## Running without Google Cloud today

The service starts and works without Google Cloud if both closed backends are switched to `noop`:

```bash
FHIR_BACKEND=noop
LLM_BACKEND=noop
```

With these settings, registration, sync, NFC keys, search, the access log and statistics work.
Two things do not:

- **No RDA delivery.** The bundles are built and then discarded.
- **No ICD coding of clinical notes.** Codes sent by the client are kept. Diagnoses that needed the
  LLM become R69 ("unknown and unspecified causes of morbidity").

[`docker-compose.yml`](https://github.com/guane-hwb/health-without-borders/blob/develop/docker-compose.yml)
does not set these variables yet, so they must be added to the `backend` service's environment.
This is a development setup, not a functional alternative under the DPG Standard.

## Planned work

- [ ] A generic FHIR R4 REST backend, tested against HAPI FHIR, and a deployment guide without Google Cloud.
- [ ] An LLM backend for OpenAI-compatible servers running an open-weights model.
- [ ] Decide whether the app should offer manual ICD coding, which would make the LLM optional.
- [ ] Publish an SBOM. GitHub's SBOM export is not available for this repository today (the API returns 404).

Status and the remaining indicators: [DPG checklist](dpg-checklist.md).
