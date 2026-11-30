"""
Patient record merger for offline-first sync.

When multiple devices operate offline on the same patient, each builds its
own version of the patient record. On sync, the server must merge these
versions intelligently instead of overwriting one with the other.

This module merges two snapshots of a patient record:
  - server_record: the version currently stored in the database
  - incoming_record: the version sent by the syncing device

List-type clinical entities (visits and vaccinations) are merged by their
unique identifiers. Declarative data (allergies, background history) uses
the incoming version as the latest update, except that a guardian consent
signature already held by the server is preserved when the incoming payload
omits it for the SAME guardian (see merge_patient_records).

A payload that is provably older than the server copy (``stale=True``: it
still carries a patient device or guardian device the server already retired) is
merged conservatively instead: identifiers and guardians stay as stored and
declarative lists are united, so an old offline copy cannot erase an allergy
or re-activate a lost patient device.

A payload without ``baseVersion`` may be just as old, but nothing proves it.
When it would remove part of the declarative lists (``keep_server_lists``,
see ``drops_declarative_items``), only the lists are united; devices and
guardians follow the payload as usual.

A visit or vaccination the server already holds keeps its stored version. When
the device's copy of it says something else (the app edits the last visit in
place), the difference is reported in ``conflicts`` as
``visit_edit_not_applied:<encounterIdentifier>`` or
``vaccination_edit_not_applied:<vaccinationId>`` instead of being dropped
without a word.
"""

import logging
import uuid as _uuid
from datetime import date, datetime
from typing import Any, Callable, Dict, Hashable, List, Optional, Set

from app.core.text_normalizer import normalize_document_number
from app.schemas.patient import DERIVED_ID_PREFIX, PatientFullRecord

logger = logging.getLogger(__name__)


def merge_patient_records(
    server_record: dict,
    incoming_record: dict,
    *,
    stale: bool = False,
    keep_server_lists: bool = False,
    keep_server_guardians: bool = False,
    conflicts: Optional[List[str]] = None,
    recorded_by: Optional[Dict[str, Any]] = None,
) -> dict:
    """
    Produce a merged patient record from the server state and an incoming
    device payload.

    The incoming record is used as the base for all declarative fields
    (patientInfo, guardianInfo, allergies, backgroundHistory). The caller
    is responsible for restoring immutable fields before calling this
    function.

    List-type clinical entities are merged by UUID:
      - medicalHistory  → keyed by encounterIdentifier
      - vaccinationRecord → keyed by vaccinationId

    Guardian consent signatures are preserved from the server copy when the
    incoming payload omits them, so a record reconstructed from a guardian
    NFC device (which is written without the signature PNG) cannot erase a
    stored signature on sync.

    ``stale``: the payload is older than the server copy. The patient device UID and
    guardians stay as stored, and allergies / background lists become the
    union of both sides (nothing the server holds is dropped).

    ``keep_server_lists``: only the allergies / background union of ``stale``,
    for a payload that may be old but is not known to be.

    ``keep_server_guardians``: the device may add clinical data but not change
    who the guardians are or which devices identify them.

    ``conflicts``: receives one entry per stored visit / vaccination whose
    incoming copy differs and was therefore not applied.

    ``recorded_by``: the server's ``recordedBy*`` / ``recordedAt`` for this
    sync. A visit or vaccination the server does not hold yet carries it, unless
    it already names the same organization and user (the endpoint stamped it).
    So client-supplied attribution is never stored, even for an item the
    endpoint took for one the server already had (security review F4).

    Returns:
        A new dict representing the merged patient record.
    """
    merged = dict(incoming_record)

    if stale:
        merged["device_uid"] = server_record.get("device_uid", merged.get("device_uid"))
    if stale or keep_server_lists:
        merged["allergies"] = _union(
            server_record.get("allergies"), incoming_record.get("allergies"), _allergy_key,
        )
        merged["backgroundHistory"] = _union_background(
            server_record.get("backgroundHistory"), incoming_record.get("backgroundHistory"),
        )

    merged["medicalHistory"] = _merge_items_by_key(
        server_items=server_record.get("medicalHistory", []),
        incoming_items=incoming_record.get("medicalHistory", []),
        key="encounterIdentifier",
        entity_label="visit",
        conflicts=conflicts,
        recorded_by=recorded_by,
    )

    merged["vaccinationRecord"] = _merge_items_by_key(
        server_items=server_record.get("vaccinationRecord", []),
        incoming_items=incoming_record.get("vaccinationRecord", []),
        key="vaccinationId",
        entity_label="vaccination",
        conflicts=conflicts,
        recorded_by=recorded_by,
    )

    if stale or keep_server_guardians:
        merged["guardianInfo"] = server_record.get("guardianInfo")
        merged["guardian2Info"] = server_record.get("guardian2Info")
        return merged

    for slot in ("guardianInfo", "guardian2Info"):
        merged[slot] = _preserve_policy_version(
            server_record.get(slot),
            _preserve_consent_signature(
                server_guardian=server_record.get(slot),
                incoming_guardian=incoming_record.get(slot),
            ),
        )

    return merged


def _text_key(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


# What makes two items of a declarative list the same item: the union keeps
# one of each, and ``drops_declarative_items`` looks for a stored one missing.
def _allergy_key(item: Dict[str, Any]) -> Hashable:
    return (item.get("category"), _text_key(item.get("allergen")))


def _chronic_key(item: Dict[str, Any]) -> Hashable:
    return _text_key(item.get("chronicDescription"))


def _family_key(item: Dict[str, Any]) -> Hashable:
    return (_text_key(item.get("conditionDescription")), item.get("relationship"))


def _medication_key(item: Dict[str, Any]) -> Hashable:
    return _text_key(item.get("medicationName"))


_BACKGROUND_LISTS = (
    ("chronicConditions", _chronic_key),
    ("familyHistory", _family_key),
    ("medications", _medication_key),
)
_BACKGROUND_NOTES = ("personalHistory", "familyHistoryNotes")


def _keys(items: Any, key: Callable[[Dict[str, Any]], Hashable]) -> Set[Hashable]:
    return {key(item) for item in (items or []) if isinstance(item, dict)}


def drops_declarative_items(server_record: dict, incoming_record: dict) -> bool:
    """
    Whether applying ``incoming_record`` would remove something the server
    holds from the declarative lists: an allergy, chronic condition, family
    history item or medication (matched as the stale union matches them), or
    a background note it leaves empty.

    Adding items, or editing one that keeps its key, removes nothing.
    """
    if _keys(server_record.get("allergies"), _allergy_key) - _keys(
        incoming_record.get("allergies"), _allergy_key
    ):
        return True
    server = server_record.get("backgroundHistory")
    if not isinstance(server, dict):
        return False
    incoming = incoming_record.get("backgroundHistory")
    if not isinstance(incoming, dict):
        incoming = {}
    for field, key in _BACKGROUND_LISTS:
        if _keys(server.get(field), key) - _keys(incoming.get(field), key):
            return True
    return any(server.get(note) and not incoming.get(note) for note in _BACKGROUND_NOTES)


def _union(
    server_items: Optional[List[Dict[str, Any]]],
    incoming_items: Optional[List[Dict[str, Any]]],
    key: Callable[[Dict[str, Any]], Hashable],
) -> List[Dict[str, Any]]:
    """Server items first (they win on a key match), then the incoming extras."""
    merged: List[Dict[str, Any]] = []
    seen: Set[Hashable] = set()
    for item in list(server_items or []) + list(incoming_items or []):
        if not isinstance(item, dict):
            continue
        item_key = key(item)
        if item_key in seen:
            continue
        seen.add(item_key)
        merged.append(item)
    return merged


def _union_background(server: Any, incoming: Any) -> Any:
    if not isinstance(server, dict):
        return incoming
    if not isinstance(incoming, dict):
        return server
    merged = dict(incoming)
    for field, key in _BACKGROUND_LISTS:
        merged[field] = _union(server.get(field), incoming.get(field), key)
    for note in _BACKGROUND_NOTES:
        if not merged.get(note):
            merged[note] = server.get(note)
    return merged


def _same_guardian(server_guardian: dict, incoming_guardian: dict) -> bool:
    """
    Whether two guardian blocks describe the same person, using the strongest
    identifier both sides carry: the document, else the device UID, else the name.
    """
    server_doc = normalize_document_number(server_guardian.get("documentNumber"))
    incoming_doc = normalize_document_number(incoming_guardian.get("documentNumber"))
    if server_doc and incoming_doc:
        return server_doc == incoming_doc
    server_uid = (server_guardian.get("device_uid") or "").strip()
    incoming_uid = (incoming_guardian.get("device_uid") or "").strip()
    if server_uid and incoming_uid:
        return server_uid == incoming_uid
    server_name = _text_key(server_guardian.get("name"))
    return bool(server_name) and server_name == _text_key(incoming_guardian.get("name"))


def adopt_stored_item_ids(patient: PatientFullRecord, stored_record: Optional[dict]) -> None:
    """
    Give items that arrived without an id the id of the stored item they are.

    The schema derives a stable id for id-less items (``DERIVED_ID_PREFIX``).
    When exactly one stored visit starts at the same moment — or one stored
    vaccination has the same date, vaccine and dose — the incoming item is that
    one, re-sent after an edit that dropped its id: it takes the stored id, so
    the merge recognises it instead of appending a copy. Mutates ``patient``.
    """
    if not stored_record:
        return

    stored_visits: Dict[Any, List[str]] = {}
    for visit in stored_record.get("medicalHistory") or []:
        started = _parse_datetime(visit.get("startDateTime"))
        if started is not None and visit.get("encounterIdentifier"):
            stored_visits.setdefault(started, []).append(visit["encounterIdentifier"])
    for visit in patient.medicalHistory:
        if (visit.encounterIdentifier or "").startswith(DERIVED_ID_PREFIX):
            matches = stored_visits.get(visit.startDateTime, [])
            if len(matches) == 1:
                visit.encounterIdentifier = matches[0]

    stored_vaccines: Dict[Any, List[str]] = {}
    for vaccine in stored_record.get("vaccinationRecord") or []:
        key = (_parse_date(vaccine.get("date")), vaccine.get("vaccineCode"), vaccine.get("dose"))
        if vaccine.get("vaccinationId"):
            stored_vaccines.setdefault(key, []).append(vaccine["vaccinationId"])
    for vaccine in patient.vaccinationRecord:
        if (vaccine.vaccinationId or "").startswith(DERIVED_ID_PREFIX):
            matches = stored_vaccines.get((vaccine.date, vaccine.vaccineCode, vaccine.dose), [])
            if len(matches) == 1:
                vaccine.vaccinationId = matches[0]


def _parse_datetime(value: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _parse_date(value: Any) -> Optional[date]:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _preserve_consent_signature(
    server_guardian: Any, incoming_guardian: Any
) -> Any:
    """
    Keep the server's guardian consent signature when the incoming guardian
    omits it.

    The guardian NFC device is written without the consent signature PNG (it is
    kilobytes and unnecessary offline), so a record reconstructed from that
    device and synced back arrives with the signature stripped. Since the merge
    takes guardianInfo from the incoming payload, without this the stored
    signature would be overwritten with null.

    Only the gap is filled: a signature already present in the incoming
    payload (an online edit carrying the full record, or an offline
    re-capture) is always preserved as-is. Returns the guardian value to use
    in the merged record — a shallow copy when a signature is restored, or the
    incoming value unchanged otherwise. Does not mutate its arguments.
    """
    if not isinstance(incoming_guardian, dict) or not isinstance(
        server_guardian, dict
    ):
        return incoming_guardian

    server_consent = server_guardian.get("consent")
    if not isinstance(server_consent, dict):
        return incoming_guardian

    if not _same_guardian(server_guardian, incoming_guardian):
        # A different person. Their consent is their own: never carry the
        # previous guardian's signature over, and drop a consent block the app
        # copied from the previous guardian (same acceptance timestamp).
        incoming_consent = incoming_guardian.get("consent")
        if (
            isinstance(incoming_consent, dict)
            and incoming_consent.get("acceptedAt") == server_consent.get("acceptedAt")
        ):
            logger.warning("Merge dropped a guardian consent inherited from the previous guardian")
            return {**incoming_guardian, "consent": None}
        return incoming_guardian
    server_signature = server_consent.get("signatureBase64")
    if not server_signature:
        return incoming_guardian

    incoming_consent = incoming_guardian.get("consent")
    if isinstance(incoming_consent, dict) and incoming_consent.get(
        "signatureBase64"
    ):
        return incoming_guardian

    restored = dict(incoming_guardian)
    if isinstance(incoming_consent, dict):
        restored_consent = dict(incoming_consent)
        restored_consent["signatureBase64"] = server_signature
        restored["consent"] = restored_consent
    else:
        # Incoming has no consent block at all — carry the server's over intact
        # so the captured signature and its metadata survive the merge.
        restored["consent"] = dict(server_consent)

    logger.info(
        "Merge restored a guardian consent signature absent from the "
        "incoming payload"
    )
    return restored


def _preserve_policy_version(server_guardian: Any, guardian: Any) -> Any:
    """
    Keep the stored ``policyVersion`` of a consent the device re-sends without it.

    Builds that predate the field send the same consent back without it, which
    would erase the version of the policy the guardian accepted (evidence under
    Ley 1581). Only for the same acceptance (same ``acceptedAt``): a new
    acceptance from such a build must not inherit an earlier policy's version.
    ``guardian`` is the incoming guardian after the signature was restored.
    """
    if not isinstance(guardian, dict) or not isinstance(server_guardian, dict):
        return guardian
    consent, stored = guardian.get("consent"), server_guardian.get("consent")
    if not isinstance(consent, dict) or not isinstance(stored, dict):
        return guardian
    if consent.get("policyVersion") or not stored.get("policyVersion"):
        return guardian
    if consent.get("acceptedAt") != stored.get("acceptedAt"):
        return guardian
    return {**guardian, "consent": {**consent, "policyVersion": stored["policyVersion"]}}


def _stamped(item: Dict[str, Any], recorded_by: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """``item`` with the server's attribution, unless it already carries it."""
    if not recorded_by:
        return item
    if all(
        item.get(field) == recorded_by[field]
        for field in ("recordedByOrganizationId", "recordedByUserId")
    ):
        return item
    return {**item, **recorded_by}


def _merge_items_by_key(
    server_items: List[Dict[str, Any]],
    incoming_items: List[Dict[str, Any]],
    key: str,
    entity_label: str,
    conflicts: Optional[List[str]] = None,
    recorded_by: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """
    Merge two lists of items using a unique key field.

    Rules:
      - Items present on both sides (same key) → server version is kept
        because it's the source of truth for already-persisted data. If the
        incoming copy differs, ``<entity_label>_edit_not_applied:<key>`` is
        added to ``conflicts``.
      - Items only on server → preserved (prevents data loss from devices
        that haven't seen them yet).
      - Items only in incoming → appended at the end (new data from this
        device).

    Items without a key (legacy data created before UUID assignment was
    enforced) are assigned a UUID in place so they can be tracked going
    forward.
    """
    _assign_missing_keys(server_items, key)
    _assign_missing_keys(incoming_items, key)

    server_by_key: Dict[str, Dict[str, Any]] = {}
    for item in server_items:
        # _assign_missing_keys above gave every item a key.
        server_by_key.setdefault(item[key], item)
    server_keys: Set[str] = set(server_by_key)

    # Start with all server items to guarantee nothing is lost
    merged: List[Dict[str, Any]] = list(server_items)

    # Append incoming items that the server doesn't have yet
    added = 0
    for item in incoming_items:
        k = item.get(key)
        if k and k not in server_keys:
            merged.append(_stamped(item, recorded_by))
            added += 1
        elif k and conflicts is not None:
            edited = _edited_fields(server_by_key[k], item, key)
            code = f"{entity_label}_edit_not_applied:{k}"
            if edited and code not in conflicts:
                # Field names only: the values are clinical text.
                logger.warning(
                    "Merge kept the stored %s; the incoming copy differs in: %s",
                    entity_label,
                    ", ".join(edited),
                )
                conflicts.append(code)

    # Log when the merge prevented data loss
    incoming_keys = {item.get(key) for item in incoming_items if item.get(key)}
    preserved = server_keys - incoming_keys
    if preserved:
        logger.warning(
            "Merge preserved %d server-side %s(s) absent from incoming payload",
            len(preserved),
            entity_label,
        )

    if added:
        logger.info(
            "Merge added %d new %s(s) from incoming payload",
            added,
            entity_label,
        )

    return merged


#: Stamped by the server on the items it receives; the app does not send them back.
_SERVER_MANAGED_FIELDS = frozenset({"recordedByOrganizationId", "recordedByUserId", "recordedAt"})
#: Who coded a diagnosis is the server's record; older builds do not send it back.
_DIAGNOSIS_PROVENANCE_FIELDS = frozenset({"source", "model", "generatedAt"})
_EMPTY: tuple = (None, "", [], {})


def _asserted(value: Any) -> Any:
    """What a value says once empty parts are removed: leaving a field empty is not an edit."""
    if isinstance(value, dict):
        pruned = {k: _asserted(v) for k, v in value.items()}
        return {k: v for k, v in pruned.items() if v not in _EMPTY}
    if isinstance(value, list):
        return [_asserted(v) for v in value]
    return value


def _comparable(field: str, value: Any) -> Any:
    if field == "diagnosis" and isinstance(value, list):
        value = [
            {k: v for k, v in d.items() if k not in _DIAGNOSIS_PROVENANCE_FIELDS}
            if isinstance(d, dict) else d
            for d in value
        ]
    return _asserted(value)


def _edited_fields(
    server_item: Dict[str, Any], incoming_item: Dict[str, Any], key: str
) -> List[str]:
    """
    Top-level fields where the device's copy of a stored item says something else.

    Only what the device sends counts. A top-level field it leaves empty is not
    an edit: a visit synced without a diagnosis is coded by the server
    afterwards, and the device's own copy still has none. The server's stamps
    and the AI provenance of diagnoses are ignored for the same reason. Inside
    a field the device does send, every difference counts (a cleared plan in
    clinicalEvaluation is an edit).
    """
    edited = []
    for field, value in incoming_item.items():
        if field == key or field in _SERVER_MANAGED_FIELDS:
            continue
        sent = _comparable(field, value)
        if sent in _EMPTY:
            continue
        if sent != _comparable(field, server_item.get(field)):
            edited.append(field)
    return edited


def _assign_missing_keys(items: List[Dict[str, Any]], key: str) -> None:
    """Assign UUIDs to items that lack a key (legacy data migration)."""
    for item in items:
        if not item.get(key):
            item[key] = str(_uuid.uuid4())