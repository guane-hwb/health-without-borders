# DPG Compliance Checklist — Health Without Borders

The **Digital Public Goods (DPG) Standard** is the set of requirements a project must meet to be
recognized as a Digital Public Good by the [Digital Public Goods Alliance](https://digitalpublicgoods.net/).
It has nine indicators; indicator 9 ("Do No Harm by Design") has three parts: **9a** data privacy &
security, **9b** inappropriate & illegal content, **9c** protection from harassment.

This is a **self-assessment**, not a DPGA decision and not a legal opinion. Items marked
*legal review* must be confirmed by the project's lawyer or the privacy & security mentor.

- **Assessed:** 2026-12-18, backend `develop` at `2574401`. First version 2026-11-30.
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
| 1  | Relevance to the SDGs | ✅ Met | <ul><li>Clinical records for medical brigades serving migrant children and adolescents ([PROJECT_CHARTER.md](https://github.com/guane-hwb/health-without-borders/blob/develop/PROJECT_CHARTER.md))</li><li>[SDG targets](sdg-targets.md) 3.8, 10.7 and 2.2, chosen on 2026-12-11</li></ul> | — |
| 2  | Use of approved open licenses | ✅ Met | <ul><li>Source code: MIT ([LICENSE](https://github.com/guane-hwb/health-without-borders/blob/develop/LICENSE))</li><li>Production dependencies: all OSI-approved ([THIRD_PARTY_NOTICES.md](https://github.com/guane-hwb/health-without-borders/blob/develop/THIRD_PARTY_NOTICES.md), [SBOM](sbom.md))</li></ul> | The WHO ICD catalogs in `app/data/` are third-party data outside the MIT License (ICD-11: CC BY-ND 3.0 IGO; ICD-10: no open license). **Options, after legal review:**<ul><li>Remove them from the repository; the production build copies them from a private bucket</li><li>Remove them; the production build downloads them from the WHO ICD API</li></ul> |
| 3  | Clear ownership | ✅ Met | <ul><li>Copyright: **GUANE ENTERPRISES S.A.S.** ([LICENSE](https://github.com/guane-hwb/health-without-borders/blob/develop/LICENSE)), stated in the README</li><li>Trademarks: [PROJECT_CHARTER.md § 5](https://github.com/guane-hwb/health-without-borders/blob/develop/PROJECT_CHARTER.md)</li><li>Contributions licensed under the MIT License, inbound = outbound ([CONTRIBUTING.md](https://github.com/guane-hwb/health-without-borders/blob/develop/CONTRIBUTING.md))</li><li>Roles and decision-making: [GOVERNANCE.md](https://github.com/guane-hwb/health-without-borders/blob/develop/GOVERNANCE.md)</li></ul> | — |
| 4  | Platform independence | ✅ Met | <ul><li>[Platform independence](platform-independence.md): each closed component and its open alternative</li><li>FHIR store: any FHIR R4 server, tested in CI against HAPI FHIR ([without Google Cloud](../infrastructure/self-hosted-deploy.md))</li><li>LLM optional: `LLM_BACKEND=noop` runs the service without a model; new diagnoses are coded R69</li><li>Any model, open-weights included, plugs in through a vendor-neutral interface ([how to add one](../architecture/ai-integration.md#adding-a-new-llm-backend))</li><li>Docker image on Debian and PostgreSQL: no lock-in to Cloud Run, Cloud SQL or Secret Manager</li><li>[SBOM](sbom.md)</li></ul> | No backend for an open model ships; automatic coding uses Gemini. **Options:**<ul><li>Keep `noop` as the open alternative (the DPGA reviewer decides)</li><li>If the reviewer asks: add a backend for OpenAI-compatible servers (Ollama, vLLM) with open-weights models</li></ul> |
| 5  | Documentation | ✅ Met | <ul><li>[Documentation site](https://guane-hwb.github.io/health-without-borders/): setup, architecture, deployment on GCP and [without Google Cloud](../infrastructure/self-hosted-deploy.md), security and a user guide</li><li>[CONTRIBUTING.md](https://github.com/guane-hwb/health-without-borders/blob/develop/CONTRIBUTING.md)</li><li>Tagged releases from v1.0.0 on, with a [changelog](https://github.com/guane-hwb/health-without-borders/blob/develop/CHANGELOG.md)</li></ul> | — |
| 6  | Mechanism for extracting non-PII data | ✅ Met | <ul><li>`GET /api/v1/stats/overview`: aggregated JSON with no patient identifiers; `/overview.csv`: the same as CSV ([stats.py](https://github.com/guane-hwb/health-without-borders/blob/develop/app/api/v1/endpoints/stats.py))</li><li>Counts from 1 to 4 are suppressed (2026-12-11)</li><li>Public OpenAPI schema; [Extracting non-PII data](non-pii-data-extraction.md)</li></ul> | Overlapping date ranges can still reveal a small count. **Plan:** none; the risk is documented and only administrators see the statistics. |
| 7  | Adherence to privacy & applicable laws | ✅ Met | <ul><li>[Privacy Policy](../legal/privacy-policy.md) v1.0, in English and [Spanish](../legal/privacy-policy-es.md), in force since 2026-12-17: controller and processors, purposes, data subjects' rights and how to exercise them, retention, and the applicable laws (§10)</li><li>[Technical privacy facts](privacy-facts.md): data collected, storage, processors, retention and consent as implemented</li><li>Guardian consent recorded with its policy version ([schemas/patient.py](https://github.com/guane-hwb/health-without-borders/blob/develop/app/schemas/patient.py))</li><li>RDA built per Res. 1888/2025</li><li>[Manual procedure to delete a patient](patient-deletion.md) (2026-12-17)</li><li>Team documents, outside the repository: retention policy v1.0, draft terms of use, data responsibility framework v1.3 and privacy impact assessment</li></ul> | The policy announces two things still to come, and the app still shows its own v1.1 notice. **Plan:**<ul><li>App: show this policy in full instead of the v1.1 notice, and record consent with version 1.0 (app checklist)</li><li>Automatic incident alerts</li></ul> |
| 8  | Adherence to standards & best practices | ✅ Met | <ul><li>FHIR R4 bundles following the Colombian RDA guide ([fhir-rda.md](../architecture/fhir-rda.md))</li><li>CI on every PR: ruff, mypy, pip-audit, `alembic check`, PostgreSQL integration tests, 100 % line and branch coverage ([ci.yml](https://github.com/guane-hwb/health-without-borders/blob/develop/.github/workflows/ci.yml))</li><li>RDA profiles checked in CI with the official HL7 validator, guide `minsalud.fhir.co.rda` 1.0.3 ([§ 5.1](../architecture/fhir-rda.md#51-profile-validation-in-ci))</li></ul> | — |
| 9a | Data privacy & security | ✅ Met | <ul><li>NFC payloads encrypted with AES-256-GCM, keys wrapped by a KEK ([nfc-key-management.md](../infrastructure/nfc-key-management.md))</li><li>Role-based access with user accounts per organization; every patient access logged, emergency access audited</li><li>JSON logs without health data; Healthcare API Data Access logs kept 400 days ([healthcare-api.md](../infrastructure/healthcare-api.md))</li><li>Least-privilege service accounts</li><li>Security review (2026-10-15) and backend audits (2026-11-04, 2026-11-30)</li><li>GitHub private vulnerability reporting (2026-12-11)</li><li>[Manual procedure to delete a patient](patient-deletion.md) (2026-12-17)</li></ul> | Pre-production tasks for the pilot deployment, and clinical notes reach the LLM as written. **Plan, before real patients:**<ul><li>New KEK and keyring, with custody and a restore test</li><li>Redis-backed rate limiter</li><li>Open NFC design items</li><li>Automatic error alerts</li><li>Lawyer: is disclosing the notes sent to the LLM enough (*legal review*)</li></ul> |
| 9b | Inappropriate & illegal content | ✅ Met | <ul><li>Content is entered by health workers: clinical notes, allergies, consent signatures</li><li>[Content and harassment policy](content-and-harassment-policy.md) (2026-12-11): content not allowed, how to report, who reviews and in what time, how content is redacted</li><li>Community space: GitHub Discussions</li><li>[Manual procedure to delete a patient](patient-deletion.md) (2026-12-17)</li></ul> | — |
| 9c | Protection from harassment | ✅ Met | <ul><li>[Code of Conduct](https://github.com/guane-hwb/health-without-borders/blob/develop/CODE_OF_CONDUCT.md), enforcement contact support@guane.com.co</li><li>[Policy](content-and-harassment-policy.md#harassment): minors are data subjects, never users; the app has no messaging; misuse of access is detected and stopped</li><li>The HWB technical lead moderates Discussions; patients and guardians complain in person to the organization that treated them</li></ul> | Offline device reads are not in the access log. **Plan:** log them in the app and sync them, like emergency access. |

## What changed since the 2026-12-17 version

- **9a:** 🟡 → ✅. The standard asks a solution that handles personal data to show how it keeps
  that data private, secure and intact, and how it prevents harm from collecting, storing and
  sharing it. The evidence shows it: encryption, role-based access, an audit of every access, logs
  without health data, security reviews, vulnerability reporting, the manual deletion procedure
  and the published Privacy Policy. What is left is hardening the pilot deployment before real
  patients; it stays listed as the plan, with the question for the lawyer about the notes sent to
  the LLM.

## What changed since the 2026-12-15 version

- **9b:** 🟡 → ✅. Removing content is manual by design, and both ways are now written down:
  inappropriate content is redacted in its field, and a whole patient is deleted at the
  organization's request following [Deleting a Patient](patient-deletion.md). UNICEF's technical
  mentor confirmed that a manual procedure is enough. The two no longer conflict: redaction
  keeps the record, deletion removes it. Illegal content goes to guane's lawyer, who decides
  case by case which authority receives it.
- **7:** 🟡 → ✅. The [Privacy Policy](../legal/privacy-policy.md) v1.0 is public, in English and
  Spanish, in force since 2026-12-17. It names the controller and the processors, the purposes,
  the rights of data subjects and how to exercise them, retention, and the laws that apply (§10).
  It announces as coming the full policy in the apps, at the authorization, and the automatic
  incident alerts. There is no PDF in the apps: the DPG Standard does not ask for one, and §9 no
  longer promises it.
- **9a:** the manual deletion procedure is listed as evidence; its status does not change.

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
- **8:** 🟡 → ✅. The bundles follow the RDA guide, CI checks them against its profiles with the
  official HL7 validator, and the code passes lint, type checks, audits and full test coverage.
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
  fixed (2026-12-11).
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
- [x] Releases and a changelog for the backend, from v1.0.0 on. *(5)*

Code:

- [x] Open FHIR backend (generic FHIR R4 REST, tested against HAPI FHIR) and a [deployment without GCP](../infrastructure/self-hosted-deploy.md). *(4)*
- [x] [RDA profile validation in CI](../architecture/fhir-rda.md#51-profile-validation-in-ci) (#115). *(8)*
- [ ] ICD catalogs as the legal review decides: (a) copy them from a private bucket at build time, or (b) download them from the WHO ICD API at build time. *(2)*
- [x] Small-cell suppression in the statistics, and a CSV export (2026-12-11). *(6, 9a)*
- [ ] The software changes decided with the privacy documents: the full policy in the app at the authorization, and accepting the terms of use in the app, data-access logs of the FHIR store kept 5 years, and automatic alerts. *(7, 9a)*

Decisions (legal or product):

- [ ] WHO ICD-10/ICD-11 redistribution. *(2)*
- [x] Privacy policy: published as v1.0 on 2026-12-17 ([Privacy Policy](../legal/privacy-policy.md)). *(7)*
- [x] Decide, for each of the 28 points where the team's privacy documents and the software differed, whether to change the code or the text, and correct the texts (2026-12-15). *(7, 9a, 9b)*
- [ ] Publish the retention policy and the terms of use; the privacy policy was published on 2026-12-17. *(7)*
- [x] Contribution licensing: inbound = outbound under the MIT License, stated in the charter and CONTRIBUTING.md (2026-12-15). *(3)*
- [x] Which open alternatives to adopt: HAPI FHIR for the FHIR store; for the LLM, no backend is shipped and each deployment adds the one for its model (2026-12-01). *(4)*
- [x] Whether the app should offer manual ICD coding: not for now; `noop` with R69 is the mode without a model (2026-12-15). *(4)*
- [x] Who moderates content and community spaces, in what time, and the complaint channel for patients and guardians: the HWB technical lead moderates the community; patients and guardians complain in person to the organization that treated them (2026-12-11). *(9b, 9c)*
- [x] How a whole record is deleted: by hand, at the organization's request, following [Deleting a Patient](patient-deletion.md); the access log is kept in the deletion record. Illegal content: guane's lawyer decides case by case which authority receives it (2026-12-17). *(9b)*
- [x] The two RDA points: every diagnosis goes as `confirmed`, with the certainty in the RIPS diagnosis type and the AI provenance in the database; the guardian is not sent (2026-12-11). *(8)*
- [x] The threshold for small-cell suppression: 5; counts from 1 to 4 are not shown (2026-12-11). *(6)*
- [ ] Who signs the evidence for indicators 7–9 on behalf of the project.
