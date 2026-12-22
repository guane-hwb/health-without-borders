# Changelog

All notable changes to the Health Without Borders backend are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the versions follow
[Semantic Versioning](https://semver.org/). The app has its own
[releases](https://github.com/guane-hwb/health-without-borders-frontend/releases).

How a version is published: [QA & PR Workflow § Releases](docs/development/qa-plan.md#step-5-releases).

## [Unreleased]

### Added

- [Privacy Policy](docs/legal/privacy-policy.md) v1.0, in English and Spanish, published with the
  documentation and in force since 2026-12-17.
- [Deleting a Patient](docs/compliance/patient-deletion.md): how an operator deletes a patient by
  hand from the database and the FHIR store, and what is left. There is still no API for it.
- **Correcting an identity:** `POST /patients/identity-correction` corrects the names, date of birth,
  sex or document of a stored patient, which a sync never changes. Only the `org_admin` of the
  organization that registered the patient, with a mandatory reason; who, when, why and the values
  before and after are kept. Adds migration `0016`. See
  [Correcting a Patient's Identity](docs/compliance/identity-correction.md).

### Fixed

- **Latest RDA-Paciente:** an allergy, condition or medication added and then removed (or the other
  way round) left the FHIR store with the wrong document as the latest one. Each change is now a new
  document. A change to data the RDA does not carry (weight, height, blood type, guardians, street…)
  no longer sends a copy. Adds migration `0015`; each patient gets one more RDA-Paciente in its next
  sync.
- **Discharge in the RDA:** «alta médica» was sent with the code the guide gives to «referido a otra
  institución», and «remitido» with that of «derivado a otro servicio». Each option is now sent as
  what it means. RDA bundles already stored keep the wrong code.
- The RDA follows the guide 1.0.3 in the identifier of the bundle, the names of the demographic
  codes, the reason of the empty sections, and the active mark of the professional, the institution
  and its site. The patient is no longer named as custodian of a visit without an institution, and
  nobody is named as having attested the RDA-Paciente.

### Changed

- [Technical Privacy Facts](docs/compliance/privacy-facts.md): consent as the app v1.5.0 records it,
  with the Privacy Policy v1.0 shown in full and the version `privacy-policy-v1.0`; consents given
  before keep `v1.1`.
- Privacy Policy §9: the apps will show the policy in full when the authorization is given, instead of
  offering it as a downloadable PDF.
- The RDA no longer carries the street, department and postal code of the patient, or the reaction
  and notes of an allergy, which the guide does not allow. They stay in the database, the app and the
  devices.
- CI checks the RDA with bundles shaped as the app sends them, and separates HWB's own errors from
  the guide's and from those that only follow from another.

## [1.0.0] - 2026-12-16

First tagged release. It brings to `main` the work merged into `develop` since 2026-09-21
(#45 to #126). The app v1.4.0 relies on it.

**Before using it with real patients,** complete the pending tasks listed in the
[Technical Privacy Facts](docs/compliance/privacy-facts.md) and the
[DPG self-assessment](docs/compliance/dpg-checklist.md), and the
[Pilot Readiness Checklist](docs/deployment/pilot-readiness.md).

### Upgrade notes

- Database changes now ship as Alembic migrations (`0001` to `0014`), applied when the service
  starts (#55).
- `GET /api/v1/patients/scan/{device_uid}` is gone. Use `POST /api/v1/patients/scan`, which keeps the
  device UID out of the URL and the request logs (#86).
- `NFC_MASTER_KEY` is imported only on a first start with `NFC_BOOTSTRAP_IMPORT=true` (#75).
- The NFC keyring is no longer sent to `org_admin` users (#77), to accounts on a temporary password
  (#87) or to browsers (#88).
- An account on a temporary password reaches only its own profile, the password change, refresh and
  logout; every other route answers `403` with the code `password_change_required` (#92).
- In the statistics, counts from 1 to 4 come back as `null` (#122).
- In the RDA, every visit diagnosis is sent as `confirmed` and the guardians are no longer sent
  (#121).

### Added

- Record versions on `/sync`, which detect old offline copies (#58), and the stored record in the
  response when there are conflicts (#71).
- Password change by the user and reset by an administrator (#66), and session revocation per user
  (#57).
- Access log for every scan, search and sync of a patient (#56), including device changes (#81).
- List of retired devices, as hashes, for the app to check offline (#73).
- FHIR delivery to any FHIR R4 server (`FHIR_BACKEND=fhir_rest`), tested against HAPI FHIR (#112).
- Origin of each diagnosis: clinician, AI suggestion or fallback (#49).
- Identity document of the professional (#103), certified blood type (#104), guardian relationship
  "Otro" with its text (#105) and mid-upper arm circumference (#107).
- CSV export of the statistics (#122).
- Size metrics of NFC writes (#106) and the app build in the sign-in logs (#85).

### Changed

- Statistics credit the organization that performed each act (#60).
- Clinical coding calls the LLM only for new data (#49), with a limit per sync, and uses
  `gemini-3.8-flash` in `us-central1` (#99).
- The database connection pool and the number of Cloud Run instances are bounded (#96).

### Fixed

- `/sync` no longer duplicates visits without an id (#50), drops newer data because of an old copy
  (#93, #114) or ignores edits without saying so (#64).
- FHIR: bundles are built from the stored record (#52), ids are always valid and each bundle is
  delivered once (#97), and diagnosis roles follow the RDA guide 1.0.3 (#115).
- Retrying a refresh after a lost response no longer signs the user out everywhere (#65, #117).
- The version of the privacy policy a guardian accepted is kept (#70).

### Security

- Production dependencies upgraded, with no known vulnerabilities on the release date; CI audits them
  on every pull request (#53, #102).
- Health data stays out of error logs (#46, #82, #95).
- Deactivating an organization blocks its users (#48).
- Limit on failed sign-ins per account, shared by all instances (#67, #76).
- Security headers on every response (#62, #118).
- A revoked NFC key is never served as a fallback (#51), and the keyring is sent only when it changed
  (#89).
- The service and its deploys run as dedicated service accounts (#91), in an image whose code is
  read-only and whose base is pinned by digest (#100).
- The documentation no longer calls the guardian device check a hardware second factor: the server
  checks the UID of the device, which can be copied (#84).

### Quality

- 100 % line and branch coverage (#109), integration tests on PostgreSQL (#59), type checks over all
  of `app/` (#101).
- The RDA bundles are checked in CI against the profiles of the guide 1.0.3 with the official HL7
  validator (#115). 71 known errors remain, listed in
  [`known_errors.txt`](scripts/rda_validation/known_errors.txt); CI fails on any new one.

### Documentation

- Self-assessment against the DPG Standard 1.1.7, with its supporting pages, the
  [SBOM](docs/compliance/sbom.md) and [GOVERNANCE.md](GOVERNANCE.md) (#110, #111, #113, #120, #123,
  #126).
- [Deployment without Google Cloud](docs/infrastructure/self-hosted-deploy.md) (#112).

[1.0.0]: https://github.com/guane-hwb/health-without-borders/releases/tag/v1.0.0
