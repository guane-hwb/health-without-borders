# SDG Targets (DPG indicator 1)

**HWB relates to SDG targets 3.8 (universal health coverage), 10.7 (safe migration) and 2.2
(child malnutrition).** The DPGA application asks which Sustainable Development Goals the project
relates to and how, for each one. This page gives the targets and the text, using only what the
product does today.

- **Chosen:** 2026-12-11, by the HWB team. Nothing has been sent to the DPGA yet.

The target wording is abridged; the full text is on the
[UN SDG site](https://sdgs.un.org/goals).

## Targets

| Target | What it asks | How HWB relates to it | Evidence in the product |
|---|---|---|---|
| **3.8** Universal health coverage | Access to quality essential health-care services and to vaccines for all | Migrant children and adolescents lose their medical history when they move. HWB keeps it on a server and, for use without connectivity, on encrypted NFC devices the patient and the guardian carry, so the next brigade sees earlier consultations, diagnoses, allergies and vaccines | Offline-first app; patient and guardian devices; FHIR R4 record ([FHIR RDA Architecture](../architecture/fhir-rda.md)) |
| **10.7** Safe, orderly and regular migration | Planned and well-managed migration policies | HWB gives health services for migrant populations a standard record that follows the person between care points, in the format Colombia requires (RDA, Res. 1888/2025) | RDA-Paciente and RDA-Consulta bundles, checked against the official guide in CI |
| **2.2** End malnutrition | Targets on stunting and wasting in children under 5 | The app records mid-upper arm circumference for children of 6 to 59 months and shows the risk colour, along with weight and height | `patientInfo.muac` ([Database Schema](../infrastructure/database.md)) |

## Considered and not chosen

| Target | Why not |
|---|---|
| **3.2** End preventable deaths of children under 5 | HWB shows an under-5 child's vaccines, allergies and earlier diagnoses at the first contact, but the target is about deaths avoided, which the project cannot show |
| **3.b** Vaccines and medicines | The target is about research and development and affordable access to vaccines. HWB records vaccines given but does not change their supply or price; 3.8 already covers access |
| **3.d** Early warning and management of health risks | The aggregated statistics ([Extracting Non-PII Data](non-pii-data-extraction.md)) are not an early-warning system |
| **16.9** Legal identity for all | An HWB device identifies a patient's health record, not their legal identity. Claiming this target could mislead |
| **17.18** Data disaggregated by migratory status | The statistics break down by nationality, but they feed no national statistical system |

## Text for the application

The answer for each target:

> **3.8:** Health Without Borders keeps the medical history of migrant children and adolescents
> available wherever they are seen. The full record syncs to a FHIR R4 server, and encrypted NFC
> devices carried by the patient and the guardian hold the essentials and the latest consultations
> and vaccines, so a health worker in any brigade can see the history even offline.
>
> **10.7:** It gives health services for migrant populations one standard record that follows the
> person between care points, in the format Colombia requires for clinical summaries
> (RDA, Resolution 1888 of 2025).
>
> **2.2:** It records the mid-upper arm circumference of children aged 6 to 59 months and flags
> the malnutrition risk at the point of care.

## Claims to avoid

- **Impact numbers** (patients served, lives saved, coverage gained): the project has not measured
  them. Add them only from approved, measured data.
- **Compliance claims**, such as compliance with Ley 1581 de 2012: they wait for the legal review
  ([Technical Privacy Facts](privacy-facts.md)).
