# Health Without Borders - Backend

![Python Version](https://img.shields.io/badge/python-3.11-blue.svg)
[![Release](https://img.shields.io/github/v/release/guane-hwb/health-without-borders)](https://github.com/guane-hwb/health-without-borders/releases)
![FastAPI](https://img.shields.io/badge/FastAPI-0.141-009688.svg)
![Docker](https://img.shields.io/badge/Docker-Available-2496ED.svg)
![GCP](https://img.shields.io/badge/Google_Cloud-Run-4285F4.svg)
![License](https://img.shields.io/badge/license-MIT-green)
![CI](https://github.com/guane-hwb/health-without-borders/actions/workflows/ci.yml/badge.svg)
[![Coverage](https://codecov.io/gh/guane-hwb/health-without-borders/graph/badge.svg)](https://codecov.io/gh/guane-hwb/health-without-borders)

**Interoperable Medical Records Platform for Migrant Children and Adolescents.**

This repository contains the source code for the Backend API of the Health Without Borders initiative. Its goal is to guarantee the continuity of medical care for migrant populations through a secure, FHIR R4-standardized system resilient to intermittent connectivity in border areas.

---

## Key Features

* **FHIR R4 Interoperability:** Generates RDA (Resumen Digital de Atención en Salud) bundles following Colombia's Resolution 1888/2025 and the IHCE Implementation Guide. CI checks them against the guide's profiles; the [known errors](docs/architecture/fhir-rda.md#51-profile-validation-in-ci) are listed and still to be fixed.
* **AI-Assisted Medical Coding:** Gemini LLM integration for automated ICD-10/11 code extraction from clinical notes and family history coding.
* **Offline-First:** Optimized sync endpoints for mobile devices with limited connectivity.
* **Delta Sync:** Only new FHIR bundles are generated and sent — no duplicate transmissions.
* **Robust Security:** JWT authentication, RBAC with multi-tenancy, and a guardian device check before a minor's record is returned from a scan of the patient device (the server checks the guardian device's UID; it is not a second factor).
* **Serverless Architecture:** Deployed on Google Cloud Run for automatic scalability.

---

## Tech Stack

* **Language:** Python 3.11+
* **Web Framework:** FastAPI (async)
* **Database:** PostgreSQL 15 (Cloud SQL in Production)
* **ORM:** SQLAlchemy 2.0
* **FHIR Store:** Google Cloud Healthcare API (R4), or any FHIR R4 server such as HAPI FHIR (`FHIR_BACKEND=fhir_rest`, see [Deployment without Google Cloud](https://guane-hwb.github.io/health-without-borders/infrastructure/self-hosted-deploy/))
* **LLM:** Google Vertex AI (Gemini; `gemini-3.8-flash` in `us-central1`, set by `LLM_MODEL_NAME` and `LLM_LOCATION`)
* **Package Manager:** `uv` (Astral)
* **Infrastructure:** Docker, Google Artifact Registry, Google Cloud Build.

---

## Project Structure

```
health-without-borders/
├── app/                              # Main application package
│   ├── main.py                       # FastAPI entry point
│   ├── api/                          # API versioning and routing
│   │   ├── deps.py                   # Shared dependencies (DB session, auth)
│   │   └── v1/endpoints/             # Endpoint modules
│   │       ├── login.py              # Authentication & JWT
│   │       ├── organizations.py      # Organization management
│   │       ├── patients.py           # Patient sync, scan, search, access log, NFC keys
│   │       ├── stats.py              # Aggregated statistics
│   │       └── users.py              # User management
│   ├── core/                         # Configuration & utilities
│   ├── db/                           # Database layer (models, session)
│   ├── schemas/                      # Pydantic models (RDA fields)
│   └── services/                     # Business logic layer
│       ├── fhir/                     # FHIR Store abstraction (vendor-neutral)
│       │   ├── base.py               # FHIRStoreBackend Protocol
│       │   ├── gcp.py                # Google Cloud Healthcare API backend
│       │   ├── rest.py               # Any FHIR R4 server (e.g. HAPI FHIR)
│       │   ├── noop.py               # No-op backend (dev/testing)
│       │   └── factory.py            # Backend selection via FHIR_BACKEND env var
│       ├── llm/                      # LLM abstraction (vendor-neutral)
│       │   ├── base.py               # MedicalCodingService Protocol
│       │   ├── gemini.py             # Google Vertex AI / Gemini backend
│       │   ├── noop.py               # No-op backend (dev/testing)
│       │   ├── factory.py            # Backend selection via LLM_BACKEND env var
│       │   ├── prompts.py            # Provider-agnostic prompt builders
│       │   └── schemas.py            # Provider-agnostic output schemas
│       ├── fhir_service.py           # FHIR R4 RDA bundle generation
│       └── patient_service.py        # Patient CRUD & strict lookup
├── migrations/                       # Alembic database migrations (applied at startup)
├── docs/                             # MkDocs documentation source
├── scripts/                          # DB initialization and data loading
├── tests/                            # Automated test suite (pytest)
├── .env.example                      # Environment variables template
├── cloudbuild.yaml                   # Google Cloud Build CI/CD pipeline
├── Dockerfile                        # Container image definition
├── mkdocs.yml                        # MkDocs configuration
├── pyproject.toml                    # Project metadata & dependencies
└── SECURITY.md                       # Vulnerability reporting policy
```

---

## Documentation

Full technical documentation is published at **[guane-hwb.github.io/health-without-borders](https://guane-hwb.github.io/health-without-borders/)**.

Key sections:
* [FHIR RDA Architecture](https://guane-hwb.github.io/health-without-borders/architecture/fhir-rda/)
* [AI & NLP Integration](https://guane-hwb.github.io/health-without-borders/architecture/ai-integration/)
* [Local Setup Guide](https://guane-hwb.github.io/health-without-borders/development/setup/)
* [Security Protocols](https://guane-hwb.github.io/health-without-borders/infrastructure/security/)
* [GCP Deployment](https://guane-hwb.github.io/health-without-borders/infrastructure/gcp-deploy/)

**Project Board:** [github.com/users/guane-hwb/projects/1](https://github.com/users/guane-hwb/projects/1)
---

## Quick Start (Local Development)

```bash
# 1. Clone repository
git clone https://github.com/guane-hwb/health-without-borders.git
cd health-without-borders

# 2. Copy environment variables template
cp .env.example .env
# Edit .env with your local values

# 3. Install dependencies
uv sync

# 4. Start local database
docker run --name hwb-db-local -e POSTGRES_PASSWORD=password -e POSTGRES_DB=hwb_local -p 5432:5432 -d postgres:15

# 5. Initialize the schema (the server also applies migrations on startup)
uv run python scripts/create_tables.py

# 6. Run the server
uv run uvicorn app.main:app --reload
```

The interactive API will be available at: **http://localhost:8000/docs**

---

## Testing

```bash
uv run pytest --cov=app --cov-report=term-missing
```

The project maintains **100 % line and branch coverage**, enforced on every PR by the CI pipeline. CI also runs the PostgreSQL integration suite (`tests/integration`), checks that the migrations match the models (`alembic check`) and audits production dependencies (`pip-audit`). See [Local Setup Guide](docs/development/setup.md#test-suites).

---

## 💬 Community

Questions, ideas, or feedback? Join the conversation in our public
[GitHub Discussions](https://github.com/guane-hwb/health-without-borders/discussions).

- **Announcements** — project news and releases
- **Q&A** — ask the development team
- **Ideas** — propose features and improvements

Please review our [Code of Conduct](CODE_OF_CONDUCT.md) and [CONTRIBUTING.md](CONTRIBUTING.md) before participating.

---

## Releases

`main` holds the latest release and `develop` the work in progress. What each version brings is in [CHANGELOG.md](CHANGELOG.md).

---

## Contributing

We welcome contributions from the community! Before submitting a Pull Request, please read [CONTRIBUTING.md](CONTRIBUTING.md) and review the [QA & PR Workflow](docs/development/qa-plan.md).

This project is released with a [Contributor Code of Conduct](CODE_OF_CONDUCT.md). By participating you agree to abide by its terms.

Who owns the project, who does what and how decisions are made: [GOVERNANCE.md](GOVERNANCE.md).

---

## Privacy

The privacy policy of the Health Without Borders platform is published at [guane-hwb.github.io/health-without-borders/legal/privacy-policy](https://guane-hwb.github.io/health-without-borders/legal/privacy-policy/) ([en español](https://guane-hwb.github.io/health-without-borders/legal/privacy-policy-es/)).

---

## Ownership and License

Health Without Borders is owned and maintained by **GUANE ENTERPRISES S.A.S.**, which holds the copyright of the source code and the "Health Without Borders" and "HWB" marks (see [PROJECT_CHARTER.md](PROJECT_CHARTER.md#5-trademarks)).

This project's source code is licensed under the MIT License — see the [LICENSE](LICENSE) file for details.

The ICD-10 / ICD-11 catalogs in `app/data/` are © World Health Organization and are **not** covered by the MIT License; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

---

**Developed for Health Without Borders**
