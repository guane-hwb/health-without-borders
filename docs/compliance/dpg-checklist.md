# DPG Compliance Checklist — Health Without Borders

The **Digital Public Goods (DPG) Standard** is the set of requirements a project must meet to be
recognized as a Digital Public Good by the [Digital Public Goods Alliance](https://digitalpublicgoods.net/).
It has nine indicators; indicator 9 ("Do No Harm by Design") has three parts: **9a** data privacy &
security, **9b** inappropriate & illegal content, **9c** protection from harassment.

This is a **self-assessment**, not a DPGA decision and not a legal opinion. Items marked
*legal review* must be confirmed by the project's lawyer or the privacy & security mentor.

- **Assessed:** 2026-12-15, backend `develop` at `0cdcdaa`. First version 2026-11-30.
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
| 1  | Relevance to the SDGs | ✅ Met | Clinical records for medical brigades serving migrant children and adolescents ([PROJECT_CHARTER.md](https://github.com/guane-hwb/health-without-borders/blob/develop/PROJECT_CHARTER.md)). | None for the application: the [SDG targets](sdg-targets.md) 3.8, 10.7 and 2.2 and the answer for each were chosen on 2026-12-11. The project has not measured its impact. |
| 2  | Use of approved open licenses | ✅ Met | Source code: MIT ([LICENSE](https://github.com/guane-hwb/health-without-borders/blob/develop/LICENSE)). Production dependencies: all OSI-approved ([THIRD_PARTY_NOTICES.md](https://github.com/guane-hwb/health-without-borders/blob/develop/THIRD_PARTY_NOTICES.md)). | Note: the repository also carries the WHO ICD catalogs (`app/data/`), third-party data that the MIT License does not cover. ICD-11 is CC BY-ND 3.0 IGO and no open license was found for ICD-10; neither is on the DPG list of approved licenses, and their redistribution is pending legal review. Two ways to stop redistributing them, without changing what the service does: (a) remove them from the repository, have the production build copy them from a private Cloud Storage bucket, use small synthetic catalogs in the tests, and let other deployments download them from the WHO ICD API with their own credentials (`scripts/sync_terminology.py`); (b) the same, but the production build downloads them from the WHO ICD API on every build, with credentials in Secret Manager. |
| 3  | Clear ownership | ✅ Met | **GUANE ENTERPRISES S.A.S.** holds the copyright ([LICENSE](https://github.com/guane-hwb/health-without-borders/blob/develop/LICENSE)) and the trademarks ([PROJECT_CHARTER.md § 5](https://github.com/guane-hwb/health-without-borders/blob/develop/PROJECT_CHARTER.md)), stated in the README. Contributions are licensed under the project's MIT License (inbound = outbound), with no CLA ([PROJECT_CHARTER.md § 4](https://github.com/guane-hwb/health-without-borders/blob/develop/PROJECT_CHARTER.md), [CONTRIBUTING.md](https://github.com/guane-hwb/health-without-borders/blob/develop/CONTRIBUTING.md)), as in the app. Roles and decision-making: [GOVERNANCE.md](https://github.com/guane-hwb/health-without-borders/blob/develop/GOVERNANCE.md). | — |
| 4  | Platform independence | ✅ Met | [Platform independence](platform-independence.md): core dependencies and each closed component with its open alternative. No closed component is mandatory. The FHIR store has a working open alternative: `FHIR_BACKEND=fhir_rest` with any FHIR R4 server, tested in CI against HAPI FHIR ([Deployment without Google Cloud](../infrastructure/self-hosted-deploy.md)). The LLM is optional: with `LLM_BACKEND=noop` the service registers patients, records visits and vaccines, writes the patient and guardian devices, and builds the RDA and the statistics without any model; the notes are kept as written and new diagnoses are coded R69 ("unknown cause"). A deployment that wants automatic coding plugs in its model, open-weights included, through a vendor-neutral interface ([llm/base.py](https://github.com/guane-hwb/health-without-borders/blob/develop/app/services/llm/base.py), [how to add one](../architecture/ai-integration.md#adding-a-new-llm-backend)), without changing the endpoints, the RDA builder or the app. Cloud Run, Cloud SQL and Secret Manager do not bind the code: it is a Docker image on a Debian base (`python:3.11-slim`) and plain PostgreSQL that reads its secrets from environment variables. An [SBOM](sbom.md) of the production Python packages is published with the documentation. | Note: HWB ships no backend for an open model (the included ones are Gemini on Vertex AI, the deployed default, and `noop`), and the app has no ICD picker. Whether `noop` is enough as the open alternative is for the DPGA reviewer to decide. |
| 5  | Documentation | ✅ Met | [Documentation site](https://guane-hwb.github.io/health-without-borders/): setup, architecture, deployment on GCP and [without Google Cloud](../infrastructure/self-hosted-deploy.md), security and a user guide. [CONTRIBUTING.md](https://github.com/guane-hwb/health-without-borders/blob/develop/CONTRIBUTING.md). | The backend has no releases or changelog. |
| 6  | Mechanism for extracting non-PII data | ✅ Met | [Extracting non-PII data](non-pii-data-extraction.md): `GET /api/v1/stats/overview` returns aggregated JSON with no patient identifiers, and `/overview.csv` the same figures as CSV ([stats.py](https://github.com/guane-hwb/health-without-borders/blob/develop/app/api/v1/endpoints/stats.py)). Counts from 1 to 4 are suppressed, so a small group cannot point to a child (2026-12-11). The OpenAPI schema is public. | Suppression works per response: overlapping windows or a complement can still reveal a small count (documented). No import of non-PII data. |
| 7  | Adherence to privacy & applicable laws | 🟡 Partial | [Technical privacy facts](privacy-facts.md): data collected, where it is stored and processed, processors, retention and consent as implemented. Guardian consent is recorded with its policy version ([schemas/patient.py](https://github.com/guane-hwb/health-without-borders/blob/develop/app/schemas/patient.py)). The RDA is built per Res. 1888/2025. The team holds, outside the repository, a privacy policy v1.0 (July 2026) that consolidates the data-processing policy v1.3, which passed the project's internal legal review; a data retention policy v1.0; draft terms of use for health workers; a data responsibility framework v1.3; and a privacy impact assessment in the UNICEF Venture Fund template. On 2026-12-15 the team corrected the privacy policy, the retention policy, the terms of use and the impact assessment so that they describe what the software does: for example, that staff of any participating organization may consult a record to give continuity of care and every access is logged, that ethnicity, disability and gender identity are optional RDA fields, that clinical notes go to Gemini on Vertex AI (`us-central1`) as written, that the copy of the consent is handed over printed or through the health worker, and that revocation and deletion are done by hand by guane's technical staff. | None of the team's documents is published yet: the corrected versions wait for legal review. They still promise three things the software does not do yet, which the team decided to build: the policy as a downloadable PDF in the app, the terms of use accepted at sign-in with a record of it, and data-access logs kept at least 5 years (the FHIR store keeps them 400 days). There is no deletion API and no retention rule; deletion is a manual procedure. The app still shows its own v1.1 notice, which names no controller, and its screens say it complies with Ley 1581/2012. The API accepts a registration without consent. Applicable laws to confirm (legal review): Ley 1581 de 2012, Decreto 1377 de 2013, Res. 1888/2025 and Res. 866/2021. |
| 8  | Adherence to standards & best practices | 🟡 Partial | FHIR R4 bundles following the RDA guide ([fhir-rda.md](../architecture/fhir-rda.md)). CI ([ci.yml](https://github.com/guane-hwb/health-without-borders/blob/develop/.github/workflows/ci.yml)) runs ruff, mypy, pip-audit, `alembic check`, a PostgreSQL integration suite, and tests with 100 % line and branch coverage. Since 2026-12-04 the CI job *RDA profiles (HL7 validator)* checks synthetic bundles against the official guide `minsalud.fhir.co.rda` 1.0.3 with the HL7 validator, and fails on any new error ([FHIR RDA Architecture § 5.1](../architecture/fhir-rda.md#51-profile-validation-in-ci)). | The bundles do not conform yet: 71 known errors, listed in `scripts/rda_validation/known_errors.txt`. The two that needed product decisions are fixed (2026-12-11): every diagnosis goes as `confirmed`, as the guide fixes, and the guardian is no longer sent. The FHIR store checks base R4 only ([healthcare-api.md](../infrastructure/healthcare-api.md)). |
| 9a | Data privacy & security | 🟡 Partial | NFC payloads encrypted with AES-256-GCM, with keys wrapped by a KEK ([nfc-key-management.md](../infrastructure/nfc-key-management.md)). Role-based access control, with user accounts per organization; patient records are shared across organizations for continuity of care. Patient access log and emergency-access audit. JSON logs without health data. Healthcare API Data Access audit logs on since 2026-11-11, kept 400 days ([healthcare-api.md](../infrastructure/healthcare-api.md)). Dedicated least-privilege service accounts. Security review (2026-10-15) and backend audits (2026-11-04, 2026-11-30) done. Data handling in [Technical privacy facts](privacy-facts.md). GitHub private vulnerability reporting on in both repositories since 2026-12-11. | Before real patients: new KEK and keyring with custody and a restore test; Redis-backed rate limiter; NFC design items; alerting on errors. Clinical notes reach the LLM without de-identification. The team's impact assessment, corrected on 2026-12-15, still lists automatic alerts, which are pending. |
| 9b | Inappropriate & illegal content | 🟡 Partial | Stored content is clinician-entered: clinical notes, allergies, consent signature images. The community space is GitHub Discussions. [Content and harassment policy](content-and-harassment-policy.md) (approved 2026-12-11): content not allowed, how to report, who reviews and in what time, how content is redacted, illegal content. | Redacting content from a patient record is manual: there is no API, and it needs an operator with database and FHIR store access. Whether a clinical record may be deleted entirely, and which authority receives illegal content, are for the lawyer. The team's corrected privacy and retention policies say that guane's technical staff delete the data by hand when consent is revoked, while the content policy keeps records and redacts them in place. |
| 9c | Protection from harassment | ✅ Met | [Code of Conduct](https://github.com/guane-hwb/health-without-borders/blob/develop/CODE_OF_CONDUCT.md) with an enforcement contact (support@guane.com.co). The [policy](content-and-harassment-policy.md#harassment) states that minors are data subjects, never users, that the app has no messaging, and how misuse of access is detected and stopped. The HWB technical lead moderates Discussions. Patients and guardians complain in person to the health organization that treated them. | Offline reads of a patient's devices are not in the access log. |

## What changed since the 2026-12-14 version

- **2:** 🟡 → ✅. The code and its dependencies are under approved licenses. The WHO ICD catalogs
  stay in the repository as third-party data, with a note on their terms and the two ways to stop
  redistributing them; which one, if any, waits for the legal review.
- **3:** 🟡 → ✅. The backend now states, like the app, that contributions are licensed under the
  MIT License (inbound = outbound). The standard asks for documented ownership, not a DCO or CLA,
  so they are no longer listed as a gap.
- **4:** 🟡 → ✅. The LLM is optional: the service runs in full with `noop`, and any model,
  open-weights included, plugs in through the vendor-neutral interface. Not shipping a backend for
  an open model is now a note, not a gap.

- **7:** the team's privacy policy, retention policy, terms of use and impact assessment were
  corrected on 2026-12-15 to match the software: 23 of the 28 points where they differed were
  fixed in the text. The other 5 are software changes: the legal name in the repositories (done),
  the policy PDF in the app, accepting the terms of use in the app, data-access logs kept 5 years
  and automatic alerts. The documents are still unpublished and wait for legal review.
- **9a, 9b:** the impact assessment no longer describes controls that do not exist, except the
  automatic alerts, which are pending. The policies now describe revocation as a manual deletion,
  which still conflicts with the content policy (legal review).

## What changed since the 2026-12-10 version

- **3:** the owner's legal name is GUANE ENTERPRISES S.A.S. (confirmed by the team on 2026-12-14).
  The LICENSE, README, charter, content policy and this checklist use it. The note on the
  2026-09-28 version below, which named "guane emerging technologies", is superseded.
  [GOVERNANCE.md](https://github.com/guane-hwb/health-without-borders/blob/develop/GOVERNANCE.md)
  describes roles and decision-making.
- **7:** ⚪ → 🟡. The team's privacy documents exist: privacy policy, retention policy, draft
  terms of use, data responsibility framework and impact assessment. None is published, and the
  team is reconciling the 20 points where they and the software differ.
- **9a, 9b:** new gaps from those documents: the impact assessment describes controls that do not
  exist yet, and the policies promise deletion that the content policy rules out.

## What changed since the 2026-11-30 version

- **1:** the [SDG targets](sdg-targets.md) are chosen: 3.8, 10.7 and 2.2.
- **5:** the deployment guide without Google Cloud exists; it is no longer a gap.
- **7:** the [technical privacy facts](privacy-facts.md) are written. They found that the in-app
  privacy notice promises things the code does not do, and that the app claims compliance with
  Ley 1581/2012. The status does not change until there is a policy.
- **8:** RDA profile validation runs in CI (#115). The two RDA product decisions are taken and
  fixed (2026-12-11), so 71 known errors remain.
- **6:** 🟡 → ✅. The statistics suppress counts from 1 to 4 and can be downloaded as CSV
  (2026-12-11).
- **9a:** private vulnerability reporting is on in both repositories (2026-12-11).
- **9b:** ⚪ → 🟡. A [content and harassment policy](content-and-harassment-policy.md), approved on
  2026-12-11. Redaction is still manual and two points are for the lawyer.
- **9c:** 🟡 → ✅. The same policy names who moderates and where patients and guardians complain.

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
- [x] [Technical privacy facts](privacy-facts.md): data collected, where it is stored and processed, processors. *(7, 9a)*
- [x] [Content and harassment policy](content-and-harassment-policy.md). *(9b, 9c)*
- [x] [SDG targets](sdg-targets.md). *(1)*
- [x] Enable GitHub private vulnerability reporting, in both repositories (2026-12-11). *(9a)*
- [x] [GOVERNANCE.md](https://github.com/guane-hwb/health-without-borders/blob/develop/GOVERNANCE.md): roles and decision-making (2026-12-14). *(3)*
- [ ] Releases and a changelog for the backend (optional). *(5)*

Code:

- [x] Open FHIR backend (generic FHIR R4 REST, tested against HAPI FHIR) and a [deployment without GCP](../infrastructure/self-hosted-deploy.md). *(4)*
- [x] [RDA profile validation in CI](../architecture/fhir-rda.md#51-profile-validation-in-ci) (#115). *(8)*
- [ ] Fix the 71 known RDA validation errors, in batches. *(8)*
- [ ] ICD catalogs as the legal review decides: (a) copy them from a private bucket at build time, or (b) download them from the WHO ICD API at build time. *(2)*
- [x] Small-cell suppression in the statistics, and a CSV export (2026-12-11). *(6, 9a)*
- [ ] The software changes decided with the privacy documents: the policy as a PDF in the app and accepting the terms of use in the app (both once the texts pass legal review), data-access logs of the FHIR store kept 5 years, and automatic alerts. *(7, 9a)*

Decisions (legal or product):

- [ ] WHO ICD-10/ICD-11 redistribution. *(2)*
- [ ] Privacy policy, consent for minors' health data, processors, international transfers, retention, impact assessment. *(7)*
- [x] Decide, for each of the 28 points where the team's privacy documents and the software differed, whether to change the code or the text, and correct the texts (2026-12-15). *(7, 9a, 9b)*
- [ ] Publish the corrected privacy documents after legal review. *(7)*
- [x] Contribution licensing: inbound = outbound under the MIT License, stated in the charter and CONTRIBUTING.md (2026-12-15). *(3)*
- [x] Which open alternatives to adopt: HAPI FHIR for the FHIR store; for the LLM, no backend is shipped and each deployment adds the one for its model (2026-12-01). *(4)*
- [x] Whether the app should offer manual ICD coding: not for now; `noop` with R69 is the mode without a model (2026-12-15). *(4)*
- [x] Who moderates content and community spaces, in what time, and the complaint channel for patients and guardians: the HWB technical lead moderates the community; patients and guardians complain in person to the organization that treated them (2026-12-11). *(9b, 9c)*
- [ ] Whether a clinical record may be deleted entirely, and which authority receives illegal content (legal review). *(9b)*
- [x] The two RDA points: every diagnosis goes as `confirmed`, with the certainty in the RIPS diagnosis type and the AI provenance in the database; the guardian is not sent (2026-12-11). *(8)*
- [x] The threshold for small-cell suppression: 5; counts from 1 to 4 are not shown (2026-12-11). *(6)*
- [ ] Who signs the evidence for indicators 7–9 on behalf of the project.
