# Platform Independence (DPG indicator 4)

**Status on 2026-12-01: not met.** One closed component is still mandatory in practice: Vertex AI
(Gemini), which codes clinical notes to ICD-10/ICD-11. The other one, the Google Cloud Healthcare API
FHIR store, now has a working open alternative: any FHIR R4 server, tested against HAPI FHIR. The rest
of the stack is open source, and the Google Cloud hosting services can be replaced without changing
code.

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
| Google Cloud Healthcare API (FHIR store) | Storing the RDA bundles built on every sync | No. It is the default (`FHIR_BACKEND=gcp`) of the deployed service | Any FHIR R4 server, e.g. [HAPI FHIR](https://hapifhir.io/) (Apache-2.0), with `FHIR_BACKEND=fhir_rest` and `FHIR_SERVER_URL` | **Works:** [`fhir/rest.py`](https://github.com/guane-hwb/health-without-borders/blob/develop/app/services/fhir/rest.py). The CI job *FHIR server (HAPI FHIR)* runs a `/sync` against HAPI FHIR v8.12.0-2 and checks that each RDA bundle is stored once |
| Vertex AI, Gemini | Coding clinical notes, family history and chronic conditions to ICD-10/ICD-11 | **Yes, in practice.** The default is `LLM_BACKEND=gemini`. With `noop` every AI-coded diagnosis becomes R69, and the app has no way to pick a code by hand | An open-weights model behind an OpenAI-compatible server (Ollama, vLLM, llama.cpp), or manual ICD coding in the app | Not implemented. The code goes through a vendor-neutral interface ([`llm/base.py`](https://github.com/guane-hwb/health-without-borders/blob/develop/app/services/llm/base.py)) |
| Cloud Run | Running the container | No | Any Docker host or Kubernetes | Works: [`Dockerfile`](https://github.com/guane-hwb/health-without-borders/blob/develop/Dockerfile), [`docker-compose.yml`](https://github.com/guane-hwb/health-without-borders/blob/develop/docker-compose.yml) |
| Cloud SQL | PostgreSQL 15 | No | Any PostgreSQL 15 | Works: CI runs the integration suite on the `postgres:15` image |
| Secret Manager | Database password, signing key, NFC key-encryption key | No | Any secret store that sets environment variables | Works: the application reads its secrets only from environment variables |
| Cloud Build, Artifact Registry | Building and deploying the GCP environment | No | Any CI/CD | Works: tests and checks run on GitHub Actions; only `cloudbuild.yaml` is GCP-specific |
| Cloud Logging | Log collection on Cloud Run | No | Any collector that reads stdout | Works: logs go to stdout, as JSON on Cloud Run and as plain text elsewhere |

## Running without Google Cloud today

[Deployment without Google Cloud](../infrastructure/self-hosted-deploy.md) runs HWB on PostgreSQL,
HAPI FHIR and the backend container, with:

```bash
FHIR_BACKEND=fhir_rest
FHIR_SERVER_URL=http://hapi:8080/fhir
LLM_BACKEND=noop
```

[`docker-compose.yml`](https://github.com/guane-hwb/health-without-borders/blob/develop/docker-compose.yml)
sets these values. Registration, sync, RDA delivery, NFC keys, search, the access log and statistics
work. One thing does not: **ICD coding of clinical notes.** Codes sent by the client are kept.
Diagnoses that needed the LLM become R69 ("unknown and unspecified causes of morbidity").

## Planned work

- [x] A generic FHIR R4 REST backend, tested against HAPI FHIR, and a [deployment guide without Google Cloud](../infrastructure/self-hosted-deploy.md).
- [ ] An LLM backend for OpenAI-compatible servers running an open-weights model.
- [ ] Decide whether the app should offer manual ICD coding, which would make the LLM optional.
- [ ] Publish an SBOM. GitHub's SBOM export is not available for this repository today (the API returns 404).

Status and the remaining indicators: [DPG checklist](dpg-checklist.md).
