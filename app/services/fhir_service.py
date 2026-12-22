"""
FHIR RDA Service — Resolution 1888/2025 + RDA implementation guide 1.0.3

REWRITTEN v3.0 to match field-by-field with the official MinSalud Postman
collection v1.4 (InteropAPI_Minsalud_Sandbox_-_Prestadores_v_1_4).

Source of truth: JSON bodies from "enviar-rda-paciente" and
"enviar-rda-consulta-externa" in the Postman collection.

KEY CHANGES v2.0 → v3.0 (all verified against Postman):
  - Bundle: Added "language": "es-CO"
  - References: Changed from urn:uuid to #id-style (contained references)
  - Composition: Corrected LOINC codes, added confidentiality/attester/custodian/event
  - Patient: Colombian surname extensions, _city/_country/_gender extensions,
             active=true, deceasedBoolean=false, address.type="physical"
  - Organization IPS: Dual-coding with 2 identifiers (NIT + CodigoPrestador)
  - Practitioner: Dual-coding + Colombian surname extensions
  - AllergyIntolerance: TipoAlergia in code.coding (NOT extension), verificationStatus
  - RiskAssessment: Type in code.coding, description in code.text, status="registered"
  - Occupation Observation: SNOMED CT (184104002), NOT LOINC
  - Encounter: identifier, Location resource, diagnosis[].extension for type
  - Condition: category + verificationStatus per Postman
  - Section LOINC codes corrected for 4 sections
  - Incapacity: Observation (AttendanceAllowanceRDA) with SNOMED components
"""

import logging
import re
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from app.core.phi_sanitizer import safe_patient_ref
from app.core.timezone import reporting_timezone
from app.schemas.patient import (
    AllergyCategory,
    BiologicalSex,
    ChronicConditionItem,
    ColombianGenderGroup,
    DiagnosisType,
    DisabilityCategory,
    DischargeDisposition,
    Ethnicity,
    FamilyRelationship,
    GenderIdentity,
    IncapacityInfo,
    MedicalHistoryItem,
    MedicationRequestItem,
    MedicationStatementItem,
    PatientFullRecord,
    RiskFactorType,
)
from app.services import iso3166
from app.services.terminology import normalize_icd10, terminology

logger = logging.getLogger(__name__)

# ============================================================================
# CONSTANTS — FHIR System URIs (ALL verified against Postman v1.4)
# ============================================================================

FHIR_RDA_BASE = "https://fhir.minsalud.gov.co/rda"

# Patient demographics
SYSTEM_PERSON_ID = f"{FHIR_RDA_BASE}/CodeSystem/ColombianPersonIdentifier"
SYSTEM_ETHNICITY = f"{FHIR_RDA_BASE}/CodeSystem/ColombianEthnicGroup"
SYSTEM_DISABILITY = f"{FHIR_RDA_BASE}/CodeSystem/ColombianDisabilityClassification"
SYSTEM_GENDER_IDENTITY = f"{FHIR_RDA_BASE}/CodeSystem/ColombianGenderIdentity"
SYSTEM_GENDER_GROUP = f"{FHIR_RDA_BASE}/CodeSystem/ColombianGenderGroup"
SYSTEM_ZONE = f"{FHIR_RDA_BASE}/CodeSystem/ColombianResidenceZone"
SYSTEM_MUNICIPALITY = f"{FHIR_RDA_BASE}/CodeSystem/DIVIPOLA"
SYSTEM_COUNTRY = f"{FHIR_RDA_BASE}/CodeSystem/ISO31661"

# Encounter context
SYSTEM_MODALITY = f"{FHIR_RDA_BASE}/CodeSystem/ColombianTechModality"
SYSTEM_SERVICE_GROUP = f"{FHIR_RDA_BASE}/CodeSystem/GrupoServicios"
SYSTEM_ENVIRONMENT = f"{FHIR_RDA_BASE}/CodeSystem/EntornoAtencion"
SYSTEM_CAUSA_EXTERNA = f"{FHIR_RDA_BASE}/CodeSystem/RIPSCausaExternaVersion2"
SYSTEM_DIAG_TYPE = f"{FHIR_RDA_BASE}/CodeSystem/RIPSTipoDiagnosticoPrincipalVersion2"
SYSTEM_DIAG_ROLE = f"{FHIR_RDA_BASE}/CodeSystem/ColombianDiagnosisRole"
SYSTEM_DISCHARGE = f"{FHIR_RDA_BASE}/CodeSystem/CondicionyDestinoUsuarioEgreso"
SYSTEM_VIA_INGRESO = f"{FHIR_RDA_BASE}/CodeSystem/ViaIngreso"
SYSTEM_REPS_SERVICES = f"{FHIR_RDA_BASE}/CodeSystem/REPShealthcareServices"
SYSTEM_CUPS = f"{FHIR_RDA_BASE}/CodeSystem/CUPS"
SYSTEM_FINALIDAD_CONSULTA = f"{FHIR_RDA_BASE}/CodeSystem/RIPSFinalidadConsultaVersion2"

# Clinical terminologies
SYSTEM_FAMILY_REL = f"{FHIR_RDA_BASE}/CodeSystem/ParentescoAntecedente"
SYSTEM_OCCUPATION = f"{FHIR_RDA_BASE}/CodeSystem/CIUO88AC"
SYSTEM_INCAPACITY = f"{FHIR_RDA_BASE}/CodeSystem/ColombianLicenseScope"
SYSTEM_ALLERGY_CAT = f"{FHIR_RDA_BASE}/CodeSystem/TipoAlergia"
SYSTEM_RISK_FACTOR = f"{FHIR_RDA_BASE}/CodeSystem/FactorRiesgo"
SYSTEM_ORG_IDS = f"{FHIR_RDA_BASE}/CodeSystem/ColombianOrganizationIdentifiers"
SYSTEM_DCI = f"{FHIR_RDA_BASE}/CodeSystem/MipresINN"
SYSTEM_IUM = f"{FHIR_RDA_BASE}/CodeSystem/IUM"
SYSTEM_HEALTH_TECH_CAT = f"{FHIR_RDA_BASE}/CodeSystem/ColombianHealthTechnologyCategory"

# International terminologies
SYSTEM_CIE10 = "http://hl7.org/fhir/sid/icd-10"
SYSTEM_CIE11 = "http://hl7.org/fhir/sid/icd-11"
SYSTEM_LOINC = "http://loinc.org"
SYSTEM_SNOMED = "http://snomed.info/sct"
SYSTEM_UNITS = "http://unitsofmeasure.org"
SYSTEM_CONDITION_CLINICAL = "http://terminology.hl7.org/CodeSystem/condition-clinical"
SYSTEM_CONDITION_VER_STATUS = "http://terminology.hl7.org/CodeSystem/condition-ver-status"
SYSTEM_ALLERGY_CLINICAL = "http://terminology.hl7.org/CodeSystem/allergyintolerance-clinical"
SYSTEM_ALLERGY_VER_STATUS = "http://terminology.hl7.org/CodeSystem/allergyintolerance-verification"
SYSTEM_ACT_CODE = "http://terminology.hl7.org/CodeSystem/v3-ActCode"
SYSTEM_HL7_ID_TYPE = "http://terminology.hl7.org/CodeSystem/v2-0203"
SYSTEM_PARTICIPATION = "http://terminology.hl7.org/CodeSystem/v3-ParticipationType"
SYSTEM_CONFIDENTIALITY = "http://terminology.hl7.org/CodeSystem/v3-Confidentiality"
SYSTEM_CONDITION_CATEGORY = "http://terminology.hl7.org/CodeSystem/condition-category"

# NamingSystem URIs
NAMING_SYSTEM_RNEC = f"{FHIR_RDA_BASE}/NamingSystem/RNEC"
NAMING_SYSTEM_REPS = f"{FHIR_RDA_BASE}/NamingSystem/REPS"
NAMING_SYSTEM_ENCOUNTERS = f"{FHIR_RDA_BASE}/NamingSystem/Encounters"
# Fixed by BundleAmbulatoryRDA and BundlePatientStatementRDA (guide 1.0.3).
NAMING_SYSTEM_RDA = f"{FHIR_RDA_BASE}/NamingSystem/identifier-RDA"

# Extension URLs
EXT_BASE = f"{FHIR_RDA_BASE}/StructureDefinition"
EXT_FATHERS_FAMILY = f"{EXT_BASE}/ExtensionFathersFamilyName"
EXT_MOTHERS_FAMILY = f"{EXT_BASE}/ExtensionMothersFamilyName"
EXT_NATIONALITY = f"{EXT_BASE}/ExtensionPatientNationality"
EXT_ETHNICITY = f"{EXT_BASE}/ExtensionPatientEthnicity"
EXT_DISABILITY = f"{EXT_BASE}/ExtensionPatientDisability"
EXT_GENDER_IDENTITY = f"{EXT_BASE}/ExtensionPatientGenderIdentity"
EXT_BIOLOGICAL_GENDER = f"{EXT_BASE}/ExtensionBiologicalGender"
EXT_BIRTH_TIME = f"{EXT_BASE}/ExtensionBirthTime"
EXT_DIVIPOLA = f"{EXT_BASE}/ExtensionDivipolaMunicipality"
EXT_COUNTRY_CODE = f"{EXT_BASE}/ExtensionCountryCode"
EXT_RESIDENCE_ZONE = f"{EXT_BASE}/ExtensionResidenceZone"
EXT_DIAG_TYPE = f"{EXT_BASE}/ExtensionDiagnosisType"
EXT_DISCHARGE = f"{EXT_BASE}/ExtensionDischargeDisposition"
EXT_ENTRY_ROUTE = f"{EXT_BASE}/ExtensionEntryRoute"

# Profile canonical URLs
PROFILE_PATIENT = f"{EXT_BASE}/PatientRDA"
PROFILE_ORG_IPS = f"{EXT_BASE}/CareDeliveryOrganizationRDA"
PROFILE_ORG_EAPB = f"{EXT_BASE}/HealthBenefitPlanAdminOrganizationRDA"
PROFILE_PRACTITIONER = f"{EXT_BASE}/PractitionerRDA"
PROFILE_ENCOUNTER_AMB = f"{EXT_BASE}/EncounterAmbulatoryRDA"
PROFILE_CONDITION = f"{EXT_BASE}/ConditionRDA"
PROFILE_CONDITION_STMT = f"{EXT_BASE}/ConditionStatementRDA"
PROFILE_ALLERGY = f"{EXT_BASE}/AllergyIntoleranceRDA"
PROFILE_ALLERGY_STMT = f"{EXT_BASE}/AllergyIntoleranceStatementRDA"
PROFILE_FAMILY_HISTORY = f"{EXT_BASE}/FamilyMemberHistoryRDA"
PROFILE_COMPOSITION_PATIENT = f"{EXT_BASE}/CompositionPatientStatementRDA"
PROFILE_COMPOSITION_AMB = f"{EXT_BASE}/CompositionAmbulatoryRDA"
PROFILE_BUNDLE_PATIENT = f"{EXT_BASE}/BundlePatientStatementRDA"
PROFILE_BUNDLE_AMB = f"{EXT_BASE}/BundleAmbulatoryRDA"
PROFILE_MEDICATION_STMT = f"{EXT_BASE}/MedicationStatementRDA"
PROFILE_MEDICATION_REQ = f"{EXT_BASE}/MedicationRequestRDA"
PROFILE_OCCUPATION_OBS = f"{EXT_BASE}/PatientOccupationAtEncounterRDA"
PROFILE_ATTENDANCE_ALLOWANCE = f"{EXT_BASE}/AttendanceAllowanceRDA"
PROFILE_SERVICE_REQUEST = f"{EXT_BASE}/ServiceRequestRDA"
PROFILE_DOC_REFERENCE = f"{EXT_BASE}/DocumentReferenceEPIRDA"
PROFILE_RISK_FACTOR = f"{EXT_BASE}/RiskFactorRDA"
PROFILE_LOCATION = f"{EXT_BASE}/CareDeliveryLocationRDA"


# ============================================================================
# HELPERS
# ============================================================================

def _fhir_datetime(dt_obj) -> str:
    """
    FHIR ``dateTime`` for a clinical timestamp.

    Older app builds sent local wall-clock time without an offset (current
    ones send it; stored records keep both kinds). Appending "Z" (the
    previous behaviour) declared a 10:30 visit in Colombia as 10:30 UTC — five
    hours early, sometimes on the previous day — and turned a value that did
    carry ``-05:00`` into the invalid ``…-05:00Z``. A naive value is read in
    the reporting zone (as the statistics already do); an aware one is kept.
    """
    if not dt_obj:
        return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(dt_obj, datetime):
        if dt_obj.tzinfo is None:
            dt_obj = dt_obj.replace(tzinfo=reporting_timezone())
        return dt_obj.isoformat()
    if isinstance(dt_obj, date):
        return dt_obj.isoformat()
    return str(dt_obj)


def _sex_to_fhir(sex: BiologicalSex) -> str:
    return {"M": "male", "F": "female", "I": "other"}.get(sex.value, "unknown")


def _sex_to_gender_group(sex: BiologicalSex) -> ColombianGenderGroup:
    return {
        "M": ColombianGenderGroup.HOMBRE,
        "F": ColombianGenderGroup.MUJER,
        "I": ColombianGenderGroup.INDETERMINADO,
    }.get(sex.value, ColombianGenderGroup.INDETERMINADO)


def _gender_group_display(gg: ColombianGenderGroup) -> str:
    return {"01": "Hombre", "02": "Mujer", "03": "Indeterminado o Intersexual"}.get(
        gg.value, "Indeterminado o Intersexual"
    )


def _allergy_category_display(cat: AllergyCategory) -> str:
    return {
        "01": "Medicamento", "02": "Alimento", "03": "Sustancia del ambiente",
        "04": "Sustancia que entran en contacto con la piel", "05": "Picadura de insectos", "06": "Otra",
    }.get(cat.value, "Otra")


_RELATIONSHIP_DISPLAYS = {"01": "Padres", "02": "Hermanos", "03": "Tíos", "04": "Abuelos"}


def _family_rel_display(rel: FamilyRelationship) -> str:
    return _RELATIONSHIP_DISPLAYS.get(rel.value, "Otro")


def _diag_type_display(dt: DiagnosisType) -> str:
    return {
        "01": "Impresión Diagnóstica", "02": "Confirmado Nuevo", "03": "Confirmado Repetido",
    }.get(dt.value, "Impresión Diagnóstica")


def _risk_factor_display(rf_type: RiskFactorType) -> str:
    return {
        "01": "Químicos", "02": "Físicos", "03": "Biomecánicos",
        "04": "Psicosociales", "05": "Biológicos", "06": "Otro",
    }.get(rf_type.value, "Otro")


def _zone_display(code: str) -> str:
    return {"01": "Urbana", "02": "Rural"}.get(code, "Urbana")


# Displays of the guide's code systems; each extension requires one.
_ETHNICITY_DISPLAYS = {
    Ethnicity.INDIGENA: "Indigena",
    Ethnicity.ROM: "ROM (Gitano)",
    Ethnicity.RAIZAL: "Raizal (Archipielago San Andrés y Providencia)",
    Ethnicity.PALENQUERO: "Palenquero de San Basilio",
    Ethnicity.NEGRO_AFROCOLOMBIANO: "Negro(a) o mulato(a) o afrocolombiano(a) o afrodescendiente",
    Ethnicity.OTRAS_ETNIAS: "Otras etnias",
    Ethnicity.NINGUNA: "Ninguna de las anteriores",
}

_DISABILITY_DISPLAYS = {
    DisabilityCategory.FISICA: "Discapacidad física",
    DisabilityCategory.VISUAL: "Discapacidad visual",
    DisabilityCategory.AUDITIVA: "Discapacidad auditiva",
    DisabilityCategory.INTELECTUAL: "Discapacidad intelectual",
    DisabilityCategory.SICOSOCIAL: "Discapacidad sicosocial",
    DisabilityCategory.SORDOCEGUERA: "Sordoceguera",
    DisabilityCategory.MULTIPLE: "Discapacidad múltiple",
    DisabilityCategory.SIN_DISCAPACIDAD: "Sin discapacidad",
}

_GENDER_IDENTITY_DISPLAYS = {
    GenderIdentity.MASCULINO: "Masculino",
    GenderIdentity.FEMENINO: "Femenino",
    GenderIdentity.TRANSGENERO: "Transgénero",
    GenderIdentity.NEUTRO: "Neutro",
    GenderIdentity.NO_DECLARA: "No lo declara",
}

#: HWB's discharge codes are its own; the guide's CondicionyDestinoUsuarioEgreso
#: uses the same numbers for other things. Sent as they were, "Alta médica"
#: (04) reached the RDA as "REFERIDO A OTRA INSTITUCION".
_DISCHARGE_TO_GUIDE = {
    DischargeDisposition.ALTA_VOLUNTARIA: ("01", "PACIENTE CON DESTINO A SU DOMICILIO"),
    DischargeDisposition.PACIENTE_MUERTO: ("02", "PACIENTE MUERTO"),
    DischargeDisposition.REMITIDO: ("04", "REFERIDO A OTRA INSTITUCION"),
    DischargeDisposition.ALTA_MEDICA: ("01", "PACIENTE CON DESTINO A SU DOMICILIO"),
}


def _doc_type_display(code: str) -> str:
    return {
        "CC": "Cédula ciudadanía", "TI": "Tarjeta de Identidad",
        "RC": "Registro civil", "CE": "Cédula de extranjería",
        "PA": "Pasaporte", "CN": "Certificado de nacido vivo",
        "CD": "Carné diplomático", "SC": "Salvoconducto de permanencia",
        "PE": "Permiso Especial de Permanencia", "PT": "Permiso Temporal de Permanencia",
        "PPT": "Permiso por protección temporal", "DE": "Documento Extranjero",
        "AS": "Adulto sin identificar", "MS": "Menor sin identificar",
        "SI": "Sin identificación",
    }.get(code, code)


def _modality_display(code: str) -> str:
    # CodeSystem ColombianTechModality of the RDA guide 1.0.3; the codes are
    # CareModality's (Res. 866/2021 Elem. 18.1).
    return {
        "01": "Intramural",
        "02": "Extramural unidad móvil",
        "03": "Extramural domiciliaria",
        "04": "Extramural jornada de salud",
        "05": "Extramural (atención pre hospitalaria o transporte asistencial)",
        "06": "Telemedicina interactiva",
        "07": "Telemedicina no interactiva",
        "08": "Telemedicina - Telexperticia",
        "09": "Telemedicina - Telemonitoreo",
    }.get(code, "")


def _service_group_display(code: str) -> str:
    return {"01": "Consulta externa", "02": "Apoyo diagnóstico y complementación terapéutica",
            "03": "Internación", "04": "Quirúrgico", "05": "Atención inmediata"}.get(code, "")


def _environment_display(code: str) -> str:
    return {"01": "Hogar", "02": "Comunitario", "03": "Escolar",
            "04": "Laboral", "05": "Institucional"}.get(code, "")


def _ref(resource_id: str) -> str:
    """Build a #id reference. Post-processing will rewrite to urn:uuid for GCP."""
    return f"#{resource_id}"


def _assign_fullurls_and_rewrite_refs(bundle: Dict[str, Any]) -> Dict[str, Any]:
    """
    Post-process a Bundle for GCP Healthcare API compatibility.

    1. Assigns a urn:uuid fullUrl to each entry based on resource.id.
    2. Rewrites all #id references to the corresponding urn:uuid.
    3. Keeps resource.id intact (MinSalud needs it).

    This makes Bundles dual-compatible: GCP resolves via fullUrl/reference,
    MinSalud resolves via resource.id / #id.
    """
    import uuid as _uuid

    # Step 1: Build id → urn:uuid mapping and assign fullUrls
    id_to_urn: Dict[str, str] = {}
    for entry in bundle.get("entry", []):
        resource = entry.get("resource", {})
        res_id = resource.get("id")
        if res_id:
            urn = f"urn:uuid:{_uuid.uuid4()}"
            id_to_urn[res_id] = urn
            entry["fullUrl"] = urn
        elif "fullUrl" not in entry:
            entry["fullUrl"] = f"urn:uuid:{_uuid.uuid4()}"

    # Step 2: Rewrite all #id references to urn:uuid
    def _rewrite(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k == "reference" and isinstance(v, str) and v.startswith("#"):
                    ref_id = v[1:]  # strip "#"
                    if ref_id in id_to_urn:
                        obj[k] = id_to_urn[ref_id]
                else:
                    _rewrite(v)
        elif isinstance(obj, list):
            for item in obj:
                _rewrite(item)

    _rewrite(bundle)
    return bundle


# ============================================================================
# RESOURCE AND BUNDLE IDS
# ============================================================================

# Namespace of every id derived below. Changing it changes every id, so a
# bundle sent before the change would no longer be recognised as the same one.
HWB_FHIR_ID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "urn:hwb:fhir-ids")

# FHIR R4 id: [A-Za-z0-9\-\.]{1,64}. The FHIR Store rejects the whole bundle
# when one of its resources has another id.
FHIR_ID_PATTERN = re.compile(r"[A-Za-z0-9\-.]{1,64}")


def _fhir_id(kind: str, *parts: str) -> str:
    """
    A valid FHIR id for ``kind`` that does not carry the text it comes from.

    Documents and codes are typed by people (a practitioner may write "1023
    456 789"), and a space, a slash or more than 64 characters made the FHIR
    Store reject the bundle on every retry. The value stays readable in the
    resource's ``identifier``; the id only has to be valid and the same every
    time for the same value.
    """
    return str(uuid.uuid5(HWB_FHIR_ID_NAMESPACE, "|".join((kind, *parts))))


def _patient_id(patient: PatientFullRecord) -> str:
    ident = patient.patientInfo.identification
    return _fhir_id("Patient", ident.documentType.value, ident.documentNumber)


def _practitioner_id(pract) -> str:
    return _fhir_id("Practitioner", pract.documentType.value, pract.documentNumber)


def _provider_id(provider) -> str:
    return _fhir_id("Organization", "REPS", provider.repsCode)


def _payer_id(payer) -> str:
    return _fhir_id("Organization", "EAPB", payer.code)


def _location_seat(provider) -> str:
    return provider.locationSeatCode or f"{provider.repsCode}-01"


def rda_paciente_bundle_id(patient_id: str, background_hash: str, seq: int = 0) -> str:
    """
    The same background sent again before the Store accepted it is the same
    document. ``seq`` counts the ones accepted: without it, removing an allergy
    added by mistake gave the id of the first document, the Store kept that one
    and its latest RDA still had the allergy. The first keeps the id it had
    before ``seq`` existed.
    """
    sent_before = [str(seq)] if seq else []
    return _fhir_id("Bundle", "rda-paciente", patient_id, background_hash, *sent_before)


def rda_consulta_bundle_id(encounter_identifier: str) -> str:
    """One RDA-Consulta per encounter, however many times it is sent."""
    return _fhir_id("Bundle", "rda-consulta", encounter_identifier)


def invalid_resource_ids(bundle: Dict[str, Any]) -> List[str]:
    """resourceType of every entry whose id is not a valid FHIR id."""
    return [
        str(entry.get("resource", {}).get("resourceType"))
        for entry in bundle.get("entry", [])
        if "id" in entry.get("resource", {})
        and not FHIR_ID_PATTERN.fullmatch(str(entry["resource"]["id"]))
    ]


# ============================================================================
# SECTION & BUNDLE SHELL BUILDERS
# ============================================================================

def _build_section(title: str, code_system: str, code_code: str,
                   code_display: str, refs: List[Dict[str, Any]]) -> Dict[str, Any]:
    section: Dict[str, Any] = {
        "title": title,
        "code": {"coding": [{"system": code_system, "code": code_code, "display": code_display}]},
    }
    if refs:
        section["entry"] = refs
    else:
        section["emptyReason"] = {
            "coding": [{"system": "http://terminology.hl7.org/CodeSystem/list-empty-reason",
                        "code": "nilknown", "display": "Nil Known"}]
        }
        section["text"] = {
            "status": "empty",
            "div": '<div xmlns="http://www.w3.org/1999/xhtml">No hay información disponible.</div>'
        }
    return section


def _build_bundle_shell(bundle_id: str, profile: str, timestamp: str,
                        composition_entry: Dict, resource_entries: List[Dict]) -> Dict[str, Any]:
    return {
        "resourceType": "Bundle",
        "id": bundle_id,
        "language": "es-CO",
        "identifier": {"system": NAMING_SYSTEM_RDA, "value": bundle_id},
        "meta": {"profile": [profile]},
        "type": "document",
        "timestamp": timestamp,
        "entry": [composition_entry] + resource_entries,
    }


# ============================================================================
# RESOURCE BUILDERS — Patient
# ============================================================================

def _country_coding(code: Optional[str], *, field: str) -> Optional[Dict[str, Any]]:
    """
    Build the Coding for a country-valued extension, or None when unmappable.

    The RDA guide binds both ExtensionPatientNationality and ExtensionCountryCode
    to a value set of ISO 3166-1 *numeric* codes with `required` strength, while
    the app stores alpha-3. The conversion happens here and nowhere else, so the
    internal model and the NFC payloads already written to patient devices
    stay untouched.

    An unrecognised code yields None so the caller omits the extension entirely.
    That trades a missing must-support element for a bundle that does not violate
    a required binding, and it means a bad country code never blocks a patient's
    clinical record from syncing. A bare country code carries no PHI, so it is
    safe to log.
    """
    numeric = iso3166.to_numeric(code)
    if numeric is None:
        logger.warning(
            "Unmappable ISO 3166-1 country code %r in %s; omitting extension.",
            code,
            field,
        )
        return None

    coding: Dict[str, Any] = {"system": SYSTEM_COUNTRY, "code": numeric}
    display = iso3166.display_for(numeric)
    # Always true today: to_numeric only returns codes of the table, and every
    # one has a name (test_every_country_has_a_display_name). Kept so a nameless
    # row added later gives no empty display.
    if display:  # pragma: no branch
        coding["display"] = display
    return coding


def _build_patient_resource(patient: PatientFullRecord) -> Dict[str, Any]:
    pi = patient.patientInfo
    ident = pi.identification
    pat_id = _patient_id(patient)

    patient_extensions: List[Dict[str, Any]] = []
    nationality_coding = _country_coding(
        pi.nationalityCode, field="patientInfo.nationalityCode"
    )
    if nationality_coding is not None:
        patient_extensions.append(
            {"url": EXT_NATIONALITY, "valueCoding": nationality_coding}
        )

    resource: Dict[str, Any] = {
        "resourceType": "Patient",
        "id": pat_id,
        "meta": {"profile": [PROFILE_PATIENT]},
        "extension": patient_extensions,
        "identifier": [
            {
                "type": {
                    "coding": [
                        {"system": SYSTEM_HL7_ID_TYPE, "code": "PN", "display": "Person number"},
                        {"system": SYSTEM_PERSON_ID, "code": ident.documentType.value,
                         "display": _doc_type_display(ident.documentType.value)},
                    ]
                },
                "id": "NationalPersonIdentifier-0",
                "use": "official",
                "system": NAMING_SYSTEM_RNEC,
                "value": ident.documentNumber,
            }
        ],
        "active": True,
        "gender": _sex_to_fhir(pi.biologicalSex),
        "birthDate": pi.dob.isoformat(),
        "deceasedBoolean": False,
    }

    # --- Name (Colombian surname extensions) ---
    family_value = pi.firstLastName
    if pi.secondLastName:
        family_value = f"{pi.firstLastName} {pi.secondLastName}"

    family_exts = [{"url": EXT_FATHERS_FAMILY, "valueString": pi.firstLastName}]
    if pi.secondLastName:
        family_exts.append({"url": EXT_MOTHERS_FAMILY, "valueString": pi.secondLastName})

    resource["name"] = [{
        "given": [g for g in [pi.firstName, pi.secondName] if g],
        "use": "official",
        "family": family_value,
        "_family": {"extension": family_exts},
    }]

    # --- Address (_city, _country, extension for zone) ---
    # Municipality, country and zone only: PatientRDA (guide 1.0.3) allows no
    # street, department or postal code. They stay in the database; the DIVIPOLA
    # code of the municipality already says the department.
    addr = pi.address
    fhir_addr: Dict[str, Any] = {
        "id": "HomeAddress-0",
        "use": "home",
        "type": "physical",
        "city": addr.city,
    }
    if addr.cityCode:
        fhir_addr["_city"] = {
            "extension": [{
                "url": EXT_DIVIPOLA,
                "valueCoding": {"code": addr.cityCode, "system": SYSTEM_MUNICIPALITY},
            }]
        }
    fhir_addr["country"] = addr.countryName or "Colombia"
    country_coding = _country_coding(addr.country, field="address.country")
    if country_coding is not None:
        fhir_addr["_country"] = {
            "extension": [
                {"url": EXT_COUNTRY_CODE, "valueCoding": country_coding},
            ]
        }
    if addr.zone:
        fhir_addr["extension"] = [{
            "url": EXT_RESIDENCE_ZONE,
            "valueCoding": {
                "system": SYSTEM_ZONE,
                "code": addr.zone.value,
                "display": _zone_display(addr.zone.value),
            },
        }]
    resource["address"] = [fhir_addr]

    # --- _gender extension (ColombianGenderGroup) ---
    gg = _sex_to_gender_group(pi.biologicalSex)
    resource["_gender"] = {
        "extension": [{
            "url": EXT_BIOLOGICAL_GENDER,
            "valueCoding": {
                "system": SYSTEM_GENDER_GROUP,
                "code": gg.value,
                "display": _gender_group_display(gg),
            },
        }]
    }

    # --- Additional patient extensions ---
    if pi.ethnicity:
        resource["extension"].append({
            "url": EXT_ETHNICITY,
            "valueCoding": {"system": SYSTEM_ETHNICITY, "code": pi.ethnicity.value,
                            "display": _ETHNICITY_DISPLAYS[pi.ethnicity]},
        })
    if pi.disabilityCategory:
        resource["extension"].append({
            "url": EXT_DISABILITY,
            "valueCoding": {"system": SYSTEM_DISABILITY, "code": pi.disabilityCategory.value,
                            "display": _DISABILITY_DISPLAYS[pi.disabilityCategory]},
        })
    if pi.genderIdentity:
        resource["extension"].append({
            "url": EXT_GENDER_IDENTITY,
            "valueCoding": {"system": SYSTEM_GENDER_IDENTITY, "code": pi.genderIdentity.value,
                            "display": _GENDER_IDENTITY_DISPLAYS[pi.genderIdentity]},
        })

    # No Patient.contact: PatientRDA (guide 1.0.3) allows none, so the
    # guardians stay in the database and on the devices, not in the RDA
    # (product decision 2026-12-11).

    return resource


# ============================================================================
# RESOURCE BUILDERS — Organization, Practitioner, Location
# ============================================================================

def _build_organization_ips(provider) -> Optional[Dict[str, Any]]:
    if not provider:
        return None
    nit = provider.nitNumber or "Desconocido"
    return {
        "resourceType": "Organization",
        "id": _provider_id(provider),
        "meta": {"profile": [PROFILE_ORG_IPS]},
        "identifier": [
            {
                "id": "TaxIdentifier-0",
                "use": "official",
                "type": {
                    "coding": [
                        {"system": SYSTEM_HL7_ID_TYPE, "code": "TAX", "display": "Tax ID number"},
                        {"system": SYSTEM_ORG_IDS, "code": "NIT",
                         "display": "Número de Identificación Tributaria"},
                    ]
                },
                "value": nit,
            },
            {
                "id": "HealthcareProviderIdentifier-0",
                "use": "official",
                "type": {
                    "coding": [
                        {"system": SYSTEM_HL7_ID_TYPE, "code": "PRN", "display": "Provider number"},
                        {"system": SYSTEM_ORG_IDS, "code": "CodigoPrestador",
                         "display": "Código de habilitación de prestador de servicios de salud"},
                    ]
                },
                "system": NAMING_SYSTEM_REPS,
                "value": provider.repsCode,
            },
        ],
        "active": True,
        "name": provider.name,
    }


def _build_organization_eapb(payer) -> Optional[Dict[str, Any]]:
    if not payer or not payer.code:
        return None
    return {
        "resourceType": "Organization",
        "id": _payer_id(payer),
        "identifier": [{"use": "official", "value": payer.code}],
        "name": payer.name or "",
    }


def _build_practitioner(pract, pract_id: str) -> Optional[Dict[str, Any]]:
    if not pract:
        return None

    if pract.firstLastName:
        family_val = pract.firstLastName
        if pract.secondLastName:
            family_val = f"{pract.firstLastName} {pract.secondLastName}"
        family_exts = [{"url": EXT_FATHERS_FAMILY, "valueString": pract.firstLastName}]
        if pract.secondLastName:
            family_exts.append({"url": EXT_MOTHERS_FAMILY, "valueString": pract.secondLastName})
        given = [g for g in [pract.firstName, pract.secondName] if g]
        name_entry: Dict[str, Any] = {
            "use": "official",
            "family": family_val,
            "_family": {"extension": family_exts},
            "given": given if given else [pract.name.split()[0]] if pract.name else [],
        }
    else:
        parts = pract.name.split() if pract.name else [""]
        name_entry = {"use": "official", "family": parts[-1] if parts else "",
                      "given": parts[:-1] if len(parts) > 1 else parts}

    return {
        "resourceType": "Practitioner",
        "id": pract_id,
        "meta": {"profile": [PROFILE_PRACTITIONER]},
        "identifier": [{
            "id": "NationalPersonIdentifier-0",
            "use": "official",
            "type": {
                "coding": [
                    {"system": SYSTEM_HL7_ID_TYPE, "code": "PN", "display": "Person number"},
                    {"system": SYSTEM_PERSON_ID, "code": pract.documentType.value,
                     "display": _doc_type_display(pract.documentType.value)},
                ]
            },
            "value": pract.documentNumber,
        }],
        "active": True,
        "name": [name_entry],
    }


def _build_location(provider) -> Optional[Dict[str, Any]]:
    if not provider:
        return None
    seat = _location_seat(provider)
    return {
        "resourceType": "Location",
        "id": _fhir_id("Location", "REPS", seat),
        "meta": {"profile": [PROFILE_LOCATION]},
        "identifier": [{"use": "official", "system": NAMING_SYSTEM_REPS, "value": seat}],
        "status": "active",
        "name": provider.name,
        "managingOrganization": {"reference": _ref(_provider_id(provider))},
    }


# ============================================================================
# RESOURCE BUILDERS — Encounter
# ============================================================================

def _build_encounter(
    visit: MedicalHistoryItem,
    patient_id: str,
    org_id: Optional[str],
    pract_id: Optional[str],
    location_id: Optional[str],
    encounter_id: str,
) -> Dict[str, Any]:
    enc_types: List[Dict[str, Any]] = [
        {"coding": [{"system": SYSTEM_MODALITY, "code": visit.careModality.value,
                      "display": _modality_display(visit.careModality.value)}]},
        {"coding": [{"system": SYSTEM_SERVICE_GROUP, "code": visit.serviceGroup.value,
                      "display": _service_group_display(visit.serviceGroup.value)}]},
    ]
    if visit.healthcareServiceCode:
        enc_types.append({"coding": [{"system": SYSTEM_REPS_SERVICES,
                                       "code": visit.healthcareServiceCode,
                                       "display": visit.healthcareServiceDisplay or ""}]})
    enc_types.append({"coding": [{"system": SYSTEM_ENVIRONMENT,
                                   "code": visit.careEnvironment.value,
                                   "display": _environment_display(visit.careEnvironment.value)}]})

    enc: Dict[str, Any] = {
        "resourceType": "Encounter",
        "id": encounter_id,
        "meta": {"profile": [PROFILE_ENCOUNTER_AMB]},
        "identifier": [{
            "id": "EncounterIdentifier",
            "use": "usual",
            "system": NAMING_SYSTEM_ENCOUNTERS,
            "value": visit.encounterIdentifier or f"ENC-{encounter_id}",
        }],
        "status": "finished",
        "class": {"system": SYSTEM_ACT_CODE, "code": "AMB", "display": "ambulatory"},
        "type": enc_types,
        "subject": {"reference": _ref(patient_id)},
        "period": {"start": _fhir_datetime(visit.startDateTime)},
    }

    if visit.endDateTime:
        enc["period"]["end"] = _fhir_datetime(visit.endDateTime)

    if visit.cupsCode:
        enc["serviceType"] = {"coding": [{"system": SYSTEM_CUPS, "code": visit.cupsCode,
                                           "display": visit.cupsDisplay or ""}]}

    if pract_id:
        enc["participant"] = [{
            "id": "AttenderPhysician",
            "type": [{"coding": [{"system": SYSTEM_PARTICIPATION, "code": "ATND", "display": "attender"}]}],
            "individual": {"reference": _ref(pract_id)},
        }]
    elif visit.physician:
        enc["participant"] = [{"individual": {"display": visit.physician}}]

    if visit.externalCause:
        enc["reasonCode"] = [{"coding": [{"system": SYSTEM_CAUSA_EXTERNA,
                                           "code": visit.externalCause,
                                           "display": visit.externalCauseDisplay or ""}]}]

    enc_extensions: List[Dict[str, Any]] = []
    if visit.dischargeDisposition:
        code, display = _DISCHARGE_TO_GUIDE[visit.dischargeDisposition]
        enc_extensions.append({
            "url": EXT_DISCHARGE,
            "extension": [{"url": "DispositionCode",
                           "valueCoding": {"system": SYSTEM_DISCHARGE,
                                           "code": code, "display": display}}],
        })
    if visit.entryRoute:
        enc_extensions.append({
            "url": EXT_ENTRY_ROUTE,
            "valueCoding": {"system": SYSTEM_VIA_INGRESO, "code": visit.entryRoute},
        })
    if enc_extensions:
        enc["extension"] = enc_extensions

    if location_id:
        enc["location"] = [{"location": {"reference": _ref(location_id)}}]
    elif visit.location:
        enc["location"] = [{"location": {"display": visit.location}}]

    if org_id:
        enc["serviceProvider"] = {"reference": _ref(org_id)}

    return enc


# ============================================================================
# RESOURCE BUILDERS — Clinical resources
# ============================================================================

def _icd_coding(icd10: str, icd11: Optional[str], fallback_display: Optional[str]) -> List[Dict[str, Any]]:
    """
    CIE-10 (and CIE-11) codings of a condition.

    The display is the catalog's name for the code, so it always matches the
    code (backend audit 2026-11-04: the LLM described H669 as "Otitis media
    aguda"). The clinician's or the LLM's own wording goes in ``code.text``.
    The code is sent without separators, as the IHCE catalog writes it.

    The CIE-11 coding is optional in the guide, but its display is not: a code
    the catalog does not have is left out. It stays in the database.
    """
    code10 = normalize_icd10(icd10)
    coding: List[Dict[str, Any]] = [{
        "system": SYSTEM_CIE10,
        "code": code10,
        "display": terminology.get_icd10_display(code10) or fallback_display or "",
    }]
    display11 = terminology.get_icd11_display(icd11) if icd11 else None
    if display11:
        coding.append({"system": SYSTEM_CIE11, "code": icd11, "display": display11})
    return coding


#: EncounterAmbulatoryRDA (guide 1.0.3) slices Encounter.diagnosis by rank,
#: closed: MainDiagnosis (rank 1, ColombianDiagnosisRole 8319008) and
#: Comorbidity-1..3 (ranks 2-4, 398192003). No more than four fit; every
#: diagnosis still gets its Condition in the composition.
MAX_ENCOUNTER_DIAGNOSES = 4


def _encounter_diagnosis(index: int, condition_id: str,
                         diagnosis_type: DiagnosisType) -> Dict[str, Any]:
    """Encounter.diagnosis entry ``index`` (0-based), as the guide's slices say."""
    if index == 0:
        return {
            "id": "MainDiagnosis",
            # The RIPS type is the principal diagnosis's (TipoDiagnosticoPrincipal).
            "extension": [{
                "url": EXT_DIAG_TYPE,
                "valueCoding": {"system": SYSTEM_DIAG_TYPE, "code": diagnosis_type.value,
                                "display": _diag_type_display(diagnosis_type)},
            }],
            "condition": {"reference": _ref(condition_id)},
            "use": {"coding": [{"system": SYSTEM_DIAG_ROLE, "code": "8319008",
                                "display": "diagnóstico primario"}]},
            "rank": 1,
        }
    return {
        "id": f"Comorbidity-{index}",
        "condition": {"reference": _ref(condition_id)},
        "use": {"coding": [{"system": SYSTEM_DIAG_ROLE, "code": "398192003",
                            "display": "comorbilidades"}]},
        "rank": index + 1,
    }


def _build_condition(diag, patient_id: str, cond_id: str) -> Dict[str, Any]:
    """
    A visit's diagnosis. ConditionRDA (guide 1.0.3) fixes verificationStatus
    to ``confirmed``, so every diagnosis goes as such, whoever coded it. The
    certainty the professional chose travels as the RIPS diagnosis type
    (01 impression, 02/03 confirmed) on Encounter.diagnosis; whether the code
    came from the AI stays in the database (``source``, ``model``), not in the
    RDA (product decision 2026-12-11).
    """
    coding = _icd_coding(diag.icd10Code, diag.icd11Code, diag.description)
    return {
        "resourceType": "Condition",
        "id": cond_id,
        "meta": {"profile": [PROFILE_CONDITION]},
        "clinicalStatus": {"coding": [{"code": "active", "system": SYSTEM_CONDITION_CLINICAL,
                                        "display": "Active"}]},
        "verificationStatus": {"coding": [{"system": SYSTEM_CONDITION_VER_STATUS,
                                            "code": "confirmed", "display": "Confirmed"}]},
        "category": [{"coding": [{"system": SYSTEM_CONDITION_CATEGORY,
                                   "code": "encounter-diagnosis",
                                   "display": "Encounter Diagnosis"}]}],
        "code": {"coding": coding, "text": diag.description},
        "subject": {"reference": _ref(patient_id)},
    }


def _build_condition_statement(cond: ChronicConditionItem, patient_id: str,
                                cond_id: str) -> Dict[str, Any]:
    resource: Dict[str, Any] = {
        "resourceType": "Condition",
        "id": cond_id,
        "meta": {"profile": [PROFILE_CONDITION_STMT]},
        "clinicalStatus": {"coding": [{"code": "active", "system": SYSTEM_CONDITION_CLINICAL,
                                        "display": "Active"}]},
        "verificationStatus": {"coding": [{"system": SYSTEM_CONDITION_VER_STATUS,
                                            "code": "unconfirmed", "display": "Unconfirmed"}]},
        "category": [{"coding": [{"system": SYSTEM_CONDITION_CATEGORY,
                                   "code": "encounter-diagnosis",
                                   "display": "Encounter Diagnosis"}]}],
        "subject": {"reference": _ref(patient_id)},
    }
    if cond.chronicCie10Code:
        coding = _icd_coding(
            cond.chronicCie10Code, cond.chronicCie11Code,
            cond.chronicCodedDisplay or cond.chronicDescription,
        )
        # code.text carries what the professional wrote; the coding is the
        # (possibly AI-suggested) interpretation of it.
        resource["code"] = {"coding": coding, "text": cond.chronicDescription}
    else:
        resource["code"] = {"text": cond.chronicDescription}
    return resource


def _build_allergy_statement(allergy, patient_id: str, a_id: str) -> Dict[str, Any]:
    """
    An allergy: its category and the name of the allergen. The guide's two
    allergy profiles (1.0.3) allow no reaction and no note, and define
    ``code.text`` as the allergen's name, so the reaction and the notes stay in
    the database, the app and the devices.
    """
    return {
        "resourceType": "AllergyIntolerance",
        "id": a_id,
        "meta": {"profile": [PROFILE_ALLERGY_STMT]},
        "clinicalStatus": {"coding": [{"system": SYSTEM_ALLERGY_CLINICAL,
                                        "code": "active", "display": "Active"}]},
        "verificationStatus": {"coding": [{"system": SYSTEM_ALLERGY_VER_STATUS,
                                            "code": "unconfirmed", "display": "Unconfirmed"}]},
        "code": {
            "coding": [{"system": SYSTEM_ALLERGY_CAT, "code": allergy.category.value,
                        "display": _allergy_category_display(allergy.category)}],
            "text": allergy.allergen,
        },
        "patient": {"reference": _ref(patient_id)},
    }


def _build_allergy_encounter(allergy, patient_id: str, encounter_id: str,
                              a_id: str) -> Dict[str, Any]:
    r = _build_allergy_statement(allergy, patient_id, a_id)
    r["meta"]["profile"] = [PROFILE_ALLERGY]
    r["encounter"] = {"reference": _ref(encounter_id)}
    r.pop("verificationStatus", None)
    return r


def _build_family_member_history(fh, patient_id: str, fmh_id: str) -> Dict[str, Any]:
    condition_code: Dict[str, Any] = {"text": fh.conditionDescription}
    if fh.conditionCie10Code:
        condition_code["coding"] = _icd_coding(
            fh.conditionCie10Code, fh.conditionCie11Code,
            fh.conditionCodedDisplay or fh.conditionDescription,
        )
    return {
        "resourceType": "FamilyMemberHistory",
        "id": fmh_id,
        "meta": {"profile": [PROFILE_FAMILY_HISTORY]},
        "status": "partial",
        "patient": {"reference": _ref(patient_id)},
        "relationship": {"coding": [{"system": SYSTEM_FAMILY_REL,
                                      "code": fh.relationship.value,
                                      "display": _family_rel_display(fh.relationship)}]},
        "condition": [{"code": condition_code}],
    }


def _build_medication_statement(med: MedicationStatementItem, patient_id: str,
                                 m_id: str) -> Dict[str, Any]:
    mc: Dict[str, Any] = {}
    if med.dciCode:
        mc["coding"] = [{"system": SYSTEM_DCI, "code": med.dciCode, "display": med.medicationName}]
    else:
        mc["text"] = med.medicationName
    r: Dict[str, Any] = {
        "resourceType": "MedicationStatement",
        "id": m_id,
        "meta": {"profile": [PROFILE_MEDICATION_STMT]},
        "status": med.status.value,
        "medicationCodeableConcept": mc,
        "subject": {"reference": _ref(patient_id)},
    }
    if med.dosage:
        r["dosage"] = [{"text": med.dosage}]
    if med.notes:
        r["note"] = [{"text": med.notes}]
    return r


def _build_medication_request(rx: MedicationRequestItem, patient_id: str,
                               encounter_id: str, pract_id: Optional[str],
                               rx_id: str, now: str) -> Dict[str, Any]:
    mc: Dict[str, Any] = {}
    codings = []
    if rx.dciCode:
        codings.append({"system": SYSTEM_DCI, "code": rx.dciCode, "display": rx.medicationName})
    if rx.iumCode:
        codings.append({"system": SYSTEM_IUM, "code": rx.iumCode})
    mc = {"coding": codings} if codings else {"text": rx.medicationName}

    r: Dict[str, Any] = {
        "resourceType": "MedicationRequest",
        "id": rx_id,
        "meta": {"profile": [PROFILE_MEDICATION_REQ]},
        "status": rx.status.value,
        "intent": rx.intent.value,
        "category": [{"coding": [{"system": SYSTEM_HEALTH_TECH_CAT, "code": "02",
                                   "display": "Medicamento con registro sanitario"}]}],
        "reportedBoolean": True,
        "medicationCodeableConcept": mc,
        "subject": {"reference": _ref(patient_id)},
        "encounter": {"reference": _ref(encounter_id)},
        "authoredOn": now,
    }
    if pract_id:
        r["requester"] = {"reference": _ref(pract_id)}
    parts = []
    if rx.dosage:
        parts.append(rx.dosage)
    if rx.frequency:
        parts.append(f"Frecuencia: {rx.frequency}")
    if rx.duration:
        parts.append(f"Duración: {rx.duration}")
    if rx.route:
        parts.append(f"Vía: {rx.route}")
    if parts:
        r["dosageInstruction"] = [{"text": ". ".join(parts)}]
    if rx.notes:
        r["note"] = [{"text": rx.notes}]
    return r


def _build_risk_assessment(rf, patient_id: str, encounter_id: str,
                            rf_id: str) -> Dict[str, Any]:
    return {
        "resourceType": "RiskAssessment",
        "id": rf_id,
        "meta": {"profile": [PROFILE_RISK_FACTOR]},
        "status": "registered",
        "code": {
            "coding": [{"system": SYSTEM_RISK_FACTOR, "code": rf.type.value,
                        "display": _risk_factor_display(rf.type)}],
            "text": rf.name,
        },
        "subject": {"reference": _ref(patient_id)},
        "encounter": {"reference": _ref(encounter_id)},
    }


def _build_occupation_obs(occ_code: str, occ_display: Optional[str],
                           patient_id: str, obs_id: str) -> Dict[str, Any]:
    vc: Dict[str, Any] = {"coding": [{"system": SYSTEM_OCCUPATION, "code": occ_code}]}
    if occ_display:
        vc["coding"][0]["display"] = occ_display
    return {
        "resourceType": "Observation",
        "id": obs_id,
        "meta": {"profile": [PROFILE_OCCUPATION_OBS]},
        "status": "final",
        "code": {
            "coding": [{"system": SYSTEM_SNOMED, "code": "184104002",
                        "display": "ocupación del paciente"}],
            "text": "Ocupación del paciente en el momento de la atención",
        },
        "subject": {"reference": _ref(patient_id)},
        "valueCodeableConcept": vc,
    }


def _build_attendance_allowance(incap: IncapacityInfo, patient_id: str,
                                 encounter_id: str, obs_id: str) -> Dict[str, Any]:
    components = [{
        "id": "LicenseScope",
        "code": {
            "coding": [{"system": SYSTEM_SNOMED, "code": "255590007", "display": "alcance"}],
            "text": "Incapacidad - Alcance de la incapacidad",
        },
        "valueCodeableConcept": {"coding": [{
            "system": SYSTEM_INCAPACITY, "code": incap.scope.value,
            "display": "Nueva" if incap.scope.value == "01" else "Prórroga",
        }]},
    }]
    if incap.maternityLeaveDays is not None:
        components.append({
            "id": "MaternityLicenseTime",
            "code": {
                "coding": [{"system": SYSTEM_SNOMED, "code": "410670007", "display": "tiempo"}],
                "text": "Días de licencia de maternidad",
            },
            "valueQuantity": {"value": incap.maternityLeaveDays, "unit": "días",
                              "system": SYSTEM_UNITS, "code": "d"},
        })
    return {
        "resourceType": "Observation",
        "id": obs_id,
        "meta": {"profile": [PROFILE_ATTENDANCE_ALLOWANCE]},
        "status": "final",
        "code": {
            "coding": [{"system": SYSTEM_SNOMED, "code": "160983005",
                        "display": "permiso de concurrencia"}],
            "text": "Datos incapacidad (SIPE – Sistema de Incapacidades y Prestaciones Economicas)",
        },
        "subject": {"reference": _ref(patient_id)},
        "encounter": {"reference": _ref(encounter_id)},
        "component": components,
    }


# ============================================================================
# BUNDLE BUILDERS — RDA-Paciente
# ============================================================================

def build_rda_paciente(
    patient: PatientFullRecord, background_hash: str = "", seq: int = 0
) -> Dict[str, Any]:
    """
    RDA-Paciente: Composition type LOINC 102089-0.
    Matches Postman "enviar-rda-paciente" field by field.

    ``background_hash`` (patient_service.compute_background_hash of the stored
    record) and ``seq`` (RDA-Paciente bundles accepted so far) are the bundle
    id: re-sending the same background is the same document, a changed
    background is a new one.
    """
    logger.debug("Building RDA-Paciente for patient %s", safe_patient_ref(patient.patientId))

    entries: List[Dict[str, Any]] = []
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    pat_id = _patient_id(patient)

    # Patient resource
    entries.append({"resource": _build_patient_resource(patient)})

    # Organization IPS (from first visit if available)
    org_id = None
    provider = None
    if patient.medicalHistory:
        provider = patient.medicalHistory[0].provider
    if provider:
        org_id = _provider_id(provider)
        entries.append({"resource": _build_organization_ips(provider)})

    # Practitioner (from first visit if available)
    pract_id = None
    pract = None
    if patient.medicalHistory:
        pract = patient.medicalHistory[0].practitioner
    if pract:
        pract_id = _practitioner_id(pract)
        entries.append({"resource": _build_practitioner(pract, pract_id)})

    # --- Sections ---
    sections = []
    idx = {"cond": 0, "allergy": 0, "fmh": 0, "medstmt": 0}

    # Section 1: Chronic conditions (ConditionStatementRDA)
    cond_refs = []
    if patient.backgroundHistory:
        for c in patient.backgroundHistory.chronicConditions:
            cid = f"Condition-{idx['cond']}" 
            idx["cond"] += 1
            entries.append({"resource": _build_condition_statement(c, pat_id, cid)})
            cond_refs.append({"reference": _ref(cid)})
    sections.append(_build_section(
        "Historial de diagnósticos de problemas de salud",
        SYSTEM_LOINC, "11450-4", "Problem list - Reported", cond_refs))

    # Section 2: Allergies (AllergyIntoleranceStatementRDA)
    allergy_refs = []
    for a in patient.allergies:
        aid = f"AllergyIntolerance-{idx['allergy']}" 
        idx["allergy"] += 1
        entries.append({"resource": _build_allergy_statement(a, pat_id, aid)})
        allergy_refs.append({"reference": _ref(aid)})
    sections.append(_build_section(
        "Historial de alergias, intolerancias y reacciones adversas",
        SYSTEM_LOINC, "48765-2", "Allergies and adverse reactions Document", allergy_refs))

    # Section 3: Medication history (MedicationStatementRDA)
    med_refs = []
    if patient.backgroundHistory and patient.backgroundHistory.medications:
        for m in patient.backgroundHistory.medications:
            mid = f"MedicationStatement-{idx['medstmt']}" 
            idx["medstmt"] += 1
            entries.append({"resource": _build_medication_statement(m, pat_id, mid)})
            med_refs.append({"reference": _ref(mid)})
    sections.append(_build_section(
        "Historial de medicamentos",
        SYSTEM_LOINC, "10160-0", "History of Medication use Narrative", med_refs))

    # Section 4: Family history (FamilyMemberHistoryRDA)
    fmh_refs = []
    if patient.backgroundHistory and patient.backgroundHistory.familyHistory:
        for fh in patient.backgroundHistory.familyHistory:
            fid = f"FamilyMemberHistory-{idx['fmh']}" 
            idx["fmh"] += 1
            entries.append({"resource": _build_family_member_history(fh, pat_id, fid)})
            fmh_refs.append({"reference": _ref(fid)})
    sections.append(_build_section(
        "Historial de antecedentes familiares",
        SYSTEM_LOINC, "10157-6", "History of family member diseases Narrative", fmh_refs))

    # --- Composition ---
    author_ref = _ref(pract_id) if pract_id else (_ref(org_id) if org_id else _ref(pat_id))
    composition: Dict[str, Any] = {
        "resource": {
            "resourceType": "Composition",
            "meta": {"profile": [PROFILE_COMPOSITION_PATIENT]},
            "status": "final",
            "type": {"coding": [{"system": SYSTEM_LOINC, "code": "102089-0",
                                  "display": "FHIR resource patient medical record"}]},
            "subject": {"reference": _ref(pat_id)},
            "date": now,
            "author": [{"reference": author_ref}],
            "title": "Resumen Digital de Atención en Salud - RDA de antecedentes manifestados por el paciente",
            "confidentiality": "N",
            "section": sections,
        }
    }
    # No attester: the guide allows only the patient as one, and it is optional.
    if org_id:
        composition["resource"]["custodian"] = {"reference": _ref(org_id)}

    # event with modality + service group + period (from first visit)
    if patient.medicalHistory:
        v0 = patient.medicalHistory[0]
        composition["resource"]["event"] = [{
            "code": [
                {"coding": [{"system": SYSTEM_MODALITY, "code": v0.careModality.value,
                              "display": _modality_display(v0.careModality.value)}]},
                {"coding": [{"system": SYSTEM_SERVICE_GROUP, "code": v0.serviceGroup.value,
                              "display": _service_group_display(v0.serviceGroup.value)}]},
            ],
            "period": {
                "start": _fhir_datetime(v0.startDateTime),
                "end": _fhir_datetime(v0.endDateTime) if v0.endDateTime else _fhir_datetime(v0.startDateTime),
            },
        }]

    bundle = _build_bundle_shell(
        bundle_id=rda_paciente_bundle_id(patient.patientId, background_hash, seq),
        profile=PROFILE_BUNDLE_PATIENT,
        timestamp=now, composition_entry=composition, resource_entries=entries)

    bundle = _assign_fullurls_and_rewrite_refs(bundle)
    logger.debug(f"RDA-Paciente bundle built with {len(bundle['entry'])} entries")
    return bundle


# ============================================================================
# BUNDLE BUILDERS — RDA-Consulta Externa
# ============================================================================

def build_rda_consulta(patient: PatientFullRecord,
                       visit: MedicalHistoryItem) -> Dict[str, Any]:
    """
    RDA-Consulta: Composition type LOINC 51845-6.
    Matches Postman "enviar-rda-consulta-externa" field by field.
    """
    logger.debug("Building RDA-Consulta for patient %s", safe_patient_ref(patient.patientId))

    entries: List[Dict[str, Any]] = []
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    pat_id = _patient_id(patient)

    # 1. Patient
    entries.append({"resource": _build_patient_resource(patient)})

    # 2. Organization IPS
    org_id = None
    location_id = None
    if visit.provider:
        org_id = _provider_id(visit.provider)
        entries.append({"resource": _build_organization_ips(visit.provider)})
        loc_resource = _build_location(visit.provider)
        # Always true: _build_location only returns None without a provider.
        if loc_resource:  # pragma: no branch
            location_id = loc_resource["id"]
            # Location added after Encounter below

    # 3. Practitioner
    pract_id = None
    if visit.practitioner:
        pract_id = _practitioner_id(visit.practitioner)
        entries.append({"resource": _build_practitioner(visit.practitioner, pract_id)})

    # 4. Encounter
    encounter_id = "Encounter-0"
    enc_resource = _build_encounter(visit, pat_id, org_id, pract_id, location_id, encounter_id)
    # Diagnoses will be attached below

    # --- Sections + clinical resources ---
    sections = []
    idx = {"cond": 0, "allergy": 0, "rf": 0, "rx": 0, "sr": 0, "obs": 0}

    # Section 1: Payer
    eapb_id = None
    payer_refs = []
    if visit.payer:
        eapb_r = _build_organization_eapb(visit.payer)
        if eapb_r:
            eapb_id = eapb_r["id"]
            entries.append({"resource": eapb_r})
            payer_refs.append({"reference": _ref(eapb_id)})
    sections.append(_build_section(
        "Entidad(es) responsable(s) por el plan de beneficios en salud (consulta)",
        SYSTEM_LOINC, "48768-6", "Payment sources Document", payer_refs))

    # Section 2: Otros datos demográficos — Occupation (SNOMED 184104002)
    occ_refs = []
    if visit.occupation:
        oid = f"Observation-{idx['obs']}" 
        idx["obs"] += 1
        entries.append({"resource": _build_occupation_obs(
            visit.occupation, visit.occupationDescription, pat_id, oid)})
        occ_refs.append({"reference": _ref(oid)})
    sections.append(_build_section(
        "Otros datos demográficos",
        SYSTEM_LOINC, "74208-0", "Demographic information + History of occupation Document",
        occ_refs))

    # Section 3: Incapacidad (AttendanceAllowanceRDA)
    incap_refs = []
    if visit.incapacity:
        iid = f"Observation-{idx['obs']}" 
        idx["obs"] += 1
        entries.append({"resource": _build_attendance_allowance(
            visit.incapacity, pat_id, encounter_id, iid)})
        incap_refs.append({"reference": _ref(iid)})
    sections.append(_build_section(
        "Datos incapacidad (SIPE – Sistema de Incapacidades y Prestaciones Economicas)",
        SYSTEM_LOINC, "105583-9", "Worker Sick leave form", incap_refs))

    # Section 4: Diagnoses
    diag_refs = []
    encounter_diagnoses = []
    for i, diag in enumerate(visit.diagnosis):
        cid = f"Condition-{idx['cond']}" 
        idx["cond"] += 1
        entries.append({"resource": _build_condition(diag, pat_id, cid)})
        diag_refs.append({"reference": _ref(cid)})
        if i < MAX_ENCOUNTER_DIAGNOSES:
            encounter_diagnoses.append(_encounter_diagnosis(i, cid, visit.diagnosisType))
    if len(visit.diagnosis) > MAX_ENCOUNTER_DIAGNOSES:
        logger.warning(
            "Visit has %d diagnoses; the Encounter lists the first %d",
            len(visit.diagnosis),
            MAX_ENCOUNTER_DIAGNOSES,
        )
    if encounter_diagnoses:
        enc_resource["diagnosis"] = encounter_diagnoses
    sections.append(_build_section(
        "Historial de diagnósticos de problemas de salud",
        SYSTEM_LOINC, "11450-4", "Problem list - Reported", diag_refs))

    # Now add Encounter + Location entries
    entries.append({"resource": enc_resource})
    if location_id and visit.provider:
        entries.append({"resource": _build_location(visit.provider)})

    # Section 5: Allergies (encounter-identified)
    allergy_refs = []
    for a in patient.allergies:
        aid = f"AllergyIntolerance-{idx['allergy']}" 
        idx["allergy"] += 1
        entries.append({"resource": _build_allergy_encounter(a, pat_id, encounter_id, aid)})
        allergy_refs.append({"reference": _ref(aid)})
    sections.append(_build_section(
        "Historial de alergias, intolerancias y reacciones adversas",
        SYSTEM_LOINC, "48765-2", "Allergies and adverse reactions Document", allergy_refs))

    # Section 6: Risk factors
    rf_refs = []
    for rf in visit.riskFactors:
        rid = f"RiskAssessment-{idx['rf']}" 
        idx["rf"] += 1
        entries.append({"resource": _build_risk_assessment(rf, pat_id, encounter_id, rid)})
        rf_refs.append({"reference": _ref(rid)})
    sections.append(_build_section(
        "Factores de riesgo",
        SYSTEM_LOINC, "75492-9", "Risk assessment and screening note", rf_refs))

    # Section 7: Prescribed medications
    rx_refs = []
    for rx in visit.prescriptions:
        rxid = f"MedicationRequest-{idx['rx']}" 
        idx["rx"] += 1
        entries.append({"resource": _build_medication_request(
            rx, pat_id, encounter_id, pract_id, rxid, now)})
        rx_refs.append({"reference": _ref(rxid)})
    sections.append(_build_section(
        "Historial de medicamentos",
        SYSTEM_LOINC, "10160-0", "History of Medication use Narrative", rx_refs))

    # Section 8: Service requests / orders (emptyReason)
    sections.append(_build_section(
        "Órdenes, prescripciones o solicitudes de servicio",
        SYSTEM_LOINC, "61146-1", "Orders for services Document", []))

    # Section 9: Supporting documents (emptyReason)
    sections.append(_build_section(
        "Documentos de soporte",
        SYSTEM_LOINC, "55107-7", "Addendum Document", []))

    # --- Composition ---
    author_ref = _ref(org_id) if org_id else (_ref(pract_id) if pract_id else _ref(pat_id))
    attester_ref = _ref(pract_id) if pract_id else (_ref(org_id) if org_id else _ref(pat_id))

    comp: Dict[str, Any] = {
        "resource": {
            "resourceType": "Composition",
            "meta": {"profile": [PROFILE_COMPOSITION_AMB]},
            "status": "final",
            "type": {"coding": [{"system": SYSTEM_LOINC, "code": "51845-6",
                                  "display": "Outpatient Consult note"}]},
            "subject": {"reference": _ref(pat_id)},
            "encounter": {"reference": _ref(encounter_id)},
            "date": now,
            "author": [{"reference": author_ref}],
            "title": "RDA Consulta",
            "confidentiality": "N",
            "attester": [{"mode": "legal", "party": {"reference": attester_ref}}],
            "event": [{
                "period": {
                    "start": _fhir_datetime(visit.startDateTime),
                    "end": _fhir_datetime(visit.endDateTime) if visit.endDateTime
                           else _fhir_datetime(visit.startDateTime),
                },
            }],
            "section": sections,
        }
    }
    # Only an organization can be the custodian (FHIR R4). Without a provider
    # there is none to name; it used to point to the patient.
    if org_id:
        comp["resource"]["custodian"] = {"reference": _ref(org_id)}

    bundle = _build_bundle_shell(
        bundle_id=(
            rda_consulta_bundle_id(visit.encounterIdentifier)
            if visit.encounterIdentifier else str(uuid.uuid4())
        ),
        profile=PROFILE_BUNDLE_AMB,
        timestamp=now, composition_entry=comp, resource_entries=entries)

    bundle = _assign_fullurls_and_rewrite_refs(bundle)
    logger.debug(f"RDA-Consulta bundle built with {len(bundle['entry'])} entries")
    return bundle


# ============================================================================
# LEGACY COMPATIBILITY — Delta sync logic
# ============================================================================

def convert_to_fhir_rda(
    patient: PatientFullRecord,
    synced_encounter_ids: list[str] | None = None,
    rda_paciente_already_sent: bool = False,
    background_data_changed: bool = False,
    background_hash: str = "",
    rda_paciente_seq: int = 0,
) -> tuple[list[dict[str, Any]], list[str]]:
    """
    Generates only the FHIR RDA bundles that need to be sent.

    H1 + H7 delta logic:
      - RDA-Paciente: generated only if not previously sent, or if
        background data changed (detected via hash comparison by the caller).
      - RDA-Consulta: generated only for visits whose encounterIdentifier
        is NOT in the set of already-synced encounter IDs.

    NOTE on vaccines (vaccinationRecord):
      Immunizations are intentionally NOT emitted in any RDA bundle. Per the
      MinSalud/Vulcano IG (https://vulcano.ihcecol.gov.co/), the patient
      document (CompositionPatientStatementRDA) has four closed sections —
      pharmacological, allergic, pathological and family antecedents — and the
      encounter documents do not carry Immunization either. The ImmunizationRDA
      profile is consumed via the dedicated query operation against the national
      PAI registry (OperationDefinition-ConsultarInmunizacion), not pushed by a
      provider inside an RDA document. Vaccines therefore live only in
      full_record_json (and on the NFC tag) for HWB's offline use case. A future
      MinSalud integration would QUERY PAI for immunization history rather than
      submit it here.

    Args:
        patient: The full patient record.
        synced_encounter_ids: Set of encounter UUIDs already sent to FHIR.
        rda_paciente_already_sent: Whether RDA-Paciente was sent at least once.
        background_data_changed: Whether the background data hash changed.
        background_hash: Hash of the stored background; part of the
            RDA-Paciente bundle id.
        rda_paciente_seq: RDA-Paciente bundles accepted so far; also part of it.

    Returns:
        Tuple of (list of FHIR bundles, list of NEW encounter IDs that were bundled).
        The caller uses the new encounter IDs to update the sync tracking.
    """
    bundles: list[dict[str, Any]] = []
    synced_set = set(synced_encounter_ids or [])
    patient_ref = safe_patient_ref(patient.patientId)

    # Identify new visits by encounter UUID, not by list index
    new_visits: list[MedicalHistoryItem] = []
    new_encounter_ids: list[str] = []
    for visit in patient.medicalHistory:
        enc_id = visit.encounterIdentifier
        if enc_id and enc_id not in synced_set:
            new_visits.append(visit)
            new_encounter_ids.append(enc_id)

    # Re-send RDA-Paciente only when background data changed or never sent
    needs_rda_paciente = (
        not rda_paciente_already_sent
        or background_data_changed
    )

    if needs_rda_paciente:
        bundles.append(build_rda_paciente(patient, background_hash, rda_paciente_seq))
        if background_data_changed and rda_paciente_already_sent:
            logger.info(
                "Background data changed for patient %s — regenerating RDA-Paciente",
                patient_ref,
            )

    # Generate RDA-Consulta for each genuinely new visit
    for visit in new_visits:
        bundles.append(build_rda_consulta(patient, visit))

    if new_visits:
        logger.info(
            "Delta: %d new visit(s) for patient %s (by encounterIdentifier)",
            len(new_visits), patient_ref,
        )
    elif not rda_paciente_already_sent:
        logger.info("First sync for patient %s, no visits yet", patient_ref)
    elif not needs_rda_paciente:
        logger.info("No changes for patient %s, skipping all bundles", patient_ref)

    for bundle in bundles:
        invalid = invalid_resource_ids(bundle)
        if invalid:
            # The FHIR Store would reject the bundle. Never the values: they
            # are documents and codes.
            logger.error(
                "RDA bundle has invalid FHIR ids patient_ref=%s resource_types=%s",
                patient_ref, sorted(set(invalid)),
            )

    logger.info("Generated %d RDA bundle(s) for patient %s", len(bundles), patient_ref)
    return bundles, new_encounter_ids