# Database Architecture & Schema

This document details the data persistence layer for the **Health Without Borders API**. The system utilizes a relational database model optimized for transactional integrity, multi-tenancy, interoperability with FHIR R4 (Resolution 1888/2025), and seamless synchronization with offline-first mobile clients.

## 1. Technology Stack

* **Engine:** PostgreSQL 15 (Managed via Google Cloud SQL in production, Docker for local development).
* **ORM (Object-Relational Mapping):** SQLAlchemy 2.0. Leverages the Data Mapper pattern to translate database schemas into Python objects, ensuring type safety and preventing SQL injection.
* **Driver:** `psycopg2-binary` for standard TCP connections and Google Cloud Unix Socket integration.
* **Migration Strategy:** Alembic migrations in `migrations/versions/`, applied when an instance starts (`app/db/migrations.py`, controlled by `RUN_MIGRATIONS_ON_STARTUP`).

### 1.1. Connection Capacity

Every Cloud Run instance has its own SQLAlchemy pool, so the database sees the sum of all of them. Two settings must stay in step:

| Setting | Where | Pilot value |
|---|---|---|
| `DB_POOL_SIZE` (connections kept open) | `app/core/config.py` | 2 |
| `DB_MAX_OVERFLOW` (extra connections under load, closed after use) | `app/core/config.py` | 3 |
| `DB_POOL_TIMEOUT` (seconds a request waits for a connection, then fails) | `app/core/config.py` | 10 |
| `--max-instances` | `cloudbuild.yaml` | 3 |
| `--min-instances` | `cloudbuild.yaml` | 1 |

The rule is:

```
max_instances × (pool_size + max_overflow) + max_instances × pool_size ≤ max_connections − 3
        3     ×            5               +      3        ×     2     = 21 ≤ 22
```

- **`max_connections`:** the pilot instance is a `db-f1-micro` with no database flags, so it has Cloud SQL's default for that tier, 25. Three are reserved for superusers, and the Cloud SQL `postgres` user the service connects as is not one, which leaves 22.
- **The second term** covers a deploy: the old revision's instances may still hold their idle pool while the new revision scales up.
- **When the pool is full,** a request waits up to `DB_POOL_TIMEOUT` and then fails with a `500`, instead of the database refusing new connections for every instance.
- **Usage so far:** in the 30 days before 2026-11-12, the most connections open at once was 5 and the most instances was 6, during deploys.
- **To grow,** move to a larger tier first (`db-g1-small` allows 50 connections), then raise `--max-instances`. `tests/api/v1/test_infrastructure.py` fails if `cloudbuild.yaml` and the pool settings break the rule.
- **`--min-instances=1`** keeps one instance up, so a login after a quiet period does not wait for a cold start: the app gives up on the login after 20 s, and in the 30 days to 2026-11-04 three logins took longer than that. The idle instance costs roughly USD 10 per month at list price (1 vCPU and 512 MiB, us-central1).

---

## 2. Data Dictionary

### 2.1. Organizations (Tenants) (`organizations`)

Serves as the root boundary for the Multi-Tenant architecture, isolating data between different NGOs, clinics, or humanitarian missions.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | Varchar | PK, UUID v4 | Internal unique identifier. |
| `name` | Varchar | Unique, Not Null, Index | The official name of the organization. |
| `is_active` | Boolean | Default: True | Soft delete flag for the entire tenant. |

### 2.2. Authentication & Authorization (`users`)

This table manages access credentials and roles. Users are strictly bound to an organization to prevent cross-tenant data leaks.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | Varchar | PK, UUID v4 | Internal unique identifier. |
| `organization_id`| Varchar | FK | Links the user to a specific `Organization`. |
| `email` | Varchar | Unique, Not Null, Index | The user's login username (OAuth2 standard). |
| `hashed_password` | Varchar | Not Null | Bcrypt encrypted hash of the password. |
| `full_name` | Varchar | Nullable | Human-readable name of the staff member. |
| `role` | Varchar | Default: 'doctor' | RBAC assignment (`superadmin`, `org_admin`, `doctor`, `nurse`). |
| `is_active` | Boolean | Default: True | Used for soft-deleting users to preserve audit logs. |
| `document_type` | Varchar(5) | Nullable | Identity document type of the professional (CC, CE, PA, CD, SC, PE, PT, PPT, DE). The app fills the practitioner of each visit with it (Res. 866 Elem. 49.1). |
| `document_number` | Varchar(32) | Nullable | Identity document number of the professional (Res. 866 Elem. 49.2). Not unique: one professional can hold accounts in two organizations. |

### 2.3. Patient Demographics (`patients`)

Stores the core identity data of migrant children. Relational columns mirror the most-queried RDA elements (Resolution 866/2021) so the database can filter without scanning JSON. The `organization_id` tracks which organization originally registered the patient (traceability), but patient records are globally accessible by any authenticated professional.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | Varchar | PK, UUID v4 | Server-generated unique identifier. The authoritative patient ID. |
| `frontend_patient_id` | Varchar | Not Null, Index | Frontend-generated UUID sent during first sync. Used for sync correlation. |
| `organization_id`| Varchar | FK, Not Null | Organization that originally registered this patient. |
| `device_uid` | Varchar | Unique, Not Null, Index | Hardware UID of the patient device (NFC chip). |
| `document_type` | Varchar(5) | Index | Identity document type — CC, CE, TI, RC, PT, PE, etc. (Res. 866 Elem. 2.1). |
| `document_number`| Varchar | Index | Identity document number (Res. 866 Elem. 2.2). |
| `first_name` | Varchar | Not Null, Index | Primer nombre (case-insensitive search). |
| `last_name` | Varchar | Not Null, Index | Primer apellido (Res. 866 Elem. 3.1). |
| `second_last_name`| Varchar | Nullable | Segundo apellido (Res. 866 Elem. 3.2). |
| `birth_date` | Date | Not Null | Date of birth for age calculation and vaccine schedules. |
| `biological_sex` | Varchar(2) | Nullable | Biological sex: M, F, I (Res. 866 Elem. 5). |
| `blood_type` | Varchar(5) | Nullable | Optional blood group (e.g., O+, A-). |
| `nationality_code`| Varchar(3) | Index | ISO 3166-1 alpha-3 country code (Res. 866 Elems. 1.1, 1.2), or `UNK`. The record keeps what the app sent (alpha-3, alpha-2 or numeric); the column is always alpha-3, so statistics count `VE`, `VEN` and `862` as one country. Critical for migrant population filtering. |
| `guardian_name` | Varchar | Nullable | Name of the legal guardian or companion. |
| `guardian_phone` | Varchar | Nullable | Contact number for the guardian. |
| `guardian2_name` | Varchar | Nullable | Name of the second guardian (optional). |
| `guardian2_phone` | Varchar | Nullable | Contact phone of the second guardian (optional). |
| `full_record_json`| JSON | Nullable | Authoritative source for the complete patient payload (clinical evaluations, diagnoses, allergies, vaccinations, family history). |
| `synced_encounter_ids`| JSON | Default: [] | List of `encounterIdentifier` UUIDs already sent to the FHIR Store. Used for encounter-based delta sync. |
| `background_data_hash`| Varchar(64) | Nullable | SHA-256 hash of the background the RDA-Paciente carries (demographics, allergies, chronic conditions, family history, medications). Used to detect changes for RDA-Paciente regeneration. |
| `rda_paciente_sent`| Boolean | Default: false | Whether the RDA-Paciente bundle has been sent to the FHIR Store at least once. |
| `rda_paciente_seq`| Integer | Default: 0 | RDA-Paciente bundles the FHIR Store has accepted; part of the next one's id (migration `0015`). |
| `fhir_delivery_claimed_until`| DateTime (tz) | Nullable | Set while one `/sync` sends this patient's RDA bundles, so an overlapping `/sync` does not send them again; cleared with the delivery record, expires on its own (migration `0011`). |
| `created_at` | DateTime | Default: now() | Audit metadata — record creation timestamp. |
| `updated_at` | DateTime | Default: now(), onupdate | Audit metadata — last modification timestamp. |

**Guardian relationship.** `guardianInfo.relationship` and `guardian2Info.relationship` hold the app's codes: `01` Padres, `02` Hermanos, `03` Tíos, `04` Abuelos and `05` Otro (requested by the app team, 2026-11-17). With `05`, `relationshipOther` keeps the text the user wrote (up to 100 characters); with any other value it is stored as `null`. Records from before the codes hold free text ("Madre"), which is still accepted, so the field is not checked against the list. The guardians are not in the RDA since 2026-12-11, because `PatientRDA` allows no `Patient.contact` ([FHIR RDA § 5.1](../architecture/fhir-rda.md#51-profile-validation-in-ci)). An unset `relationshipOther` is left out of `background_data_hash`, so adding the field resent no RDA-Paciente; a written one counts, like the rest of the guardian's data.

**Constraints:**

- `UNIQUE(device_uid)` — A physical patient device is linked to exactly one patient globally. This is the primary identity key for cross-organization sync (see § 3.1).
- `UNIQUE(frontend_patient_id, organization_id)` — A residual constraint from the earlier org-scoped model. It is no longer the sync identity mechanism (sync now resolves and merges globally) and remains only as a defensive guard against a single organization's device double-inserting the same frontend-generated ID.

### 2.4. Token Revocation (`revoked_tokens`)

Stores the JTI (JWT ID) of tokens that have been explicitly revoked via logout or refresh token rotation. Checked on every authenticated request. Entries whose `expires_at` has passed can be safely deleted (the token would be invalid anyway).

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `jti` | Varchar | PK | JWT ID claim from the revoked token. |
| `revoked_at` | DateTime | Default: now() | When the token was revoked. |
| `expires_at` | DateTime | Not Null | Original token expiry — safe to delete this row after this time. |
| `replaced_by_jti` | Varchar | Nullable | For a rotated refresh token, the refresh token issued in its place (see the retry grace in `security.md` § 1). NULL for a token revoked in favour of a retry, which is never itself a retry. NULL for tokens revoked by logout. |

### 2.5. NFC Keyring (`nfc_keys`, `nfc_keyring_state`, `nfc_key_events`)

Holds the AES keys that encrypt NFC chip payloads, so a version can be created
or revoked at runtime instead of through a redeploy.

| Table | Purpose |
| :--- | :--- |
| `nfc_keys` | One row per key version. `wrapped_key` is the key **sealed under the KEK**, never the key itself; `kek_id` is a fingerprint of the KEK that sealed it. |
| `nfc_keyring_state` | Single row naming the version new writes use. Advanced with a conditional update so two instances cannot both move it. |
| `nfc_key_events` | Append-only record of every generation, rotation and revocation, with actor and reason. |

> ### ⚠️ A database backup of these tables is useless on its own
>
> `nfc_keys` stores **wrapped** key material. Unwrapping it requires `NFC_KEK`,
> which lives in Secret Manager and **is not part of any database backup**.
>
> Restoring the database without also holding the KEK yields rows nobody can
> open. Chips on those versions become readable only online, until each one is
> rewritten. No patient data is lost — the chip UID resolves the patient
> through the backend — but offline reads stop working across the fleet.
>
> **Before relying on a database backup, confirm the KEK backup is available
> and matches.** The `kek_id` column is what makes that check cheap: compare it
> against the fingerprint of the backed-up KEK without unwrapping anything.
>
> Custody, the backup procedure and the fingerprint check are documented in
> [NFC Key Management](nfc-key-management.md).

### 2.6. NFC Key Version Telemetry (`nfc_key_version_observations`)

Append-only record of which key version each chip was last seen on, used to
decide whether a version can be retired without leaving chips unreadable
offline. Holds `device_ref` (an HMAC of the chip UID, never the UID, since a UID
resolves to its patient through `/scan`), a role, a version, timestamps and the
reporter. Rows older than `NFC_KEY_SIGHTING_RETENTION_DAYS` (730) are deleted.
No clinical data, no key material.

### 2.7. NFC Write-Size Telemetry (`nfc_write_metrics`)

Append-only record of how big each chip write was, reported by the app, used
to size the NFC payload format. Holds the device role, payload format, key
version, payload and NDEF message sizes, the chip's NDEF capacity and, for a
guardian copy, how many consultations and vaccines it kept out of how many the
record held; plus `written_at` (the device's clock), the reporter, their
organization, the reporting build (`app_version`, from `X-App-Version`) and
`reported_at`. No chip UID (not even an HMAC), no patient id, no clinical
content. Rows older than `NFC_WRITE_METRIC_RETENTION_DAYS` (365) are deleted.
See [NFC Write Metrics](nfc-write-metrics.md).

### 2.8. Identity Corrections (`patient_identity_corrections`)

Append-only ledger of the corrections to who a patient is (migration `0016`), one row per correction. `previous` and `corrected` hold personal data: the API never returns them, and they are deleted with the patient.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | Varchar | PK, UUID v4 | |
| `patient_id` | Varchar | FK, Not Null, Index | Patient whose identity was corrected. |
| `actor_id` | Varchar | FK, Not Null, Index | `org_admin` who corrected it. |
| `organization_id` | Varchar | FK, Not Null, Index | Their organization at the time. |
| `reason` | Varchar | Not Null | Why. |
| `previous` | JSON | Not Null | Identity fields of `patientInfo` before. |
| `corrected` | JSON | Not Null | The same fields after. |
| `record_version` | Integer | Not Null | `record_version` the correction produced. |
| `corrected_at` | DateTime (tz) | Not Null, Index | Server time. |

### 2.9. Standard Clinical Catalogs

There are no catalog tables (the former `catalog_vaccines` and `catalog_cie10` were removed). The ICD catalogs used to validate the codes the LLM suggests are JSON files loaded into memory at startup: `app/data/icd10_codes.json` and `app/data/icd11_codes.json` (WHO ICD; source, languages and license status in `THIRD_PARTY_NOTICES.md` and [AI Integration](../architecture/ai-integration.md) § 5). Vaccine codes are stored as the app sends them (CVX); statistics group them after normalizing (`03` and `3` are one vaccine), but there is no vaccine catalog on the server.

---

## 3. Architecture & Design Decisions

### 3.1. Global Patients (Shared Across Organizations)
Every `User` belongs to an `Organization`, but **patient records do not**. A patient is a single global record shared by every organization — by design for humanitarian settings where a child registered by NGO "A" in Cúcuta may later be seen by NGO "B" in Bogotá. The `organization_id` on a patient records only who *first* registered them (traceability); per-visit attribution lives on the FHIR `Encounter.serviceProvider`, not on the patient row.

**Sync identity resolution.** `POST /patients/sync` resolves the single global record a payload belongs to (`_find_patient_for_sync`):

1. `frontend_patient_id` — this device's own prior record. Covers re-syncs and device replacement (where the incoming `device_uid` is new).
2. `device_uid` — the hardware tag. A different organization scanning the same child's device resolves to the existing record and **merges** into it, instead of colliding on the unique `device_uid`. Visits are combined by `encounterIdentifier`, so neither organization's visits are lost.

**Identity guard.** When the match comes from the tag (the payload's `patientId` is not the stored record's), the patient device UID alone proves nothing — any NFC phone can read it. The payload must be the same child: if the stored patient has a real identity document, the incoming number must match it (an empty one is refused); if it has none, or a placeholder type (`AS`/`MS`/`SI`), birth date, first name and first surname must match. An identity the patient had before a correction counts too: a chip not written since still says it. Otherwise the sync is refused with `409 identity_mismatch`. Even when it matches, a tag-resolved sync may add visits and vaccinations but **cannot change the guardians or their devices** (a guardian device UID is what the scan of a minor's patient device requires; it is a check, not a second factor — see security.md § 2.2); the response reports `guardians_not_changed_by_tag_resolved_sync`. This relies on the operating assumption that **a physical patient device is never reassigned from one child to another**.

**Stale payloads.** A sync that still carries a patient or guardian device UID already present in `retired_device_uids` is an offline copy from before a replacement. It keeps the stored patient device and guardians, merges allergies and background lists as a union (nothing stored is dropped), adds its new visits/vaccinations, and reports `stale_payload_retired_device_uid` in `conflicts`. A retired patient device UID can never be bound to a new patient (`409 device_retired`). A copy that sends `baseVersion` lower than `record_version` is treated the same way (`stale_payload_base_version`), unless it says the same as the stored record about everything the rule protects (patient device, guardians, allergies, background): then nothing would be lost either way, which is what a retry looks like when the first attempt was saved but its answer never reached the device.

**Patient data on an old copy.** The stale rule above protects devices, guardians and the declarative lists; `patientInfo` comes from the payload. Until 2026-12 that let an old copy undo what another device recorded since: an arm circumference of 11.0 cm (red) measured by device B went back to the 14.0 of device A's older copy, often with no conflict at all (backend audit 2026-11-30, `x-30nov26-copia-antigua-revierte-signos-vitales`). Now `patients.patient_info_versions` (migration 0014) holds, for each group of `patientInfo`, the `record_version` at which it last changed: `weight`, `height`, `muac`, `bloodType` (with `isBloodTypeCertified`), `address`, `nationality` (code and name), `ethnicity` (with `ethnicCommunity`), `disabilityCategory` and `genderIdentity`. Identity fields are not in it, since no sync changes them. When a payload's `baseVersion` is lower than `record_version`, a group the server changed after that version keeps the server's value if the payload says otherwise, and `conflicts` gets `patient_info_kept:<group>`; the stored record comes back in `record`. A group the server has not changed since is the copy's to change, so a measurement taken offline on an old copy still applies when nobody else changed it. When both changed the same group, the server's value stays and the app is told (decided 2026-12-02); dated measurements would settle it better and are not done. Records stored before migration 0014 have no versions: their groups count as unchanged since version 0, so they behave as before until a group changes. Copies without `baseVersion` are not affected: the server cannot tell their age.

**Copies without `baseVersion`.** An app build from before 2026-10-06, or a copy rebuilt from a guardian device written before the record had a version, syncs an existing record without `baseVersion`, so the server cannot tell an old copy from a fresh one. If the payload would remove something from the declarative lists (an allergy, chronic condition, family history item or medication, or empty a background note), those lists become the union of both sides and `conflicts` gets `missing_base_version`. Since 2026-11 (backend audit `be-nov26-copia-sin-baseversion-borra-alergias`): before, "last write wins" let an old offline copy erase an allergy recorded since. What the payload adds is taken, and its devices and guardians follow the usual rules. A copy that removes nothing is applied as before. Each such sync logs `Sync without baseVersion app_version=…`, to see when the field can be made mandatory.

**Identity edits.** Names, birth date, sex and identity document of a stored patient never change by sync (§ 3.1). A payload that says otherwise gets `identity_edit_not_applied` in `conflicts`, and the stored record comes back in `record`, instead of the correction being dropped without a word; the log names the fields, never the values. A field the payload leaves empty is not an edit (a copy rebuilt from a device may lack the second names); names compare without accents, case or extra spaces, the document number without separators. The `org_admin` of the organization that registered the patient corrects a stored identity with `POST /patients/identity-correction` (decided 2026-12-22; [how](../compliance/identity-correction.md)). It writes the record, its relational columns and a row of `patient_identity_corrections` in one transaction, under the patient's row lock, with the same duplicate check as a registration.

**Certified blood type.** `patientInfo.isBloodTypeCertified` says whether the blood type comes from an exam or only from what the guardian said (requested by the app team, 2026-11-17). It lives in `full_record_json`, and `/scan` and `/search` return it (`false` for records stored before the field). Once it is true, no sync changes `bloodType` or makes the flag false again, not even another certified value: that is the product decision of 2026-11-17, and there is no way yet to correct a certification made by mistake. A payload that tries gets `blood_type_certified_not_changed` in `conflicts` and the stored record in `record`. An empty blood type is not an edit, and neither is a payload without the flag, which app builds from before it cannot send. The rule runs next to the identity rule, before the merge, so it holds for stale copies, copies without `baseVersion` and copies found by the patient device. A certified value must be one of the eight ABO/Rh groups the app offers, and is stored in that form (`" ab+ "` becomes `AB+`). An uncertified one stays free text, as before. The flag is not in the RDA, so it is left out of `background_data_hash` and adding it resent no RDA-Paciente.

**Arm circumference.** `patientInfo.muac` is the mid-upper arm circumference in cm (requested by the app team, 2026-11-25). It is optional and applies to children of 6 to 59 months; the app works out the risk colour (red ≤ 11.5, yellow 11.6–13.5, green ≥ 13.6) and the backend only stores it in `full_record_json` and returns it in `/scan` and `/search`. Any value above 0 and up to 50 is accepted: the app checks a narrower range itself, and a 422 would be permanent in its queue. App builds from before the field drop it when they rebuild the record, so a payload without `muac` keeps the stored value; an explicit `null` clears it. It is not in the RDA, so it is left out of `background_data_hash`.

**Retired devices offline.** A retired patient or guardian device still holds its data, and offline the app opens a record from the devices alone, without asking the server. `GET /patients/retired-devices` gives the app the list to check first: `sha256("hwb-retired-device:v1:" + UID)` of every UID in `retired_device_uids`, where the UID keeps only its hex digits, in upper case, as the app's `normalizeNfcUid` does. The phone keeps hashes, not UIDs. They are a pseudonym, not a secret: the prefix is public and NFC UIDs are short. The app downloads the list on every sync and passes the previous `server_time` as `since` to get only what is new. `retired_at` is the start of the sync's transaction, not its commit, so the server reads back 10 minutes before `since` and a few hashes repeat. The test vectors shared with the app are in `tests/contract/fixtures/retired_device_hashes.json`.

**The stored record back.** When `conflicts` is not empty and the payload is the device's own copy (matched by `patientId`), the `/sync` response carries `record`: the record as stored after the merge, with its `recordVersion`, so the app shows and writes to the chips what the server holds. A copy matched by the patient device UID gets no `record`: that would let the patient device UID read a minor's record without the guardian device.

**Edits of stored visits and vaccinations.** A visit or vaccination the server already holds (same `encounterIdentifier` / `vaccinationId`) keeps its stored version. When the payload's copy of it says something else — the app edits the last visit in place — the response lists `visit_edit_not_applied:<encounterIdentifier>` or `vaccination_edit_not_applied:<vaccinationId>` in `conflicts`, and the log names the fields that differ (never their values). Only what the device sends counts: a field it leaves empty (a visit's diagnoses, which the server codes after the first sync), the server's `recordedBy*` stamps and the AI provenance of diagnoses are not edits.

**Concurrency.** The upsert reads the patient with `SELECT … FOR UPDATE`, so two syncs of the same patient are serialised instead of the second overwriting the first.

**Duplicate-identity guard (new patient device, same person).** `device_uid` alone cannot stop a "false split": if a second organization attends the child with a *new* tag (neither `device_uid` nor `frontend_patient_id` matches — e.g. the first patient device was lost and the second organization issues its own), nothing collides and a second global record would be created for the same person. Before creating a record, the sync therefore also checks the identity document: if `documentType` + `documentNumber` already belong to another patient, the sync is refused with `409` (`DuplicateIdentityError`) and nothing is written, so the app keeps the record pending instead of splitting the clinical history.

* The number is compared in canonical form (lowercased, separators removed — see `normalize_document_number`), so `VZ-9876543` and `vz 987.6543` are the same document.
* Uniqueness is on **type + number**, so the same digits under a different `documentType` are a different identity. A child whose `RC` is later re-issued as a `TI` with the same number is therefore *not* recognised as a duplicate — reconciling that transition still needs the planned search-and-relink flow.
* Placeholder types `AS`, `MS` and `SI` (adulto/menor sin identificar, sin identificación) are exempt: their numbers are assigned locally at registration, so enforcing uniqueness would block every unnamed patient after the first.
* The guard runs on the **creation path only**. Re-syncs and device replacements target an existing record, whose identification block is immutable, so they can never take over another patient's document.
* Enforcement is at application level; there is no `UNIQUE(document_type, document_number)` constraint, since existing data may already contain duplicates and the exempt types would violate it. On PostgreSQL the check takes a transaction-scoped advisory lock (`pg_advisory_xact_lock`) keyed on type + canonical number, so two simultaneous registrations of the same document are serialised: the second waits for the first to commit, finds its row and gets `409 duplicate_identity`.

### 3.2. Hybrid Relational-Document Model (JSON)
Migrant populations often have unstructured or transient data.
* **Implementation:** PostgreSQL's `JSON` data type stores the `full_record_json` field — the authoritative source for the complete patient payload.
* **Relational Columns:** The most-queried fields (`document_number`, `first_name`, `last_name`, `nationality_code`) are mirrored as indexed relational columns for fast lookups without scanning JSON. The mutable ones (`nationality_code`, `blood_type`, `guardian_name`, `guardian_phone`, `guardian2_name`, `guardian2_phone`) are rewritten from the stored record on every sync, so a corrected nationality or a removed guardian reaches the statistics and `/search` (migration `0005` brought the existing rows in line).
* **FHIR Source:** The JSON is the source of truth used to build FHIR R4 RDA bundles for interoperability.

### 3.3. Delta Sync Tracking
Four columns track sync state: `synced_encounter_ids` (JSON list of encounter UUIDs already sent), `rda_paciente_sent` (boolean), `background_data_hash` (SHA-256) and `rda_paciente_seq` (integer). Visits are identified by their `encounterIdentifier` UUID rather than list index, preventing duplicates when records are merged from multiple devices. The background hash detects changes in demographics, allergies, and chronic conditions to avoid unnecessary RDA-Paciente retransmission. Tracking is updated **only after successful FHIR Store upload** — if GCP fails, the next sync retries automatically. `fhir_delivery_claimed_until` lets only one `/sync` at a time send a patient's bundles; see [FHIR RDA § 2.1](../architecture/fhir-rda.md#21-each-bundle-reaches-the-fhir-store-once).

### 3.4. Soft Deletion (`is_active`)
Deactivation (`PATCH` with `is_active: false`) is the way to retire a user or an organization: it keeps every row and blocks access. `DELETE` exists but only succeeds when nothing references the rows: a user or organization referenced by audit records (patient access log, NFC telemetry and key events) cannot be deleted and the API answers `409`, and an organization with patients or with a `superadmin` cannot be deleted either. This preserves historical integrity for audits.

### 3.5. Indexing Strategy
* **Search Optimization:** B-Tree indexes on `first_name`, `last_name`, `document_number`, and `nationality_code` for fast patient lookups. Sync identity now resolves by `device_uid` (unique) and `frontend_patient_id` (indexed); the composite `(organization_id, frontend_patient_id)` index is retained but no longer on the sync path.
* **Data Integrity:** Unique constraints on `users.email` and `patients.device_uid`. The composite `(frontend_patient_id, organization_id)` constraint is retained from the org-scoped model as a defensive guard (see § 2.3).

---

## 4. Role-Based Access Control (RBAC) Matrix

### 4.1. Organizations

| Endpoint | `superadmin` | `org_admin` | `doctor` | `nurse` |
|---|---|---|---|---|
| `POST /organizations` | ✅ | ❌ | ❌ | ❌ |
| `GET /organizations` | ✅ All orgs | ✅ Own org only | ❌ | ❌ |

### 4.2. Users

| Endpoint | `superadmin` | `org_admin` | `doctor` | `nurse` |
|---|---|---|---|---|
| `POST /users` | ✅ Any org | ✅ Own org only (`doctor`/`nurse` only) | ❌ | ❌ |
| `GET /users` | ✅ All users | ✅ Own org only | ❌ | ❌ |

### 4.3. Patients

| Endpoint | `superadmin` | `org_admin` | `doctor` | `nurse` |
|---|---|---|---|---|
| `POST /patients/scan` | ❌ | ✅ | ✅ Global | ✅ Global |
| `POST /patients/sync` | ❌ | ❌ | ✅ Full record | ✅ All but new visits¹ |
| `POST /patients/search` | ❌ | ✅ | ✅ Global | ✅ Global |
| `GET /patients/retired-devices` | ❌ | ✅ | ✅ Global | ✅ Global |
| `POST /patients/identity-correction` | ❌ | ✅ Patients their org registered | ❌ | ❌ |

¹ A `nurse` cannot add a visit the server does not hold yet (`403`). Everything else in the record — vaccinations, allergies, background, guardians, demographics — a nurse can add or change, as a doctor can.

> Patients are global — any authenticated professional from any organization
> can read and update any patient. The `organization_id` on the patient record
> tracks who originally registered them (traceability), not access control, except to correct the patient's identity.

### 4.4. Design Rationale

- **`superadmin` has zero clinical access.** It is a platform administrator role. It cannot read, create, or modify any patient record.
- **`org_admin` manages staff.** It provisions and lists `doctor`/`nurse` users within its organization and has no access to the `sync` (write) path. It can only correct the identity of a patient its organization registered. Per § 4.3, the current code does grant `org_admin` read access to patients via `scan` and `search`.
- **Patient data is global, not tenant-scoped.** Patient reads and writes (`scan`, `search`, `sync`) are intentionally *not* filtered by `current_user.organization_id` — any authenticated clinician can reach any patient. Tenant scoping applies only to the **Organizations** and **Users** administration endpoints, where each `org_admin` is confined to its own organization. Cross-organization access to a patient record is therefore expected behavior, not a vulnerability.