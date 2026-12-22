# FHIR RDA Architecture — Resolution 1888/2025

This document describes the FHIR R4 interoperability layer that generates **Resumen Digital de Atención en Salud (RDA)** bundles following Colombia's Resolution 1888 of 2025, which mandates the Interoperabilidad de la Historia Clínica Electrónica (IHCE). The bundles do not meet every rule of the guide's profiles yet: § 5.1 lists the known errors.

Implementation Guide: [vulcano.ihcecol.gov.co/guia](https://vulcano.ihcecol.gov.co/guia/)

---

## 1. Bundle Types

The system generates two types of FHIR R4 Bundles, both of type `document`:

**RDA-Paciente** — Patient self-reported health background. Contains allergies, family history, chronic conditions, and medication statements declared by the patient or their guardian. Generated once and refreshed when background data changes.

**RDA-Consulta** — Ambulatory encounter clinical data. Contains the encounter metadata, diagnoses (ICD-10/11), allergies identified during the visit, risk factors, prescribed medications, occupation, incapacity, and discharge disposition. One bundle per medical visit.

---

## 2. Delta Sync Logic

The system tracks which bundles have already been sent to the FHIR Store using four database columns on the `patients` table:

- `synced_encounter_ids` (JSON list): `encounterIdentifier` UUIDs of visits already transmitted.
- `rda_paciente_sent` (Boolean): Whether the RDA-Paciente bundle has been sent at least once.
- `background_data_hash` (SHA-256): Hash of the background the RDA-Paciente carries (demographics, allergies, chronic conditions, family history, medications). What the document does not carry is left out, so changing only that sends nothing: weight, height, arm circumference, blood type, ethnic community, street, department and postal code, the guardians, the reaction and notes of an allergy, and the personal and family history notes.
- `rda_paciente_seq` (Integer): How many RDA-Paciente bundles the FHIR Store has accepted.

On each `/sync` call:

1. **RDA-Paciente** is regenerated only if it has never been sent, or if the `background_data_hash` changed since the last sync (indicating updated demographics, allergies, or chronic conditions).
2. **RDA-Consulta** bundles are generated only for visits whose `encounterIdentifier` UUID is **not** in the `synced_encounter_ids` list. This encounter-based delta is robust against record merges from multiple devices — unlike index-based slicing, the order of entries in `medicalHistory` does not matter.
3. Tracking columns are updated **only after successful GCP upload** — if GCP fails, the next sync retries automatically.

### 2.1. Each Bundle Reaches the FHIR Store Once

A bundle can be sent twice: the app retries a `/sync` that was slow, or the FHIR Store stores a bundle but its answer does not arrive within the read timeout, and the next `/sync` sends it again. Three things keep that from creating a second document (backend audit 2026-11-04, `be-nov26-reintento-duplica-rda-en-fhir`):

- **Deterministic bundle ids.** `Bundle.id` and `Bundle.identifier.value` are a UUID v5, the same every time the same document is built:
  - RDA-Consulta: from the visit's `encounterIdentifier`;
  - RDA-Paciente: from `patientId`, `background_data_hash` and `rda_paciente_seq`, so a changed background is a new document even when it returns to an earlier state. Without the count, removing an allergy added by mistake gave the id of the first document: the FHIR Store kept that one and its latest RDA-Paciente still had the allergy (backend audit 2026-12-22, `be-22dic26-rda-no-refleja-una-alergia-revertida`). A re-send before the Store accepts it keeps the count, so it is still recognised. When an RDA-Paciente is sent and not accepted, the hash is cleared: the Store may hold it all the same, so the next `/sync` sends the background again.
- **Conditional create.** The GCP backend sends each bundle with `If-None-Exist: identifier=<value>`. The value is a UUID, so the system is left out: bundles stored before 2026-12-16 carry another one. When the FHIR Store already holds it, it answers `200` without creating anything, and that counts as delivered. A `412` (more than one match, left by sends before this existed) also counts as delivered.
- **One sender per patient.** Before sending, `/sync` claims the delivery in `patients.fhir_delivery_claimed_until`, under the row lock, and decides the bundles from the tracking columns read under that lock. A second `/sync` for the same patient that arrives meanwhile does not send; it answers `fhir_status: "in_progress"`, the app keeps the row pending, and its next attempt finds the bundles recorded. The claim is given back with the delivery record and expires after `FHIR_DELIVERY_CLAIM_SECONDS` (360 s, longer than any request can live), so a request that dies while sending does not hold it.

Bundles sent before this change have random identifiers, so the first re-send of one of those is not recognised.

The hash changed on 2026-12-22, so each patient registered before gets one more RDA-Paciente in its next `/sync`.

### 2.2. Resource Ids

FHIR R4 only allows `[A-Za-z0-9\-\.]{1,64}` in an id, and the FHIR Store rejects the whole bundle when one resource breaks it. Documents and codes are typed by people (`1023 456 789`, `SINT/1122`), so no resource id is built from them any more (`be-nov26-id-patient-fhir-invalido-bloquea-envio`). `Patient`, `Practitioner`, both `Organization`s (IPS by REPS code, EAPB by payer code) and `Location` get a UUID v5 of their type and value; the readable value stays in their `identifier`. The same person or place has the same id in every bundle. A bundle whose ids still fail the pattern is logged with the resource types only.

---

## 3. FHIR Resource Mapping

### RDA-Paciente Bundle

| FHIR Resource | Source | Profile |
|---|---|---|
| Patient | `patientInfo` + `identification` | PatientRDA |
| AllergyIntolerance | `allergies[]` | AllergyIntoleranceStatementRDA |
| FamilyMemberHistory | `backgroundHistory.familyHistory[]` | FamilyMemberHistoryRDA |
| Condition | `backgroundHistory.chronicConditions[]` | ConditionStatementRDA |
| MedicationStatement | `backgroundHistory.medications[]` | MedicationStatementRDA |
| Composition | Wraps all 4 sections | CompositionPatientStatementRDA |

### RDA-Consulta Bundle

| FHIR Resource | Source | Profile |
|---|---|---|
| Patient | Same as RDA-Paciente | PatientRDA |
| Encounter | `medicalHistory[n]` metadata | EncounterAmbulatoryRDA |
| Condition | `medicalHistory[n].diagnosis[]` | ConditionRDA |
| AllergyIntolerance | `allergies[]` (encounter-linked) | AllergyIntoleranceRDA |
| Organization (IPS) | `medicalHistory[n].provider` | OrganizationIPS |
| Organization (EAPB) | `medicalHistory[n].payer` | OrganizationEAPB |
| Practitioner | `medicalHistory[n].practitioner` | PractitionerRDA |
| RiskAssessment | `medicalHistory[n].riskFactors[]` | RiskFactorRDA |
| MedicationRequest | `medicalHistory[n].prescriptions[]` | MedicationRequestRDA |
| Observation (Occupation) | `medicalHistory[n].occupation` | PatientOccupationAtEncounterRDA |
| Coverage (Incapacity) | `medicalHistory[n].incapacity` | AttendanceAllowanceRDA |
| ServiceRequest | emptyReason (not captured by HWB) | ServiceRequestRDA |
| DocumentReference | emptyReason (not captured by HWB) | DocumentReferenceEPIRDA |
| Composition | Wraps all 9 sections | CompositionAmbulatoryRDA |

---

## 4. Terminology Systems

| System | URI | Usage |
|---|---|---|
| ICD-10 (WHO) | `http://hl7.org/fhir/sid/icd-10` | Diagnosis coding (no-dot format: `A099` not `A09.9`) |
| ICD-11 (WHO) | `http://hl7.org/fhir/sid/icd-11` | Diagnosis coding (optional). The system and code format the RDA requires are still to be confirmed against the IG |
| SISPRO | `https://www.sispro.gov.co/terminologias/...` | Modality, service group, environment, diagnosis type, allergy category, risk factors |
| DIVIPOLA | DANE codes | Municipality identification |
| LOINC | `http://loinc.org` | Composition section codes |
| SNOMED CT | `http://snomed.info/sct` | Occupation (184104002), incapacity component codes |

### Terminology Catalog Files

ICD-10 and ICD-11 codes are validated against the complete WHO catalogs, downloaded from the WHO ICD API and stored as compact `{code: display}` JSON files. The display a coding carries in the RDA is the catalog's name for the code.

| File | Source | Entries |
|---|---|---|
| `app/data/icd10_codes.json` | WHO ICD-10, 2019 edition. Names in English, or in Spanish where the Vulcano `CodeSystem-ICD10CO` fragment gives one | 12,597 |
| `app/data/icd11_codes.json` | WHO ICD-11 MMS, release 2024-01, in Spanish | 34,691 |

Both files include chapters and blocks, which are never accepted as a diagnosis code. The terms for redistributing them are pending legal review (see `THIRD_PARTY_NOTICES.md`).

To update: `python scripts/sync_terminology.py`, which needs WHO ICD API credentials (see [AI & NLP Integration](../architecture/ai-integration.md#5-terminology-validation)).

---

## 5. Key FHIRPath Constraints

The Google Cloud Healthcare API FHIR Store validates these constraints before accepting bundles:

1. **Bundle identifier**: Document bundles must have `identifier.system` and `identifier.value`.
2. **Composition sections**: Each section must have `text`, `entry` (non-empty), or nested `section`. Empty sections use `emptyReason` + a minimal `text` div.
3. **Referential integrity**: All `reference` fields must resolve to an entry within the bundle.

### 5.1. Profile Validation in CI

The FHIR Store checks base R4 only (§ 7), so a bundle it accepts is not necessarily what the RDA profiles ask for. The CI job **RDA profiles (HL7 validator)** closes that gap: it builds synthetic bundles from the app-shaped contract fixtures (`scripts/rda_validation/build_sample_bundles.py`), downloads the guide's conformance resources from Vulcano (`scripts/rda_validation/fetch_guide.sh`, guide `minsalud.fhir.co.rda` 1.0.3), and runs the official HL7 validator (`validator_cli.jar`, pinned version and SHA-256) against them. The bundles and the validator's report are kept as a build artifact for 7 days.

**Known errors.** They are listed, normalised, in `scripts/rda_validation/known_errors.txt`. The job fails on any error that is not in that list, so the bundles cannot get worse; a listed error that no longer occurs is reported so its line is removed. The number of lines says little by itself, so the list and the job's summary split them in three groups (2026-12-16, over an RDA-Paciente and two RDA-Consulta shaped as the app sends them):

| Group | Lines | What it is |
|---|---|---|
| HWB's own | 29 | What is left to do. They come from the eight missing data below |
| The guide's | 11 | The guide 1.0.3 requires something and refuses it elsewhere: no bundle can avoid them |
| Consequences | 57 | A resource with an error matches no profile, so every reference to it and its slice of the bundle fail too |

**What is missing.** HWB does not have these data, and none of them can be filled in without asking someone:

| The guide requires | Today | Where it would come from |
|---|---|---|
| The visit's epicrisis as a PDF (`DocumentReferenceEPIRDA`, one per visit) | Not generated | The backend, from the stored visit |
| CUPS code of the visit (`Encounter.serviceType`) | The API accepts it; the app does not ask | The consultation form |
| External cause (`Encounter.reasonCode`) | The API accepts it; the app does not ask | The consultation form |
| Profession and ReTHUS number (`Practitioner.qualification`) | Not stored | The user's account |
| First surname of the professional, on its own | The app sends the full name as one text | The user's account |
| Class and address of the institution (`Organization.type`, `address`) | The app sends its name and REPS code, typed by hand (`0` when empty) | The organization's record |
| An institution in every visit (`Composition.custodian`) | Optional in the app | The organization's record |
| Prescriptions as data: DCI code, purpose, frequency, route and dose | Free text | The consultation form |

**Defects of the guide 1.0.3.** To be reported to the Ministry:

- `ExtensionBiologicalGender` is required in `Patient.gender`, and its declared context only allows it in `Patient`. The same happens with `ExtensionDiagnosisType`: required in `Encounter.diagnosis`, allowed only in `Procedure`.
- The one-year rule of the visit's period uses `toDate()` on a value the validator cannot apply it to ("not a known function name").
- `Encounter.participant` is sliced, closed, by a `type` that has no fixed value.
- With those three corrected in a local copy of the guide, two more appear in `BundleAmbulatoryRDA`, whose slices overlap: `ProcedureResources` declares no profile, so it matches every entry, and `PayorResources` accepts the same `PatientRDA` as `PatientResource`.

In that corrected copy the patient, the background conditions, the family history, the medications, the diagnoses and the RDA-Paciente's allergies have no errors.

**What the RDA says and what it leaves out.** Where the guide allows no place for a datum, it stays in the database, the app and the devices. Bundles stored before each change keep what they had.

- **Diagnoses** (2026-12-11): every visit diagnosis is sent as `confirmed`, as `ConditionRDA` fixes, whether a clinician or the AI coded it. The certainty the professional chose travels as the RIPS diagnosis type on `Encounter.diagnosis` (01 impresión diagnóstica, 02 confirmado nuevo, 03 confirmado repetido). Whether the code came from the AI is kept in the database (`source`, `model`, `generatedAt`) and is not in the RDA. A medical lead should validate this reading of the guide.
- **Guardians** (2026-12-11): not sent. `PatientRDA` allows no `Patient.contact`, and the guide has no profile for a related person. They were part of `background_data_hash` until 2026-12-22, when it changed for other reasons.
- **Address** (2026-12-16): municipality, country and zone. `PatientRDA` allows no street, department or postal code.
- **Allergies** (2026-12-16): category and allergen. Both allergy profiles allow no reaction and no note, and define the text as the allergen's name. A medical lead should confirm that the RDA may go without the reaction.
- **Discharge** (2026-12-16): HWB numbers its options differently from `CondicionyDestinoUsuarioEgreso`, and the number used to be sent as it was, so «alta médica» (04) reached the RDA as «referido a otra institución». Now each option is sent as what it means: alta voluntaria and alta médica as 01 (home), fallecido as 02, remitido as 04 (referred to another institution). A medical lead should confirm the equivalences.
- **ICD-11**: only when the catalog has a name for the code, which the guide requires.

How the check works:

- The guide is published under CC BY-NC-SA 4.0, which the DPG Standard does not accept as an open license, so it is downloaded on every run and never committed.
- Vulcano has no `package.tgz`: the script reads the list of resources from its artifacts page and fetches each one. It fails if the online version is not the one HWB targets, so a new guide is a deliberate change.
- There is no terminology server (`-tx n/a`): codes from the guide's own code systems are checked against the downloaded ones; LOINC, SNOMED CT and ICD are not.

**Encounter diagnoses.** `EncounterAmbulatoryRDA` slices `Encounter.diagnosis` by `rank`, closed: `MainDiagnosis` (rank 1, role `8319008` «diagnóstico primario», with the RIPS type of the principal diagnosis) and `Comorbidity-1` to `Comorbidity-3` (ranks 2–4, role `398192003` «comorbilidades»). At most four fit. A visit with more still gets a `Condition` for each in the composition; the Encounter lists the first four and the log says so.

---

## 6. AI-Powered Medical Coding

Three LLM tasks run during `/sync` before FHIR bundle generation:

**Diagnosis extraction** (`extract_diagnoses`): Analyzes free-text `clinicalEvaluation` fields to produce ICD-10/11 codes. The `diagnosisType` is set by the physician at the encounter level, not by the LLM.

**Family history coding** (`code_family_history_item`): Maps `conditionDescription` free text (e.g., "Diabetes") to ICD-10/11 codes. Only runs for items that don't already have codes.

**Chronic condition coding** (`code_chronic_condition`): Maps `chronicDescription` free text (e.g., "Hipertensión") to ICD-10/11 codes. Only runs for items that don't already have codes.

All three tasks use Gemini via Vertex AI with `temperature=0.0` for deterministic output and structured JSON response schemas. Every code returned by the LLM is validated against the WHO ICD-10/11 catalogs before being accepted into the bundle. Invalid codes are replaced with `R69` (honest fallback). See [AI & NLP Integration](../architecture/ai-integration.md) for full details.

---

## 7. FHIR Store Configuration (GCP)

Current setup in `hwb-fhir-store`:

| Setting | Value | Rationale |
|---|---|---|
| Version | R4 | Required by IHCE Implementation Guide |
| Referential integrity | Enabled | Prevents inconsistent references |
| Resource versioning | Enabled | Maintains audit trail per Res. 1888 Art. 6 |
| Strict search | Disabled | Lenient mode for development |
| Complex reference analysis | Enabled | Needed for extensions with references |
| Profile validation | Disabled | Done in CI instead, against the guide 1.0.3 (§ 5.1) |

---

## 8. Vendor-Neutral Abstraction Layer

As a Digital Public Good, the project cannot depend exclusively on one cloud vendor. The FHIR Store is accessed through a Protocol-based abstraction layer that allows swapping the backend without touching the endpoint code.

### Architecture

```
app/services/fhir/
├── base.py       # FHIRStoreBackend Protocol — the contract
├── gcp.py        # Google Cloud Healthcare API implementation
├── rest.py       # Any FHIR R4 server over its REST API (e.g. HAPI FHIR)
├── noop.py       # No-op implementation (for local dev without a FHIR store)
├── factory.py    # Reads FHIR_BACKEND config, returns right instance
└── __init__.py   # Re-exports fhir_backend singleton + Protocol
```

The endpoint (`patients.py`) imports `fhir_backend` from `app.services.fhir`. It never imports a concrete backend directly. The factory reads the `FHIR_BACKEND` environment variable to decide which implementation to instantiate at startup.

### Configuration

Set `FHIR_BACKEND` in your `.env` file:

| Value | Effect |
|---|---|
| `gcp` (default) | Uses Google Cloud Healthcare API FHIR Store |
| `fhir_rest` | Sends the bundles to any FHIR R4 server at `FHIR_SERVER_URL` (optional bearer token in `FHIR_SERVER_TOKEN`), with the same conditional create on the bundle identifier. Tested in CI against HAPI FHIR; see [Deployment without Google Cloud](../infrastructure/self-hosted-deploy.md) |
| `noop` | Discards bundles silently (useful for local dev and tests) |

### Adding a New Backend

Any server that implements the FHIR R4 REST API already works with `fhir_rest`. To support a store that needs its own authentication or URL scheme (as the Google Cloud Healthcare API does):

1. Create a new module in `app/services/fhir/` implementing the `FHIRStoreBackend` Protocol (just one method: `send_bundle(bundle: dict) -> FHIRBundleSendResult`).
2. Register it in `factory.py` with a new branch in `get_fhir_backend()`.
3. Set `FHIR_BACKEND="your_backend_name"` in the environment.

No other file in the codebase needs to change.
