# Deployment without Google Cloud

HWB runs on open components only: PostgreSQL, the backend container and a FHIR R4 server such as
[HAPI FHIR](https://hapifhir.io/) (Apache-2.0), which receives the RDA bundles in place of the
Google Cloud Healthcare API. The one feature it does not include is AI-assisted ICD coding of clinical
notes: HWB ships no backend for an open model, so this setup runs with `LLM_BACKEND=noop`. To code
with the model you use, open-weights included, add a backend for it (see
[Adding a New LLM Backend](../architecture/ai-integration.md#adding-a-new-llm-backend)).

The FHIR part is checked on every pull request: the CI job *FHIR server (HAPI FHIR)* runs a `/sync`
against a real HAPI FHIR server and checks that each RDA bundle is stored once.

## Components

| Component | Image or package | Role |
|---|---|---|
| Backend | This repository's `Dockerfile` | The API |
| PostgreSQL 15 | `postgres:15` | Database |
| HAPI FHIR | `hapiproject/hapi` (v8.12.0-2 in `docker-compose.yml`) | Stores the RDA bundles |
| Redis or Valkey (optional) | `redis:7-alpine` in `docker-compose.yml` | Login rate-limit counters shared between instances |

Redis 7.4 and later are not under an OSI-approved license. For a fully open deployment, use Valkey
(BSD-3-Clause) or drop `REDIS_URL`, and the limiter keeps its counters in memory.

## Try it locally with Docker Compose

[`docker-compose.yml`](https://github.com/guane-hwb/health-without-borders/blob/develop/docker-compose.yml)
already sets `FHIR_BACKEND=fhir_rest`, `FHIR_SERVER_URL=http://hapi:8080/fhir` and `LLM_BACKEND=noop`.

```bash
export SECRET_KEY="$(openssl rand -hex 32)"
export FIRST_SUPERUSER_PASSWORD="<a password of your choice>"

docker compose up -d --build db redis hapi backend
docker compose --profile init run --rm init   # schema and the first superadmin (admin@hwb.org)

curl http://localhost:8000/health-check       # {"status":"ok"}
```

HAPI FHIR takes a minute or two to start. Its FHIR base is published at `http://localhost:8090/fhir`.
After a patient is synced, the RDA bundles are on the server:

```bash
curl -s "http://localhost:8090/fhir/Bundle?_summary=count" -H "Accept: application/fhir+json"
```

The backend logs `FHIR server URL is not HTTPS` at startup. That is expected inside Compose's private
network, and is a reason not to use this setup as is for real data.

## Configuration

| Variable | Value | Notes |
|---|---|---|
| `FHIR_BACKEND` | `fhir_rest` | Any FHIR R4 server that supports `POST [base]/Bundle` with conditional create (`If-None-Exist`) |
| `FHIR_SERVER_URL` | The server's FHIR base, e.g. `https://fhir.example.org/fhir` | Without it, bundles are skipped and the sync reports `fhir_status: "skipped"` |
| `FHIR_SERVER_TOKEN` | Optional | Sent as `Authorization: Bearer …`. A secret |
| `LLM_BACKEND` | `noop`, or the backend you add for your model | With `noop`, codes sent by the client are kept and diagnoses that needed the LLM become R69 |
| `DATABASE_URL` or `DB_*` | Your PostgreSQL 15 | See [Database](database.md) |
| `SECRET_KEY` | 32 random bytes, hex | Signs the session tokens |
| `REDIS_URL` | Optional | See Components above |
| `NFC_KEK`, `NFC_MASTER_KEY` | See [NFC Key Management](nfc-key-management.md) | Without NFC keys the service runs, but the app cannot read or write the patient device and guardian device |

The rest of the settings are the same as on Google Cloud; `.env.example` lists them.

## Before real patient data

- **HAPI FHIR storage.** The image's default configuration keeps its data in an embedded database
  inside the container, which is meant for testing. Configure HAPI FHIR with PostgreSQL and
  persistent storage, as its [JPA server starter](https://github.com/hapifhir/hapi-fhir-jpaserver-starter)
  documents, and back it up.
- **Access to HAPI FHIR.** It has no authentication by default. Keep it on a private network, or put
  it behind a reverse proxy with TLS and authentication and give the backend its token in
  `FHIR_SERVER_TOKEN`.
- **TLS** in front of the backend.
- **The legal review** of where the records are stored and processed (see the
  [DPG checklist](../compliance/dpg-checklist.md), indicator 7).
