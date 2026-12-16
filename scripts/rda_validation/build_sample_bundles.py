"""
Write synthetic RDA bundles for profile validation (docs/architecture/fhir-rda.md § 6).

Built from the app-shaped contract fixtures (tests/contract/fixtures): a minor
registered with background, allergies and a vaccine, and a consultation with a
main diagnosis and a comorbidity. Synthetic data only.

    uv run python scripts/rda_validation/build_sample_bundles.py <out_dir>
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.schemas.patient import PatientFullRecord  # noqa: E402
from app.services.fhir_service import (  # noqa: E402
    build_rda_consulta,
    build_rda_paciente,
)

FIXTURES = ROOT / "tests" / "contract" / "fixtures"

DIAGNOSES = [
    {"icd10Code": "J069", "icd11Code": "CA07.0",
     "description": "Infección aguda de las vías respiratorias superiores, no especificada",
     "source": "clinician"},
    {"icd10Code": "E440", "description": "Desnutrición proteicocalórica moderada",
     "source": "clinician"},
]


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def sample_patient() -> PatientFullRecord:
    record = _fixture("register_minor")
    # The fixture's country is unknown (UNK), which omits the nationality
    # extension; a known one exercises it.
    record["patientInfo"]["nationalityCode"] = "VEN"
    visit = _fixture("consultation")
    visit["diagnosis"] = DIAGNOSES
    record["medicalHistory"] = [visit]
    record["vaccinationRecord"] = [_fixture("vaccine")]
    return PatientFullRecord.model_validate(record)


def main(out_dir: str) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    patient = sample_patient()
    bundles = {"rda-paciente.json": build_rda_paciente(patient, "sample")}
    for i, visit in enumerate(patient.medicalHistory):
        bundles[f"rda-consulta-{i}.json"] = build_rda_consulta(patient, visit)
    for name, bundle in bundles.items():
        (out / name).write_text(json.dumps(bundle, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"wrote {out / name}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "rda-samples")
