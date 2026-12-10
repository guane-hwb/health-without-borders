# SDG Targets (DPG indicator 1)

**Status: draft.** This is a proposal for the team, which chooses the targets that go in the DPGA
application. Nothing has been sent to the DPGA.

**HWB relates most directly to SDG targets 3.8 (universal health coverage) and 10.7 (safe
migration), with 2.2 (child malnutrition) and 3.2 (child mortality) as supporting targets.** The
DPGA application asks which Sustainable Development Goals the project relates to and how, for each
one. This page proposes the targets and the text, using only what the product does today.

The target wording is abridged; the full text is on the
[UN SDG site](https://sdgs.un.org/goals).

## Proposed targets

| Target | What it asks | How HWB relates to it | Evidence in the product |
|---|---|---|---|
| **3.8** Universal health coverage | Access to quality essential health-care services and to vaccines for all | Migrant children and adolescents lose their medical history when they move. HWB keeps it on a device the patient carries and on a server, so the next brigade sees earlier consultations, diagnoses, allergies and vaccines, even without connectivity | Offline-first app; patient and guardian devices; FHIR R4 record ([FHIR RDA Architecture](../architecture/fhir-rda.md)) |
| **10.7** Safe, orderly and regular migration | Planned and well-managed migration policies | HWB gives health services for migrant populations a standard record that follows the person between care points, in the format Colombia requires (RDA, Res. 1888/2025) | RDA-Paciente and RDA-Consulta bundles, checked against the official guide in CI |
| **2.2** End malnutrition | Targets on stunting and wasting in children under 5 | The app records mid-upper arm circumference for children of 6 to 59 months and shows the risk colour, along with weight and height | `patientInfo.muac` ([Database Schema](../infrastructure/database.md)) |
| **3.2** End preventable deaths of children under 5 | Reduce neonatal and under-5 mortality | The record lets a health worker see an under-5 child's vaccines, allergies and earlier diagnoses at the first contact | Vaccination history and allergies on the patient's devices |

## Considered and not proposed

| Target | Why not |
|---|---|
| **3.b** Vaccines and medicines | The target is about research and development and affordable access to vaccines. HWB records vaccines given but does not change their supply or price; 3.8 already covers access |
| **3.d** Early warning and management of health risks | The aggregated statistics ([Extracting Non-PII Data](non-pii-data-extraction.md)) are not an early-warning system |
| **16.9** Legal identity for all | An HWB device identifies a patient's health record, not their legal identity. Claiming this target could mislead |
| **17.18** Data disaggregated by migratory status | The statistics break down by nationality, but they feed no national statistical system |

## Text for the application

A draft answer, per target, for the team to edit:

> **3.8:** Health Without Borders keeps the medical history of migrant children and adolescents
> available wherever they are seen. The record travels on an encrypted NFC device the patient
> carries and syncs to a FHIR R4 server, so a health worker in any brigade can see earlier
> consultations, diagnoses, allergies and vaccines, even offline.
>
> **10.7:** It gives health services for migrant populations one standard record that follows the
> person between care points, in the format Colombia requires for clinical summaries
> (RDA, Resolution 1888 of 2025).
>
> **2.2:** It records the mid-upper arm circumference of children aged 6 to 59 months and flags
> the malnutrition risk at the point of care.
>
> **3.2:** It shows the vaccines, allergies and earlier diagnoses of children under five at the
> first contact with a health worker.

## Claims to avoid

- **Impact numbers** (patients served, lives saved, coverage gained): the project has not measured
  them. Add them only from approved, measured data.
- **Compliance claims**, such as compliance with Ley 1581 de 2012: they wait for the legal review
  ([Technical Privacy Facts](privacy-facts.md)).
