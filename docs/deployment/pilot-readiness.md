# Pilot Readiness Checklist

This document consolidates the technical prerequisites, deployment steps, and validation criteria required to launch Health Without Borders at a new pilot site. It is intended for the technical team and the pilot site coordinator.

For detailed instructions on each subsystem, refer to the linked documentation pages.

---

## 1. Infrastructure Prerequisites

Before onboarding a pilot site, verify that all cloud infrastructure is operational.

| Component | Verification | Reference |
|---|---|---|
| Cloud SQL instance running | `gcloud sql instances describe <INSTANCE>` shows `RUNNABLE` | [GCP Deployment](../infrastructure/gcp-deploy.md) |
| FHIR Store accessible | Healthcare API dashboard shows the store with R4, referential integrity enabled | [FHIR Store Configuration](../infrastructure/healthcare-api.md) |
| Cloud Run service healthy | `GET /health-check` returns `200 OK` | [GCP Deployment](../infrastructure/gcp-deploy.md) |
| Secret Manager configured | The service mounts exactly `hwb-db-pass`, `hwb-secret-key` and `nfc-kek` (`gcloud run services describe` lists `DB_PASS`, `SECRET_KEY`, `NFC_KEK` as secrets). `hwb-nfc-master-key` is no longer mounted: version 0 lives wrapped under `NFC_KEK` in the database | [GCP Deployment § Security](../infrastructure/gcp-deploy.md#4-security-secret-manager-setup) |
| CI/CD pipeline green | Latest Cloud Build on `develop` succeeded (lint + tests + deploy) | [QA & PR Workflow](../development/qa-plan.md) |
| ICD-10/11 terminology loaded | Application startup logs show `"Terminology loaded: N ICD-10 codes, M ICD-11 codes"` | [AI & NLP Integration § Terminology](../architecture/ai-integration.md#5-terminology-validation) |

---

## 2. Organization & User Setup

Each pilot site operates as its own organization for staff and administration. Patient clinical records, however, are **global** — shared across all organizations by design (see Database Schema § 3.1), so a child registered at one site can be attended at any other. The setup sequence is:

**Step 1 — Create the organization:**

A `superadmin` user creates the organization via `POST /api/v1/organizations` with its `name` (and `is_active`). The request may also carry an `admin` object (`email`, `full_name`, `password`) to create the site's `org_admin` in the same transaction, which replaces Step 2. The provider's REPS code and NIT are not organization fields: the app sends them with each visit (`provider.repsCode`, `provider.nitNumber`), and they go to the RDA from there.

**Step 2 — Create an `org_admin` user:**

If it was not created in Step 1, the `superadmin` provisions an `org_admin` for the new organization via `POST /api/v1/users` (with `organization_id`). This admin will manage the site's clinical staff.

**Step 3 — The `org_admin` creates clinical users:**

The site's `org_admin` creates `doctor` and `nurse` accounts for the healthcare professionals who will use the mobile app. Each user is scoped to their organization. The account should carry the professional's identity document (`document_type` and `document_number`): the app reads it from `GET /users/me` at sign-in and fills the practitioner of every visit with it, online and offline (Res. 866 Elems. 49.1, 49.2). For an account created without it, the `org_admin` (or the `superadmin`, for an `org_admin`) sets it with `PATCH /api/v1/users/{id}`; users cannot set their own.

**Step 4 — Distribute credentials:**

Provide each user with their email and temporary password. Users authenticate via `POST /api/v1/login/access-token` to obtain an access and a refresh token (`POST /api/v1/login/refresh` renews them). The login response carries `must_change_password: true` for an account an administrator created or reset; the user then chooses their own password with `POST /api/v1/users/me/password` (at least 12 characters). An administrator can issue a new temporary password with `POST /api/v1/users/{id}/reset-password`. While the flag is set, the app shows only the password-change screen and the server delivers no NFC keys. The session can only read the profile (`GET /users/me`), change the password, refresh and sign out: every other call answers `403` with `code` `password_change_required`, so whoever set the temporary password cannot read or write records with it.

For the full RBAC matrix (who can do what), see [Database Schema § RBAC](../infrastructure/database.md#4-role-based-access-control-rbac-matrix).

---

## 3. Mobile App Configuration

The mobile app connects to the backend through these settings:

| Setting | Value | Notes |
|---|---|---|
| API Base URL | `https://<CLOUD_RUN_SERVICE_URL>/api/v1` | Provided after Cloud Run deployment |
| Authentication | Bearer JWT from `/login/access-token` | Access token 60 min; refresh token 7 days |
| NFC chip compatibility | NTAG 213/215/216 (patients), DESFire EV3 4K (guardians) | See [FHIR RDA Architecture](../architecture/fhir-rda.md) |
| Offline mode | App queues sync requests locally | Syncs automatically when connectivity returns |

**Pre-pilot device checklist:**

- [ ] App installed on all tablets/phones
- [ ] NFC reading tested on each device (scan a test patient device)
- [ ] Backend URL configured and login successful
- [ ] At least one test patient synced end-to-end (sync → FHIR Store)

---

## 4. Data Flow Validation

Before going live with real patients, validate the full pipeline with synthetic data.

### 4.1. End-to-end sync test

1. Log in as a `doctor` on the mobile app.
2. Register a synthetic patient with demographics, allergies, family history, and chronic conditions.
3. Add a medical consultation with clinical evaluation text.
4. Sync the patient to the backend.
5. Verify in the backend logs or FHIR Store that:
   - Two FHIR bundles were generated (RDA-Paciente + RDA-Consulta).
   - ICD-10/11 codes were assigned by the LLM and validated against the WHO ICD catalogs. A diagnosis coded `R69` with `ai_fallback` means the LLM call failed: the log line `Error … with Gemini: ClientError code=403 status=PERMISSION_DENIED` gives the cause (that one: the project's billing is not in good standing). Do not go live while every visit falls back to `R69`.
   - The bundles were accepted by the FHIR Store (`fhir_status: "success"`). The store checks base FHIR R4 only, not the RDA profiles; profile conformance is checked in CI (§ 5).

### 4.2. NFC round-trip test

1. Sync a patient as above.
2. Write the patient's triage data to the patient device (NFC chip).
3. On a different phone, scan the patient device via `POST /api/v1/patients/scan` (`{"device_uid": ..., "guardian_device_uid": ...}`).
4. Verify the patient record is returned correctly.

### 4.3. Guardian device check

1. Register a minor patient with a guardian device.
2. Scan the minor's patient device without the guardian device → verify access is denied (`403 guardian_required`).
3. Scan with the guardian device → verify access is granted.

This checks that the UID of a registered guardian device is sent, not that the device is physically present: it is not a second factor ([security.md § 2.2](../infrastructure/security.md#22-minors-the-guardian-device)).

### 4.4. Nurse restriction test

1. Log in as a `nurse`.
2. Attempt to sync a patient with a new medical history entry → verify `403 Forbidden`.
3. Sync a patient with only new vaccination records → verify `201 Created`.

The synthetic payloads in `tests/contract/fixtures/` (shaped exactly as the app sends them) can be used for these tests.

---

## 5. FHIR Compliance Verification

The system generates FHIR R4 RDA bundles for the [RDA implementation guide 1.0.3](https://vulcano.ihcecol.gov.co/) (`minsalud.fhir.co.rda`). Before pilot launch, verify:

| Check | How to verify |
|---|---|
| RDA-Paciente has 4 sections | Inspect bundle: chronic conditions, allergies, medications, family history. Empty sections have `emptyReason`. |
| RDA-Consulta has 9 sections | Inspect bundle: payer, demographics, incapacity, diagnoses, allergies, risk factors, prescriptions, orders (emptyReason), documents (emptyReason). |
| Bundles conform to the RDA profiles | The CI job «RDA profiles (HL7 validator)» is green on the deployed commit ([FHIR RDA Architecture § 5.1](../architecture/fhir-rda.md#51-profile-validation-in-ci)). The FHIR Store itself checks base R4 only. |
| Bundle passes GCP FHIR Store | Sync a patient and confirm `fhir_status: "success"` in the response. |
| ICD-10 codes are valid | Check application logs for warnings that end in `LLM ICD-10 code not in the catalog`. Each one means the LLM returned a code outside the catalog and the diagnosis or background item became R69. Occasional R69 fallbacks are acceptable; frequent ones indicate a prompt or catalog issue. An ICD-11 code outside the catalog is dropped, with a warning that ends in `— stripping`. |
| ICD-10 codes use no-dot format | Inspect a few generated codes in the bundle — they should be in the format `A099`, not `A09.9`. |
| References resolve | No `#id` references remain in the stored bundle (the system rewrites them to `urn:uuid`). |

For the full resource mapping, see [FHIR RDA Architecture § Resource Mapping](../architecture/fhir-rda.md#3-fhir-resource-mapping).

---

## 6. Security Checklist

| Item | Status | Reference |
|---|---|---|
| JWT authentication enforced on all clinical endpoints | Verify with an unauthenticated request → `401` | [Security Protocols](../infrastructure/security.md) |
| RBAC roles enforced | Test with wrong role → `403` | [Database Schema § RBAC](../infrastructure/database.md#4-role-based-access-control-rbac-matrix) |
| Passwords hashed with bcrypt | Verified in codebase (`get_password_hash`) | [Security Protocols](../infrastructure/security.md) |
| Secrets in Secret Manager (not env vars) | Check Cloud Run configuration | [GCP Deployment § Security](../infrastructure/gcp-deploy.md#4-security-secret-manager-setup) |
| `.env` / credentials excluded from repo | `.gitignore` and `.dockerignore` verified | [Security Protocols](../infrastructure/security.md) |
| Tenant scoping (admin only) | `org_admin` and user management confined to own org; patient data is intentionally global | [Database Schema § RBAC](../infrastructure/database.md#44-design-rationale) |

---

## 7. Monitoring During Pilot

Once the pilot is live, monitor these operational metrics:

| Metric | Where to check | Alert threshold |
|---|---|---|
| API error rate | Cloud Run → Metrics → Request count by status | > 5% 5xx in 15 min |
| Sync latency (p95) | Cloud Run → Metrics → Request latencies | > 10s |
| FHIR bundle failures | Application logs: `jsonPayload.message:"Patient sync FHIR warning"` | Any occurrence |
| Database connections | Cloud SQL → Metrics → Active connections | > 80% of max |
| LLM coding failures | Application logs: `jsonPayload.logger:"app.services.llm"` and `severity>=WARNING` | Any occurrence |
| ICD validation fallbacks | Application logs: `jsonPayload.message:"LLM ICD-10 code not in the catalog"` | > 10% of syncs |

Application log lines carry their `severity` (since 2026-11), so a log-based alert in Cloud Monitoring can watch `severity>=ERROR` for the service: unhandled errors, failed startups and FHIR delivery errors. The alerts themselves are not created yet.

For log access, see [GCP Deployment § Monitoring](../infrastructure/gcp-deploy.md#9-monitoring-and-maintenance).

---

## 8. Rollback Procedure

If a critical issue is discovered during the pilot:

1. **Immediate:** Revert Cloud Run to the previous revision: `gcloud run services update-traffic <SERVICE> --to-revisions=<PREVIOUS_REVISION>=100 --region=<REGION>`.
2. **If data is affected:** The FHIR Store has resource versioning enabled — previous versions of resources are preserved. Cloud SQL can be restored from a backup or to a point in time only if they were enabled on the instance; on the pilot instance they are (daily backups, 14 kept, point-in-time recovery for 7 days, since 2026-10-02). Restore into a new instance and point the service at it, and restore the matching `NFC_KEK` with it (see [NFC Key Management](../infrastructure/nfc-key-management.md)). The restore procedure has not been rehearsed yet.
3. **If the issue is in the mobile app:** Distribute a hotfix APK or revert to the previous build.

---

## 9. Go / No-Go Criteria

The pilot can proceed when **all** of the following are true:

- [ ] All items in Section 1 (Infrastructure) are verified.
- [ ] Organization and users created (Section 2).
- [ ] All 4 data flow tests pass (Section 4).
- [ ] FHIR compliance checks pass (Section 5).
- [ ] Security checklist complete (Section 6).
- [ ] Monitoring dashboards accessible (Section 7).
- [ ] At least 3 healthcare staff trained on the mobile app.
- [ ] Patient devices and guardian devices (NFC) available in sufficient quantity.
- [ ] Rollback procedure documented and tested (Section 8).
