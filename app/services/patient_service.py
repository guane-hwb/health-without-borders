import copy
import hashlib
import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func, text
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.phi_sanitizer import pseudonym, safe_patient_ref
from app.core.text_normalizer import (
    DOCUMENT_SEPARATORS,
    normalize_document_number,
    normalize_text,
    text_matches,
)
from app.db.errors import violates
from app.db.models import Patient, PatientIdentityCorrection, RetiredDeviceUid
from app.schemas.patient import (
    UNKNOWN_NATIONALITY_CODE,
    IdentityCorrectionRequest,
    PatientFullRecord,
    PatientInfo,
)
from app.services.iso3166 import to_alpha3
from app.services.record_merger import drops_declarative_items, merge_patient_records

# Setup Logger
logger = logging.getLogger(__name__)


class DeviceUidConflictError(Exception):
    """
    Raised when a patient sync would bind a ``device_uid`` (NFC tag / patient device)
    that is already registered to a different patient.

    ``device_uid`` is globally unique, so this covers both a brand-new patient
    reusing an existing tag and a device replacement that points an existing
    patient at a tag owned by someone else. The API layer maps this to a
    ``409 Conflict`` instead of a generic ``500``.
    """


class ConcurrentSyncError(Exception):
    """
    Raised when another request created the same new patient (same
    ``patientId``) between this sync's checks and its commit: the app retried
    while its first attempt was still running. Retrying is right — the next
    attempt merges into the record the first one created — so the API maps
    this to a transient ``503 sync_in_progress``, never to a permanent ``409``.
    """


class IdentityMismatchError(Exception):
    """
    Raised when a sync resolves to an existing patient through the patient device
    UID alone (the payload's ``patientId`` is not that record's) and the
    payload does not prove it is the same person. The UID is readable by any
    NFC phone, so it is not enough to merge into — let alone to change the
    guardians of — a child's record. Mapped to ``409 identity_mismatch``.
    """


class DeviceRetiredError(Exception):
    """
    Raised when a NEW patient would be registered on a patient device UID the
    server already retired (lost, damaged or replaced). Mapped to
    ``409 device_retired``.
    """


class InvalidPatientDataError(Exception):
    """
    Raised when the database rejects a value the schema let through — a string
    longer than its column, for example. It is the client's data that is wrong,
    so the API layer maps this to a ``422`` rather than a ``500`` that the app
    would retry forever.
    """


class PatientNotFoundError(Exception):
    """No patient has that ``patientId``. The API layer answers ``404``."""


class OtherOrganizationError(Exception):
    """The patient was registered by another organization (``403``)."""


class RecordChangedError(Exception):
    """The record changed since the caller read it (``409``)."""


class IdentityUnchangedError(Exception):
    """The correction says what the record already says (``409``)."""


class DuplicateIdentityError(Exception):
    """
    Raised when a sync would create a *second* patient record for an identity
    document (type + number) that is already registered under another
    ``device_uid``.

    ``device_uid`` only catches a patient device being reused. A child who lost their
    patient device and is registered from scratch in the next clinic arrives with a
    new tag *and* a new mobile-generated ``patientId``, so nothing collides and
    the same person silently ends up with two records and a split clinical
    history. The API layer maps this to a ``409 Conflict``, so the app keeps the
    record pending instead of duplicating the patient.
    """


# ---------------------------------------------------------------------------
# Background data hash computation
# ---------------------------------------------------------------------------

#: Fields stored and returned to the app but absent from the RDA-Paciente, so a
#: change in them alone does not send another copy of the same document.
_NOT_IN_RDA_PACIENTE = frozenset({
    "ethnicCommunity", "isBloodTypeCertified", "muac", "weight", "height", "bloodType",
    "nationalityName",
})
_ADDRESS_NOT_IN_RDA = frozenset({"street", "state", "zipCode"})
_BACKGROUND_NOT_IN_RDA = frozenset({"personalHistory", "familyHistoryNotes"})
_ALLERGY_NOT_IN_RDA = frozenset({"reaction", "notes"})


_DEVICE_UID_INDEX = "ix_patients_device_uid"
_FRONTEND_ID_CONSTRAINT = "uq_patient_frontend_id_org"


def _raise_for_new_patient_conflict(
    db: Session, exc: IntegrityError, patient_in: PatientFullRecord
) -> None:
    """
    Name what made the insert of a new patient fail (the session is rolled back).

    The checks before the insert passed, so another request committed in
    between. If it created this very patient (same ``patientId``), it is the
    app's own retry racing its first attempt: retrying is right. A patient device
    taken by a different patient is the usual conflict. Anything else is not a
    conflict the client can resolve and propagates as a server error.
    """
    on_device_uid = violates(exc, _DEVICE_UID_INDEX, "patients.device_uid")
    on_patient_id = violates(
        exc, _FRONTEND_ID_CONSTRAINT, "patients.frontend_patient_id, patients.organization_id"
    )
    if not (on_device_uid or on_patient_id):
        raise exc
    same_sync = (
        db.query(Patient.id).filter(Patient.frontend_patient_id == patient_in.patientId).first()
        is not None
    )
    if same_sync:
        raise ConcurrentSyncError(
            "This patient was created by another request a moment ago; retry."
        ) from exc
    raise DeviceUidConflictError(
        "A patient is already registered with this device tag."
    ) from exc


def mirror_columns(record: dict) -> dict:
    """
    The relational copies of fields held in the JSON record.

    Statistics group by ``nationality_code`` and ``/search`` confirms identity
    with the guardian names, so these columns must follow the stored record on
    every write: they were set only at creation, and a corrected nationality or
    a removed second guardian lived on in reports and in identity checks.
    Nationality is kept as alpha-3 so 'VE', 'VEN' and '862' count as one country.
    """
    info = record.get("patientInfo") or {}
    guardian = record.get("guardianInfo") or {}
    guardian2 = record.get("guardian2Info") or {}
    return {
        "nationality_code": to_alpha3(info.get("nationalityCode")) or UNKNOWN_NATIONALITY_CODE,
        "blood_type": info.get("bloodType"),
        "guardian_name": guardian.get("name"),
        "guardian_phone": guardian.get("phone"),
        "guardian2_name": guardian2.get("name"),
        "guardian2_phone": guardian2.get("phone"),
    }


def _without(value: Any, names: frozenset[str]) -> Any:
    return {k: v for k, v in value.items() if k not in names} if isinstance(value, dict) else value


def compute_background_hash(record: dict) -> str:
    """
    Compute a SHA-256 hash over the patient fields that are part of the
    RDA-Paciente bundle (everything except medicalHistory and
    vaccinationRecord, which go into RDA-Consulta bundles).

    When this hash changes between syncs, the RDA-Paciente bundle must
    be re-generated and re-sent to the FHIR Store.

    Fields included:
      - patientInfo (demographics, identification)
      - backgroundHistory (chronic conditions, family history, medications)
      - allergies

    What the document does not carry is left out (the ``_..._NOT_IN_RDA``
    sets, and the guardians): a change there would only send it again.
    """
    patient_info = _without(record.get("patientInfo"), _NOT_IN_RDA_PACIENTE)
    if isinstance(patient_info, dict) and "address" in patient_info:
        patient_info["address"] = _without(patient_info["address"], _ADDRESS_NOT_IN_RDA)
    background_fields = {
        "patientInfo": patient_info,
        "backgroundHistory": _without(record.get("backgroundHistory"), _BACKGROUND_NOT_IN_RDA),
        "allergies": [_without(a, _ALLERGY_NOT_IN_RDA) for a in record.get("allergies") or []],
    }
    # Deterministic serialization — sort keys so field order doesn't
    # cause false positives.
    serialized = json.dumps(background_fields, sort_keys=True, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------

def get_patient_by_device_uid(db: Session, device_uid: str) -> Optional[Patient]:
    """
    Fetches a patient using a hardware tag.
    Patients are global — any authenticated professional can access any patient.
    """
    return db.query(Patient).filter(
        Patient.device_uid == device_uid,
    ).first()


def get_retired_device_uid(
    db: Session, device_uid: str
) -> Optional[RetiredDeviceUid]:
    """
    Return the most recent retirement record for a ``device_uid``, or None.

    Used so a scan of a patient device that was retired (lost/damaged/replaced) can be
    answered distinctly — "this tag was retired and no longer belongs to HWB" —
    instead of as a generic 404 that looks like a blank or unknown chip.
    """
    return (
        db.query(RetiredDeviceUid)
        .filter(RetiredDeviceUid.device_uid == device_uid)
        .order_by(RetiredDeviceUid.retired_at.desc())
        .first()
    )


def _record_guardian_retirements(
    db: Session,
    *,
    old_record: Optional[dict],
    patient_in: PatientFullRecord,
    patient_id: str,
    reason: str,
    actor_user_id: Optional[str],
) -> None:
    """
    Append retirement rows for any guardian device UID that is being replaced or
    removed on this sync.

    Guardian UIDs live inside ``full_record_json`` (``guardianInfo.device_uid``
    and ``guardian2Info.device_uid``), not on a Patient column. We compare the
    persisted (old) UID of each guardian slot against the incoming one; when the
    old UID is non-empty and differs from the new one, the old UID is retired
    with ``device_role='guardian'``.

    Idempotent: after a successful sync the stored UID equals the incoming one,
    so a retried sync retires nothing further. A slot whose guardian was removed
    (incoming UID empty/absent) still retires the old UID.
    """
    old = old_record or {}
    guardian2 = patient_in.guardian2Info
    slots = (
        (
            (old.get("guardianInfo") or {}).get("device_uid"),
            patient_in.guardianInfo.device_uid,
        ),
        (
            (old.get("guardian2Info") or {}).get("device_uid"),
            guardian2.device_uid if guardian2 is not None else None,
        ),
    )
    for old_uid, new_uid in slots:
        old_norm = (old_uid or "").strip()
        new_norm = (new_uid or "").strip()
        if old_norm and old_norm != new_norm:
            db.add(
                RetiredDeviceUid(
                    device_uid=old_norm,
                    patient_id=patient_id,
                    reason=reason,
                    retired_by=actor_user_id,
                    device_role="guardian",
                )
            )
            logger.info(
                "Guardian device retired for patient %s reason=%s",
                safe_patient_ref(patient_id),
                reason,
            )


def _ensure_device_uid_available(
    db: Session, device_uid: str, exclude_patient_id: Optional[str] = None
) -> None:
    """
    Guard the global uniqueness of ``device_uid`` before a write.

    Raises ``DeviceUidConflictError`` if the tag is already bound to a different
    patient. On creation, any existing owner is a conflict. On patient device
    replacement, the tag's current owner may legitimately be the same patient,
    so ``exclude_patient_id`` is used to skip that self-match.
    """
    owner = get_patient_by_device_uid(db, device_uid)
    if owner is not None and owner.id != exclude_patient_id:
        logger.warning(
            "Device tag already registered to another patient existing_ref=%s device=%s",
            safe_patient_ref(owner.id),
            pseudonym(device_uid),
        )
        raise DeviceUidConflictError(
            "A patient is already registered with this device tag."
        )


# Maximum rows pulled for in-Python name matching. ``document_number`` +
# ``birth_date`` is an identity pair, so real candidate sets are 1 row; the cap
# only bounds the damage of dirty data (duplicate registrations) and never
# widens access — more than one surviving match is denied anyway.
_CANDIDATE_LIMIT = 10


def _normalized_document_column(column):
    """
    SQL expression that reduces a stored document number to the same canonical
    form as ``normalize_document_number``, so "VZ-9876543" is found by
    "vz 9876543". Uses only ``lower``/``replace``, which behave identically on
    PostgreSQL and on the SQLite used by the test suite.

    Diacritics are not stripped here (no portable SQL primitive does it) —
    identity document numbers are alphanumeric, so there is nothing to strip.
    """
    expression = func.lower(column)
    for separator in DOCUMENT_SEPARATORS:
        expression = func.replace(expression, separator, "")
    return expression


# Document types that stand in for "no usable identity document" (adulto/menor
# sin identificar, sin identificación). Their number is a placeholder assigned
# at registration, so two records sharing one is not evidence of the same
# person — the duplicate-identity guard skips them.
UNIDENTIFIED_DOCUMENT_TYPES = frozenset({"AS", "MS", "SI"})


def get_patient_by_document(
    db: Session, document_type: Optional[str], document_number: Optional[str]
) -> Optional[Patient]:
    """
    Fetch the patient registered under an identity document, or None.

    The number is compared in canonical form (see ``normalize_document_number``)
    so "VZ-9876543" and "vz 9876543" resolve to the same person. The type is
    compared literally: it is a closed code list (``DocumentType``) persisted
    from the enum value, so there is nothing to normalize.
    """
    normalized = normalize_document_number(document_number)
    if not document_type or not normalized:
        return None
    return (
        db.query(Patient)
        .filter(
            Patient.document_type == document_type,
            _normalized_document_column(Patient.document_number) == normalized,
        )
        .first()
    )


def _identity_lock_key(document_type: str, normalized_number: str) -> int:
    """A signed 64-bit key for pg_advisory_xact_lock, the same in every instance."""
    digest = hashlib.sha256(
        f"hwb-identity|{document_type}|{normalized_number}".encode()
    ).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def _lock_identity(db: Session, document_type: str, document_number: Optional[str]) -> None:
    """
    Serialise registrations of the same identity document.

    The duplicate check reads before it writes, and nothing in the schema stops
    two copies (there is no unique index: existing data may hold duplicates).
    Two simultaneous registrations of the same child from two devices both
    passed the check and created two patients (backend audit 2026-11-04,
    be-nov26-guardia-de-identidad-duplicada-sin-restriccion). The second one
    now waits here until the first commits, then finds its row and gets the
    409. The lock belongs to the transaction, so commit or rollback frees it.
    SQLite (tests, local) runs one writer at a time and needs none.
    """
    normalized = normalize_document_number(document_number)
    if not normalized or db.get_bind().dialect.name != "postgresql":
        return
    db.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": _identity_lock_key(document_type, normalized)},
    )


def _ensure_identity_available(
    db: Session,
    document_type: Optional[str],
    document_number: Optional[str],
    exclude_patient_id: Optional[str] = None,
) -> None:
    """
    Guard against registering the same person twice under different patient devices.

    Raises ``DuplicateIdentityError`` if the identity document (type + number)
    already belongs to another patient record. The creation path and
    ``correct_patient_identity`` need this: a sync never changes the
    identification block of an existing record.

    Placeholder document types (``UNIDENTIFIED_DOCUMENT_TYPES``) are skipped —
    their numbers are assigned locally at registration and say nothing about who
    the patient is, so enforcing uniqueness on them would block every unnamed
    patient after the first.
    """
    if not document_type or document_type in UNIDENTIFIED_DOCUMENT_TYPES:
        return
    _lock_identity(db, document_type, document_number)
    owner = get_patient_by_document(db, document_type, document_number)
    if owner is not None and owner.id != exclude_patient_id:
        logger.warning(
            "Identity document already registered existing_ref=%s type=%s doc=%s",
            safe_patient_ref(owner.id),
            document_type,
            pseudonym(document_number or ""),
        )
        raise DuplicateIdentityError(
            "A patient is already registered with this identity document."
        )


def _stored_given_names(patient: Patient) -> tuple[Optional[str], ...]:
    """
    Every given name on record for a patient.

    ``first_name`` is mirrored in a relational column, but the second given name
    only lives in the authoritative ``full_record_json`` payload, and clinicians
    type what the document shows ("Santiago Andrés"). Reading it here keeps both
    names searchable without a schema migration. The payload is patient-supplied
    JSON, so every step is defensive.
    """
    second_name = None
    record = patient.full_record_json
    if isinstance(record, dict):
        patient_info = record.get("patientInfo")
        if isinstance(patient_info, dict):
            second_name = patient_info.get("secondName")
    return (patient.first_name, second_name)


def _identity_matches(
    patient: Patient,
    first_name: str,
    last_name: str,
    guardian_name: Optional[str],
) -> bool:
    """
    Confirm a candidate row against the typed names, tolerating accents, case
    and partial entry (see ``text_matches``).
    """
    if not text_matches(first_name, *_stored_given_names(patient)):
        return False

    if not text_matches(last_name, patient.last_name, patient.second_last_name):
        return False

    if guardian_name and not text_matches(
        guardian_name, patient.guardian_name, patient.guardian2_name
    ):
        return False

    return True


def find_patient_strict(
    db: Session,
    document_number: str,
    birth_date: date,
    first_name: str,
    last_name: str,
    guardian_name: Optional[str] = None,
) -> Optional[Patient]:
    """
    Strict patient lookup — returns exactly one patient or None.

    All four mandatory parameters must match for a result to be returned. This
    prevents accidental exposure of patient data and complies with Ley 1581 de
    2012 (Habeas Data) and Resolución 1888/2025 privacy requirements.

    Identity is pinned by ``document_number`` + ``birth_date``; the names are a
    confirmation step, so they are compared on standardized text instead of
    literally — the same child is registered as "Andrés Guerrero" in one clinic
    and typed as "andres guerrero" in the next, and must still be found.

    Matching rules:
      - document_number: exact match, ignoring case and the optional separators
                         in ``DOCUMENT_SEPARATORS`` ("vz 987.6543" == "VZ-9876543")
      - birth_date:      exact match
      - first_name:      partial match against the patient's given names
                         (first and second), ignoring case and accents
      - last_name:       partial match against the patient's last names — one
                         or both, in any order ("Guerrero", "Duque Guerrero")
      - guardian_name:   if provided, partial match against either guardian

    Returns None if zero or more than one patient matches (ambiguous = denied).
    A number made only of separators ("---") never matches: it normalizes to
    an empty string, which would otherwise find every patient stored without a
    document number.
    """
    normalized_document = normalize_document_number(document_number)
    if not normalized_document:
        return None
    candidates = (
        db.query(Patient)
        .filter(
            _normalized_document_column(Patient.document_number) == normalized_document,
            Patient.birth_date == birth_date,
        )
        # One more than the cap, so a set the cap would cut is seen as such:
        # without an order, which ten rows came back depended on the query
        # plan, and the one that made the lookup ambiguous could be left out.
        .limit(_CANDIDATE_LIMIT + 1)
        .all()
    )
    if len(candidates) > _CANDIDATE_LIMIT:
        logger.warning(
            "Ambiguous patient lookup doc=%s — more than %d candidates, access denied",
            pseudonym(document_number),
            _CANDIDATE_LIMIT,
        )
        return None

    results = [
        patient
        for patient in candidates
        if _identity_matches(patient, first_name, last_name, guardian_name)
    ]

    if len(results) == 1:
        return results[0]

    if len(results) > 1:
        logger.warning(
            "Ambiguous patient lookup doc=%s — %d matches, access denied",
            pseudonym(document_number),
            len(results),
        )

    return None


# ---------------------------------------------------------------------------
# Create / Update
# ---------------------------------------------------------------------------

def _find_patient_for_sync(
    db: Session,
    frontend_patient_id: str,
    device_uid: Optional[str],
    *,
    lock: bool = False,
) -> Optional[Patient]:
    """
    Resolve the single global patient record a sync should merge into.

    Patients are global: the same child is one shared record across every
    organization, so identity is no longer scoped by ``organization_id``.
    Resolution order:

      1. ``frontend_patient_id`` — this device's own prior record. Covers
         re-syncs and device replacement (where the incoming ``device_uid``
         is new), so the existing record is updated in place rather than
         duplicated, and a device pointing its own patient at a tag owned by
         someone else is handled downstream by the replacement guard.
      2. ``device_uid`` — the hardware tag. A different organization scanning
         the same child's device resolves to the existing record and merges
         into it (an identity guard in ``create_or_update_patient`` refuses the
         merge if the tag presents a different identity document).

    Returns None only when neither signal matches — a genuinely new patient.

    ``lock=True`` takes a row lock (``SELECT … FOR UPDATE``) held until the
    caller commits, so two syncs of the same patient are serialised: the second
    one merges on top of the first instead of overwriting it with a merge of
    the same stale read (a lost update that dropped a confirmed visit).
    """
    query = db.query(Patient)
    if lock:
        query = query.with_for_update()
    existing = query.filter(Patient.frontend_patient_id == frontend_patient_id).first()
    if existing is not None:
        return existing
    if device_uid:
        return query.filter(Patient.device_uid == device_uid).first()
    return None


def _retired_uids(db: Session, uids: set[str]) -> set[str]:
    """The subset of ``uids`` present in the retirement ledger."""
    uids = {uid for uid in uids if uid}
    if not uids:
        return set()
    rows = (
        db.query(RetiredDeviceUid.device_uid)
        .filter(RetiredDeviceUid.device_uid.in_(uids))
        .distinct()
        .all()
    )
    return {row[0] for row in rows}


def _guardians_differ(stored_record: Optional[dict], patient_in: PatientFullRecord) -> bool:
    """Whether the payload names other guardians, or other devices, than stored."""
    def identity(guardian) -> tuple:
        if not guardian:
            return (None, None, None)
        return (
            normalize_text(guardian.get("name") or ""),
            (guardian.get("device_uid") or "").strip(),
            normalize_document_number(guardian.get("documentNumber")),
        )

    stored = stored_record or {}
    incoming = patient_in.model_dump(mode="json", include={"guardianInfo", "guardian2Info"})
    return any(
        identity(stored.get(slot)) != identity(incoming.get(slot))
        for slot in ("guardianInfo", "guardian2Info")
    )


#: What a stale payload is kept from changing (see merge_patient_records): the
#: patient device, the guardians and the declarative lists.
_STALE_PROTECTED_KEYS = (
    "device_uid", "guardianInfo", "guardian2Info", "allergies", "backgroundHistory",
)


def _stale_rule_changes_nothing(stored_record: dict, incoming_record: dict) -> bool:
    """
    Whether the payload says the same as the stored record about everything
    the stale merge protects.

    Then the old base loses nothing: merged conservatively or not, the result
    is the same. It is what a retry looks like when its first attempt was
    saved but the answer never reached the device (a client timeout).
    """
    return all(
        stored_record.get(key) == incoming_record.get(key) for key in _STALE_PROTECTED_KEYS
    )


#: The parts of patientInfo a copy based on an older recordVersion must not
#: take back (RULE 1c in create_or_update_patient). Fields that go together (a
#: value and what qualifies it) form one group, versioned and kept as one. The
#: identity fields are not here: RULE 1 never lets a sync change them.
PATIENT_INFO_GROUPS: dict[str, tuple[str, ...]] = {
    "weight": ("weight",),
    "height": ("height",),
    "muac": ("muac",),
    "bloodType": ("bloodType", "isBloodTypeCertified"),
    "address": ("address",),
    "nationality": ("nationalityCode", "nationalityName"),
    "ethnicity": ("ethnicity", "ethnicCommunity"),
    "disabilityCategory": ("disabilityCategory",),
    "genderIdentity": ("genderIdentity",),
}


def _info_value(info: dict, field: str) -> Any:
    # Records stored before the flag existed lack it; they mean false.
    if field == "isBloodTypeCertified":
        return info.get(field) is True
    return info.get(field)


def _group_differs(group: str, a: dict, b: dict) -> bool:
    return any(
        _info_value(a, field) != _info_value(b, field) for field in PATIENT_INFO_GROUPS[group]
    )


def _keep_newer_patient_info(
    stored_info: dict, incoming_info: dict, versions: dict, base_version: int
) -> list[str]:
    """
    Put back, in ``incoming_info``, every group the server changed after
    ``base_version`` and the copy says otherwise about; return those groups.

    The copy was made before that change, so its value is the one the server
    replaced: taking it would undo a newer weight or arm circumference recorded
    by another device (backend audit 2026-11-30,
    x-30nov26-copia-antigua-revierte-signos-vitales). A group the server has not
    changed since the base is the device's to change. When both changed it, the
    server's value stays and the app is told (decided 2026-12-02).

    A group without a version (records stored before 2026-12) counts as
    unchanged since version 0.
    """
    kept = []
    for group, fields in PATIENT_INFO_GROUPS.items():
        if versions.get(group, 0) <= base_version:
            continue
        if not _group_differs(group, stored_info, incoming_info):
            continue
        for field in fields:
            incoming_info[field] = stored_info.get(field)
        kept.append(group)
    return kept


def _patient_info_versions(
    stored_info: dict, saved_info: dict, versions: Optional[dict], new_version: int
) -> dict:
    """The versions after a save: each group that changed gets ``new_version``."""
    updated = dict(versions or {})
    for group in PATIENT_INFO_GROUPS:
        if _group_differs(group, stored_info, saved_info):
            updated[group] = new_version
    return updated


#: The identity fields a sync never changes on a stored patient (RULE 1 in
#: create_or_update_patient), compared as identity is matched elsewhere.
_IDENTITY_TEXT_FIELDS = ("firstName", "secondName", "firstLastName", "secondLastName")


def _identity_edits(stored_info: dict, incoming_info: dict) -> list[str]:
    """
    The identity fields where the payload says something else than the stored
    record, which the sync will not apply.

    A field the payload leaves empty is not an edit: a copy rebuilt from a
    device may lack the second names. Names compare without accents, case or
    extra spaces, the document number without separators. A field the stored
    record lacks (written by an older version) takes the payload's value, so it
    is not reported either, except the second names, which RULE 1 always keeps.
    """
    edits = []
    for field in _IDENTITY_TEXT_FIELDS:
        incoming = normalize_text(incoming_info.get(field))
        if not incoming:
            continue
        if field not in ("secondName", "secondLastName") and field not in stored_info:
            continue
        if incoming != normalize_text(stored_info.get(field)):
            edits.append(field)
    for field in ("dob", "biologicalSex"):
        value = incoming_info.get(field)
        if value and field in stored_info and str(value) != str(stored_info.get(field)):
            edits.append(field)
    stored_id = stored_info.get("identification")
    incoming_id = incoming_info.get("identification") or {}
    if isinstance(stored_id, dict) and (
        incoming_id.get("documentType") != stored_id.get("documentType")
        or normalize_document_number(incoming_id.get("documentNumber"))
        != normalize_document_number(stored_id.get("documentNumber"))
    ):
        edits.append("identification")
    return edits


def _blood_type_certified(stored_info: dict) -> bool:
    """Whether the stored record holds a certified blood type."""
    return stored_info.get("isBloodTypeCertified") is True and bool(
        (stored_info.get("bloodType") or "").strip()
    )


def _blood_type_edit(stored_info: dict, incoming: PatientInfo) -> bool:
    """
    Whether the payload tries to change a certified blood type: another value,
    or isBloodTypeCertified sent as false. An empty blood type is not an edit
    (a copy rebuilt from a device may lack it), and neither is a payload that
    leaves the flag out (app builds from before the field).
    """
    incoming_blood = (incoming.bloodType or "").strip().upper()
    if incoming_blood and incoming_blood != (stored_info.get("bloodType") or "").strip().upper():
        return True
    return "isBloodTypeCertified" in incoming.model_fields_set and not incoming.isBloodTypeCertified


def _same_person(existing: Patient, patient_in: PatientFullRecord) -> bool:
    """
    Whether a payload that reached ``existing`` through its patient device UID is the
    same child.

    If the stored patient has a real identity document, the payload must carry
    the same number — an empty one no longer passes (it used to, which let
    anyone who read the patient device UID take over the record). Only when the
    stored patient has no real document (none, or a placeholder type such as
    AS/MS/SI whose numbers are local) does it fall back to birth date plus given
    name and first surname.
    """
    identification = patient_in.patientInfo.identification
    existing_doc = normalize_document_number(existing.document_number)
    if existing_doc and (existing.document_type or "") not in UNIDENTIFIED_DOCUMENT_TYPES:
        return normalize_document_number(identification.documentNumber) == existing_doc
    info = patient_in.patientInfo
    return (
        existing.birth_date == info.dob
        and normalize_text(existing.first_name or "") == normalize_text(info.firstName)
        and normalize_text(existing.last_name or "") == normalize_text(info.firstLastName)
    )


def _was_same_person(db: Session, existing: Patient, patient_in: PatientFullRecord) -> bool:
    """
    Whether the payload carries an identity ``existing`` had before a correction.

    A chip or a phone that has not heard of the correction still says the old
    document. Refusing it would leave its visits out for good; the old identity
    it brings is not applied (RULE 1).
    """
    corrections = db.query(PatientIdentityCorrection.previous).filter(
        PatientIdentityCorrection.patient_id == existing.id
    )
    for (previous,) in corrections:
        document = previous.get("identification") or {}
        dob = previous.get("dob")
        former = Patient(
            document_type=document.get("documentType"),
            document_number=document.get("documentNumber"),
            first_name=previous.get("firstName"),
            last_name=previous.get("firstLastName"),
            birth_date=date.fromisoformat(dob) if dob else None,
        )
        if _same_person(former, patient_in):
            return True
    return False


#: ``create_or_update_patient`` without ``expected_patient_id``: no check.
_ANY_PATIENT = object()


def _recorded_by(org_id: Optional[str], actor_user_id: Optional[str]) -> Optional[dict]:
    """Who recorded the items this sync adds, for the merge to stamp."""
    if not actor_user_id:
        return None
    return {
        "recordedByOrganizationId": org_id,
        "recordedByUserId": actor_user_id,
        "recordedAt": datetime.now(timezone.utc).isoformat(),
    }


def get_stored_record_for_sync(
    db: Session, frontend_patient_id: str, device_uid: Optional[str]
) -> tuple[Optional[str], Optional[dict]]:
    """
    Return the id of the patient a sync would merge into and a copy of its
    stored record, or ``(None, None)`` if the patient does not exist yet.

    Uses the same identity resolution as the upsert (``_find_patient_for_sync``)
    so the checks that run before any expensive work — which visits are new,
    whether a nurse is adding clinical history, which background items are
    already coded — look at the same record the write will target, including
    one first registered by a different organization. The id goes to
    ``create_or_update_patient`` as ``expected_patient_id``: this read takes no
    lock, and the write must not land on another patient than the one checked.
    """
    existing = _find_patient_for_sync(db, frontend_patient_id, device_uid)
    if not existing:
        return None, None
    return existing.id, copy.deepcopy(existing.full_record_json or {})


def check_sync_admissible(db: Session, patient_in: PatientFullRecord) -> None:
    """
    Refuse, before any LLM call, a payload the write is certain to refuse.

    The guards live in ``create_or_update_patient``, which runs after the LLM
    has coded the new visits: a payload refused there had already sent its
    clinical notes to the model for a record that is never kept (backend audit
    2026-11-30, be-30nov26-notas-al-llm-antes-de-las-guardas, PoC-3). This
    repeats the guards that need nothing the LLM produces, raising the same
    errors.

    Read only and without locks, so it is a pre-check, not the decision: the
    write repeats every guard under its locks. It refuses only what the write
    would refuse with the same data; where the outcome depends on whether the
    copy is stale, it lets the payload through.
    """
    existing = _find_patient_for_sync(db, patient_in.patientId, patient_in.device_uid)
    if existing is None:
        _ensure_device_uid_available(db, patient_in.device_uid)
        if _retired_uids(db, {patient_in.device_uid}):
            raise DeviceRetiredError("This device tag was retired.")
        identification = patient_in.patientInfo.identification
        document_type = identification.documentType.value
        if document_type not in UNIDENTIFIED_DOCUMENT_TYPES and get_patient_by_document(
            db, document_type, identification.documentNumber
        ) is not None:
            raise DuplicateIdentityError(
                "A patient is already registered with this identity document."
            )
        return

    if (
        existing.frontend_patient_id != patient_in.patientId
        and not _same_person(existing, patient_in)
        and not _was_same_person(db, existing, patient_in)
    ):
        raise IdentityMismatchError(
            "This device tag is registered to a patient with a different identity."
        )

    # A new patient device for this record, when the copy cannot be stale (a
    # stale copy keeps the stored device, and the write does not check it).
    current_version = existing.record_version or 1
    if (
        patient_in.device_uid
        and patient_in.device_uid != existing.device_uid
        and (patient_in.baseVersion is None or patient_in.baseVersion >= current_version)
        and not _retired_uids(db, _payload_device_uids(patient_in))
    ):
        _ensure_device_uid_available(db, patient_in.device_uid, exclude_patient_id=existing.id)


def _payload_device_uids(patient_in: PatientFullRecord) -> set[str]:
    """Every patient and guardian device UID the payload carries."""
    guardian2 = patient_in.guardian2Info
    return {
        (patient_in.device_uid or "").strip(),
        (patient_in.guardianInfo.device_uid or "").strip(),
        ((guardian2.device_uid if guardian2 else None) or "").strip(),
    } - {""}


def _as_utc(value: datetime) -> datetime:
    # SQLite gives back naive datetimes; PostgreSQL keeps the zone.
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def claim_fhir_delivery(
    db: Session,
    patient_id: str,
    now: Optional[datetime] = None,
) -> Optional[tuple[list[str], Optional[str], bool, int]]:
    """
    Take the right to send this patient's RDA bundles, or None if another
    /sync holds it.

    Two overlapping /sync requests for the same patient used to read the same
    delivered encounters and both send the new RDA-Consulta (backend audit
    2026-11-04, be-nov26-reintento-duplica-rda-en-fhir). The claim is taken
    under the row lock and returns the delivery state read under that lock,
    so the bundles are decided after any delivery the other request recorded.
    It expires after FHIR_DELIVERY_CLAIM_SECONDS, so a request that dies while
    sending does not hold it.

    Returns (synced_encounter_ids, background_data_hash, rda_paciente_sent,
    rda_paciente_seq).
    """
    now = now or datetime.now(timezone.utc)
    patient = db.query(Patient).filter(Patient.id == patient_id).with_for_update().one()
    held_until = patient.fhir_delivery_claimed_until
    if held_until is not None and _as_utc(held_until) > now:
        db.rollback()
        return None
    patient.fhir_delivery_claimed_until = now + timedelta(
        seconds=settings.FHIR_DELIVERY_CLAIM_SECONDS
    )
    state = (
        list(patient.synced_encounter_ids or []),
        patient.background_data_hash,
        bool(patient.rda_paciente_sent),
        patient.rda_paciente_seq,
    )
    db.commit()
    return state


def record_fhir_delivery(
    db: Session,
    patient_id: str,
    accepted_encounter_ids: list[str],
    sent_background_hash: Optional[str],
    release_claim: bool = False,
    rda_paciente_unconfirmed: bool = False,
) -> None:
    """
    Record what the FHIR Store accepted, bundle by bundle.

    Only accepted bundles are recorded, each on its own: a failed RDA-Paciente
    leaves the hash untouched so the next sync re-sends it, and a failed
    RDA-Consulta does not force the ones that were accepted to be sent (and
    stored) again. The row is re-read under a lock and the ids are united with
    what is stored, so a concurrent sync's deliveries are not overwritten.

    ``release_claim`` gives back the claim taken by claim_fhir_delivery, in the
    same transaction, so the next /sync sees what this one delivered.

    ``rda_paciente_unconfirmed`` says an RDA-Paciente was sent and not
    accepted. The FHIR Store may hold it all the same (its answer was lost), so
    the last hash is no longer known to be what the Store shows: it is
    forgotten and the next /sync sends the background again, even if it went
    back to what it was before.
    """
    if not accepted_encounter_ids and sent_background_hash is None and not release_claim:
        return
    patient = db.query(Patient).filter(Patient.id == patient_id).with_for_update().one()
    if release_claim:
        patient.fhir_delivery_claimed_until = None
    if accepted_encounter_ids:
        patient.synced_encounter_ids = sorted(
            set(patient.synced_encounter_ids or []) | set(accepted_encounter_ids)
        )
    if sent_background_hash is not None:
        patient.rda_paciente_sent = True
        patient.background_data_hash = sent_background_hash
        patient.rda_paciente_seq += 1
    elif rda_paciente_unconfirmed:
        patient.background_data_hash = None
    db.commit()


def create_or_update_patient(
    db: Session,
    patient_in: PatientFullRecord,
    org_id: str,
    actor_user_id: Optional[str] = None,
    conflicts: Optional[list[str]] = None,
    expected_patient_id: Any = _ANY_PATIENT,
) -> tuple["Patient", list[str], str, bool]:
    """
    Persists patient data into the local PostgreSQL database.

    Returns:
        Tuple of (Patient instance, synced_encounter_ids, old_bg_hash, rda_paciente_sent).

        The caller uses synced_encounter_ids to determine which visits
        are new, and old_bg_hash to decide whether the
        RDA-Paciente bundle needs regeneration.

    ``conflicts``, when given, receives a code for every part of the payload
    that was deliberately not applied (see ``PatientSyncResponse.conflicts``).

    ``expected_patient_id``: the patient (or ``None`` for a new one) that
    ``get_stored_record_for_sync`` resolved when the caller checked the
    payload. If the locked lookup here resolves another one, a concurrent sync
    changed which record this payload belongs to after those checks (security
    review F4): raises ``ConcurrentSyncError`` so the app retries and the
    checks run again against the right record.
    """
    if conflicts is None:
        conflicts = []

    # Resolve the single global patient this sync belongs to. Patients are
    # shared across organizations, so identity is the mobile-generated
    # frontend_patient_id first (this device's own record) and the hardware
    # tag (device_uid) second — a second organization scanning the same
    # patient device merges into the existing record instead of colliding on the
    # unique device_uid.
    existing_patient = _find_patient_for_sync(
        db, patient_in.patientId, patient_in.device_uid, lock=True
    )
    if expected_patient_id is not _ANY_PATIENT:
        resolved_id = existing_patient.id if existing_patient is not None else None
        if resolved_id != expected_patient_id:
            logger.warning(
                "Sync target changed between the checks and the write expected=%s resolved=%s",
                safe_patient_ref(expected_patient_id) if expected_patient_id else "new",
                safe_patient_ref(resolved_id) if resolved_id else "new",
            )
            raise ConcurrentSyncError(
                "Another sync changed which patient this payload resolves to."
            )

    # Merge-by-tag guard. When the match came from the hardware tag rather than
    # this device's own record (frontend_patient_id differs), the payload was
    # built from scratch for a patient device that already belongs to someone. The
    # UID alone is public, so the payload must prove it is the same child —
    # an empty document no longer passes — and even then it may add clinical
    # data but not replace the guardians or their devices (the guardian device is
    # the second factor for reading a minor's record).
    resolved_by_tag = (
        existing_patient is not None
        and existing_patient.frontend_patient_id != patient_in.patientId
    )
    if existing_patient is not None and resolved_by_tag:
        if not _same_person(existing_patient, patient_in) and not _was_same_person(
            db, existing_patient, patient_in
        ):
            logger.warning(
                "Sync tag identity mismatch existing_ref=%s device=%s",
                safe_patient_ref(existing_patient.id),
                pseudonym(patient_in.device_uid or ""),
            )
            raise IdentityMismatchError(
                "This device tag is registered to a patient with a different identity."
            )
        if _guardians_differ(existing_patient.full_record_json, patient_in):
            conflicts.append("guardians_not_changed_by_tag_resolved_sync")

    # Serialize the full JSON once to ensure consistency
    new_record_dump = patient_in.model_dump(mode="json")

    # retiredDeviceReason is a transport-only signal for patient device re-labeling;
    # it must never be persisted into the authoritative clinical record or
    # echoed back on /scan. Drop it before hashing, merging or storing.
    new_record_dump.pop("retiredDeviceReason", None)
    # Same for the version fields: the version lives in patients.record_version
    # and is added to /scan and /search responses, never stored in the JSON.
    new_record_dump.pop("baseVersion", None)
    new_record_dump.pop("recordVersion", None)

    # Compute the new background hash
    new_bg_hash = compute_background_hash(new_record_dump)

    if existing_patient:
        logger.info("Updating existing patient: %s", safe_patient_ref(existing_patient.id))
        # A row written without its JSON is treated as an empty record.
        old_record_dump = existing_patient.full_record_json or {}

        # A payload that still carries a patient device or guardian device the server
        # has already retired is, by construction, older than the stored
        # record: an offline copy from before a replacement. Applying it
        # "last write wins" re-activated the lost patient device and erased what was
        # recorded since (an allergy, the new guardian device). Keep the stored
        # identifiers and guardians, unite the declarative lists, and still
        # take the new visits / vaccinations it brings.
        incoming_guardian_uids = {
            (patient_in.guardianInfo.device_uid or "").strip(),
            ((patient_in.guardian2Info.device_uid if patient_in.guardian2Info else None) or "").strip(),
        }
        stored_guardian_uids = {
            ((old_record_dump.get("guardianInfo") or {}).get("device_uid") or "").strip(),
            ((old_record_dump.get("guardian2Info") or {}).get("device_uid") or "").strip(),
        }
        changed_uids = incoming_guardian_uids - stored_guardian_uids
        if patient_in.device_uid != existing_patient.device_uid:
            changed_uids.add(patient_in.device_uid)
        stale = bool(_retired_uids(db, changed_uids))
        if stale:
            logger.warning(
                "Stale sync payload (carries a retired device UID) patient=%s",
                safe_patient_ref(existing_patient.id),
            )
            conflicts.append("stale_payload_retired_device_uid")

        # The general case: the device says which version its copy is based on.
        # Without baseVersion, see keep_server_lists below.
        current_version = existing_patient.record_version or 1
        if (
            patient_in.baseVersion is not None
            and patient_in.baseVersion < current_version
            and not _stale_rule_changes_nothing(old_record_dump, new_record_dump)
        ):
            logger.warning(
                "Stale sync payload (baseVersion %s < %s) patient=%s",
                patient_in.baseVersion,
                current_version,
                safe_patient_ref(existing_patient.id),
            )
            stale = True
            conflicts.append("stale_payload_base_version")

        # Without baseVersion (apps before 2026-10-06, or a copy from a guardian
        # device written before the record had a version) the server cannot
        # tell an old copy from a fresh one. "Last write wins" let such a copy erase an
        # allergy recorded since. It still adds what it brings, but what it
        # would remove from the declarative lists stays, and the app is told.
        keep_server_lists = (
            not stale
            and patient_in.baseVersion is None
            and drops_declarative_items(old_record_dump, new_record_dump)
        )
        if keep_server_lists:
            logger.warning(
                "Sync without baseVersion would remove declarative items; kept patient=%s",
                safe_patient_ref(existing_patient.id),
            )
            conflicts.append("missing_base_version")
        synced_encounter_ids = list(existing_patient.synced_encounter_ids or [])
        old_bg_hash = existing_patient.background_data_hash or ""
        rda_paciente_sent = existing_patient.rda_paciente_sent

        # RULE 1: PROTECT IMMUTABLE FIELDS (Name, DOB, document, sex)
        # A stored record that lacks one (written by an older version) takes
        # the payload's instead of failing every sync of the patient with a
        # KeyError, which the app retries forever.
        old_info = old_record_dump.get("patientInfo") or {}
        new_info = new_record_dump["patientInfo"]
        # Say so instead of dropping a correction without a word. Field names
        # only: the values are PHI.
        identity_edits = _identity_edits(old_info, new_info)
        if identity_edits:
            logger.warning(
                "Identity edit not applied patient=%s fields=%s",
                safe_patient_ref(existing_patient.id),
                ",".join(identity_edits),
            )
            conflicts.append("identity_edit_not_applied")
        for field in ("firstName", "firstLastName", "dob", "biologicalSex", "identification"):
            new_info[field] = old_info.get(field, new_info[field])
        new_info["secondLastName"] = old_info.get("secondLastName")
        new_info["secondName"] = old_info.get("secondName")

        # RULE 1b: A CERTIFIED BLOOD TYPE IS FINAL (decided 2026-11-17)
        # Once an exam certified it, no sync changes it or withdraws the
        # certification, whatever the copy (stale, without baseVersion, found
        # by the patient device). It runs before the merge, which takes
        # patientInfo from the payload.
        if _blood_type_certified(old_info):
            if _blood_type_edit(old_info, patient_in.patientInfo):
                logger.warning(
                    "Certified blood type edit not applied patient=%s",
                    safe_patient_ref(existing_patient.id),
                )
                conflicts.append("blood_type_certified_not_changed")
            new_info["bloodType"] = old_info.get("bloodType")
            new_info["isBloodTypeCertified"] = True

        # The arm circumference (muac) is newer than app builds still in use,
        # which drop what they do not know: a payload without the field keeps
        # the stored value instead of erasing it.
        if "muac" not in patient_in.patientInfo.model_fields_set:
            new_info["muac"] = old_info.get("muac")

        # RULE 1c: A COPY BASED ON AN OLDER VERSION DOES NOT UNDO NEWER PATIENT DATA
        # The merge takes patientInfo from the payload. A part of it the server
        # changed after the copy's base (another device measured the child
        # since) keeps the server's value. Whether or not the lists above are
        # treated as stale: an old copy that agrees on them still carries the
        # old weight.
        if patient_in.baseVersion is not None and patient_in.baseVersion < current_version:
            kept_groups = _keep_newer_patient_info(
                old_info,
                new_info,
                existing_patient.patient_info_versions or {},
                patient_in.baseVersion,
            )
            if kept_groups:
                logger.warning(
                    "Older patientInfo not applied patient=%s groups=%s",
                    safe_patient_ref(existing_patient.id),
                    ",".join(kept_groups),
                )
                conflicts.extend(f"patient_info_kept:{group}" for group in kept_groups)

        keep_guardians = stale or resolved_by_tag

        # RULE 2: MERGE CLINICAL LISTS BY UUID
        # Prevents data loss when multiple devices sync different visits
        # or vaccinations for the same patient.
        merged_record = merge_patient_records(
            old_record_dump,
            new_record_dump,
            stale=stale,
            keep_server_lists=keep_server_lists,
            keep_server_guardians=keep_guardians,
            conflicts=conflicts,
            recorded_by=_recorded_by(org_id, actor_user_id),
        )
        existing_patient.full_record_json = merged_record
        # RULE 3: THE RELATIONAL COPIES FOLLOW THE STORED RECORD
        for column, value in mirror_columns(merged_record).items():
            setattr(existing_patient, column, value)
        existing_patient.record_version = current_version + 1
        existing_patient.patient_info_versions = _patient_info_versions(
            old_info,
            merged_record.get("patientInfo") or {},
            existing_patient.patient_info_versions,
            current_version + 1,
        )
        # background_data_hash is NOT updated here: it records what the FHIR
        # Store last ACCEPTED (see record_fhir_delivery). Updating it on save
        # meant a failed RDA-Paciente upload was never retried.

        # Single retirement reason for this sync — applies to every device UID
        # (patient device and/or guardian devices) that changes in this call.
        retire_reason = (
            patient_in.retiredDeviceReason.value
            if patient_in.retiredDeviceReason is not None
            else "replaced"
        )

        # PATIENT DEVICE REPLACEMENT (Update device_uid) — never from a stale payload
        if (
            not stale
            and patient_in.device_uid
            and patient_in.device_uid != existing_patient.device_uid
        ):
            # Reject early if the new tag already belongs to another patient.
            _ensure_device_uid_available(
                db, patient_in.device_uid, exclude_patient_id=existing_patient.id
            )
            # Retire the old tag before overwriting it, so the previous UID is
            # never silently lost. The row is added to this same transaction and
            # commits atomically with the device_uid change below — if the commit
            # races into an IntegrityError, the retirement rolls back with it.
            old_device_uid = existing_patient.device_uid
            db.add(
                RetiredDeviceUid(
                    device_uid=old_device_uid,
                    patient_id=existing_patient.id,
                    reason=retire_reason,
                    retired_by=actor_user_id,
                    device_role="patient",
                )
            )
            logger.info(
                "Device tag retired and replaced for patient %s reason=%s",
                safe_patient_ref(existing_patient.id),
                retire_reason,
            )
            existing_patient.device_uid = patient_in.device_uid

        # GUARDIAN DEVICE REPLACEMENT — guardian UIDs live inside full_record_json,
        # so their re-labeling is persisted by the merge above; here we only
        # record the retirement of any old guardian UID for the audit ledger.
        if not keep_guardians:
            _record_guardian_retirements(
                db,
                old_record=old_record_dump,
                patient_in=patient_in,
                patient_id=existing_patient.id,
                reason=retire_reason,
                actor_user_id=actor_user_id,
            )

        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            # Safety net for the race between the patient device pre-check above and
            # this commit. Any other integrity error is not a patient device conflict.
            if violates(exc, _DEVICE_UID_INDEX, "patients.device_uid"):
                raise DeviceUidConflictError(
                    "A patient is already registered with this device tag."
                ) from exc
            raise
        except DataError:
            db.rollback()
            raise InvalidPatientDataError("A value does not fit its database column.")
        db.refresh(existing_patient)
        return existing_patient, synced_encounter_ids, old_bg_hash, rda_paciente_sent

    else:
        # Reject early if this tag is already registered to any patient.
        _ensure_device_uid_available(db, patient_in.device_uid)
        # ...or if it was retired: a lost or replaced patient device no longer
        # belongs to HWB and must not identify a new child.
        if _retired_uids(db, {patient_in.device_uid}):
            raise DeviceRetiredError("This device tag was retired.")

        pi = patient_in.patientInfo
        # Reject just as early if this person is already on record under a
        # different patient device: a new tag plus a new frontend_patient_id collides
        # on nothing, so without this the same child gets a second record and a
        # split clinical history.
        _ensure_identity_available(
            db,
            pi.identification.documentType.value,
            pi.identification.documentNumber,
        )

        logger.info("Creating new patient record: %s", safe_patient_ref(patient_in.patientId))

        db_patient = Patient(
            # Server generates the PK; frontend ID stored separately
            frontend_patient_id=patient_in.patientId,
            organization_id=org_id,
            device_uid=patient_in.device_uid,
            document_type=pi.identification.documentType.value,
            document_number=pi.identification.documentNumber,
            first_name=pi.firstName,
            last_name=pi.firstLastName,
            second_last_name=pi.secondLastName,
            birth_date=pi.dob,
            biological_sex=pi.biologicalSex.value,
            **mirror_columns(new_record_dump),
            full_record_json=new_record_dump,
            synced_encounter_ids=[],
            background_data_hash=new_bg_hash,
            rda_paciente_sent=False,
        )

        db.add(db_patient)
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            _raise_for_new_patient_conflict(db, exc, patient_in)
        except DataError:
            db.rollback()
            raise InvalidPatientDataError("A value does not fit its database column.")
        db.refresh(db_patient)
        # New patient: no synced encounters, empty hash, not sent
        return db_patient, [], "", False


def correct_patient_identity(
    db: Session,
    correction: IdentityCorrectionRequest,
    *,
    org_id: str,
    actor_user_id: str,
) -> tuple[Patient, PatientFullRecord, list[str]]:
    """
    Correct who a stored patient is, and record who did it and why.

    The only path that changes the identity block, which ``/sync`` protects
    (RULE 1). It touches nothing else: visits, vaccines, allergies, guardians
    and devices stay. The record, its relational columns and the ledger row
    commit together, under the patient's row lock, so a simultaneous sync is
    merged before or after, never lost.

    Only the organization that registered the patient may do it, as with a
    deletion (docs/compliance/patient-deletion.md).

    Returns the patient, its record as validated, and the fields that changed.
    """
    by_patient_id = db.query(Patient).filter(Patient.frontend_patient_id == correction.patientId)
    patient = by_patient_id.filter(Patient.organization_id == org_id).with_for_update().first()
    if patient is None:
        if by_patient_id.first() is None:
            raise PatientNotFoundError("Patient not found.")
        raise OtherOrganizationError("The patient was registered by another organization.")
    if patient.record_version != correction.recordVersion:
        raise RecordChangedError("The record changed since it was read.")

    record = copy.deepcopy(patient.full_record_json or {})
    info = record.setdefault("patientInfo", {})
    identity = correction.identity
    corrected = identity.model_dump(mode="json")
    previous = {field: info.get(field) for field in corrected}
    changed = changed_identity_fields(previous, corrected)
    if not changed:
        raise IdentityUnchangedError("The record already has this identity.")

    info.update(corrected)
    # Before anything is written: a record that does not validate cannot be read
    # back nor turned into an RDA.
    model = PatientFullRecord.model_validate(record)

    document = identity.identification
    if (document.documentType.value, normalize_document_number(document.documentNumber)) != (
        patient.document_type, normalize_document_number(patient.document_number)
    ):
        _ensure_identity_available(
            db,
            document.documentType.value,
            document.documentNumber,
            exclude_patient_id=patient.id,
        )

    patient.full_record_json = record
    patient.document_type = document.documentType.value
    patient.document_number = document.documentNumber
    patient.first_name = identity.firstName
    patient.last_name = identity.firstLastName
    patient.second_last_name = identity.secondLastName
    patient.birth_date = identity.dob
    patient.biological_sex = identity.biologicalSex.value
    patient.record_version += 1
    db.add(
        PatientIdentityCorrection(
            patient_id=patient.id,
            actor_id=actor_user_id,
            organization_id=org_id,
            reason=correction.reason,
            previous=previous,
            corrected=corrected,
            record_version=patient.record_version,
        )
    )
    db.commit()
    db.refresh(patient)
    # Field names only: the values are PHI.
    logger.info(
        "Patient identity corrected patient=%s fields=%s",
        safe_patient_ref(patient.id),
        ",".join(changed),
    )
    return patient, model, changed


def changed_identity_fields(previous: dict, corrected: dict) -> list[str]:
    """
    The identity fields whose value differs. Compared as written, so an accent
    or a dash can be corrected; no second name is the same as an empty one.
    """
    return [
        field for field, value in corrected.items() if (previous.get(field) or None) != value
    ]
