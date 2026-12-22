"""
Patient Schema — Resolution 1888/2025 + RDA implementation guide 1.0.3

Rewritten to match the official MinSalud Postman collection v1.4 field by field.

CHANGELOG v3.0 (Postman-verified full conformity):
  - FIX: ResidenceZone codes changed from "U"/"R" to "01"/"02" per Postman.
  - NEW: ColombianGenderGroup enum (01=Hombre, 02=Mujer, 03=Indeterminado)
         for the _gender.extension (ExtensionBiologicalGender).
  - CHANGED: PractitionerInfo now includes firstName, secondName,
         firstLastName, secondLastName for proper Practitioner name generation
         with ExtensionFathersFamilyName / ExtensionMothersFamilyName.
  - CHANGED: ProviderInfo now includes nitNumber for dual-coding Organization
         identifiers (NIT + CodigoPrestador).
  - CHANGED: Address.countryName now has display name (e.g. "Colombia") for
         address.country and _country.extension generation.
  - All existing fields, enums, and models are preserved for backward compat.
"""

import logging
import uuid as _uuid
from datetime import date, datetime, timezone
from enum import Enum
from typing import Annotated, Any, List, Optional

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.text_normalizer import normalize_document_number
from app.services.iso3166 import to_numeric as _iso_to_numeric

logger = logging.getLogger(__name__)

#: Prefix of identifiers the server derives for visits / vaccinations that
#: arrive without one (see PatientFullRecord._derive_missing_item_ids).
DERIVED_ID_PREFIX = "hwb-derived-"
_DERIVED_ID_NAMESPACE = _uuid.UUID("6f1c7d0e-3b7a-4f7e-9a51-2d8f0c4b9e21")


def derived_item_id(*parts: Any) -> str:
    """Stable identifier for an item that came without one."""
    seed = "|".join("" if part is None else str(part) for part in parts)
    return DERIVED_ID_PREFIX + str(_uuid.uuid5(_DERIVED_ID_NAMESPACE, seed))

# ============================================================================
# ENUMS — Resolution 866/2021 coded domains
# ============================================================================

class DocumentType(str, Enum):
    """
    Tipo de documento de identificación de persona.
    CodeSystem: ColombianPersonIdentifier
    URI: https://fhir.minsalud.gov.co/rda/CodeSystem/ColombianPersonIdentifier
    Fuente: https://vulcano.ihcecol.gov.co/CodeSystem-ColombianPersonIdentifier.html
    """
    CN = "CN"    # Certificado de nacido vivo
    RC = "RC"    # Registro civil
    TI = "TI"    # Tarjeta de identidad
    CC = "CC"    # Cédula de ciudadanía
    PA = "PA"    # Pasaporte
    CD = "CD"    # Carné diplomático
    CE = "CE"    # Cédula de extranjería
    SC = "SC"    # Salvoconducto de permanencia
    PE = "PE"    # Permiso Especial de Permanencia
    PT = "PT"    # Permiso Temporal de Permanencia
    PPT = "PPT"  # Permiso por protección temporal
    DE = "DE"    # Documento Extranjero
    AS = "AS"    # Adulto sin identificar
    MS = "MS"    # Menor sin identificar
    SI = "SI"    # Sin identificación


class BiologicalSex(str, Enum):
    """Sexo biológico — Res. 866/2021 Elem. 3."""
    M = "M"   # Masculino
    F = "F"   # Femenino
    I = "I"   # Indeterminado / Intersexual # noqa: E741


class ColombianGenderGroup(str, Enum):
    """
    Grupo de sexo biológico colombiano — para extensión _gender en Patient.
    CodeSystem: ColombianGenderGroup
    URI: https://fhir.minsalud.gov.co/rda/CodeSystem/ColombianGenderGroup
    Fuente: Postman MinSalud v1.4

    Se usa en Patient._gender.extension[ExtensionBiologicalGender].valueCoding.
    Es DIFERENTE de ColombianGenderIdentity (identidad de género).
    """
    HOMBRE = "01"
    MUJER = "02"
    INDETERMINADO = "03"


class ResidenceZone(str, Enum):
    """
    Zona territorial de residencia — Res. 866/2021 Elem. 14.
    CodeSystem: ColombianResidenceZone
    URI: https://fhir.minsalud.gov.co/rda/CodeSystem/ColombianResidenceZone

    CAMBIO v3.0: Códigos cambiados de "U"/"R" a "01"/"02" según Postman.
    """
    URBANA = "01"
    RURAL = "02"


class Ethnicity(str, Enum):
    """
    Pertenencia étnica.
    CodeSystem: ColombianEthnicGroup
    URI: https://fhir.minsalud.gov.co/rda/CodeSystem/ColombianEthnicGroup
    """
    INDIGENA = "1"
    ROM = "2"
    RAIZAL = "3"
    PALENQUERO = "4"
    NEGRO_AFROCOLOMBIANO = "5"
    OTRAS_ETNIAS = "6"
    NINGUNA = "99"


class DisabilityCategory(str, Enum):
    """
    Categoría de discapacidad.
    CodeSystem: ColombianDisabilityClassification
    URI: https://fhir.minsalud.gov.co/rda/CodeSystem/ColombianDisabilityClassification
    """
    FISICA = "01"
    VISUAL = "02"
    AUDITIVA = "03"
    INTELECTUAL = "04"
    SICOSOCIAL = "05"
    SORDOCEGUERA = "06"
    MULTIPLE = "07"
    SIN_DISCAPACIDAD = "08"


class GenderIdentity(str, Enum):
    """
    Identidad de género.
    CodeSystem: ColombianGenderIdentity
    URI: https://fhir.minsalud.gov.co/rda/CodeSystem/ColombianGenderIdentity
    """
    MASCULINO = "01"
    FEMENINO = "02"
    TRANSGENERO = "03"
    NEUTRO = "04"
    NO_DECLARA = "05"


class CareModality(str, Enum):
    """Modalidad de atención — Res. 866/2021 Elem. 18.1."""
    INTRAMURAL = "01"
    EXTRAMURAL_MOVIL = "02"
    EXTRAMURAL_DOMICILIARIA = "03"
    EXTRAMURAL_JORNADA = "04"
    EXTRAMURAL_PREHOSPITALARIA = "05"
    TELEMEDICINA_INTERACTIVA = "06"
    TELEMEDICINA_NO_INTERACTIVA = "07"
    TELEMEDICINA_TELEXPERTICIA = "08"
    TELEMEDICINA_TELEMONITOREO = "09"


class ServiceGroup(str, Enum):
    """Grupo de servicios — Res. 866/2021 Elem. 18.2."""
    CONSULTA_EXTERNA = "01"
    APOYO_DIAGNOSTICO = "02"
    INTERNACION = "03"
    QUIRURGICO = "04"
    ATENCION_INMEDIATA = "05"


class CareEnvironment(str, Enum):
    """Entorno donde se realiza la atención — Res. 866/2021 Elem. 19."""
    HOGAR = "01"
    COMUNITARIO = "02"
    ESCOLAR = "03"
    LABORAL = "04"
    INSTITUCIONAL = "05"


class AllergyCategory(str, Enum):
    """Código que indica tipo de alergia — Res. 866/2021 Elem. 47.1."""
    MEDICAMENTO = "01"
    ALIMENTO = "02"
    SUSTANCIA_AMBIENTE = "03"
    SUSTANCIA_PIEL = "04"
    PICADURA_INSECTOS = "05"
    OTRA = "06"


class FamilyRelationship(str, Enum):
    """Parentesco del antecedente familiar — Res. 866/2021 Elem. 47.4."""
    PADRES = "01"
    HERMANOS = "02"
    TIOS = "03"
    ABUELOS = "04"


class CodeSource(str, Enum):
    """
    Who produced a clinical code (diagnosis or background ICD coding).

    Everything the LLM produces is a *suggestion*: it is stored and sent to the
    RDA as provisional until a clinician confirms it, and it must stay
    distinguishable from what a professional recorded.
    """
    CLINICIAN = "clinician"
    AI_SUGGESTED = "ai_suggested"
    AI_FALLBACK = "ai_fallback"  # the LLM failed or gave an invalid code → R69


class DiagnosisType(str, Enum):
    """Tipo de diagnóstico — Res. 866/2021 Elem. 37.3."""
    IMPRESION_DIAGNOSTICA = "01"
    CONFIRMADO_NUEVO = "02"
    CONFIRMADO_REPETIDO = "03"


class RiskFactorType(str, Enum):
    """Tipo de factor de riesgo — Res. 866/2021 Elem. 48.1."""
    QUIMICOS = "01"
    FISICOS = "02"
    BIOMECANICOS = "03"
    PSICOSOCIALES = "04"
    BIOLOGICOS = "05"
    OTRO = "06"


class DischargeDisposition(str, Enum):
    """Condición y destino del usuario al egreso — Res. 866/2021 Elem. 41."""
    ALTA_VOLUNTARIA = "01"
    PACIENTE_MUERTO = "02"
    REMITIDO = "03"
    ALTA_MEDICA = "04"


class IncapacityScope(str, Enum):
    """Alcance de la incapacidad — Res. 866/2021 Elem. 45.1."""
    NUEVA = "01"
    PRORROGA = "02"


class MedicationStatus(str, Enum):
    """Status for MedicationStatement — FHIR R4 value set."""
    ACTIVE = "active"
    COMPLETED = "completed"
    STOPPED = "stopped"
    UNKNOWN = "unknown"


class MedicationRequestStatus(str, Enum):
    """Status for MedicationRequest — FHIR R4 value set."""
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class MedicationRequestIntent(str, Enum):
    """Intent for MedicationRequest — FHIR R4 value set."""
    ORDER = "order"
    PLAN = "plan"
    PROPOSAL = "proposal"


class RetiredDeviceReason(str, Enum):
    """
    Motivo por el que se retira el dispositivo anterior en un re-etiquetado.

    Solo aplica cuando un ``/sync`` reemplaza el ``device_uid`` de un registro
    existente. Si el ``device_uid`` cambia y la app no envía el motivo, el
    servidor registra el retiro igual con el valor genérico ``replaced``.
    """
    LOST = "lost"        # Dispositivo perdido
    DAMAGED = "damaged"  # Dispositivo dañado


# ============================================================================
# SUB-MODELS — Patient demographics
# ============================================================================

class Address(BaseModel):
    """Dirección de residencia habitual del paciente."""
    street: Optional[str] = None
    city: str = Field(..., description="Nombre del municipio de residencia habitual")
    cityCode: Optional[str] = Field(None, description="Código DIVIPOLA del municipio (Elem. 12.1)")
    state: str = Field(..., description="Departamento")
    zipCode: Optional[str] = None
    country: str = Field(
        "COL",
        description=(
            "Código ISO 3166-1 del país de residencia (Elem. 11.1). Se acepta "
            "alfa-3 ('COL'), alfa-2 o numérico; la app envía alfa-3. El bundle "
            "FHIR siempre emite el numérico, que es lo que exige el IG del RDA."
        ),
    )
    countryName: Optional[str] = Field(None, description="Nombre del país de residencia (Elem. 11.2)")
    zone: Optional[ResidenceZone] = Field(None, description="Zona territorial (Elem. 14)")


class PatientIdentification(BaseModel):
    """Identificación del paciente (Elems. 2.1, 2.2)."""
    documentType: DocumentType = Field(..., description="Tipo de documento (Elem. 2.1)")
    documentNumber: str = Field(..., description="Número de documento (Elem. 2.2)")


#: The ABO/Rh groups the app offers; a certified blood type must be one of them.
BLOOD_TYPES = ("O+", "O-", "A+", "A-", "B+", "B-", "AB+", "AB-")

#: Upper bound for the mid-upper arm circumference. Looser than the app's own
#: check on purpose: the app's queue treats a 422 as permanent.
MAX_MUAC_CM = 50


class PatientInfo(BaseModel):
    """Datos demográficos del paciente — Sección RDA Identificación."""
    identification: PatientIdentification
    firstLastName: str = Field(..., description="Primer apellido (Elem. 1.1)")
    secondLastName: Optional[str] = Field(None, description="Segundo apellido (Elem. 1.2)")
    firstName: str = Field(..., description="Primer nombre (Elem. 1.3)")
    secondName: Optional[str] = Field(None, description="Segundo nombre (Elem. 1.4)")
    dob: date = Field(..., description="Fecha de nacimiento (Elem. 7)")
    nationalityCode: str = Field(
        ...,
        description=(
            "Código ISO 3166-1 del país de nacionalidad (Elem. 9). Se acepta "
            "alfa-3 ('COL'), alfa-2 o numérico; la app envía alfa-3. El bundle "
            "FHIR siempre emite el numérico, que es lo que exige el IG del RDA."
        ),
    )
    nationalityName: Optional[str] = Field(None, description="Nombre del país (Elem. 10)")
    biologicalSex: BiologicalSex = Field(..., description="Sexo biológico (Elem. 3)")
    ethnicity: Optional[Ethnicity] = Field(None, description="Pertenencia étnica (Elem. 5)")
    ethnicCommunity: Optional[str] = Field(
        None,
        # The app sends it under both names.
        validation_alias=AliasChoices("ethnicCommunity", "ethnic_community"),
        description=(
            "Comunidad étnica (texto libre). Se guarda y se devuelve en /scan; "
            "no forma parte del RDA."
        ),
    )
    disabilityCategory: Optional[DisabilityCategory] = Field(None, description="Discapacidad (Elem. 6)")
    genderIdentity: Optional[GenderIdentity] = Field(None, description="Identidad de género (Elem. 4)")
    address: Address
    bloodType: Optional[str] = Field(None, description="Tipo de sangre (uso clínico interno)")
    isBloodTypeCertified: bool = Field(
        False,
        description=(
            "El tipo de sangre viene de un examen, no solo de lo que dijo el "
            "cuidador. Una vez true, ninguna sincronización cambia bloodType "
            "ni vuelve esto false (blood_type_certified_not_changed). Sin "
            "bloodType es false. Certificado, bloodType debe ser uno de "
            + ", ".join(BLOOD_TYPES) + "."
        ),
    )
    weight: Optional[float] = Field(None, description="Peso en Kg")
    height: Optional[float] = Field(None, description="Talla en cm")
    muac: Optional[float] = Field(
        None,
        gt=0,
        le=MAX_MUAC_CM,
        description=(
            "Circunferencia media de brazo en cm. Opcional; solo aplica de 6 a "
            "59 meses y la app calcula la clasificación (rojo ≤ 11.5, amarillo "
            "11.6–13.5, verde ≥ 13.6). Una sincronización sin el campo conserva "
            "el valor guardado. No forma parte del RDA."
        ),
    )

    @field_validator("isBloodTypeCertified", mode="before")
    @classmethod
    def _null_is_not_certified(cls, value: Any) -> Any:
        return False if value is None else value

    @model_validator(mode="after")
    def _certified_needs_a_blood_type(self) -> "PatientInfo":
        if not self.isBloodTypeCertified:
            return self
        blood = (self.bloodType or "").strip().upper()
        if not blood:
            # Nothing to certify. Assigned only when it was true, so a payload
            # that left the field out still has it unset (see patient_service).
            self.isBloodTypeCertified = False
        elif blood not in BLOOD_TYPES:
            raise ValueError(
                "A certified patientInfo.bloodType must be one of "
                + ", ".join(BLOOD_TYPES) + "."
            )
        else:
            self.bloodType = blood
        return self


class GuardianConsent(BaseModel):
    """
    Prueba de consentimiento informado del cuidador — Ley 1581/2012 (Habeas Data).

    Almacena la evidencia de que el cuidador autorizó el tratamiento de datos
    del menor. La firma se almacena como imagen PNG codificada en base64.
    """
    accepted: bool = Field(..., description="El cuidador aceptó la política de privacidad")
    acceptedAt: datetime = Field(..., description="Timestamp ISO 8601 del momento de aceptación")
    email: Optional[str] = Field(None, description="Correo para envío del comprobante de consentimiento")
    signatureBase64: Optional[str] = Field(None, description="Firma biométrica como imagen PNG en base64")
    policyVersion: Optional[str] = Field(
        None,
        description=(
            "Versión de la política de tratamiento de datos que aceptó el cuidador "
            "(p. ej. 'v1.1'). Ausente en consentimientos anteriores a este campo."
        ),
    )


#: Guardian relationship "Otro": the text the user wrote goes in relationshipOther.
GUARDIAN_RELATIONSHIP_OTHER = "05"
MAX_RELATIONSHIP_OTHER_LENGTH = 100


class GuardianInfo(BaseModel):
    """Información del cuidador/tutor del menor."""
    name: str
    relationship: str = Field(
        ...,
        description=(
            "Parentesco: 01 Padres, 02 Hermanos, 03 Tíos, 04 Abuelos, 05 Otro "
            "(el texto va en relationshipOther). Los registros anteriores "
            "pueden tener texto libre ('Madre'), que se acepta igual."
        ),
    )
    relationshipOther: Optional[str] = Field(
        None,
        description=(
            "Parentesco escrito por el usuario cuando relationship es '05', "
            f"hasta {MAX_RELATIONSHIP_OTHER_LENGTH} caracteres. Con cualquier "
            "otro relationship se guarda null."
        ),
    )
    phone: str
    device_uid: Optional[str] = Field(None, description="Hardware ID del dispositivo NFC del cuidador")
    documentType: Optional[str] = Field(None, description="Tipo de documento del cuidador")
    documentNumber: Optional[str] = Field(None, description="Número de documento del cuidador")
    consent: Optional[GuardianConsent] = Field(None, description="Consentimiento informado — Ley 1581/2012")

    @model_validator(mode="after")
    def _other_text_only_for_other(self) -> "GuardianInfo":
        other = (self.relationshipOther or "").strip()
        if self.relationship.strip() != GUARDIAN_RELATIONSHIP_OTHER or not other:
            self.relationshipOther = None
            return self
        if len(other) > MAX_RELATIONSHIP_OTHER_LENGTH:
            raise ValueError(
                f"relationshipOther must be at most {MAX_RELATIONSHIP_OTHER_LENGTH} characters."
            )
        self.relationshipOther = other
        return self


# ============================================================================
# SUB-MODELS — Health backgrounds (antecedentes)
# ============================================================================

class FamilyHistoryItem(BaseModel):
    """Antecedente familiar estructurado — Res. 866/2021 Elems. 47.3, 47.4."""
    conditionCie10Code: Optional[str] = Field(None, description="Código CIE-10")
    conditionCie11Code: Optional[str] = Field(None, description="Código CIE-11 (opcional)")
    conditionDescription: str = Field(
        ..., description="Descripción de la condición, tal como la registró el profesional"
    )
    relationship: FamilyRelationship = Field(..., description="Parentesco (Elem. 47.4)")
    conditionCodedDisplay: Optional[str] = Field(
        None, description="Nombre del código CIE asignado (no reemplaza la descripción)"
    )
    codingSource: Optional[CodeSource] = Field(
        None, description="Origen del código: profesional o sugerencia de IA"
    )


class ChronicConditionItem(BaseModel):
    """Antecedente patológico estructurado — IG RDA ConditionStatementRDA."""
    chronicDescription: str = Field(
        ..., description="Descripción de la condición crónica, tal como la registró el profesional"
    )
    chronicCie10Code: Optional[str] = Field(None, description="Código CIE-10 — resuelto por LLM")
    chronicCie11Code: Optional[str] = Field(None, description="Código CIE-11 — resuelto por LLM (opcional)")
    chronicCodedDisplay: Optional[str] = Field(
        None, description="Nombre del código CIE asignado (no reemplaza la descripción)"
    )
    codingSource: Optional[CodeSource] = Field(
        None, description="Origen del código: profesional o sugerencia de IA"
    )


class MedicationStatementItem(BaseModel):
    """Antecedente farmacológico — MedicationStatementRDA."""
    medicationName: str = Field(..., description="Nombre del medicamento")
    dciCode: Optional[str] = Field(None, description="Código DCI — MIPRES")
    status: MedicationStatus = Field(default=MedicationStatus.ACTIVE)
    dosage: Optional[str] = Field(None, description="Posología (texto libre)")
    notes: Optional[str] = Field(None, description="Observaciones adicionales")


class BackgroundHistory(BaseModel):
    """Antecedentes de salud declarados por el paciente."""
    chronicConditions: List[ChronicConditionItem] = Field(default_factory=list)
    personalHistory: Optional[str] = Field(default=None)
    familyHistory: List[FamilyHistoryItem] = Field(default_factory=list)
    familyHistoryNotes: Optional[str] = Field(default=None)
    medications: List[MedicationStatementItem] = Field(default_factory=list)

# ============================================================================
# SUB-MODELS — Allergies
# ============================================================================

class AllergyInfo(BaseModel):
    """Alergia o intolerancia — Res. 866/2021 Elems. 47.1, 47.2."""
    category: AllergyCategory = Field(..., description="Tipo de alergia (Elem. 47.1)")
    allergen: str = Field(..., description="Nombre del alérgeno (Elem. 47.2)")
    reaction: Optional[str] = Field(None, description="Descripción de la reacción adversa")
    notes: Optional[str] = None


# ============================================================================
# SUB-MODELS — Vaccinations
# ============================================================================

class VaccinationRecordItem(BaseModel):
    vaccinationId: Optional[str] = Field(None, description="UUID v4 del registro de vacunación")
    date: date
    vaccineName: str
    vaccineCode: str
    dose: int
    administratedBy: str
    administratedAt: str
    status: str
    recordedByOrganizationId: Optional[str] = Field(
        None, description="Organización que registró el ítem (la asigna el servidor)"
    )
    recordedByUserId: Optional[str] = Field(
        None, description="Usuario que registró el ítem (lo asigna el servidor)"
    )
    recordedAt: Optional[datetime] = Field(
        None, description="Momento en que el servidor recibió el ítem"
    )

    @model_validator(mode='before')
    @classmethod
    def _ensure_vaccination_id(cls, data):
        """Assign a UUID if the frontend didn't provide one."""
        if isinstance(data, dict) and not data.get('vaccinationId'):
            data['vaccinationId'] = str(_uuid.uuid4())
        return data


# ============================================================================
# SUB-MODELS — Clinical encounter data
# ============================================================================

class ClinicalEvaluation(BaseModel):
    """Datos ingresados por el médico en la consulta."""
    historyOfCurrentIllness: Optional[str] = Field(None)
    generalPhysicalExamination: Optional[str] = Field(None)
    systemsExamination: Optional[str] = Field(None)
    treatmentPlanObservations: Optional[str] = Field(None)


class DiagnosisItem(BaseModel):
    """Diagnóstico CIE-10/11 — Res. 866/2021 Elems. 37.1, 37.2."""
    icd10Code: str = Field(..., description="Código CIE-10 (Elem. 37.1)")
    icd11Code: Optional[str] = Field(None, description="Código CIE-11 (opcional)")
    description: str = Field(..., description="Nombre del diagnóstico (Elem. 37.2)")
    source: Optional[CodeSource] = Field(
        None,
        description=(
            "Origen del diagnóstico. Los generados por IA se envían al RDA como "
            "provisionales. Ausente en registros anteriores a este campo."
        ),
    )
    model: Optional[str] = Field(None, description="Modelo de IA que lo sugirió")
    generatedAt: Optional[datetime] = Field(None, description="Momento de la sugerencia de IA")


class RiskFactor(BaseModel):
    """Factor de riesgo — Res. 866/2021 Elems. 48.1, 48.2."""
    type: RiskFactorType = Field(..., description="Tipo (Elem. 48.1)")
    name: str = Field(..., description="Nombre (Elem. 48.2)")


class IncapacityInfo(BaseModel):
    """Incapacidad — Res. 866/2021 Elems. 45.1, 45.2, 46."""
    scope: IncapacityScope = Field(..., description="Alcance (Elem. 45.1)")
    days: int = Field(..., description="Días (Elem. 45.2)")
    maternityLeaveDays: Optional[int] = Field(None, description="Días licencia maternidad (Elem. 46)")


class PractitionerInfo(BaseModel):
    """
    Profesional de salud — Res. 866/2021 Elems. 49.1, 49.2.

    v3.0: Añadidos campos de nombre desglosado para ExtensionFathersFamilyName /
    ExtensionMothersFamilyName en el Practitioner FHIR.
    """
    documentType: DocumentType = Field(..., description="Tipo de documento (Elem. 49.1)")
    documentNumber: str = Field(..., description="Número de documento (Elem. 49.2)")
    name: str = Field(..., description="Nombre completo (visualización / legacy)")
    firstName: Optional[str] = Field(None, description="Primer nombre")
    secondName: Optional[str] = Field(None, description="Segundo nombre")
    firstLastName: Optional[str] = Field(None, description="Primer apellido")
    secondLastName: Optional[str] = Field(None, description="Segundo apellido")


class ProviderInfo(BaseModel):
    """
    Prestador de servicios de salud — Res. 866/2021 Elem. 16.

    v3.0: Añadido nitNumber para dual-coding Organization (NIT + CodigoPrestador).
    """
    repsCode: str = Field(..., description="Código REPS (Elem. 16)")
    name: str = Field(..., description="Nombre del prestador")
    nitNumber: Optional[str] = Field(None, description="NIT del prestador")
    locationSeatCode: Optional[str] = Field(
        None, description="Código sede (ej: repsCode-01) para Location"
    )


class PayerInfo(BaseModel):
    """EAPB — Res. 866/2021 Elems. 15.1, 15.2."""
    code: Optional[str] = Field(None, description="Código EAPB (Elem. 15.1)")
    name: Optional[str] = Field(None, description="Nombre EAPB (Elem. 15.2)")


class MedicationRequestItem(BaseModel):
    """Prescripción de medicamento — MedicationRequestRDA."""
    medicationName: str = Field(..., description="Nombre del medicamento")
    dciCode: Optional[str] = Field(None, description="Código DCI — MIPRES/SISPRO")
    iumCode: Optional[str] = Field(None, description="IUM")
    dosage: Optional[str] = Field(None, description="Posología (texto libre)")
    quantity: Optional[str] = Field(None, description="Cantidad prescrita")
    frequency: Optional[str] = Field(None, description="Frecuencia")
    duration: Optional[str] = Field(None, description="Duración")
    route: Optional[str] = Field(None, description="Vía de administración")
    status: MedicationRequestStatus = Field(default=MedicationRequestStatus.ACTIVE)
    intent: MedicationRequestIntent = Field(default=MedicationRequestIntent.ORDER)
    notes: Optional[str] = Field(None, description="Indicaciones adicionales")


class MedicalHistoryItem(BaseModel):
    """Un evento de atención médica (consulta/visita) = Encounter + datos asociados."""
    type: str = Field("Consultation", description="Tipo de evento")
    startDateTime: datetime = Field(..., description="Inicio de atención (Elem. 17)")
    endDateTime: Optional[datetime] = Field(None, description="Fin de atención (Elem. 43)")

    careModality: CareModality = Field(default=CareModality.INTRAMURAL)
    serviceGroup: ServiceGroup = Field(default=ServiceGroup.CONSULTA_EXTERNA)
    careEnvironment: CareEnvironment = Field(default=CareEnvironment.INSTITUCIONAL)
    entryRoute: Optional[str] = Field(None, description="Vía de ingreso (Elem. 20)")
    externalCause: Optional[str] = Field(None, description="Causa externa (Elem. 21)")
    externalCauseDisplay: Optional[str] = Field(None)

    healthcareServiceCode: Optional[str] = Field(None, description="Código servicio REPS")
    healthcareServiceDisplay: Optional[str] = Field(None)
    cupsCode: Optional[str] = Field(None, description="Código CUPS")
    cupsDisplay: Optional[str] = Field(None)
    encounterIdentifier: Optional[str] = Field(None, description="ID del encuentro")

    provider: Optional[ProviderInfo] = Field(None)
    practitioner: Optional[PractitionerInfo] = Field(None)
    location: Optional[str] = Field(None, description="Lugar de atención (legacy)")
    physician: Optional[str] = Field(None, description="Médico (legacy)")

    clinicalEvaluation: ClinicalEvaluation = Field(default_factory=ClinicalEvaluation)
    diagnosis: List[DiagnosisItem] = Field(default_factory=list)
    diagnosisType: DiagnosisType = Field(default=DiagnosisType.IMPRESION_DIAGNOSTICA)
    dischargeDisposition: Optional[DischargeDisposition] = Field(None)
    riskFactors: List[RiskFactor] = Field(default_factory=list)
    incapacity: Optional[IncapacityInfo] = Field(None)
    payer: Optional[PayerInfo] = Field(None)

    occupation: Optional[str] = Field(None, description="Código CIUO-88 A.C. (Elem. 22)")
    occupationDescription: Optional[str] = Field(None)
    prescriptions: List[MedicationRequestItem] = Field(default_factory=list)
    recordedByOrganizationId: Optional[str] = Field(
        None, description="Organización que registró el ítem (la asigna el servidor)"
    )
    recordedByUserId: Optional[str] = Field(
        None, description="Usuario que registró el ítem (lo asigna el servidor)"
    )
    recordedAt: Optional[datetime] = Field(
        None, description="Momento en que el servidor recibió el ítem"
    )

    @model_validator(mode='before')
    @classmethod
    def _ensure_encounter_id(cls, data):
        """Assign a UUID if the frontend didn't provide one."""
        if isinstance(data, dict) and not data.get('encounterIdentifier'):
            data['encounterIdentifier'] = str(_uuid.uuid4())
        return data


# ============================================================================
# MAIN MODEL — Full Patient Record
# ============================================================================

class PatientFullRecord(BaseModel):
    """
    Modelo principal del registro completo del paciente.
    Payload de POST /sync y respuesta de GET /scan.
    """
    patientId: str = Field(..., description="UUID v4 generado por el frontend")
    device_uid: str = Field(..., description="UID del hardware NFC/QR del dispositivo del paciente")

    retiredDeviceReason: Optional[RetiredDeviceReason] = Field(
        None,
        description=(
            "Motivo de retiro del dispositivo anterior cuando este sync reemplaza "
            "el device_uid (re-etiquetado por dispositivo perdido o dañado). Solo se "
            "usa si el device_uid cambia respecto al registro existente; si no se "
            "envía, el retiro se registra como 'replaced'. Es una señal de "
            "transporte: no se persiste en el registro clínico ni se devuelve en "
            "/scan, y nunca crea un registro duplicado."
        ),
    )

    baseVersion: Optional[int] = Field(
        None, ge=1,
        description=(
            "recordVersion de la copia sobre la que trabajó el dispositivo (la "
            "recibida en /scan, /search o /sync). Si es menor que la del servidor, "
            "el payload se trata como una copia antigua: no cambia el dispositivo "
            "del paciente ni los cuidadores, las alergias y antecedentes se unen "
            "en lugar de reemplazarse, y se informa en `conflicts` "
            "(`stale_payload_base_version`). Si no se envía para un registro "
            "existente, el servidor no sabe si la copia es antigua: si quitaría "
            "alergias, antecedentes o medicamentos, esas listas se unen y se "
            "informa `missing_base_version`. Señal de transporte: no se guarda."
        ),
    )
    recordVersion: Optional[int] = Field(
        None,
        description=(
            "Versión del registro en el servidor; la devuelven /scan y /search. "
            "El dispositivo debe guardarla y enviarla como baseVersion."
        ),
    )

    patientInfo: PatientInfo
    guardianInfo: GuardianInfo
    guardian2Info: Optional[GuardianInfo] = Field(None, description="Segundo cuidador/tutor (opcional)")

    backgroundHistory: Optional[BackgroundHistory] = None
    allergies: List[AllergyInfo] = Field(default_factory=list)

    medicalHistory: List[MedicalHistoryItem] = Field(default_factory=list)
    vaccinationRecord: List[VaccinationRecordItem] = Field(default_factory=list)

    class Config:
        from_attributes = True

    @model_validator(mode="before")
    @classmethod
    def _derive_missing_item_ids(cls, data):
        """
        Give visits and vaccinations that arrive without an identifier a
        DETERMINISTIC one, derived from the patient and the item's own data.

        The app's edit screens rebuild the last visit without its
        ``encounterIdentifier``. A random UUID per request made every re-sync of
        that record look like a brand-new visit: another LLM diagnosis, another
        RDA-Consulta, another row in the statistics. A derived id is the same on
        every request, so the item is added at most once — and /sync adopts the
        stored id of the visit it matches (see record_merger.adopt_stored_item_ids).

        Visits are keyed on their start time only: the staff edit screen changes
        the practitioner, but keeps the date.
        """
        if not isinstance(data, dict):
            return data
        patient_id = data.get("patientId")
        for field, key, parts in (
            ("medicalHistory", "encounterIdentifier", ("startDateTime",)),
            ("vaccinationRecord", "vaccinationId", ("date", "vaccineCode", "dose")),
        ):
            items = data.get(field)
            if not isinstance(items, list):
                continue
            if all(not isinstance(i, dict) or i.get(key) for i in items):
                continue
            filled = []
            for item in items:
                if isinstance(item, dict) and not item.get(key):
                    item = {
                        **item,
                        key: derived_item_id(field, patient_id, *(item.get(p) for p in parts)),
                    }
                filled.append(item)
            # Copy instead of mutating: the input may be a stored JSON value.
            data = {**data, field: filled}
        return data


# ============================================================================
# SYNC INPUT — stricter than the stored/returned record
# ============================================================================

#: Nationality the app sends for "Otro"; it has no ISO meaning and does not fit
#: the 3-character column, so it is stored as the reserved "unknown" value.
UNKNOWN_NATIONALITY_CODE = "UNK"
_NATIONALITY_ALIASES = {"OTHER": UNKNOWN_NATIONALITY_CODE, "": UNKNOWN_NATIONALITY_CODE}

#: Size limits for one /sync payload. Generous for any real patient, but they
#: bound what a single request can make the server (and the LLM) process.
MAX_SYNC_LIST_ITEMS = {
    "medicalHistory": 1000,
    "vaccinationRecord": 1000,
    "allergies": 200,
}
MAX_BACKGROUND_LIST_ITEMS = 200
MAX_TEXT_LENGTH = 20_000
MAX_SIGNATURE_LENGTH = 2_000_000
MAX_ID_LENGTH = 128
MAX_BLOOD_TYPE_LENGTH = 5  # patients.blood_type is VARCHAR(5)

_GUARDIAN_KEY_ALIASES = {"docType": "documentType", "docNumber": "documentNumber"}


def _walk_strings(value: Any, path: str = ""):
    """Yield (path, string) for every string inside a dumped model."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _walk_strings(item, f"{path}.{key}" if path else key)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _walk_strings(item, f"{path}[{index}]")


#: Keys the app sends that are read under another name, so they are not lost.
_ALIASED_PAYLOAD_KEYS = frozenset({
    "patientInfo.ethnic_community",
    *(f"{guardian}.{alias}" for guardian in ("guardianInfo", "guardian2Info")
      for alias in _GUARDIAN_KEY_ALIASES),
})


def fields_not_kept(sent: Any, kept: Any, path: str = "") -> list[str]:
    """
    Paths of the keys in a /sync body that the validated record does not keep.

    The model ignores unknown keys, so a field the app adds before the backend
    knows it is dropped without an error (ethnicCommunity was, for months).
    List positions are written as ``[]``: the result names fields, never values.
    """
    missing: set[str] = set()
    if isinstance(sent, dict) and isinstance(kept, dict):
        for key, value in sent.items():
            child = f"{path}.{key}" if path else key
            if key not in kept:
                if child not in _ALIASED_PAYLOAD_KEYS:
                    missing.add(child)
            else:
                missing.update(fields_not_kept(value, kept[key], child))
    elif isinstance(sent, list) and isinstance(kept, list):
        for sent_item, kept_item in zip(sent, kept):
            missing.update(fields_not_kept(sent_item, kept_item, f"{path}[]"))
    return sorted(missing)


class PatientSyncRecord(PatientFullRecord):
    """
    Body of ``POST /patients/sync``.

    Same shape as :class:`PatientFullRecord`, plus the checks that belong to
    *writing*: normalisation of values older apps send, and limits that keep a
    value from failing in PostgreSQL (a 500 the app would retry forever) or a
    single request from fanning out into unbounded work. They live here and not
    on ``PatientFullRecord`` because that model also validates what ``/scan`` and
    ``/search`` return — tightening it would make historical records unreadable.
    """

    @model_validator(mode="before")
    @classmethod
    def _normalise_legacy_values(cls, data):
        if not isinstance(data, dict):
            return data

        info = data.get("patientInfo")
        if isinstance(info, dict) and isinstance(info.get("nationalityCode"), str):
            code = info["nationalityCode"].strip().upper()
            if code in _NATIONALITY_ALIASES:
                logger.warning(
                    "Sync nationalityCode %r stored as %s", code, UNKNOWN_NATIONALITY_CODE
                )
                code = _NATIONALITY_ALIASES[code]
            info["nationalityCode"] = code

        # Older app builds edit the guardian with docType/docNumber. Unknown keys
        # are dropped by the model, which silently erased the guardian document.
        for key in ("guardianInfo", "guardian2Info"):
            guardian = data.get(key)
            if not isinstance(guardian, dict):
                continue
            for alias, canonical in _GUARDIAN_KEY_ALIASES.items():
                if alias in guardian:
                    value = guardian.pop(alias)
                    if not guardian.get(canonical):
                        guardian[canonical] = value
        return data

    @model_validator(mode="after")
    def _enforce_write_limits(self):
        if not self.patientId.strip():
            raise ValueError("patientId must not be empty.")
        if not self.device_uid.strip():
            raise ValueError("device_uid must not be empty.")
        for name in ("patientId", "device_uid"):
            if len(getattr(self, name)) > MAX_ID_LENGTH:
                raise ValueError(f"{name} is longer than {MAX_ID_LENGTH} characters.")

        code = self.patientInfo.nationalityCode
        if code != UNKNOWN_NATIONALITY_CODE and _iso_to_numeric(code) is None:
            raise ValueError(
                "patientInfo.nationalityCode must be an ISO 3166-1 code "
                f"(alpha-3, alpha-2 or numeric) or '{UNKNOWN_NATIONALITY_CODE}'."
            )
        blood = self.patientInfo.bloodType
        if blood is not None and len(blood) > MAX_BLOOD_TYPE_LENGTH:
            raise ValueError(
                f"patientInfo.bloodType is longer than {MAX_BLOOD_TYPE_LENGTH} characters."
            )

        for name, limit in MAX_SYNC_LIST_ITEMS.items():
            if len(getattr(self, name)) > limit:
                raise ValueError(f"{name} has more than {limit} items.")
        background = self.backgroundHistory
        if background is not None:
            for name in ("chronicConditions", "familyHistory", "medications"):
                if len(getattr(background, name)) > MAX_BACKGROUND_LIST_ITEMS:
                    raise ValueError(
                        f"backgroundHistory.{name} has more than "
                        f"{MAX_BACKGROUND_LIST_ITEMS} items."
                    )

        for path, text in _walk_strings(self.model_dump(mode="json")):
            limit = (
                MAX_SIGNATURE_LENGTH if path.endswith("signatureBase64") else MAX_TEXT_LENGTH
            )
            if len(text) > limit:
                raise ValueError(f"{path} is longer than {limit} characters.")
        return self


# ============================================================================
# API RESPONSES
# ============================================================================

class PatientSyncResponse(BaseModel):
    status: str
    internal_id: str
    fhir_status: Optional[str] = Field(
        "unknown",
        description=(
            "'success' when every RDA bundle this sync needed is in the FHIR Store; "
            "'error' or 'skipped' when one was not delivered; 'in_progress' when "
            "another /sync for the same patient is sending them right now. Anything "
            "but 'success' means: keep the row pending and sync it again later."
        ),
    )
    vida_code: Optional[str] = Field(None, description="Código VIDA retornado por IHCE")
    message: str
    record_version: Optional[int] = Field(
        None, description="Server version of the record after this sync (send it as baseVersion next time)"
    )
    conflicts: List[str] = Field(
        default_factory=list,
        description=(
            "Parts of the payload the server did not apply because they were "
            "older than what it holds (e.g. a retired patient device), or not the "
            "device's to change, or edits of a visit / vaccination it already "
            "holds (visit_edit_not_applied:<encounterIdentifier>, "
            "vaccination_edit_not_applied:<vaccinationId>). "
            "missing_base_version: no baseVersion, and the payload would remove "
            "allergies or background items; the lists were united. "
            "identity_edit_not_applied: names, birth date, sex or document "
            "differ from the stored ones, which a sync never changes. "
            "blood_type_certified_not_changed: the stored blood type is "
            "certified, and the payload sends another one or withdraws the "
            "certification; neither is applied. "
            "patient_info_kept:<group>: the copy is based on an older "
            "recordVersion and says otherwise about a part of patientInfo the "
            "server changed since (weight, height, muac, bloodType, address, "
            "nationality, ethnicity, disabilityCategory, genderIdentity); the "
            "server's value stays. The rest of the record was synced."
        ),
    )
    record: Optional[PatientFullRecord] = Field(
        None,
        description=(
            "The record as stored after this sync, with its recordVersion, so "
            "the device can show and write to the chips what the server "
            "actually holds. Sent only when `conflicts` is not empty and the "
            "payload is the device's own copy (matched by patientId, not by the "
            "patient device: that match must not read a minor's record without the "
            "guardian device)."
        ),
    )


# ============================================================================
# API REQUESTS
# ============================================================================

class PatientSearchRequest(BaseModel):
    """
    Body for the strict patient lookup endpoint.

    Identity criteria travel in the request body (not the query string) so that
    the patient's document number, names and birth date never appear in access
    logs, proxy logs or browser history.
    """
    document_number: str = Field(
        ..., min_length=3,
        description="Número de documento de identidad del paciente (Res. 866 Elem. 2.2)",
    )
    birth_date: date = Field(..., description="Fecha de nacimiento del paciente (YYYY-MM-DD)")
    first_name: str = Field(
        ..., min_length=2,
        description="Nombre(s) del paciente — primer nombre, o primero y segundo",
    )
    last_name: str = Field(
        ..., min_length=2,
        validation_alias=AliasChoices("last_name", "last_names"),
        description=(
            "Apellidos del paciente — uno solo si solo tiene uno, ambos si tiene "
            "dos"
        ),
    )
    guardian_name: Optional[str] = Field(
        None, min_length=3,
        description="Nombre completo del cuidador (refuerza la verificación si el paciente tiene cuidador)",
    )
    access_reason: Optional[str] = Field(
        None, max_length=500,
        description=(
            "Motivo de la consulta. Se guarda en el registro de accesos junto con "
            "quién buscó y cuándo; la búsqueda no exige el dispositivo del cuidador."
        ),
    )

    model_config = ConfigDict(populate_by_name=True)


class PatientScanRequest(BaseModel):
    """
    Body of ``POST /patients/scan``: the patient device UID travels in the
    body, not the URL, so it never reaches access or proxy logs (the project
    treats device UIDs as PHI).
    """
    device_uid: str = Field(..., min_length=1, max_length=128,
                            description="UID de hardware del dispositivo del paciente")
    guardian_device_uid: Optional[str] = Field(
        None, max_length=128,
        description="UID del dispositivo del cuidador; obligatorio para menores",
    )


#: One line of text: no control characters, and not blank.
_IdentityText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]


class PatientIdentityFields(BaseModel):
    """
    The whole identity as it must read after the correction.

    Every field is required, the second names too (``null`` for none): a field
    left out by mistake is a 422, not a name erased.
    """
    identification: PatientIdentification
    firstName: _IdentityText
    secondName: Optional[_IdentityText]
    firstLastName: _IdentityText
    secondLastName: Optional[_IdentityText]
    dob: date
    biologicalSex: BiologicalSex

    model_config = ConfigDict(extra="forbid")

    @field_validator("identification")
    @classmethod
    def _document_number_is_usable(cls, value: PatientIdentification) -> PatientIdentification:
        number = value.documentNumber.strip()
        if not normalize_document_number(number) or not number.isprintable() or len(number) > 64:
            raise ValueError("documentNumber must hold letters or digits, up to 64 characters.")
        return value.model_copy(update={"documentNumber": number})

    @field_validator("dob")
    @classmethod
    def _dob_is_possible(cls, value: date) -> date:
        if not date(1900, 1, 1) <= value <= datetime.now(timezone.utc).date():
            raise ValueError("dob must be between 1900-01-01 and today.")
        return value


class IdentityCorrectionRequest(BaseModel):
    """Body of ``POST /patients/identity-correction``."""
    patientId: str = Field(
        ..., min_length=1, max_length=MAX_ID_LENGTH,
        description="patientId of the record, as /search returned it",
    )
    recordVersion: int = Field(
        ..., ge=1,
        description="recordVersion of the record the administrator is looking at",
    )
    reason: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=10, max_length=500, pattern=r"^[^\x00]+$"
        ),
    ] = Field(..., description="Why the identity is wrong. Kept with the correction")
    identity: PatientIdentityFields

    model_config = ConfigDict(extra="forbid")


class IdentityCorrectionResponse(BaseModel):
    status: str
    record_version: int = Field(..., description="Version of the record after the correction")
    changed_fields: List[str] = Field(..., description="patientInfo fields that changed")
    fhir_status: str = Field(
        ...,
        description=(
            "Delivery of the new RDA-Paciente, as in /sync. If it is not 'success' the "
            "correction is saved all the same and the patient's next /sync sends it"
        ),
    )


class PatientAccessQuery(BaseModel):
    """Which patient's access ledger to read: server id or current patient device UID."""
    patient_id: Optional[str] = Field(None, min_length=1, max_length=128)
    device_uid: Optional[str] = Field(None, min_length=1, max_length=128)
    limit: int = Field(100, ge=1, le=500)

    @model_validator(mode="after")
    def _exactly_one_key(self):
        if (self.patient_id is None) == (self.device_uid is None):
            raise ValueError("Provide exactly one of patient_id or device_uid.")
        return self


class PatientAccessEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    actor_id: str
    organization_id: str
    channel: str
    guardian_factor: bool
    reason: Optional[str] = None
    accessed_at: datetime


class EmergencyAccessView(BaseModel):
    """A break-glass opening recorded offline by the device and synced later."""
    model_config = ConfigDict(from_attributes=True)

    patient_uid: str = Field(..., description="Patient device UID the phone read (may be a retired one)")
    user_id: Optional[str] = Field(None, description="Actor the device declared")
    uploaded_by: Optional[str] = Field(None, description="Authenticated user who synced it")
    organization_id: str = Field(..., description="Organization of that user")
    reason: str
    occurred_at: str = Field(..., description="Device time (ISO 8601)")
    received_at: datetime = Field(..., description="Server receipt time")


class DeviceChangeView(BaseModel):
    """A device retired from the record: replaced, lost or damaged. No UID."""

    device_role: str = Field(..., description="'patient' or 'guardian' device")
    reason: str = Field(..., description="'lost', 'damaged' or 'replaced'")
    retired_by: Optional[str] = Field(None, description="User who made the change, when known")
    organization_id: Optional[str] = Field(None, description="Organization of that user")
    retired_at: datetime


class IdentityCorrectionView(BaseModel):
    """A correction to who the patient is. Field names only, never the values."""

    actor_id: str
    organization_id: str
    reason: str
    changed_fields: List[str]
    record_version: int
    corrected_at: datetime


class PatientAccessResponse(BaseModel):
    patient_id: str
    entries: List[PatientAccessEntry]
    emergency_entries: List[EmergencyAccessView] = Field(
        default_factory=list,
        description="Openings without the guardian device, made offline (newest received first)",
    )
    device_changes: List[DeviceChangeView] = Field(
        default_factory=list,
        description="Patient and guardian devices retired from the record (newest first)",
    )
    identity_corrections: List[IdentityCorrectionView] = Field(
        default_factory=list,
        description="Corrections to the patient's identity (newest first)",
    )
