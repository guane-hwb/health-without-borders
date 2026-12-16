"""
Unit tests for app/services/fhir_service.py

Coverage targets (Codecov patch report):
  - Helpers: _fhir_datetime, _sex_to_fhir, _sex_to_gender_group,
             _allergy_category_display, _family_rel_display, _diag_type_display,
             _risk_factor_display, _zone_display, _doc_type_display,
             _modality_display, _service_group_display, _environment_display,
             _assign_fullurls_and_rewrite_refs, _patient_id
  - Resource builders: _build_patient_resource, _build_organization_ips,
             _build_organization_eapb, _build_practitioner, _build_location,
             _build_encounter, _build_condition, _build_condition_statement,
             _build_allergy_statement, _build_allergy_encounter,
             _build_family_member_history, _build_medication_statement,
             _build_medication_request, _build_risk_assessment,
             _build_occupation_obs, _build_attendance_allowance
  - Bundle builders: build_rda_paciente, build_rda_consulta
  - Public API: convert_to_fhir_rda (delta logic)

All tests are pure-Python — no DB, no HTTP client.
"""

import json
from datetime import date, datetime
from unittest.mock import patch

import pytest

from app.schemas.patient import (
    Address,
    AllergyCategory,
    AllergyInfo,
    BackgroundHistory,
    BiologicalSex,
    CareEnvironment,
    CareModality,
    ChronicConditionItem,
    ClinicalEvaluation,
    DiagnosisItem,
    DiagnosisType,
    DisabilityCategory,
    Ethnicity,
    FamilyHistoryItem,
    FamilyRelationship,
    GenderIdentity,
    GuardianInfo,
    IncapacityInfo,
    IncapacityScope,
    MedicalHistoryItem,
    MedicationRequestItem,
    MedicationStatementItem,
    PatientFullRecord,
    PatientIdentification,
    PatientInfo,
    PayerInfo,
    PractitionerInfo,
    ProviderInfo,
    ResidenceZone,
    RiskFactor,
    RiskFactorType,
    ServiceGroup,
)
from app.services.fhir_service import (
    _allergy_category_display,
    _assign_fullurls_and_rewrite_refs,
    _build_allergy_encounter,
    _build_allergy_statement,
    _build_attendance_allowance,
    _build_condition,
    _build_condition_statement,
    _build_encounter,
    _build_family_member_history,
    _build_location,
    _build_medication_request,
    _build_medication_statement,
    _build_occupation_obs,
    _build_organization_eapb,
    _build_organization_ips,
    _build_patient_resource,
    _build_practitioner,
    _build_risk_assessment,
    _diag_type_display,
    _doc_type_display,
    _environment_display,
    _family_rel_display,
    _fhir_datetime,
    _fhir_id,
    _modality_display,
    _patient_id,
    _risk_factor_display,
    _service_group_display,
    _sex_to_fhir,
    _sex_to_gender_group,
    _zone_display,
    build_rda_consulta,
    build_rda_paciente,
    convert_to_fhir_rda,
)
from app.services.terminology import terminology

# ============================================================================
# FIXTURES — minimal valid patient record
# ============================================================================

def _make_patient(
    *,
    with_guardian: bool = True,
    with_background: bool = True,
    with_allergies: bool = True,
    with_visit: bool = False,
    visit_override: MedicalHistoryItem = None,
) -> PatientFullRecord:
    """Factory for a minimal but valid PatientFullRecord."""
    addr = Address(
        street="Calle 10 # 5-20",
        city="Cúcuta",
        cityCode="54001",
        state="Norte de Santander",
        zipCode="540001",
        country="170",
        countryName="Colombia",
        zone=ResidenceZone.URBANA,
    )
    pi = PatientInfo(
        identification=PatientIdentification(documentType="PT", documentNumber="VZ-9876543"),
        firstLastName="Rodríguez",
        secondLastName="Pérez",
        firstName="Santiago",
        secondName="Andrés",
        dob=date(2020, 1, 1),
        nationalityCode="862",
        nationalityName="Venezuela",
        biologicalSex=BiologicalSex.M,
        address=addr,
        bloodType="O+",
        weight=15.5,
        height=100.0,
    )
    guardian = GuardianInfo(
        name="María Pérez",
        relationship="Madre",
        phone="+573001234567",
        device_uid="GUARDIAN-UID-001",
    ) if with_guardian else GuardianInfo(name="", relationship="", phone="")

    background = BackgroundHistory(
        chronicConditions=[
            ChronicConditionItem(
                chronicDescription="Diabetes mellitus tipo 2",
                chronicCie10Code="E11",
                chronicCie11Code="5A11",
            )
        ],
        familyHistory=[
            FamilyHistoryItem(
                conditionDescription="Hipertensión",
                conditionCie10Code="I10",
                relationship=FamilyRelationship.PADRES,
            )
        ],
    ) if with_background else None

    allergies = [
        AllergyInfo(
            category=AllergyCategory.MEDICAMENTO,
            allergen="Penicilina",
            reaction="Habones",
            notes="Reacción leve",
        )
    ] if with_allergies else []

    visits = []
    if visit_override:
        visits = [visit_override]
    elif with_visit:
        visits = [_make_visit()]

    return PatientFullRecord(
        patientId="TEST-FHIR-001",
        device_uid="04:TEST:UID",
        patientInfo=pi,
        guardianInfo=guardian,
        backgroundHistory=background,
        allergies=allergies,
        medicalHistory=visits,
        vaccinationRecord=[],
    )


def _make_visit(
    *,
    with_diagnosis: bool = True,
    with_provider: bool = True,
    with_practitioner: bool = True,
    with_payer: bool = False,
    with_risk_factors: bool = False,
    with_prescriptions: bool = False,
    with_occupation: bool = False,
    with_incapacity: bool = False,
    with_discharge: bool = False,
    with_entry_route: bool = False,
) -> MedicalHistoryItem:
    provider = ProviderInfo(
        repsCode="540015400101",
        name="Hospital Erasmo Meoz",
        nitNumber="890500600",
        locationSeatCode="540015400101-01",
    ) if with_provider else None

    practitioner = PractitionerInfo(
        documentType="CC",
        documentNumber="88001234",
        name="GOMEZ, ANDREA",
        firstName="Andrea",
        firstLastName="Gomez",
    ) if with_practitioner else None

    diagnosis = [
        DiagnosisItem(icd10Code="J06.9", icd11Code="CA0Z",
                      description="Infección aguda de las vías respiratorias superiores")
    ] if with_diagnosis else []

    risk_factors = [RiskFactor(type=RiskFactorType.BIOLOGICOS, name="Exposición a virus")] \
        if with_risk_factors else []

    prescriptions = [
        MedicationRequestItem(
            medicationName="Acetaminofén",
            dciCode="N02BE01",
            dosage="500mg cada 8h",
            frequency="cada 8 horas",
            duration="5 días",
            route="oral",
        )
    ] if with_prescriptions else []

    payer = PayerInfo(code="EPS001", name="EPS Test") if with_payer else None
    incapacity = IncapacityInfo(scope=IncapacityScope.NUEVA, days=3) if with_incapacity else None

    return MedicalHistoryItem(
        type="Consultation",
        startDateTime=datetime(2026, 1, 15, 9, 0, 0),
        endDateTime=datetime(2026, 1, 15, 9, 45, 0),
        careModality=CareModality.INTRAMURAL,
        serviceGroup=ServiceGroup.CONSULTA_EXTERNA,
        careEnvironment=CareEnvironment.INSTITUCIONAL,
        provider=provider,
        practitioner=practitioner,
        clinicalEvaluation=ClinicalEvaluation(
            historyOfCurrentIllness="Fiebre de 3 días",
            generalPhysicalExamination="T: 38.5°C",
            systemsExamination="Respiratorio normal",
            treatmentPlanObservations="Reposo y antitérmicos",
        ),
        diagnosis=diagnosis,
        diagnosisType=DiagnosisType.IMPRESION_DIAGNOSTICA,
        riskFactors=risk_factors,
        prescriptions=prescriptions,
        payer=payer,
        incapacity=incapacity,
        occupation="2211" if with_occupation else None,
        occupationDescription="Médico general" if with_occupation else None,
        dischargeDisposition="04" if with_discharge else None,
        entryRoute="01" if with_entry_route else None,
    )


# ============================================================================
# HELPER FUNCTION TESTS
# ============================================================================

class TestFhirDatetime:
    def test_none_returns_utc_now(self):
        result = _fhir_datetime(None)
        assert result.endswith("Z")

    def test_naive_datetime_is_local_time(self):
        """The app sends local wall-clock time; it must not become UTC (poc14)."""
        dt = datetime(2026, 9, 22, 10, 30, 0)
        assert _fhir_datetime(dt) == "2026-09-22T10:30:00-05:00"

    def test_aware_datetimes_keep_their_offset(self):
        from datetime import timedelta, timezone

        minus_five = datetime(2026, 9, 22, 10, 30, tzinfo=timezone(timedelta(hours=-5)))
        utc = datetime(2026, 9, 22, 15, 30, tzinfo=timezone.utc)
        assert _fhir_datetime(minus_five) == "2026-09-22T10:30:00-05:00"
        assert _fhir_datetime(utc) == "2026-09-22T15:30:00+00:00"
        assert not _fhir_datetime(minus_five).endswith("Z")

    def test_date_object(self):
        d = date(2020, 1, 1)
        result = _fhir_datetime(d)
        assert result == "2020-01-01"

    def test_string_passthrough(self):
        result = _fhir_datetime("2026-01-15T09:00:00Z")
        assert result == "2026-01-15T09:00:00Z"


class TestSexHelpers:
    def test_sex_to_fhir_male(self):
        assert _sex_to_fhir(BiologicalSex.M) == "male"

    def test_sex_to_fhir_female(self):
        assert _sex_to_fhir(BiologicalSex.F) == "female"

    def test_sex_to_fhir_indeterminate(self):
        assert _sex_to_fhir(BiologicalSex.I) == "other"

    def test_sex_to_gender_group_male(self):
        gg = _sex_to_gender_group(BiologicalSex.M)
        assert gg.value == "01"

    def test_sex_to_gender_group_female(self):
        gg = _sex_to_gender_group(BiologicalSex.F)
        assert gg.value == "02"

    def test_sex_to_gender_group_indeterminate(self):
        gg = _sex_to_gender_group(BiologicalSex.I)
        assert gg.value == "03"


class TestDisplayHelpers:
    def test_allergy_category_display_known(self):
        assert _allergy_category_display(AllergyCategory.MEDICAMENTO) == "Medicamento"

    def test_allergy_category_display_unknown_fallback(self):
        # Enum only has known values, test the fallback via patching value
        from unittest.mock import MagicMock
        fake = MagicMock()
        fake.value = "99"
        assert _allergy_category_display(fake) == "Otra"

    def test_family_rel_display(self):
        assert _family_rel_display(FamilyRelationship.ABUELOS) == "Abuelos"
        assert _family_rel_display(FamilyRelationship.PADRES) == "Padres"

    def test_diag_type_display(self):
        assert _diag_type_display(DiagnosisType.IMPRESION_DIAGNOSTICA) == "Impresión Diagnóstica"
        assert _diag_type_display(DiagnosisType.CONFIRMADO_NUEVO) == "Confirmado Nuevo"

    def test_risk_factor_display(self):
        assert _risk_factor_display(RiskFactorType.BIOLOGICOS) == "Biológicos"
        assert _risk_factor_display(RiskFactorType.QUIMICOS) == "Químicos"

    def test_zone_display(self):
        assert _zone_display("01") == "Urbana"
        assert _zone_display("02") == "Rural"
        assert _zone_display("99") == "Urbana"  # fallback

    def test_doc_type_display_known(self):
        assert _doc_type_display("CC") == "Cédula ciudadanía"
        assert _doc_type_display("PT") == "Permiso Temporal de Permanencia"

    def test_doc_type_display_unknown_passthrough(self):
        assert _doc_type_display("XYZ") == "XYZ"

    def test_modality_display(self):
        assert _modality_display("01") == "Intramural"
        assert _modality_display("99") == ""  # unknown

    def test_service_group_display(self):
        assert _service_group_display("01") == "Consulta externa"
        assert _service_group_display("99") == ""

    def test_environment_display(self):
        assert _environment_display("05") == "Institucional"
        assert _environment_display("99") == ""


class TestPatientId:
    def test_patient_id_is_derived_from_the_document(self):
        patient = _make_patient()
        assert _patient_id(patient) == _fhir_id("Patient", "PT", "VZ-9876543")
        assert _patient_id(patient) == _patient_id(_make_patient())  # stable


class TestAssignFullUrls:
    def test_rewrites_hash_references(self):
        """#id references are rewritten to urn:uuid after post-processing."""
        bundle = {
            "entry": [
                {
                    "resource": {
                        "resourceType": "Patient",
                        "id": "patient-1",
                    }
                },
                {
                    "resource": {
                        "resourceType": "Condition",
                        "id": "cond-1",
                        "subject": {"reference": "#patient-1"},
                    }
                },
            ]
        }
        result = _assign_fullurls_and_rewrite_refs(bundle)

        # Every entry should now have a fullUrl
        for entry in result["entry"]:
            assert entry["fullUrl"].startswith("urn:uuid:")

        # The #patient-1 reference should be rewritten to the matching urn:uuid
        patient_urn = result["entry"][0]["fullUrl"]
        cond_ref = result["entry"][1]["resource"]["subject"]["reference"]
        assert cond_ref == patient_urn

    def test_entry_without_id_still_gets_full_url(self):
        bundle = {"entry": [{"resource": {"resourceType": "Bundle"}}]}
        result = _assign_fullurls_and_rewrite_refs(bundle)
        assert result["entry"][0]["fullUrl"].startswith("urn:uuid:")


# ============================================================================
# RESOURCE BUILDER TESTS
# ============================================================================

class TestBuildPatientResource:
    def test_basic_structure(self):
        patient = _make_patient()
        r = _build_patient_resource(patient)
        assert r["resourceType"] == "Patient"
        assert r["id"] == _fhir_id("Patient", "PT", "VZ-9876543")
        assert r["active"] is True
        assert r["gender"] == "male"
        assert r["birthDate"] == "2020-01-01"
        assert r["deceasedBoolean"] is False

    def test_name_includes_both_surnames(self):
        patient = _make_patient()
        r = _build_patient_resource(patient)
        assert "Rodríguez Pérez" in r["name"][0]["family"]

    def test_address_zone_extension(self):
        patient = _make_patient()
        r = _build_patient_resource(patient)
        addr = r["address"][0]
        assert addr["city"] == "Cúcuta"
        zone_ext = addr["extension"][0]
        assert zone_ext["valueCoding"]["code"] == "01"  # URBANA

    def test_gender_group_extension(self):
        patient = _make_patient()
        r = _build_patient_resource(patient)
        gg_ext = r["_gender"]["extension"][0]
        assert gg_ext["valueCoding"]["code"] == "01"  # Hombre

    def test_guardian_is_not_in_the_rda(self):
        """PatientRDA allows no Patient.contact: the guardian stays in the database."""
        patient = _make_patient(with_guardian=True)
        r = _build_patient_resource(patient)
        assert "contact" not in r
        assert "María Pérez" not in json.dumps(r)

    def test_no_street_omits_line(self):
        patient = _make_patient()
        patient.patientInfo.address.street = None
        r = _build_patient_resource(patient)
        assert "line" not in r["address"][0]

    def test_optional_identity_extensions(self):
        patient = _make_patient()
        patient.patientInfo.ethnicity = Ethnicity.INDIGENA
        patient.patientInfo.disabilityCategory = DisabilityCategory.VISUAL
        patient.patientInfo.genderIdentity = GenderIdentity.NO_DECLARA
        r = _build_patient_resource(patient)
        codes = {e["url"].rsplit("/", 1)[-1]: e["valueCoding"]["code"] for e in r["extension"]}
        assert codes["ExtensionPatientEthnicity"] == "1"
        assert codes["ExtensionPatientDisability"] == "02"
        assert codes["ExtensionPatientGenderIdentity"] == "05"

    def test_identity_extensions_omitted_when_absent(self):
        r = _build_patient_resource(_make_patient())
        urls = [e["url"] for e in r["extension"]]
        assert not any(
            u.endswith(("Ethnicity", "Disability", "GenderIdentity")) for u in urls
        )


class TestBuildOrganizationIps:
    def test_returns_none_if_no_provider(self):
        assert _build_organization_ips(None) is None

    def test_basic_structure(self):
        provider = ProviderInfo(repsCode="540015400101", name="Hospital Meoz", nitNumber="890500600")
        r = _build_organization_ips(provider)
        assert r["resourceType"] == "Organization"
        assert r["id"] == _fhir_id("Organization", "REPS", "540015400101")
        assert r["identifier"][1]["value"] == "540015400101"
        # Two identifiers: NIT + CodigoPrestador
        assert len(r["identifier"]) == 2

    def test_unknown_nit_fallback(self):
        provider = ProviderInfo(repsCode="540015400101", name="Hospital Meoz")
        r = _build_organization_ips(provider)
        assert r["identifier"][0]["value"] == "Desconocido"


class TestBuildOrganizationEapb:
    def test_returns_none_if_no_payer(self):
        assert _build_organization_eapb(None) is None

    def test_returns_none_if_no_code(self):
        assert _build_organization_eapb(PayerInfo(name="EPS Test")) is None

    def test_basic_structure(self):
        r = _build_organization_eapb(PayerInfo(code="EPS001", name="EPS Test"))
        assert r["resourceType"] == "Organization"
        assert r["id"] == _fhir_id("Organization", "EAPB", "EPS001")
        assert r["identifier"] == [{"use": "official", "value": "EPS001"}]
        assert r["name"] == "EPS Test"


class TestBuildPractitioner:
    def test_returns_none_if_no_pract(self):
        assert _build_practitioner(None, "pract-id") is None

    def test_with_desglose_names(self):
        pract = PractitionerInfo(
            documentType="CC", documentNumber="88001234", name="GOMEZ, ANDREA",
            firstName="Andrea", firstLastName="Gomez", secondLastName="López",
        )
        r = _build_practitioner(pract, "CC-88001234")
        assert r["resourceType"] == "Practitioner"
        name = r["name"][0]
        assert name["family"] == "Gomez López"
        family_exts = name["_family"]["extension"]
        assert any(e["url"].endswith("FathersFamilyName") for e in family_exts)
        assert any(e["url"].endswith("MothersFamilyName") for e in family_exts)

    def test_without_desglose_falls_back_to_full_name(self):
        pract = PractitionerInfo(
            documentType="CC", documentNumber="88001234", name="Gomez Andrea",
        )
        r = _build_practitioner(pract, "CC-88001234")
        assert r["name"][0]["family"] == "Andrea"


class TestBuildLocation:
    def test_returns_none_if_no_provider(self):
        assert _build_location(None) is None

    def test_uses_location_seat_code(self):
        provider = ProviderInfo(repsCode="540015400101", name="Hospital Meoz",
                                locationSeatCode="540015400101-01")
        r = _build_location(provider)
        assert r["id"] == _fhir_id("Location", "REPS", "540015400101-01")
        assert r["identifier"][0]["value"] == "540015400101-01"
        assert r["name"] == "Hospital Meoz"

    def test_defaults_seat_code_when_absent(self):
        provider = ProviderInfo(repsCode="540015400101", name="Hospital Meoz")
        r = _build_location(provider)
        # defaults to repsCode-01
        assert r["identifier"][0]["value"] == "540015400101-01"
        assert r["id"] == _fhir_id("Location", "REPS", "540015400101-01")


class TestBuildEncounter:
    def test_basic_structure(self):
        visit = _make_visit()
        r = _build_encounter(visit, "PT-VZ-001", "540015400101", "CC-88001234",
                              "540015400101-01", "Encounter-0")
        assert r["resourceType"] == "Encounter"
        assert r["status"] == "finished"
        assert r["class"]["code"] == "AMB"

    def test_end_datetime_included(self):
        visit = _make_visit()
        r = _build_encounter(visit, "PT-VZ-001", None, None, None, "Encounter-0")
        assert "end" in r["period"]

    def test_discharge_and_entry_route_extensions(self):
        visit = _make_visit(with_discharge=True, with_entry_route=True)
        r = _build_encounter(visit, "PT-VZ-001", None, None, None, "Encounter-0")
        ext_urls = [e["url"] for e in r.get("extension", [])]
        assert any("Discharge" in u for u in ext_urls)
        assert any("EntryRoute" in u for u in ext_urls)

    def test_no_practitioner_uses_physician_display(self):
        visit = _make_visit(with_practitioner=False)
        visit.physician = "Dr. Fallback"
        r = _build_encounter(visit, "PT-VZ-001", None, None, None, "Encounter-0")
        assert r["participant"][0]["individual"]["display"] == "Dr. Fallback"

    def test_service_cups_and_external_cause_codings(self):
        visit = _make_visit()
        visit.healthcareServiceCode = "328"
        visit.healthcareServiceDisplay = "Medicina general"
        visit.cupsCode = "890201"
        visit.externalCause = "38"
        r = _build_encounter(visit, "PT-VZ-001", None, None, None, "Encounter-0")

        service = next(t["coding"][0] for t in r["type"]
                       if t["coding"][0]["system"].endswith("REPShealthcareServices"))
        assert service["code"] == "328"
        assert service["display"] == "Medicina general"
        # Display fields are optional and fall back to an empty string.
        assert r["serviceType"]["coding"][0]["code"] == "890201"
        assert r["serviceType"]["coding"][0]["display"] == ""
        assert r["reasonCode"][0]["coding"][0]["code"] == "38"
        assert r["reasonCode"][0]["coding"][0]["display"] == ""

    def test_optional_codings_omitted_when_absent(self):
        r = _build_encounter(_make_visit(), "PT-VZ-001", None, None, None, "Encounter-0")
        assert len(r["type"]) == 3
        assert "serviceType" not in r
        assert "reasonCode" not in r

    def test_no_location_id_uses_location_display(self):
        visit = _make_visit()
        visit.location = "Puesto de salud La Parada"
        r = _build_encounter(visit, "PT-VZ-001", None, None, None, "Encounter-0")
        assert r["location"] == [{"location": {"display": "Puesto de salud La Parada"}}]


class TestBuildCondition:
    def test_basic_condition(self):
        diag = DiagnosisItem(icd10Code="J06.9", description="Infección respiratoria")
        r = _build_condition(diag, "PT-VZ-001", "Condition-0")
        assert r["resourceType"] == "Condition"
        # Sent as the IHCE catalog writes it; named as the catalog names it.
        assert r["code"]["coding"][0]["code"] == "J069"
        assert r["code"]["coding"][0]["display"] == terminology.get_icd10_display("J069")
        assert r["code"]["text"] == "Infección respiratoria"

    def test_display_falls_back_to_the_description_when_the_catalog_has_no_name(self):
        diag = DiagnosisItem(icd10Code="J069", icd11Code="CA07.0", description="Infección")
        with patch.object(terminology, "get_icd10_display", return_value=None), \
                patch.object(terminology, "get_icd11_display", return_value=None):
            r = _build_condition(diag, "PT-VZ-001", "Condition-0")
        # The CIE-11 coding needs the catalog's name, so without one it is left out.
        assert [c["display"] for c in r["code"]["coding"]] == ["Infección"]

    def test_verification_status_has_system(self):
        diag = DiagnosisItem(icd10Code="J06.9", description="Infección respiratoria")
        r = _build_condition(diag, "PT-VZ-001", "Condition-0")
        assert (
            r["verificationStatus"]["coding"][0]["system"]
            == "http://terminology.hl7.org/CodeSystem/condition-ver-status"
        )

    def test_includes_icd11_when_present(self):
        diag = DiagnosisItem(icd10Code="J06.9", icd11Code="CA0Z", description="Infección")
        r = _build_condition(diag, "PT-VZ-001", "Condition-0")
        codes = [c["system"] for c in r["code"]["coding"]]
        assert "http://hl7.org/fhir/sid/icd-11" in codes


class TestBuildConditionStatement:
    def test_with_cie10_code(self):
        cond = ChronicConditionItem(chronicDescription="Diabetes", chronicCie10Code="E11",
                                    chronicCie11Code="5A11")
        r = _build_condition_statement(cond, "PT-VZ-001", "Condition-0")
        assert r["code"]["coding"][0]["code"] == "E11"
        # ICD-11 also present
        assert r["code"]["coding"][1]["code"] == "5A11"

    def test_without_cie10_uses_text(self):
        cond = ChronicConditionItem(chronicDescription="Condición desconocida")
        r = _build_condition_statement(cond, "PT-VZ-001", "Condition-0")
        assert r["code"]["text"] == "Condición desconocida"

    def test_verification_status_has_system(self):
        cond = ChronicConditionItem(chronicDescription="Diabetes", chronicCie10Code="E11")
        r = _build_condition_statement(cond, "PT-VZ-001", "Condition-0")
        assert (
            r["verificationStatus"]["coding"][0]["system"]
            == "http://terminology.hl7.org/CodeSystem/condition-ver-status"
        )


class TestBuildAllergyStatement:
    def test_basic_structure(self):
        allergy = AllergyInfo(category=AllergyCategory.MEDICAMENTO, allergen="Penicilina",
                               reaction="Habones", notes="Nota")
        r = _build_allergy_statement(allergy, "PT-VZ-001", "Allergy-0")
        assert r["resourceType"] == "AllergyIntolerance"
        assert r["code"]["text"] == "Penicilina"

    def test_reaction_and_notes_stay_out_of_the_rda(self):
        """Both allergy profiles allow none; the database and the devices keep them."""
        allergy = AllergyInfo(category=AllergyCategory.MEDICAMENTO, allergen="Penicilina",
                               reaction="Habones", notes="Nota")
        for r in (_build_allergy_statement(allergy, "PT-VZ-001", "Allergy-0"),
                  _build_allergy_encounter(allergy, "PT-VZ-001", "Encounter-0", "Allergy-0")):
            assert "reaction" not in r
            assert "note" not in r

    def test_status_codings_have_systems(self):
        allergy = AllergyInfo(category=AllergyCategory.MEDICAMENTO, allergen="Penicilina")
        r = _build_allergy_statement(allergy, "PT-VZ-001", "Allergy-0")
        assert (
            r["clinicalStatus"]["coding"][0]["system"]
            == "http://terminology.hl7.org/CodeSystem/allergyintolerance-clinical"
        )
        assert (
            r["verificationStatus"]["coding"][0]["system"]
            == "http://terminology.hl7.org/CodeSystem/allergyintolerance-verification"
        )

    def test_encounter_allergy_adds_encounter_ref(self):
        allergy = AllergyInfo(category=AllergyCategory.ALIMENTO, allergen="Maní")
        r = _build_allergy_encounter(allergy, "PT-VZ-001", "Encounter-0", "Allergy-0")
        assert "encounter" in r
        assert "verificationStatus" not in r


class TestBuildFamilyMemberHistory:
    def test_basic_structure(self):
        fh = FamilyHistoryItem(conditionDescription="Hipertensión",
                                conditionCie10Code="I10",
                                relationship=FamilyRelationship.PADRES)
        r = _build_family_member_history(fh, "PT-VZ-001", "FMH-0")
        assert r["resourceType"] == "FamilyMemberHistory"
        assert r["condition"][0]["code"]["coding"][0]["code"] == "I10"

    def test_with_icd11_code(self):
        fh = FamilyHistoryItem(conditionDescription="Diabetes",
                                conditionCie10Code="E11",
                                conditionCie11Code="5A11",
                                relationship=FamilyRelationship.ABUELOS)
        r = _build_family_member_history(fh, "PT-VZ-001", "FMH-0")
        systems = [c["system"] for c in r["condition"][0]["code"]["coding"]]
        assert "http://hl7.org/fhir/sid/icd-11" in systems


class TestBuildMedicationStatement:
    def test_with_dci_code(self):
        med = MedicationStatementItem(medicationName="Metformina", dciCode="A10BA02",
                                       dosage="500mg con comidas")
        r = _build_medication_statement(med, "PT-VZ-001", "MedStmt-0")
        assert r["resourceType"] == "MedicationStatement"
        assert r["medicationCodeableConcept"]["coding"][0]["code"] == "A10BA02"
        assert r["dosage"][0]["text"] == "500mg con comidas"

    def test_without_dci_uses_text(self):
        med = MedicationStatementItem(medicationName="Medicamento genérico")
        r = _build_medication_statement(med, "PT-VZ-001", "MedStmt-0")
        assert r["medicationCodeableConcept"]["text"] == "Medicamento genérico"
        assert "dosage" not in r
        assert "note" not in r

    def test_notes_included(self):
        med = MedicationStatementItem(medicationName="Metformina", notes="Tomar con comida")
        r = _build_medication_statement(med, "PT-VZ-001", "MedStmt-0")
        assert r["note"] == [{"text": "Tomar con comida"}]


class TestBuildMedicationRequest:
    def test_basic_structure(self):
        rx = MedicationRequestItem(
            medicationName="Acetaminofén", dciCode="N02BE01", iumCode="12345",
            dosage="500mg", frequency="cada 8h", duration="5 días", route="oral",
            notes="Con comida",
        )
        r = _build_medication_request(rx, "PT-VZ-001", "Encounter-0", "CC-88001234",
                                       "MedReq-0", "2026-01-15T09:00:00Z")
        assert r["resourceType"] == "MedicationRequest"
        assert r["requester"]["reference"].startswith("urn:uuid:") or \
               r["requester"]["reference"] == "#CC-88001234"
        assert "dosageInstruction" in r
        assert r["note"][0]["text"] == "Con comida"

    def test_without_pract_no_requester(self):
        rx = MedicationRequestItem(medicationName="Ibuprofeno")
        r = _build_medication_request(rx, "PT-VZ-001", "Encounter-0", None,
                                       "MedReq-0", "2026-01-15T09:00:00Z")
        assert "requester" not in r


class TestBuildRiskAssessment:
    def test_basic_structure(self):
        rf = RiskFactor(type=RiskFactorType.BIOLOGICOS, name="Exposición a virus")
        r = _build_risk_assessment(rf, "PT-VZ-001", "Encounter-0", "RA-0")
        assert r["resourceType"] == "RiskAssessment"
        assert r["status"] == "registered"
        assert r["code"]["text"] == "Exposición a virus"


class TestBuildOccupationObs:
    def test_with_display(self):
        r = _build_occupation_obs("2211", "Médico general", "PT-VZ-001", "Obs-0")
        assert r["resourceType"] == "Observation"
        assert r["valueCodeableConcept"]["coding"][0]["code"] == "2211"
        assert r["valueCodeableConcept"]["coding"][0]["display"] == "Médico general"

    def test_without_display(self):
        r = _build_occupation_obs("2211", None, "PT-VZ-001", "Obs-0")
        assert "display" not in r["valueCodeableConcept"]["coding"][0]


class TestBuildAttendanceAllowance:
    def test_basic_incapacity(self):
        incap = IncapacityInfo(scope=IncapacityScope.NUEVA, days=3)
        r = _build_attendance_allowance(incap, "PT-VZ-001", "Encounter-0", "Obs-0")
        assert r["resourceType"] == "Observation"
        assert len(r["component"]) == 1
        assert r["component"][0]["valueCodeableConcept"]["coding"][0]["code"] == "01"

    def test_with_maternity_leave_adds_component(self):
        incap = IncapacityInfo(scope=IncapacityScope.PRORROGA, days=5, maternityLeaveDays=98)
        r = _build_attendance_allowance(incap, "PT-VZ-001", "Encounter-0", "Obs-0")
        assert len(r["component"]) == 2
        assert r["component"][1]["valueQuantity"]["value"] == 98


# ============================================================================
# BUNDLE BUILDER TESTS
# ============================================================================

class TestBuildRdaPaciente:
    def test_bundle_structure(self):
        patient = _make_patient()
        bundle = build_rda_paciente(patient)
        assert bundle["resourceType"] == "Bundle"
        assert bundle["type"] == "document"
        assert bundle["language"] == "es-CO"

    def test_composition_is_first_entry(self):
        patient = _make_patient()
        bundle = build_rda_paciente(patient)
        first = bundle["entry"][0]["resource"]
        assert first["resourceType"] == "Composition"
        assert first["type"]["coding"][0]["code"] == "102089-0"

    def test_includes_patient_resource(self):
        patient = _make_patient()
        bundle = build_rda_paciente(patient)
        types = [e["resource"]["resourceType"] for e in bundle["entry"]]
        assert "Patient" in types

    def test_includes_chronic_condition(self):
        patient = _make_patient(with_background=True)
        bundle = build_rda_paciente(patient)
        types = [e["resource"]["resourceType"] for e in bundle["entry"]]
        assert "Condition" in types

    def test_includes_allergy(self):
        patient = _make_patient(with_allergies=True)
        bundle = build_rda_paciente(patient)
        types = [e["resource"]["resourceType"] for e in bundle["entry"]]
        assert "AllergyIntolerance" in types

    def test_all_refs_rewritten_from_hash(self):
        """After build, no #id references should remain in the bundle."""
        patient = _make_patient(with_visit=True)
        bundle = build_rda_paciente(patient)
        import json
        bundle_str = json.dumps(bundle)
        assert "\"#" not in bundle_str

    def test_with_visit_adds_org_and_practitioner(self):
        patient = _make_patient(with_visit=True)
        bundle = build_rda_paciente(patient)
        types = [e["resource"]["resourceType"] for e in bundle["entry"]]
        assert "Organization" in types
        assert "Practitioner" in types

    def test_event_added_when_has_visit(self):
        patient = _make_patient(with_visit=True)
        bundle = build_rda_paciente(patient)
        comp = bundle["entry"][0]["resource"]
        assert "event" in comp

    @staticmethod
    def _medication_section(bundle):
        comp = bundle["entry"][0]["resource"]
        return next(s for s in comp["section"] if s["title"] == "Historial de medicamentos")

    def test_includes_background_medications(self):
        patient = _make_patient()
        patient.backgroundHistory.medications = [
            MedicationStatementItem(medicationName="Metformina", dciCode="A10BA02"),
            MedicationStatementItem(medicationName="Losartán"),
        ]
        bundle = build_rda_paciente(patient)

        meds = [e for e in bundle["entry"]
                if e["resource"]["resourceType"] == "MedicationStatement"]
        assert len(meds) == 2
        section = self._medication_section(bundle)
        assert [r["reference"] for r in section["entry"]] == [m["fullUrl"] for m in meds]

    def test_no_medications_marks_section_empty(self):
        bundle = build_rda_paciente(_make_patient())
        section = self._medication_section(bundle)
        assert "entry" not in section
        assert section["emptyReason"]["coding"][0]["code"] == "nilknown"


class TestBuildRdaConsulta:
    def test_bundle_structure(self):
        patient = _make_patient()
        visit = _make_visit()
        bundle = build_rda_consulta(patient, visit)
        assert bundle["resourceType"] == "Bundle"
        assert bundle["language"] == "es-CO"

    def test_composition_loinc_51845_6(self):
        patient = _make_patient()
        visit = _make_visit()
        bundle = build_rda_consulta(patient, visit)
        comp = bundle["entry"][0]["resource"]
        assert comp["type"]["coding"][0]["code"] == "51845-6"

    def test_includes_encounter(self):
        patient = _make_patient()
        visit = _make_visit()
        bundle = build_rda_consulta(patient, visit)
        types = [e["resource"]["resourceType"] for e in bundle["entry"]]
        assert "Encounter" in types

    def test_includes_condition_for_each_diagnosis(self):
        patient = _make_patient()
        visit = _make_visit(with_diagnosis=True)
        bundle = build_rda_consulta(patient, visit)
        conditions = [e for e in bundle["entry"]
                      if e["resource"]["resourceType"] == "Condition"]
        assert len(conditions) == 1

    def test_includes_payer_section(self):
        patient = _make_patient()
        visit = _make_visit(with_payer=True)
        bundle = build_rda_consulta(patient, visit)
        types = [e["resource"]["resourceType"] for e in bundle["entry"]]
        assert "Organization" in types

    def test_includes_risk_factor(self):
        patient = _make_patient()
        visit = _make_visit(with_risk_factors=True)
        bundle = build_rda_consulta(patient, visit)
        types = [e["resource"]["resourceType"] for e in bundle["entry"]]
        assert "RiskAssessment" in types

    def test_includes_prescription(self):
        patient = _make_patient()
        visit = _make_visit(with_prescriptions=True)
        bundle = build_rda_consulta(patient, visit)
        types = [e["resource"]["resourceType"] for e in bundle["entry"]]
        assert "MedicationRequest" in types

    def test_includes_occupation_observation(self):
        patient = _make_patient()
        visit = _make_visit(with_occupation=True)
        bundle = build_rda_consulta(patient, visit)
        obs = [e for e in bundle["entry"]
               if e["resource"]["resourceType"] == "Observation"]
        assert len(obs) >= 1

    def test_includes_incapacity_observation(self):
        patient = _make_patient()
        visit = _make_visit(with_incapacity=True)
        bundle = build_rda_consulta(patient, visit)
        obs = [e for e in bundle["entry"]
               if e["resource"]["resourceType"] == "Observation"]
        assert len(obs) >= 1

    def test_no_hash_references_remaining(self):
        import json
        patient = _make_patient(with_allergies=True)
        visit = _make_visit(with_diagnosis=True, with_risk_factors=True)
        bundle = build_rda_consulta(patient, visit)
        assert "\"#" not in json.dumps(bundle)

    def test_location_included_when_provider_present(self):
        patient = _make_patient()
        visit = _make_visit(with_provider=True)
        bundle = build_rda_consulta(patient, visit)
        types = [e["resource"]["resourceType"] for e in bundle["entry"]]
        assert "Location" in types


# ============================================================================
# CONVERT_TO_FHIR_RDA — DELTA LOGIC TESTS
# ============================================================================

class TestConvertToFhirRda:
    def test_first_sync_no_visits_generates_one_bundle(self):
        patient = _make_patient(with_visit=False)
        bundles, new_ids = convert_to_fhir_rda(
            patient,
            synced_encounter_ids=[],
            rda_paciente_already_sent=False,
        )
        assert len(bundles) == 1
        comp = bundles[0]["entry"][0]["resource"]
        assert comp["type"]["coding"][0]["code"] == "102089-0"  # RDA-Paciente
        assert new_ids == []

    def test_first_sync_one_visit_generates_two_bundles(self):
        patient = _make_patient(with_visit=True)
        bundles, new_ids = convert_to_fhir_rda(
            patient,
            synced_encounter_ids=[],
            rda_paciente_already_sent=False,
        )
        assert len(bundles) == 2
        assert len(new_ids) == 1

    def test_no_new_visits_already_sent_generates_zero_bundles(self):
        patient = _make_patient(with_visit=True)
        # H7: The single visit's encounterIdentifier is now in the synced set
        enc_id = patient.medicalHistory[0].encounterIdentifier
        bundles, new_ids = convert_to_fhir_rda(
            patient,
            synced_encounter_ids=[enc_id],
            rda_paciente_already_sent=True,
        )
        assert len(bundles) == 0
        assert new_ids == []

    def test_new_visit_added_generates_one_consulta(self):
        """H7: Second sync with 1 new visit and unchanged background → only 1 RDA-Consulta."""
        visit1 = _make_visit()
        visit2 = _make_visit()
        visit2.startDateTime = datetime(2026, 4, 10, 9, 0, 0)
        patient = _make_patient(visit_override=None)
        patient.medicalHistory = [visit1, visit2]

        # Only visit1's encounter ID has been synced
        bundles, new_ids = convert_to_fhir_rda(
            patient,
            synced_encounter_ids=[visit1.encounterIdentifier],
            rda_paciente_already_sent=True,
            background_data_changed=False,
        )
        # H1+H7: background unchanged → no RDA-Paciente; 1 new visit → 1 RDA-Consulta
        assert len(bundles) == 1
        assert len(new_ids) == 1
        assert new_ids[0] == visit2.encounterIdentifier

    def test_background_change_regenerates_rda_paciente(self):
        """H1: Changed background triggers RDA-Paciente even without new visits."""
        patient = _make_patient(with_visit=True)
        enc_id = patient.medicalHistory[0].encounterIdentifier
        bundles, new_ids = convert_to_fhir_rda(
            patient,
            synced_encounter_ids=[enc_id],
            rda_paciente_already_sent=True,
            background_data_changed=True,  # H1: background data hash changed
        )
        assert len(bundles) == 1  # Only RDA-Paciente (no new visits)
        assert new_ids == []



# ============================================================================
# Optional parts of a visit and an address
# ============================================================================

def _resource_types(bundle):
    return [e["resource"]["resourceType"] for e in bundle["entry"]]


def test_visit_without_practitioner_has_no_practitioner_resource():
    visit = _make_visit(with_practitioner=False)
    bundle = build_rda_consulta(_make_patient(visit_override=visit), visit)

    assert "Practitioner" not in _resource_types(bundle)
    encounter = next(e["resource"] for e in bundle["entry"]
                     if e["resource"]["resourceType"] == "Encounter")
    assert "participant" not in encounter


def test_visit_without_diagnoses_leaves_the_encounter_without_them():
    """FHIR forbids empty arrays: no diagnosis means no Encounter.diagnosis."""
    visit = _make_visit(with_diagnosis=False)
    bundle = build_rda_consulta(_make_patient(visit_override=visit), visit)

    encounter = next(e["resource"] for e in bundle["entry"]
                     if e["resource"]["resourceType"] == "Encounter")
    assert "diagnosis" not in encounter
    assert "Condition" not in _resource_types(bundle)


def test_payer_without_code_gives_an_empty_payer_section():
    visit = _make_visit()
    visit.payer = PayerInfo(name="EPS sin código")
    bundle = build_rda_consulta(_make_patient(visit_override=visit), visit)

    composition = bundle["entry"][0]["resource"]
    payer_section = next(s for s in composition["section"] if s["code"]["coding"][0]["code"] == "48768-6")
    assert "entry" not in payer_section or payer_section["entry"] == []
    orgs = [e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Organization"]
    assert all("EPS" not in (o.get("name") or "") for o in orgs)


def test_address_without_state_has_no_state():
    patient = _make_patient()
    patient.patientInfo.address.state = None

    address = _build_patient_resource(patient)["address"][0]

    assert "state" not in address
    assert address["city"] == "Cúcuta"


def test_fullurl_rewrite_keeps_existing_urls_and_unknown_references():
    """An entry without id keeps the fullUrl it has; a #ref to nothing stays."""
    bundle = {
        "entry": [
            {"fullUrl": "urn:uuid:given", "resource": {"resourceType": "Basic"}},
            {"resource": {"resourceType": "Patient", "id": "Patient-0"}},
            {"resource": {
                "resourceType": "Observation",
                "id": "Obs-0",
                "subject": {"reference": "#Patient-0"},
                "focus": [{"reference": "#Missing-0"}],
            }},
        ]
    }

    result = _assign_fullurls_and_rewrite_refs(bundle)

    assert result["entry"][0]["fullUrl"] == "urn:uuid:given"
    observation = result["entry"][2]["resource"]
    assert observation["subject"]["reference"] == result["entry"][1]["fullUrl"]
    assert observation["focus"][0]["reference"] == "#Missing-0"


def test_every_country_has_a_display_name():
    """_country_coding relies on it to always send Coding.display."""
    from app.services import iso3166

    assert all(name for _, _, _, name in iso3166._COUNTRIES)


# --- Displays and diagnosis roles as the RDA guide 1.0.3 has them (backend
# audit 2026-11-30, be-30nov26-displays-fhir-de-modalidad-y-rol-de-diagnostico) ---


def _encounter(bundle):
    return next(e["resource"] for e in bundle["entry"]
                if e["resource"]["resourceType"] == "Encounter")


def _diagnoses(n):
    return [
        DiagnosisItem(icd10Code="J06.9", icd11Code="CA0Z", description=f"Diagnóstico {i}")
        for i in range(n)
    ]


def test_the_main_diagnosis_and_the_comorbidities_follow_the_guide_slices():
    visit = _make_visit().model_copy(update={"diagnosis": _diagnoses(3)})

    entries = _encounter(build_rda_consulta(_make_patient(), visit))["diagnosis"]

    assert [(d["id"], d["rank"], d["use"]["coding"][0]["code"], d["use"]["coding"][0]["display"])
            for d in entries] == [
        ("MainDiagnosis", 1, "8319008", "diagnóstico primario"),
        ("Comorbidity-1", 2, "398192003", "comorbilidades"),
        ("Comorbidity-2", 3, "398192003", "comorbilidades"),
    ]
    assert "extension" in entries[0]  # the RIPS type of the principal diagnosis
    assert all("extension" not in d for d in entries[1:])


def test_the_encounter_lists_four_diagnoses_and_the_composition_all(caplog):
    import logging

    visit = _make_visit().model_copy(update={"diagnosis": _diagnoses(6)})
    logger = logging.getLogger("app.services.fhir_service")
    logger.addHandler(caplog.handler)  # the app's logging config does not propagate
    caplog.set_level(logging.WARNING, logger="app.services.fhir_service")
    try:
        bundle = build_rda_consulta(_make_patient(), visit)
    finally:
        logger.removeHandler(caplog.handler)

    assert [d["id"] for d in _encounter(bundle)["diagnosis"]] == [
        "MainDiagnosis", "Comorbidity-1", "Comorbidity-2", "Comorbidity-3",
    ]
    conditions = [e for e in bundle["entry"] if e["resource"]["resourceType"] == "Condition"]
    assert len(conditions) == 6
    assert "Visit has 6 diagnoses; the Encounter lists the first 4" in caplog.text


@pytest.mark.parametrize("code, display", [
    ("01", "Intramural"),
    ("02", "Extramural unidad móvil"),
    ("03", "Extramural domiciliaria"),
    ("04", "Extramural jornada de salud"),
    ("05", "Extramural (atención pre hospitalaria o transporte asistencial)"),
    ("06", "Telemedicina interactiva"),
    ("07", "Telemedicina no interactiva"),
    ("08", "Telemedicina - Telexperticia"),
    ("09", "Telemedicina - Telemonitoreo"),
])
def test_modality_display_matches_the_guide(code, display):
    from app.schemas.patient import CareModality
    from app.services.fhir_service import _modality_display

    assert CareModality(code)  # every code the app may send has a display
    assert _modality_display(code) == display


def test_other_displays_match_the_guide():
    from types import SimpleNamespace

    from app.services.fhir_service import (
        _allergy_category_display,
        _doc_type_display,
        _gender_group_display,
        _service_group_display,
    )

    assert _gender_group_display(SimpleNamespace(value="03")) == "Indeterminado o Intersexual"
    assert _allergy_category_display(SimpleNamespace(value="04")) == (
        "Sustancia que entran en contacto con la piel"
    )
    assert _doc_type_display("TI") == "Tarjeta de Identidad"
    assert _service_group_display("02") == "Apoyo diagnóstico y complementación terapéutica"
