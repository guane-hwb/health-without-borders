# DPG Compliance Checklist — Health Without Borders

The **Digital Public Goods (DPG) Standard** is the set of requirements a project must meet to be
recognized as a Digital Public Good by the [Digital Public Goods Alliance](https://digitalpublicgoods.net/).
It has nine indicators; indicator 9 ("Do No Harm by Design") has three parts: **9a** data privacy &
security, **9b** inappropriate & illegal content, **9c** protection from harassment.

This is a **self-assessment**, not a DPGA decision and not a legal opinion. Items marked
*legal review* must be confirmed by the project's lawyer or the privacy & security mentor.

- **Assessed:** 2026-11-30, backend `develop` at `a7d579a`.
- **Standard version:** 1.1.7 (2025-06-26), the latest entry in the
  [DPG Standard changelog](https://github.com/DPGAlliance/DPG-Standard/blob/main/CHANGELOG.md).
  `standard.md` in that repository still says 1.1.4 and its README says 1.1.6.
- **Sources:** [standard.md](https://github.com/DPGAlliance/DPG-Standard/blob/main/standard.md),
  the application questions in
  [standard-questions.md](https://github.com/DPGAlliance/DPG-Standard/blob/main/standard-questions.md),
  and the per-indicator evidence guidance in the
  [dpg-resources wiki](https://github.com/DPGAlliance/dpg-resources/wiki).
- **Scope:** HWB is one solution in two repositories. This file covers the backend; the Flutter
  client has its own checklist in
  [health-without-borders-frontend](https://github.com/guane-hwb/health-without-borders-frontend/blob/develop/docs/compliance/dpg-checklist.md).
  An application to the DPGA should cover both.
- **Status legend:** ✅ Met · 🟡 Partial · 🔴 Not met · ⚪ Evidence missing

| #  | Indicator | Status | Evidence | Gap |
|----|-----------|--------|----------|-----|
| 1  | Relevance to the SDGs | ✅ Met | Clinical records for medical brigades serving migrant children and adolescents ([PROJECT_CHARTER.md](https://github.com/guane-hwb/health-without-borders/blob/develop/PROJECT_CHARTER.md)). | The application asks how the solution relates to each selected SDG target (e.g. 3.8 universal health coverage, 3.b vaccines, 10.7 migration). Not written yet. |
| 2  | Use of approved open licenses | 🟡 Partial | Source code: MIT ([LICENSE](https://github.com/guane-hwb/health-without-borders/blob/develop/LICENSE)). Production dependencies: all OSI-approved ([THIRD_PARTY_NOTICES.md](https://github.com/guane-hwb/health-without-borders/blob/develop/THIRD_PARTY_NOTICES.md)). | The repository redistributes WHO ICD catalogs (`app/data/`). ICD-11 is CC BY-ND 3.0 IGO and no open license was found for ICD-10; neither is on the DPG list of approved licenses. Decision pending legal review. |
| 3  | Clear ownership | 🟡 Partial | **guane emerging technologies** holds the copyright ([LICENSE](https://github.com/guane-hwb/health-without-borders/blob/develop/LICENSE)) and the trademarks ([PROJECT_CHARTER.md § 5](https://github.com/guane-hwb/health-without-borders/blob/develop/PROJECT_CHARTER.md)), stated in the README. | No contributor sign-off (DCO) or CLA. Whether a funding agreement affects ownership of the code is not documented (legal review). |
| 4  | Platform independence | 🟡 Partial | [Platform independence](platform-independence.md): core dependencies and each closed component with its open alternative. Vendor-neutral interfaces for the FHIR store ([fhir/base.py](https://github.com/guane-hwb/health-without-borders/blob/develop/app/services/fhir/base.py)) and the LLM ([llm/base.py](https://github.com/guane-hwb/health-without-borders/blob/develop/app/services/llm/base.py)). Cloud Run, Cloud SQL and Secret Manager do not bind the code: it is a Docker image on plain PostgreSQL that reads its secrets from environment variables. The FHIR store has a working open alternative: `FHIR_BACKEND=fhir_rest` with any FHIR R4 server, tested in CI against HAPI FHIR ([Deployment without Google Cloud](../infrastructure/self-hosted-deploy.md)). The LLM is not tied to a model: each deployment plugs in the one it uses, open-weights included, by adding a backend that implements `MedicalCodingService`, without changing the endpoints, the RDA builder or the app ([how to add one](../architecture/ai-integration.md#adding-a-new-llm-backend)). The service runs without any model (`LLM_BACKEND=noop`). An [SBOM](sbom.md) of the production dependencies is published with the documentation. | HWB ships no backend for an open model: the ones included are Gemini (Vertex AI, the deployed default) and `noop`. Without a model, the diagnoses of new visits become R69, and the app has no ICD picker, so a reviewer may consider the closed LLM mandatory in practice. The SBOM covers the backend's Python packages, not the operating system packages of the image or the app. |
| 5  | Documentation | ✅ Met | [Documentation site](https://guane-hwb.github.io/health-without-borders/): setup, architecture, deployment, security and a user guide. [CONTRIBUTING.md](https://github.com/guane-hwb/health-without-borders/blob/develop/CONTRIBUTING.md). | No deployment guide outside GCP. The backend has no releases or changelog. |
| 6  | Mechanism for extracting non-PII data | 🟡 Partial | [Extracting non-PII data](non-pii-data-extraction.md): `GET /api/v1/stats/overview` returns aggregated JSON with no patient identifiers ([stats.py](https://github.com/guane-hwb/health-without-borders/blob/develop/app/api/v1/endpoints/stats.py)). The OpenAPI schema is public. | No small-cell suppression: with very few patients a breakdown can identify someone. No file export (CSV/NDJSON). |
| 7  | Adherence to privacy & applicable laws | ⚪ Evidence missing | Guardian consent is recorded with its policy version ([schemas/patient.py](https://github.com/guane-hwb/health-without-borders/blob/develop/app/schemas/patient.py)). The RDA is built per Res. 1888/2025. | There is no published privacy or data-processing policy. The API accepts a registration without consent. There is no retention or deletion rule for patient records. Patient data is stored and processed in Google Cloud `us-central1`, including the LLM calls. Processors, international transfers, data-subject requests and an impact assessment are not documented. Applicable laws to confirm (legal review): Ley 1581 de 2012, Decreto 1377 de 2013, Res. 1888/2025 and Res. 866/2021. |
| 8  | Adherence to standards & best practices | 🟡 Partial | FHIR R4 bundles following the RDA guide ([fhir-rda.md](../architecture/fhir-rda.md)). CI ([ci.yml](https://github.com/guane-hwb/health-without-borders/blob/develop/.github/workflows/ci.yml)) runs ruff, mypy, pip-audit, `alembic check`, a PostgreSQL integration suite, and tests with 100 % line and branch coverage. | No validation against the RDA profiles, either in CI or in the FHIR store, where profile validation is disabled ([healthcare-api.md](../infrastructure/healthcare-api.md)). |
| 9a | Data privacy & security | 🟡 Partial | NFC payloads encrypted with AES-256-GCM, with keys wrapped by a KEK ([nfc-key-management.md](../infrastructure/nfc-key-management.md)). Role-based, multi-tenant access control. Patient access log and emergency-access audit. JSON logs without health data. Healthcare API Data Access audit logs on since 2026-11-11, kept 400 days ([healthcare-api.md](../infrastructure/healthcare-api.md)). Dedicated least-privilege service accounts. Security review (2026-10-15) and backend audit (2026-11-04) done. | Before real patients: new KEK and keyring with custody and a restore test; Redis-backed rate limiter; NFC design items; alerting on errors. Clinical notes reach the LLM without de-identification. |
| 9b | Inappropriate & illegal content | ⚪ Evidence missing | Stored content is clinician-entered: clinical notes, allergies, consent signature images. The community space is GitHub Discussions. | No policy that defines inappropriate content, who reviews it, how it is reported and removed, or the expected response time. |
| 9c | Protection from harassment | 🟡 Partial | [Code of Conduct](https://github.com/guane-hwb/health-without-borders/blob/develop/CODE_OF_CONDUCT.md) with an enforcement contact (support@guane.com.co). | The moderation of Discussions is not documented. Minors are data subjects, not users; this is not stated. There is no complaint channel for patients and guardians. |

## What changed since the 2026-09-28 version

- **3:** the previous version named "Guane Enterprises" and said the README stated it. The owner is
  guane emerging technologies, as in the LICENSE.
- **4:** the previous version said there were no mandatory proprietary dependencies. The GCP FHIR
  store and Gemini were the defaults with no open alternative. The FHIR store now has one (any
  FHIR R4 server, tested against HAPI FHIR); the LLM goes through a model-neutral interface, with
  a guide for adding a backend.
- **7:** the previous version marked compliance with Colombian regulation as met. Nothing in the
  repository evidences it yet.
- **8:** the previous version marked it as met. RDA profile conformance is not validated.
- **9a:** the previous version did not mention the Data Access audit logs, the health-data-free logs
  or the work still pending before production.
- **9c:** the previous version said Discussions are moderated. No moderation process is documented.
- **2:** the WHO terms are now verified and summarized in
  [THIRD_PARTY_NOTICES.md](https://github.com/guane-hwb/health-without-borders/blob/develop/THIRD_PARTY_NOTICES.md).

## Action plan

Documentation:

- [x] [Platform-independence page](platform-independence.md): core dependencies, closed components and their open alternatives. *(4)*
- [x] Publish an [SBOM](sbom.md). *(4)*
- [x] [Guide for adding an LLM backend](../architecture/ai-integration.md#adding-a-new-llm-backend), so each deployment can plug in its model. *(4)*
- [x] [Non-PII data extraction page](non-pii-data-extraction.md). *(6)*
- [ ] Technical privacy facts: data collected, where it is stored and processed, processors. *(7, 9a)*
- [ ] Content-handling and harassment policy. *(9b, 9c)*
- [ ] SDG targets. *(1)*
- [ ] Enable GitHub private vulnerability reporting (repository setting). *(9a)*

Code:

- [x] Open FHIR backend (generic FHIR R4 REST, tested against HAPI FHIR) and a [deployment without GCP](../infrastructure/self-hosted-deploy.md). *(4)*
- [ ] RDA profile validation in CI. *(8)*
- [ ] ICD catalogs as the legal review decides. *(2)*
- [ ] Small-cell suppression in the statistics. *(6, 9a)*

Decisions (legal or product):

- [ ] WHO ICD-10/ICD-11 redistribution. *(2)*
- [ ] Privacy policy, consent for minors' health data, processors, international transfers, retention, impact assessment. *(7)*
- [ ] Contributor sign-off (DCO or CLA) and the funder's rights, if any. *(3)*
- [x] Which open alternatives to adopt: HAPI FHIR for the FHIR store; for the LLM, no backend is shipped and each deployment adds the one for its model (2026-12-01). *(4)*
- [ ] Whether the app should offer manual ICD coding, so a deployment without a model does not send R69. *(4)*
- [ ] Who moderates content and community spaces, and in what time. *(9b, 9c)*
- [ ] Who signs the evidence for indicators 7–9 on behalf of the project.
