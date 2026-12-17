"""
Rules of the RDA guide 1.0.3 the bundles used to break (docs/architecture/
fhir-rda.md § 5.1). CI checks the whole bundles with the official validator;
these keep each rule on its own, with the reason.
"""
import json

import pytest

from app.schemas.patient import (
    DisabilityCategory,
    DischargeDisposition,
    Ethnicity,
    GenderIdentity,
)
from app.services.fhir_service import (
    SYSTEM_DISCHARGE,
    _build_encounter,
    _build_patient_resource,
    build_rda_consulta,
    build_rda_paciente,
)
from tests.api.v1.test_fhir_service import _make_patient, _make_visit


def _resource(bundle, kind):
    return next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == kind)


def _both_bundles(patient, visit):
    return [build_rda_paciente(patient), build_rda_consulta(patient, visit)]


@pytest.mark.parametrize(
    ("chosen", "code", "display"),
    [
        (DischargeDisposition.ALTA_VOLUNTARIA, "01", "PACIENTE CON DESTINO A SU DOMICILIO"),
        (DischargeDisposition.PACIENTE_MUERTO, "02", "PACIENTE MUERTO"),
        (DischargeDisposition.REMITIDO, "04", "REFERIDO A OTRA INSTITUCION"),
        (DischargeDisposition.ALTA_MEDICA, "01", "PACIENTE CON DESTINO A SU DOMICILIO"),
    ],
)
def test_the_discharge_says_in_the_guide_what_the_professional_chose(chosen, code, display):
    """HWB and the guide number them differently: 04 is "alta médica" here, "referido" there."""
    visit = _make_visit()
    visit.dischargeDisposition = chosen

    encounter = _build_encounter(visit, "Patient-0", None, None, None, "Encounter-0")

    discharge = next(e for e in encounter["extension"] if e["url"].endswith("DischargeDisposition"))
    assert discharge["extension"][0]["valueCoding"] == {
        "system": SYSTEM_DISCHARGE, "code": code, "display": display,
    }


@pytest.mark.parametrize(
    ("field", "extension", "values"),
    [
        ("ethnicity", "ExtensionPatientEthnicity", Ethnicity),
        ("disabilityCategory", "ExtensionPatientDisability", DisabilityCategory),
        ("genderIdentity", "ExtensionPatientGenderIdentity", GenderIdentity),
    ],
)
def test_every_demographic_code_carries_its_display(field, extension, values):
    for value in values:
        patient = _make_patient()
        setattr(patient.patientInfo, field, value)
        coding = next(
            e["valueCoding"] for e in _build_patient_resource(patient)["extension"]
            if e["url"].endswith(extension)
        )
        assert coding["code"] == value.value
        assert coding["display"]


def test_the_address_is_the_municipality_the_country_and_the_zone():
    patient = _make_patient()
    patient.patientInfo.address.street = "Calle 1 # 2-3"
    patient.patientInfo.address.state = "Norte de Santander"
    patient.patientInfo.address.zipCode = "540001"

    resource = _build_patient_resource(patient)

    address = resource["address"][0]
    assert not {"line", "state", "postalCode"} & address.keys()
    assert address["city"] == "Cúcuta"
    assert "Calle 1" not in json.dumps(resource)


def test_the_bundles_use_the_identifier_system_of_the_guide():
    visit = _make_visit()
    for bundle in _both_bundles(_make_patient(visit_override=visit), visit):
        assert bundle["identifier"] == {
            "system": "https://fhir.minsalud.gov.co/rda/NamingSystem/identifier-RDA",
            "value": bundle["id"],
        }


def test_an_empty_section_says_why_in_words():
    visit = _make_visit()
    composition = _resource(build_rda_consulta(_make_patient(visit_override=visit), visit), "Composition")
    reasons = [s["emptyReason"]["coding"][0] for s in composition["section"] if "emptyReason" in s]
    assert reasons
    assert {r["display"] for r in reasons} == {"Nil Known"}


def test_the_practitioner_and_the_provider_are_active_and_the_provider_has_its_name():
    visit = _make_visit()
    for bundle in _both_bundles(_make_patient(visit_override=visit), visit):
        assert _resource(bundle, "Practitioner")["active"] is True
        organization = _resource(bundle, "Organization")
        assert organization["active"] is True
        assert organization["name"] == visit.provider.name


def test_the_patient_is_never_the_custodian():
    """FHIR R4 allows only an organization; without a provider there is none."""
    visit = _make_visit()
    visit.provider = None
    for bundle in _both_bundles(_make_patient(visit_override=visit), visit):
        assert "custodian" not in _resource(bundle, "Composition")


def test_nobody_attests_the_rda_paciente():
    """The guide allows only the patient as attester, and the patient signs nothing."""
    visit = _make_visit()
    assert "attester" not in _resource(build_rda_paciente(_make_patient(visit_override=visit)), "Composition")
