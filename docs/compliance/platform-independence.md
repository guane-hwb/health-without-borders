# Platform Independence (DPG indicator 4)

**Status on 2026-12-15: met (self-assessment).** No closed component is needed to install and run HWB:

- The Google Cloud Healthcare API FHIR store has a working open alternative: any FHIR R4 server,
  tested in CI against HAPI FHIR.
- The ICD coding of clinical notes is not tied to a model. HWB defines the contract a model has to
  meet (`MedicalCodingService`), and each deployment plugs in the model it uses, open-weights
  included, by adding a backend: one new module and a line in the factory, with no change to the
  endpoints, the RDA builder or the app ([how to add one](../architecture/ai-integration.md#adding-a-new-llm-backend)).
- The rest of the stack is open source, and the Google Cloud hosting services can be replaced
  without changing code.

The LLM is optional. With `LLM_BACKEND=noop` the service runs without any model: health workers
register patients, record visits and vaccines, write the patient device and the guardian device, and
the backend builds the RDA bundles and the statistics. The clinical notes and the descriptions of
chronic conditions and family history are stored as the health worker wrote them; only the ICD code
of a new diagnosis is the honest fallback R69 ("unknown cause") instead of a suggested one. The
included backends are Gemini (Vertex AI, closed, the default of the deployed service) and `noop`;
HWB does not ship a backend for an open model, and the app has no screen to pick an ICD code by
hand.

The [DPG Standard](https://github.com/DPGAlliance/DPG-Standard/blob/main/standard.md) asks
solutions with mandatory closed dependencies to show "functional, open alternatives that can be used
without significant changes to the core product". The
[evidence guidance](https://github.com/DPGAlliance/dpg-resources/wiki/4.-Platform-Independence)
asks for a list of core dependencies, the open alternative to each closed one, and a dependency
graph (SBOM).

For the LLM, HWB's position is that it is not a mandatory dependency: the core product works without
it (`noop`), and a model, open-weights included, is added as an extension, a new backend module,
not as a significant change to the core product. Whether that is enough is for the DPGA reviewer to
decide.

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

The complete, pinned list of backend packages is `uv.lock`. The production ones, with their
versions, licenses and dependency graph, are published as an [SBOM](sbom.md); their licenses are
summarized in [THIRD_PARTY_NOTICES.md](https://github.com/guane-hwb/health-without-borders/blob/develop/THIRD_PARTY_NOTICES.md).

## Closed components and their open alternatives

| Component | Used for | Mandatory today? | Open alternative | Status |
|---|---|---|---|---|
| Google Cloud Healthcare API (FHIR store) | Storing the RDA bundles built on every sync | No. It is the default (`FHIR_BACKEND=gcp`) of the deployed service | Any FHIR R4 server, e.g. [HAPI FHIR](https://hapifhir.io/) (Apache-2.0), with `FHIR_BACKEND=fhir_rest` and `FHIR_SERVER_URL` | **Works:** [`fhir/rest.py`](https://github.com/guane-hwb/health-without-borders/blob/develop/app/services/fhir/rest.py). The CI job *FHIR server (HAPI FHIR)* runs a `/sync` against HAPI FHIR v8.12.0-2 and checks that each RDA bundle is stored once |
| Vertex AI, Gemini | Coding clinical notes, family history and chronic conditions to ICD-10/ICD-11 | Not to run the service: it runs with `LLM_BACKEND=noop`. Yes for automatic ICD coding of clinical notes, since the app has no way to pick a code by hand | Any model with a backend that implements `MedicalCodingService`, including an open-weights model behind an OpenAI-compatible server (Ollama, vLLM, llama.cpp) | **Interface ready, no open backend shipped.** The code goes through a model-neutral interface ([`llm/base.py`](https://github.com/guane-hwb/health-without-borders/blob/develop/app/services/llm/base.py)); adding a backend is a new module and a branch in `factory.py` ([guide](../architecture/ai-integration.md#adding-a-new-llm-backend)) |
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
work. One thing does not, until a backend for a model is added: **ICD coding of clinical notes.**
Codes sent by the client are kept. Diagnoses that needed the LLM become R69 ("unknown and
unspecified causes of morbidity").

## Planned work

- [x] A generic FHIR R4 REST backend, tested against HAPI FHIR, and a [deployment guide without Google Cloud](../infrastructure/self-hosted-deploy.md).
- [x] A [guide for adding an LLM backend](../architecture/ai-integration.md#adding-a-new-llm-backend). HWB will not ship a backend for each model: each deployment adds the one for the model it uses (decided 2026-12-01).
- [ ] Decide whether the app should offer manual ICD coding, which would make the LLM optional.
- [x] Publish an [SBOM](sbom.md) of the production dependencies.

Status and the remaining indicators: [DPG checklist](dpg-checklist.md).
