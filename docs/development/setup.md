# Local Development Environment Setup

This guide outlines the steps required to configure an isolated local development environment for the **Health Without Borders API**.

**Note:** This setup utilizes a local Docker container for the database. This ensures complete isolation from the host system and prevents accidental modifications to the production Cloud SQL databases described in `gcp-deploy.md`.

---

## 1. Repository Setup

1. **Clone the Repository:**

    ```bash
    git clone https://github.com/<YOUR_ORG>/health-without-borders.git
    cd health-without-borders
    ```

2. **Install Dependencies:** The project uses `uv` (by Astral) for ultra-fast dependency resolution and virtual environment management.

    ```bash
    uv sync
    ```
    *This command automatically creates a `.venv` directory and installs all required packages defined in `pyproject.toml`.*

---

## 2. Environment Configuration

The application requires specific environment variables to connect to the local Docker database.

1. **Create the Environment File:** Copy the example template to create your local active `.env` file.

    ```bash
    cp .env.example .env
    ```

2. **Configure Variables:** Open the `.env` file and ensure the following values are set. These credentials strictly map to the local Docker container we will create in the next step.

    ```bash
    # Database Connection (Local Docker)
    DATABASE_URL=postgresql://postgres:password@localhost:5432/hwb_local

    # Security (Insecure keys for local development ONLY)
    SECRET_KEY=dev_secret_key_change_in_production
    ALGORITHM=HS256
    ACCESS_TOKEN_EXPIRE_MINUTES=60          # 1 hour (production default)
    REFRESH_TOKEN_EXPIRE_MINUTES=10080      # 7 days (optional — this is the default)

    # Redis (optional for local dev — falls back to in-memory rate limiting)
    # REDIS_URL=redis://localhost:6379/0

    # Vertex AI / LLM Configuration
    GCP_PROJECT_ID=migrants-unicef
    LLM_MODEL_NAME=gemini-2.5-pro

    # General
    PROJECT_NAME="HWB Local Dev"
    DEBUG=True
    ```

    !!! note "Token expiration for local development"
        If you find the 60-minute access token too short for long testing sessions,
        you can temporarily set `ACCESS_TOKEN_EXPIRE_MINUTES=1440` (24 hours) in your
        local `.env`. **Do not use this value in production.**

---

## 3. Database Setup (Docker)

To avoid installing PostgreSQL directly on your host operating system and managing versions, we spin up an ephemeral Docker container.

1. **Start the Database Container:** Run the following command to initialize a local PostgreSQL 15 instance.

    ```bash
    docker run --name hwb-db-local \
        -e POSTGRES_USER=postgres \
        -e POSTGRES_PASSWORD=password \
        -e POSTGRES_DB=hwb_local \
        -p 5432:5432 \
        -d postgres:15
    ```
    - **`-p 5432:5432`**: Maps the container's internal Postgres port to your machine's localhost.
    - **`-d`**: Runs the container in detached mode (in the background).

2. **Verify Status:** Ensure the container is running without errors:

    ```bash
    docker ps
    ```

---

## 4. Data Initialization (Local Seeding)

A fresh Docker database starts completely empty. You must create the schema and seed the initial data to test the API locally.

1. **Create Database Tables:** Applies the Alembic migrations (`alembic upgrade head`). The server also does this on startup, so this step is optional.

    ```bash
    uv run python scripts/create_tables.py
    ```

2. **Create an Admin User:** Creates a default superuser for testing JWT authentication in Swagger.

    ```bash
    uv run python scripts/create_generic_user.py
    ```
    *(Check the script output or source code for the generated default login credentials, e.g., `doctor@hwb.org`).*

3. **Update the ICD-10/11 Terminology Catalogs (optional):** `app/data/icd10_codes.json` and `app/data/icd11_codes.json` are committed to the repository, so this step is only needed to update them. `scripts/sync_terminology.py` downloads the complete catalogs from the WHO ICD API (ICD-10 2019 in English, ICD-11 MMS in Spanish) and writes the compact lookup files used for post-LLM code validation. It needs WHO ICD API credentials (register at [icd.who.int/icdapi](https://icd.who.int/icdapi)); `WHO_CLIENT_ID` and `WHO_CLIENT_SECRET` work instead of the flags.

    ```bash
    uv run python scripts/sync_terminology.py --client-id "..." --client-secret "..."

    # Optional: Spanish ICD-10 names from the Vulcano fragment
    uv run python scripts/sync_terminology.py --client-id "..." --client-secret "..." \
        --vulcano-icd10 CodeSystem-ICD10CO.json
    ```

    `--local ICD10.json ICD11.json` builds the files from the Vulcano fragments instead (about 395 codes). The script refuses to replace a larger catalog with a smaller one unless you pass `--force`, and with a fragment the service only checks the format of a code, not that it exists. The source and license status of the catalogs are in `THIRD_PARTY_NOTICES.md`.

---

## 5. Running the Application

Start the local development server with hot-reloading enabled. Any changes made to the Python code will automatically restart the server.

```bash
uv run uvicorn app.main:app --reload
```

- **API Root:** `http://localhost:8000`
- **Interactive Documentation (Swagger UI):** `http://localhost:8000/docs`

---

## 6. Testing

It is mandatory to run the test suite before submitting a Pull Request.

```bash
uv run pytest
```

---

## 7. Troubleshooting

- **`Database Connection Refused` or `OperationalError`:**
    - Ensure the Docker container is actively running (`docker ps`).
    - Verify that the `DATABASE_URL` in your `.env` exactly matches the credentials and database name (`hwb_local`) used in the `docker run` command.
    - Check if port `5432` is already occupied by a native PostgreSQL installation on your machine. If so, stop the native service or map Docker to a different port (e.g., `-p 5433:5432`).

- **`ModuleNotFoundError`:**
    - Ensure you are prefixing all commands with `uv run ...` to execute them within the project's virtual environment.
    - Run `uv sync` again to ensure all dependencies are properly downloaded.

- **`Terminology file not found` warning at startup:**
    - Run `uv run python scripts/sync_terminology.py --local ...` with the CodeSystem JSONs, or download them from [vulcano.ihcecol.gov.co](https://vulcano.ihcecol.gov.co/).
    - If the catalog files are missing, the app still runs but LLM-generated ICD codes will not be validated (graceful degradation).

## Changing the database schema

The schema is versioned with Alembic (`migrations/versions/`). When you change a model in `app/db/models.py`:

1. Generate a migration against a local database that is at the latest revision:

    ```bash
    uv run alembic upgrade head
    uv run alembic revision --autogenerate -m "short description"
    ```

2. Review the generated file. Autogenerate does not detect everything (renames, data backfills), and a column added as `NOT NULL` to an existing table needs a `server_default` or a backfill.
3. Commit it with the model change. CI runs `alembic check` and fails if the models and the migrations disagree.

Deployed services apply new migrations themselves on startup.

## Test suites

* **No test reaches Google.** `tests/conftest.py` sets `FHIR_BACKEND=noop` and `LLM_BACKEND=noop` before the application is imported, whatever your `.env` says. It also refuses every request to a Google host (`*.googleapis.com` and the metadata server) through `requests` or `httpx`, and fails the test that tried it. A test that needs a real backend must mock its transport, as `tests/api/v1/test_fhir_idempotency.py` does. The guard exists because local runs with the GCP backends in `.env` sent synthetic bundles to the pilot's FHIR Store, authenticated with the machine's application-default credentials (`gcloud auth application-default login`), which are separate from the account `gcloud` itself uses.
* **Unit and API tests** (`tests/api/`, SQLite in memory) and **contract tests** (`tests/contract/`, payloads shaped exactly as the mobile app serializes them) run with a plain `uv run pytest`. CI requires 100 % line coverage.
* **PostgreSQL integration tests** (`tests/integration/`) run the real application — startup and migrations included — with real users and tokens against PostgreSQL. They are skipped unless `DATABASE_URL` points to PostgreSQL, and they **drop and recreate the schema**, so the database name must contain `test`:

    ```bash
    docker run -d --name hwb-test-db -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=hwb_test -p 5433:5432 postgres:15
    DATABASE_URL=postgresql://postgres:postgres@localhost:5433/hwb_test \
      SECRET_KEY=local_integration_secret_0123456789abcdef FHIR_BACKEND=noop LLM_BACKEND=noop \
      uv run pytest tests/integration -m pg --no-cov
    ```

    CI runs them in the `Integration (PostgreSQL 15)` job.

