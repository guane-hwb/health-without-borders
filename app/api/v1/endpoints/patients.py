import asyncio
import logging
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.app_version import app_version
from app.core.config import settings
from app.core.errors import (
    DEVICE_RETIRED,
    DEVICE_UID_CONFLICT,
    DUPLICATE_IDENTITY,
    GUARDIAN_MISMATCH,
    GUARDIAN_REQUIRED,
    IDENTITY_MISMATCH,
    IDENTITY_UNCHANGED,
    OTHER_ORGANIZATION,
    RECORD_CHANGED,
    STORED_RECORD_INVALID,
    SYNC_IN_PROGRESS,
    ApiError,
)
from app.core.phi_sanitizer import mask_id, pseudonym
from app.core.rate_limit import limiter, user_or_client_ip
from app.db.models import Patient, User, UserRole
from app.db.session import get_db
from app.schemas.emergency_access import (
    EmergencyAccessSyncRequest,
    EmergencyAccessSyncResponse,
)
from app.schemas.nfc_key_version import (
    NfcKeyRevokeRequest,
    NfcKeyRevokeResponse,
    NfcKeyringStatusResponse,
    NfcKeyRotateRequest,
    NfcKeyRotateResponse,
    NfcKeyVersionSyncRequest,
    NfcKeyVersionSyncResponse,
    NfcKeyVersionUsageResponse,
)
from app.schemas.nfc_write_metric import (
    NfcWriteMetricSummaryResponse,
    NfcWriteMetricSyncRequest,
    NfcWriteMetricSyncResponse,
)
from app.schemas.patient import (
    CodeSource,
    DeviceChangeView,
    EmergencyAccessView,
    IdentityCorrectionRequest,
    IdentityCorrectionResponse,
    IdentityCorrectionView,
    PatientAccessEntry,
    PatientAccessQuery,
    PatientAccessResponse,
    PatientFullRecord,
    PatientScanRequest,
    PatientSearchRequest,
    PatientSyncRecord,
    PatientSyncResponse,
    fields_not_kept,
)
from app.schemas.retired_device import RetiredDevicesResponse
from app.services.access_log_service import (
    SCAN,
    SEARCH,
    SYNC,
    list_device_changes,
    list_emergency_access,
    list_identity_corrections,
    list_patient_access,
    record_patient_access,
)
from app.services.emergency_access_service import store_emergency_access_entries
from app.services.fhir import fhir_backend
from app.services.fhir_service import convert_to_fhir_rda
from app.services.llm import medical_llm_processor
from app.services.llm.base import ai_code_source, fallback_diagnosis, mark_ai_diagnoses
from app.services.nfc_key_service import (
    keyring_status,
    revoke_version,
    rotate_to_new_version,
)
from app.services.nfc_key_version_service import (
    store_key_version_observations,
    summarize_key_version_usage,
)
from app.services.nfc_write_metric_service import (
    MAX_WINDOW_DAYS,
    store_write_metrics,
    summarize_write_metrics,
)
from app.services.patient_service import (
    ConcurrentSyncError,
    DeviceRetiredError,
    DeviceUidConflictError,
    DuplicateIdentityError,
    IdentityMismatchError,
    IdentityUnchangedError,
    InvalidPatientDataError,
    OtherOrganizationError,
    PatientNotFoundError,
    RecordChangedError,
    changed_identity_fields,
    check_sync_admissible,
    claim_fhir_delivery,
    compute_background_hash,
    correct_patient_identity,
    create_or_update_patient,
    find_patient_strict,
    get_patient_by_device_uid,
    get_retired_device_uid,
    get_stored_record_for_sync,
    record_fhir_delivery,
)
from app.services.record_merger import adopt_stored_item_ids
from app.services.retired_device_service import list_retired_device_hashes
from app.services.terminology import terminology

logger = logging.getLogger(__name__)

router = APIRouter()

@router.post("/scan", response_model=PatientFullRecord, status_code=status.HTTP_200_OK)
async def scan_patient(
    body: PatientScanRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Retrieve a patient's full medical record by scanning their patient device.

    Both UIDs travel in the body, so neither appears in any URL or access log.
    The old `GET /patients/scan/{device_uid}` put the patient device UID in the
    URL and was removed once no installed build called it.

    **Guardian device check for minors:**
    If the patient is under 18 (or has no birth date), `guardian_device_uid`
    is required and must match a guardian device registered in the record.

    Every successful scan is recorded in the patient access log.

    **Body:**
    - `device_uid`: the UID read from the patient device.
    - `guardian_device_uid` (conditional): the UID read from the guardian
      device. Required only for minors.

    **Allowed roles:** `doctor`, `nurse`, `org_admin`.

    **Responses:**
    - `200`: Full patient record returned.
    - `403`: Caller is not `doctor`, `nurse` or `org_admin`.
    - `403` `guardian_required`: Patient is a minor and no guardian device UID
      was sent.
    - `403`: Patient is a minor and the guardian device UID does not match.
    - `404`: No patient registered with that device UID.
    - `410`: The device was retired (lost/damaged/replaced) and no longer
      belongs to HWB. Body: `{"code": "device_retired", "reason": ..., "message": ...}`.
    """
    return await _scan(body.device_uid, body.guardian_device_uid, db, current_user)


def _is_minor(birth_date: Optional[date]) -> bool:
    """Unknown birth date counts as a minor: the guardian check is the safe side."""
    if birth_date is None:
        return True
    today = date.today()
    age = today.year - birth_date.year - (
        (today.month, today.day) < (birth_date.month, birth_date.day)
    )
    return age < 18


async def _scan(
    device_uid: str,
    guardian_device_uid: Optional[str],
    db: Session,
    current_user: User,
) -> dict:
    if current_user.role not in {UserRole.doctor, UserRole.nurse, UserRole.org_admin}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Only medical staff can view patient records."
        )
    actor_id = current_user.id
    actor_org_id = current_user.organization_id

    logger.info(
        "Patient scan request actor_id=%s org_id=%s device_ref=%s",
        actor_id,
        actor_org_id,
        pseudonym(device_uid),
    )
    
    # Wrap synchronous DB call in to_thread to avoid blocking the event loop
    patient_db = await asyncio.to_thread(get_patient_by_device_uid, db, device_uid)
    
    if not patient_db:
        # Distinguish a retired patient device (lost/damaged/replaced) from a genuinely
        # unknown tag, so the app can tell the user the patient device was retired
        # instead of showing a blank/unknown-chip error.
        retired = await asyncio.to_thread(get_retired_device_uid, db, device_uid)
        if retired is not None:
            logger.info(
                "Scan of retired device tag org_id=%s device_ref=%s reason=%s",
                actor_org_id,
                pseudonym(device_uid),
                retired.reason,
            )
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail={
                    "code": "device_retired",
                    "reason": retired.reason,
                    "message": (
                        "This patient device has been retired and no longer "
                        "belongs to HWB."
                    ),
                },
            )
        logger.warning(
            "Patient scan not found org_id=%s device_ref=%s",
            actor_org_id,
            pseudonym(device_uid),
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patient not found."
        )

    # recordVersion travels with the response only; it is not in the stored JSON.
    record = {**(patient_db.full_record_json or {}), "recordVersion": patient_db.record_version}
    patient_id = patient_db.id
    guardian_factor = False

    # Minors (or patients with no recorded birth date) need the guardian device.
    if _is_minor(patient_db.birth_date):
        if not guardian_device_uid:
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "Guardian device scan required for minors.",
                code=GUARDIAN_REQUIRED,
            )

        # Accept either guardian's tag. A missing guardian block is tolerated
        # (it simply matches nothing) instead of raising a 500.
        valid_uids = {
            (record.get(slot) or {}).get("device_uid")
            for slot in ("guardianInfo", "guardian2Info")
        } - {None, ""}
        if guardian_device_uid not in valid_uids:
            logger.warning(
                "Guardian validation failed actor_id=%s org_id=%s patient_ref=%s",
                actor_id,
                actor_org_id,
                mask_id(patient_id),
            )
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "Guardian tag mismatch. Access denied.",
                code=GUARDIAN_MISMATCH,
            )
        guardian_factor = True

    _ensure_readable(record, patient_id)
    # Recorded before the record is returned: no trace, no access.
    await asyncio.to_thread(
        record_patient_access,
        db,
        patient_id=patient_id,
        actor_id=actor_id,
        organization_id=actor_org_id,
        channel=SCAN,
        guardian_factor=guardian_factor,
    )
    return record


def _ensure_readable(record: dict, patient_id: str) -> None:
    """
    Check a stored record against the response schema before it is audited.

    FastAPI validated the response only after the access was recorded, so a
    record that no longer validates (a field that became required) gave a
    500 and still left a row saying it had been read. The log names the
    failing fields, never their values.
    """
    try:
        PatientFullRecord.model_validate(record)
    except ValidationError as exc:
        fields = sorted({
            ".".join(str(part) for part in error["loc"] if not isinstance(part, int))
            for error in exc.errors()
        })
        logger.error(
            "Stored record does not validate patient_ref=%s fields=%s",
            mask_id(patient_id),
            ", ".join(fields),
        )
        raise ApiError(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "The stored record could not be read; the error was logged.",
            code=STORED_RECORD_INVALID,
        ) from None


def _stamp_new_items(
    patient_data: PatientFullRecord,
    new_visits: list,
    stored_record: Optional[dict],
    actor_id: str,
    actor_org_id: str,
) -> None:
    """
    Record who performed each visit / vaccination new to the server.

    Patients are global, so the organization that registered a child is often
    not the one that vaccinates or sees them; statistics attribute each act to
    the organization that recorded it. Taken from the authenticated caller,
    never from the payload. Items the server already holds keep theirs (the
    merge keeps the stored version).
    """
    stored_vaccine_ids = {
        v.get("vaccinationId")
        for v in (stored_record or {}).get("vaccinationRecord") or []
    }
    new_vaccines = [
        v for v in patient_data.vaccinationRecord if v.vaccinationId not in stored_vaccine_ids
    ]
    recorded_at = datetime.now(timezone.utc)
    for item in [*new_visits, *new_vaccines]:
        item.recordedByOrganizationId = actor_org_id
        item.recordedByUserId = actor_id
        item.recordedAt = recorded_at


def _normalized_text(value: Optional[str]) -> str:
    return " ".join((value or "").split()).casefold()


def _code_source(value: Optional[str]) -> Optional[CodeSource]:
    """Stored JSON holds the enum's value; legacy items have none."""
    return CodeSource(value) if value else None


_NOTE_FIELDS = (
    "historyOfCurrentIllness",
    "generalPhysicalExamination",
    "systemsExamination",
    "treatmentPlanObservations",
)


def _has_clinical_notes(evaluation) -> bool:
    return any((getattr(evaluation, f, None) or "").strip() for f in _NOTE_FIELDS)


def _valid_client_diagnoses(diagnoses: list) -> list:
    """
    The diagnoses a client sent on a new visit whose ICD-10 code is in the
    catalog; an invalid ICD-11 is dropped from the diagnosis that keeps it.
    The app never sends any (it shows what the server coded), so this guards
    the RDA against other clients (backend audit 2026-11-04,
    be-nov26-codigos-cie-sin-contrastar-con-catalogo).
    """
    valid = []
    for diagnosis in diagnoses:
        # Kept as sent ("J06.9"): rewriting it would make every later copy of
        # the visit look edited. The RDA normalises it.
        if not terminology.validate_icd10(diagnosis.icd10Code):
            continue
        if not terminology.validate_icd11(diagnosis.icd11Code):
            diagnosis.icd11Code = None
        valid.append(diagnosis)
    if len(valid) < len(diagnoses):
        logger.warning(
            "Client diagnoses dropped: ICD-10 not in the catalog count=%d",
            len(diagnoses) - len(valid),
        )
    return valid


def _client_code_is_valid(icd10: Optional[str], icd11: Optional[str]) -> bool:
    return terminology.validate_icd10(icd10) and terminology.validate_icd11(icd11)


class _LlmJob:
    """One LLM call /sync may make: ``run`` makes it, ``skip`` is what happens
    when the budget does not reach it."""

    def __init__(self, run, skip) -> None:
        self.run = run
        self.skip = skip


async def _run_llm_jobs(jobs: list[_LlmJob]) -> None:
    """
    Make at most LLM_MAX_CALLS_PER_SYNC calls, LLM_MAX_CONCURRENT_CALLS at a
    time, and start none after LLM_SYNC_BUDGET_SECONDS. The rest are skipped.
    A /sync therefore lasts at most the budget plus one call timeout, however
    many uncoded items it carries (backend audit 2026-11-04,
    be-nov26-sync-llamadas-llm-sin-tope).
    """
    if not jobs:
        return
    loop = asyncio.get_running_loop()
    deadline = loop.time() + settings.LLM_SYNC_BUDGET_SECONDS
    semaphore = asyncio.Semaphore(settings.LLM_MAX_CONCURRENT_CALLS)
    allowed = jobs[: settings.LLM_MAX_CALLS_PER_SYNC]
    skipped = len(jobs) - len(allowed)
    for job in jobs[len(allowed):]:
        job.skip()

    async def guarded(job: _LlmJob) -> bool:
        async with semaphore:
            if loop.time() >= deadline:
                job.skip()
                return False
            await job.run()
            return True

    made = await asyncio.gather(*(guarded(job) for job in allowed))
    skipped += made.count(False)
    if skipped:
        logger.warning(
            "LLM budget reached in /sync calls_made=%d skipped=%d", made.count(True), skipped
        )


async def _apply_llm_coding(
    patient_data: PatientFullRecord,
    new_visits: list,
    stored_record: Optional[dict],
) -> None:
    """
    Fill in the codes the app does not send, without touching what it did send.

    - Diagnoses: only NEW visits without a diagnosis go to the LLM; visits the
      server already holds keep their stored diagnosis in the merge, so asking
      again only re-sent clinical notes to Vertex and threw the answer away.
      Every AI diagnosis is stamped with its provenance; a valid diagnosis the
      client sent on a new visit is the clinician's. A visit without any
      clinical note gets the R69 fallback without a call.
    - Background (family history, chronic conditions): the clinician's text is
      never replaced. The code and its display go to separate fields. An item
      whose text is already coded on the server reuses that coding instead of
      calling the LLM again. A code the client sent that is not in the catalog
      is dropped, and the item is coded like an uncoded one.
    - Every call goes through one budget per /sync (_run_llm_jobs). A new visit
      the budget does not reach gets the R69 fallback; a background item stays
      uncoded, and a later /sync codes it.
    """
    model = getattr(medical_llm_processor, "model_name", "unknown")
    jobs: list[_LlmJob] = []

    for visit in new_visits:
        if visit.diagnosis:
            visit.diagnosis = _valid_client_diagnoses(visit.diagnosis)
        if visit.diagnosis:
            for diagnosis in visit.diagnosis:
                if diagnosis.source is None:
                    diagnosis.source = CodeSource.CLINICIAN
            continue
        evaluation = visit.clinicalEvaluation
        if not _has_clinical_notes(evaluation):
            visit.diagnosis = [fallback_diagnosis()]
            continue

        async def code_visit(visit=visit, evaluation=evaluation) -> None:
            diagnoses = await asyncio.to_thread(
                medical_llm_processor.extract_diagnoses,
                history=evaluation.historyOfCurrentIllness,
                physical=evaluation.generalPhysicalExamination,
                systems=evaluation.systemsExamination,
                plan=evaluation.treatmentPlanObservations,
            )
            visit.diagnosis = mark_ai_diagnoses(diagnoses, model)

        def skip_visit(visit=visit) -> None:
            visit.diagnosis = [fallback_diagnosis()]

        jobs.append(_LlmJob(code_visit, skip_visit))

    background = patient_data.backgroundHistory
    if background is not None:
        stored_background = (stored_record or {}).get("backgroundHistory") or {}
        jobs.extend(_chronic_condition_jobs(background, stored_background))
        jobs.extend(_family_history_jobs(background, stored_background))

    await _run_llm_jobs(jobs)


def _chronic_condition_jobs(background, stored_background: dict) -> list[_LlmJob]:
    stored_chronic = {
        _normalized_text(item.get("chronicDescription")): item
        for item in stored_background.get("chronicConditions") or []
        if item.get("chronicCie10Code")
    }
    jobs: list[_LlmJob] = []
    for cc_item in background.chronicConditions:
        if not cc_item.chronicDescription:
            continue
        if cc_item.chronicCie10Code:
            if _client_code_is_valid(cc_item.chronicCie10Code, cc_item.chronicCie11Code):
                continue
            logger.warning("Client chronic condition code not in the catalog; recoding it")
            cc_item.chronicCie10Code = cc_item.chronicCie11Code = None
            cc_item.chronicCodedDisplay = None
            cc_item.codingSource = None
        known = stored_chronic.get(_normalized_text(cc_item.chronicDescription))
        if known is not None:
            cc_item.chronicCie10Code = known.get("chronicCie10Code")
            cc_item.chronicCie11Code = known.get("chronicCie11Code")
            cc_item.chronicCodedDisplay = known.get("chronicCodedDisplay")
            cc_item.codingSource = _code_source(known.get("codingSource"))
            continue

        async def code_chronic(cc_item=cc_item) -> None:
            coded = await asyncio.to_thread(
                medical_llm_processor.code_chronic_condition, cc_item.chronicDescription
            )
            cc_item.chronicCie10Code = coded.get("icd10Code")
            cc_item.chronicCie11Code = coded.get("icd11Code")
            cc_item.chronicCodedDisplay = coded.get("description")
            cc_item.codingSource = ai_code_source(coded)

        jobs.append(_LlmJob(code_chronic, lambda: None))
    return jobs


def _family_history_jobs(background, stored_background: dict) -> list[_LlmJob]:
    stored_family = {
        (_normalized_text(item.get("conditionDescription")), item.get("relationship")): item
        for item in stored_background.get("familyHistory") or []
        if item.get("conditionCie10Code")
    }
    jobs: list[_LlmJob] = []
    for item in background.familyHistory:
        if not item.conditionDescription:
            continue
        if item.conditionCie10Code:
            if _client_code_is_valid(item.conditionCie10Code, item.conditionCie11Code):
                continue
            logger.warning("Client family history code not in the catalog; recoding it")
            item.conditionCie10Code = item.conditionCie11Code = None
            item.conditionCodedDisplay = None
            item.codingSource = None
        known = stored_family.get(
            (_normalized_text(item.conditionDescription), item.relationship.value)
        )
        if known is not None:
            item.conditionCie10Code = known.get("conditionCie10Code")
            item.conditionCie11Code = known.get("conditionCie11Code")
            item.conditionCodedDisplay = known.get("conditionCodedDisplay")
            item.codingSource = _code_source(known.get("codingSource"))
            continue

        async def code_family(item=item) -> None:
            coded = await asyncio.to_thread(
                medical_llm_processor.code_family_history_item, item.conditionDescription
            )
            item.conditionCie10Code = coded.get("icd10Code")
            item.conditionCie11Code = coded.get("icd11Code")
            item.conditionCodedDisplay = coded.get("description")
            item.codingSource = ai_code_source(coded)

        jobs.append(_LlmJob(code_family, lambda: None))
    return jobs


async def _deliver_rda(
    db: Session,
    patient_id: str,
    record: PatientFullRecord,
    background_hash: str,
    state: tuple[list[str], Optional[str], bool],
) -> str:
    """
    Send the RDA bundles of a stored record the FHIR Store does not have yet,
    record what it accepted, and return the ``fhir_status`` for the response.

    ``state`` is what the store has, as the caller read it: the encounters sent,
    the background hash and whether an RDA-Paciente was ever sent.
    """
    def build_bundles(synced_ids, last_bg_hash, paciente_sent, paciente_seq=0):
        # background_data_hash is the hash the FHIR Store last accepted.
        return convert_to_fhir_rda(
            record,
            synced_encounter_ids=synced_ids,
            rda_paciente_already_sent=paciente_sent,
            background_data_changed=paciente_sent and last_bg_hash != background_hash,
            background_hash=background_hash,
            rda_paciente_seq=paciente_seq,
        )

    fhir_bundles, new_encounter_ids = build_bundles(*state)
    claimed = False
    delivering_elsewhere = False
    if fhir_bundles:
        # Only one /sync at a time sends this patient's bundles. The state
        # read under the claim may already hold what an overlapping request
        # delivered, so the delta is computed again from it.
        claim = await asyncio.to_thread(claim_fhir_delivery, db, patient_id)
        if claim is None:
            delivering_elsewhere = True
            logger.info(
                "Patient sync FHIR delivery in progress elsewhere patient_ref=%s",
                mask_id(patient_id),
            )
            fhir_bundles, new_encounter_ids = [], []
        else:
            claimed = True
            fhir_bundles, new_encounter_ids = build_bundles(*claim)
    logger.debug("Generated %d FHIR RDA Bundle(s) (delta)", len(fhir_bundles))
    # RDA-Paciente, when generated, is first; then one RDA-Consulta per id.
    bundle_kinds = [None] * (len(fhir_bundles) - len(new_encounter_ids)) + new_encounter_ids

    # Do not hold a pooled connection while waiting on the FHIR Store.
    await asyncio.to_thread(db.rollback)

    # Send each Bundle to the configured FHIR Store. A request that found
    # another one sending reports it as not delivered yet: the app keeps the
    # row pending and its next attempt finds the bundles recorded.
    if delivering_elsewhere:
        fhir_status = "in_progress"
    else:
        fhir_status = "success" if not fhir_bundles else "unknown"
    accepted_encounter_ids: list[str] = []
    sent_background_hash = None
    rda_paciente_unconfirmed = False
    for i, (bundle, encounter_id) in enumerate(zip(fhir_bundles, bundle_kinds)):
        result = await asyncio.to_thread(fhir_backend.send_bundle, bundle)
        bundle_status = result.get("status", "unknown")

        if bundle_status != "success":
            logger.warning(
                "Patient sync FHIR warning patient_ref=%s bundle=%d status=%s",
                mask_id(patient_id),
                i,
                bundle_status,
            )
            fhir_status = bundle_status
            rda_paciente_unconfirmed |= encounter_id is None
            continue
        if fhir_status == "unknown":
            fhir_status = "success"
        if encounter_id is None:
            sent_background_hash = background_hash
        else:
            accepted_encounter_ids.append(encounter_id)
        logger.info(
            "Patient sync FHIR success patient_ref=%s bundle=%d",
            mask_id(patient_id), i
        )

    # Record every accepted bundle, even if another one failed, and give
    # the claim back.
    await asyncio.to_thread(
        record_fhir_delivery,
        db, patient_id, accepted_encounter_ids, sent_background_hash,
        claimed, rda_paciente_unconfirmed,
    )
    return fhir_status


@router.post("/sync", response_model=PatientSyncResponse, status_code=status.HTTP_201_CREATED)
async def sync_patient(
    patient_data: PatientSyncRecord,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Synchronize a patient record from the mobile app to the cloud.

    **Process flow:**
    1. If any visit NEW to the server is missing a diagnosis, the clinical
       evaluation text is analyzed by a medical LLM (Gemini) to suggest one.
       AI diagnoses carry `source`, `model` and `generatedAt` and go to the
       RDA as `provisional`.
    2. If a `familyHistory` / `chronicConditions` item lacks ICD codes, the
       server reuses the coding it already stored for the same text or asks the
       LLM. The professional's text is never replaced: the code's name goes to
       `conditionCodedDisplay` / `chronicCodedDisplay`.
    3. The record is persisted or updated in PostgreSQL.
    4. Only NEW FHIR RDA Bundles are generated (delta logic):
       - RDA-Paciente: on first sync or when background data changes.
       - RDA-Consulta: only for visits not previously sent, identified by
         encounterIdentifier UUID.
    5. Bundles are transmitted to the Google Cloud Healthcare API.
    6. Sync tracking is updated in the database.

    **Nurse restriction:** A `nurse` may call this endpoint to append vaccination records,
    but cannot add visits the server does not already hold — neither to an
    existing patient nor when creating one. Attempts to do so return `403`.

    **Device tag conflict:** If the record's `device_uid` is already registered to a
    different patient, the endpoint returns `409` and no record is created or modified.

    **Simultaneous first syncs:** If another request created this same new
    patient (same `patientId`) a moment before, the endpoint returns
    `503` with `code` `sync_in_progress` and `Retry-After`; the retry merges
    into that record.

    **Unreadable stored record:** `/scan` and `/search` answer `500` with `code`
    `stored_record_invalid`, and record no access, when the stored record no
    longer validates; the log names the failing fields.

    **Duplicate identity:** If the record would create a NEW patient whose identity
    document (`documentType` + `documentNumber`) already belongs to another record,
    the endpoint returns `409` and nothing is created — the same person must not be
    registered twice under two different `device_uid`s. Unidentified document types
    (`AS`, `MS`, `SI`) are exempt, since their numbers are local placeholders.

    **Edits the server does not apply:** a visit or vaccination the server already
    holds keeps its stored version. If the payload's copy of it differs (an
    edited plan, `diagnosisType`, practitioner…), `conflicts` lists
    `visit_edit_not_applied:<encounterIdentifier>` or
    `vaccination_edit_not_applied:<vaccinationId>`; the rest of the record syncs.

    **Identity:** names, birth date, sex and document of a stored patient never
    change by sync. A payload that says otherwise gets
    `identity_edit_not_applied` in `conflicts` (an empty field is not an edit).

    **Certified blood type:** once `patientInfo.isBloodTypeCertified` is true,
    no sync changes `bloodType` or makes it false again, not even another
    certified value. A payload that sends another blood type, or the flag as
    `false`, gets `blood_type_certified_not_changed` in `conflicts`; an empty
    blood type, or a payload without the flag (app builds from before it), is
    not an edit. A certified `bloodType` must be one of O+, O-, A+, A-, B+, B-,
    AB+, AB- (`422` otherwise); without a blood type the flag is false.

    **A copy based on an older `baseVersion`:** a part of `patientInfo` the
    server changed after that version (another device measured the child
    since) keeps the server's value, and `conflicts` gets
    `patient_info_kept:<group>` (`weight`, `height`, `muac`, `bloodType`,
    `address`, `nationality`, `ethnicity`, `disabilityCategory`,
    `genderIdentity`). A part the server did not change since is the copy's to
    change. Each group remembers the `record_version` at which it last changed.

    **No `baseVersion`:** for an existing record the server cannot tell an old
    copy from a fresh one. If the payload would remove allergies or background
    items (chronic conditions, family history, medications, notes), the stored
    ones are kept, what the payload adds is taken, and `conflicts` gets
    `missing_base_version`.

    **The stored record back:** when `conflicts` is not empty and the payload is
    the device's own copy (same `patientId`), `record` carries the record as
    stored after this sync, with its `recordVersion`. Not for a copy matched by
    the patient device: that would read a minor's record without the guardian device.

    **Allowed roles:** `doctor`, `nurse`.
    """
    # A field the app sends that the schema does not know is dropped without
    # an error; log its name (never its value) so the gap shows up.
    dropped = fields_not_kept(await request.json(), patient_data.model_dump(mode="json"))
    if dropped:
        logger.warning("Sync payload fields the server does not keep: %s", ", ".join(dropped))

    # Read once, up front: after a failed commit the session is rolled back and
    # current_user is expired, so touching its attributes in the error handler
    # below would raise again and turn a clean 4xx/500 into an unlogged crash.
    actor_id = current_user.id
    actor_org_id = current_user.organization_id
    actor_role = current_user.role

    if actor_role not in {UserRole.doctor, UserRole.nurse}:
        logger.warning(
            "Unauthorized patient sync actor_id=%s role=%s org_id=%s",
            actor_id,
            actor_role,
            actor_org_id,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Only doctors and nurses can create or update patient records."
        )
    
    try:
        # Look at the record this sync will merge into BEFORE any LLM work:
        # only visits and background items the server does not have yet are
        # new, and the check below and the LLM calls must use that, not the
        # size of the payload.
        try:
            expected_patient_id, stored_record = await asyncio.to_thread(
                get_stored_record_for_sync,
                db,
                patient_data.patientId,
                patient_data.device_uid,
            )
            # A payload the write will refuse (409) is refused here, before
            # its clinical notes reach the LLM. The write checks again.
            await asyncio.to_thread(check_sync_admissible, db, patient_data)
        finally:
            # Release the connection: the LLM calls below can take seconds
            # each and must not hold a pooled connection "idle in transaction".
            await asyncio.to_thread(db.rollback)

        # Which builds still sync an existing record without baseVersion, so
        # the field can be made mandatory once none is left in the field.
        if stored_record is not None and patient_data.baseVersion is None:
            logger.info("Sync without baseVersion app_version=%s", app_version(request))

        # An item the app re-sent without its id (the edit screens drop it)
        # takes the id of the stored item it is, so it is not added twice.
        adopt_stored_item_ids(patient_data, stored_record)

        stored_visit_ids = {
            visit.get("encounterIdentifier")
            for visit in (stored_record or {}).get("medicalHistory") or []
        }
        new_visits = [
            visit
            for visit in patient_data.medicalHistory
            if visit.encounterIdentifier not in stored_visit_ids
        ]

        # A nurse may append vaccines but must not add medical history. What
        # counts is whether any visit is new to the server — comparing list
        # sizes let a nurse add a visit by sending only that one, or create a
        # patient that already had visits.
        if actor_role == UserRole.nurse and new_visits:
            logger.warning(
                "Nurse attempted to add medical history actor_id=%s org_id=%s patient_ref=%s",
                actor_id,
                actor_org_id,
                mask_id(patient_data.patientId),
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access Denied: Nurses can only add vaccines, not medical history.",
            )

        await _apply_llm_coding(patient_data, new_visits, stored_record)
        _stamp_new_items(patient_data, new_visits, stored_record, actor_id, actor_org_id)

        # 1. Save to DB (wrapped in to_thread to avoid blocking the event loop)
        logger.info(
            "Patient sync started actor_id=%s role=%s org_id=%s patient_ref=%s",
            actor_id,
            actor_role,
            actor_org_id,
            mask_id(patient_data.patientId),
        )
        conflicts: list[str] = []
        saved_patient, synced_encounter_ids, old_bg_hash, rda_paciente_sent = (
            await asyncio.to_thread(
                create_or_update_patient,
                db, patient_data, actor_org_id,
                actor_id, conflicts, expected_patient_id,
            )
        )
        
        # 2. FHIR RDA Conversion — DELTA by encounter UUID + background hash.
        # Built from the STORED record, not the payload: the payload may carry
        # identity fields the server refused, or allergies a stale copy lacked;
        # the RDA must say exactly what HWB holds.
        saved_patient_id = str(saved_patient.id)
        saved_record_version = saved_patient.record_version
        stored_record = saved_patient.full_record_json or {}
        # Matched by the app's own patientId, not resolved by the patient device.
        own_record = saved_patient.frontend_patient_id == patient_data.patientId
        stored_model: Optional[PatientFullRecord] = None
        try:
            stored_model = PatientFullRecord.model_validate(stored_record)
            rda_source = stored_model
        except ValidationError:
            logger.warning(
                "Stored record does not validate; building the RDA from the payload "
                "patient_ref=%s", mask_id(saved_patient_id),
            )
            rda_source = patient_data
        current_bg_hash = compute_background_hash(stored_record)

        await asyncio.to_thread(
            record_patient_access,
            db,
            patient_id=saved_patient_id,
            actor_id=actor_id,
            organization_id=actor_org_id,
            channel=SYNC,
        )

        # 3. Send what the FHIR Store does not have yet.
        fhir_status = await _deliver_rda(
            db, saved_patient_id, rda_source, current_bg_hash,
            (synced_encounter_ids, old_bg_hash, rda_paciente_sent),
        )

        # The server kept part of its own copy: send it back, so the device
        # shows (and writes to the chips) what HWB holds instead of asking for
        # another scan.
        merged_record = (
            stored_model.model_copy(update={"recordVersion": saved_record_version})
            if conflicts and own_record and stored_model is not None
            else None
        )
        return PatientSyncResponse(
            status="success",
            internal_id=saved_patient_id,
            fhir_status=fhir_status,
            vida_code=None,
            message="Patient synced and processed successfully",
            record_version=saved_record_version,
            conflicts=conflicts,
            record=merged_record,
        )

    except HTTPException:
        raise

    except InvalidPatientDataError:
        logger.warning(
            "Patient sync rejected by the database constraints actor_id=%s org_id=%s",
            actor_id,
            actor_org_id,
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The patient record contains a value the server cannot store.",
        )

    except ConcurrentSyncError:
        logger.warning(
            "Patient sync raced another request creating the same patient actor_id=%s org_id=%s",
            actor_id,
            actor_org_id,
        )
        # Transient on purpose: the app retries 5xx, and the retry merges into
        # the record the other request created. A 409 would be permanent.
        raise ApiError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "This patient is being saved by another request; retry in a few seconds.",
            SYNC_IN_PROGRESS,
            headers={"Retry-After": "5"},
        )
    except DeviceUidConflictError:
        logger.warning(
            "Patient sync device tag conflict actor_id=%s org_id=%s",
            actor_id,
            actor_org_id,
        )
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "A patient is already registered with this device tag.",
            code=DEVICE_UID_CONFLICT,
        )

    except IdentityMismatchError:
        logger.warning(
            "Patient sync identity mismatch on a tag-resolved record actor_id=%s org_id=%s",
            actor_id,
            actor_org_id,
        )
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "This device tag is registered to a patient with a different identity.",
            code=IDENTITY_MISMATCH,
        )

    except DeviceRetiredError:
        logger.warning(
            "Patient sync on a retired device tag actor_id=%s org_id=%s",
            actor_id,
            actor_org_id,
        )
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "This device tag was retired and cannot identify a new patient.",
            code=DEVICE_RETIRED,
        )

    except DuplicateIdentityError:
        logger.warning(
            "Patient sync duplicate identity document actor_id=%s org_id=%s",
            actor_id,
            actor_org_id,
        )
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "A patient is already registered with this identity document.",
            code=DUPLICATE_IDENTITY,
        )

    except Exception:
        await asyncio.to_thread(db.rollback)
        # The formatter strips exception messages (they may embed PHI), so the
        # traceback keeps only types and frames.
        logger.exception(
            "Critical error during patient sync actor_id=%s org_id=%s",
            actor_id,
            actor_org_id,
        )

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, 
            detail="Internal Server Error processing patient data."
        )

@router.post("/search", response_model=PatientFullRecord, status_code=status.HTTP_200_OK)
@limiter.limit(settings.RATE_LIMIT_PATIENT_SEARCH)
async def search_patient(
    request: Request,
    criteria: PatientSearchRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Strict patient lookup by identity — returns exactly one patient or 404.

    This endpoint enforces strict matching to protect patient data privacy 
    in compliance with Ley 1581 de 2012 (Habeas Data) and Ley 1751 de 2015.
    It will **never** return a list of patients.

    Identity criteria are sent in the **request body** (not the query string) so
    that the document number, names and birth date never leak into access logs,
    proxies or browser history.

    Identity is pinned by `document_number` + `birth_date`. The names confirm
    that identity, so they are compared on **standardized text** — accents,
    letter case and extra spacing are ignored, and a partial entry is enough.
    A child registered as "Andrés Guerrero" is therefore still found when a
    clinician in the next clinic types "andres guerrero".

    **Body fields (`PatientSearchRequest`):**
    - `document_number`: Exact match against the patient's identity document,
      ignoring case and optional separators (`vz 987.6543` finds `VZ-9876543`).
    - `birth_date`: Exact match (YYYY-MM-DD).
    - `first_name`: Partial match against the patient's given names (first and
      second), accent- and case-insensitive.
    - `last_name`: Partial match against the patient's last names — send one if
      the patient has one, both if they have two, in any order. Accepted as
      `last_names` too.
    - `guardian_name` (optional): If the patient has a registered guardian,
      providing this adds an extra layer of verification. Partial match is allowed.
    - `access_reason` (optional): Why the record is being looked up. Stored in
      the patient access log.

    Every successful lookup is recorded in the patient access log (actor,
    organization, time, reason). The guardian device is not required here, so
    for a minor that log entry is the trace of the access.

    **Security:**
    - If the criteria match more than one patient (ambiguous), the endpoint 
      returns 404 — it will not expose either record.

    **Allowed roles:** `doctor`, `nurse`, `org_admin`.

    **Responses:**
    - `200`: Patient record found and returned.
    - `403`: Caller is not authorized.
    - `404`: No patient found matching the provided criteria.
    - `422`: Missing or malformed body fields.
    """
    if current_user.role not in {UserRole.doctor, UserRole.nurse, UserRole.org_admin}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Only medical staff can view patient records."
        )

    logger.info(
        "Patient strict lookup actor_id=%s role=%s org_id=%s doc_ref=%s",
        current_user.id,
        current_user.role,
        current_user.organization_id,
        pseudonym(criteria.document_number),
    )

    # Wrap synchronous DB call in to_thread to avoid blocking the event loop
    patient = await asyncio.to_thread(
        find_patient_strict,
        db=db,
        document_number=criteria.document_number,
        birth_date=criteria.birth_date,
        first_name=criteria.first_name,
        last_name=criteria.last_name,
        guardian_name=criteria.guardian_name,
    )

    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No patient found matching the provided criteria."
        )

    record = {**(patient.full_record_json or {}), "recordVersion": patient.record_version}
    _ensure_readable(record, patient.id)
    # Recorded before the record is returned: no trace, no access. Search
    # never presents the guardian device, even for a minor.
    await asyncio.to_thread(
        record_patient_access,
        db,
        patient_id=patient.id,
        actor_id=current_user.id,
        organization_id=current_user.organization_id,
        channel=SEARCH,
        guardian_factor=False,
        reason=criteria.access_reason,
    )
    return record


@router.post(
    "/identity-correction",
    response_model=IdentityCorrectionResponse,
    status_code=status.HTTP_200_OK,
)
async def correct_identity(
    body: IdentityCorrectionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Correct who a stored patient is: names, birth date, sex or document.

    `/sync` never changes them (`identity_edit_not_applied`); this is the only
    way. Nothing else in the record changes.

    **Body:** `patientId` and `recordVersion` as `/search` returned them, the
    `reason` (10 to 500 characters) and the whole `identity` as it must read
    after the correction, with the second names as `null` if there are none.

    **What it does:** saves the identity, keeps who corrected it, when, why and
    the values before and after, and sends the new RDA-Paciente. RDA documents
    already sent keep the identity they were issued with. `/access-log` lists
    the corrections, without the values.

    **What it cannot do:** the patient and guardian devices hold the old
    identity until the app writes them again. A copy that still carries it
    syncs its visits, and its identity is not applied.

    **Allowed roles:** `org_admin` of the organization that registered the
    patient.

    **Responses:**
    - `200`: Corrected.
    - `403`: Caller is not `org_admin`, or (`other_organization`) another
      organization registered the patient.
    - `404`: No patient with that `patientId`.
    - `409`: `duplicate_identity` (another patient has that document),
      `record_changed` (search again) or `identity_unchanged`.
    - `422`: Missing reason, or a missing or invalid field.
    """
    actor_id = current_user.id
    actor_org_id = current_user.organization_id
    if current_user.role != UserRole.org_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Only organization administrators can correct an identity.",
        )

    try:
        patient, record, changed = await asyncio.to_thread(
            correct_patient_identity, db, body, org_id=actor_org_id, actor_user_id=actor_id
        )
    except PatientNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found.")
    except OtherOrganizationError:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "Only the organization that registered the patient can correct their identity.",
            code=OTHER_ORGANIZATION,
        )
    except RecordChangedError:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "The record changed since it was read. Search for the patient again.",
            code=RECORD_CHANGED,
        )
    except IdentityUnchangedError:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "The record already has this identity.",
            code=IDENTITY_UNCHANGED,
        )
    except DuplicateIdentityError:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "A patient is already registered with this identity document.",
            code=DUPLICATE_IDENTITY,
        )
    except ValidationError:
        logger.error(
            "Identity correction on a stored record that does not validate patient_ref=%s",
            mask_id(body.patientId),
        )
        raise ApiError(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "The stored record could not be read; the error was logged.",
            code=STORED_RECORD_INVALID,
        ) from None

    record_version = patient.record_version
    logger.info(
        "Patient identity correction actor_id=%s org_id=%s patient_ref=%s",
        actor_id,
        actor_org_id,
        mask_id(patient.id),
    )
    fhir_status = await _deliver_rda(
        db,
        patient.id,
        record,
        compute_background_hash(patient.full_record_json or {}),
        (
            list(patient.synced_encounter_ids or []),
            patient.background_data_hash,
            patient.rda_paciente_sent,
        ),
    )
    return IdentityCorrectionResponse(
        status="success",
        record_version=record_version,
        changed_fields=changed,
        fhir_status=fhir_status,
    )


@router.get(
    "/retired-devices",
    response_model=RetiredDevicesResponse,
    status_code=status.HTTP_200_OK,
)
def get_retired_devices(
    since: Optional[datetime] = Query(
        None,
        description=(
            "`server_time` of the previous call. Without it, every retired "
            "device is returned. A value without an offset is read as UTC."
        ),
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    List the retired patient and guardian devices, as hashes, so the app can
    refuse them offline.

    A lost, damaged or replaced device still holds its data. Online, `/scan`
    answers `410 device_retired`; offline, the app opens a record from the
    devices alone and needs this list to know a device was retired. It
    downloads the list on every sync and keeps it.

    Each entry is `sha256("hwb-retired-device:v1:" + UID)` in hex, where the
    UID keeps only its hex digits, in upper case (`04:a1:b2` → `04A1B2`), as
    the app's `normalizeNfcUid` does. The UIDs themselves are not sent.

    **Incremental:** pass the previous response's `server_time` as `since`
    to get only the devices retired after it (with a few minutes of overlap,
    so some hashes repeat). The list only grows: the ledger it comes from is
    append-only.

    **Allowed roles:** `doctor`, `nurse`, `org_admin`. Doctors and nurses read
    devices with the NFC keyring. `org_admin` has not received the keyring
    since PR #77, but may still list the hashes, which carry no patient data.

    **Responses:**
    - `200`: `uid_hashes` (sorted, no duplicates) and `server_time`.
    - `403`: Caller is not `doctor`, `nurse` or `org_admin`.
    - `422`: `since` is not a date-time.
    """
    if current_user.role not in {
        UserRole.doctor,
        UserRole.nurse,
        UserRole.org_admin,
    }:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Access Denied: Only clinical staff and organization admins "
                "can list retired devices."
            ),
        )

    uid_hashes, server_time = list_retired_device_hashes(db, since)
    logger.info(
        "Retired device list served actor_id=%s incremental=%s count=%d",
        current_user.id,
        since is not None,
        len(uid_hashes),
    )
    return RetiredDevicesResponse(uid_hashes=uid_hashes, server_time=server_time)


@router.post(
    "/emergency-access",
    response_model=EmergencyAccessSyncResponse,
    status_code=status.HTTP_200_OK,
)
async def sync_emergency_access(
    payload: EmergencyAccessSyncRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Sync break-glass (emergency access) audit entries from the mobile app.

    When a clinician opens a minor's record through the offline emergency path
    (without the guardian's second factor), the app records the access locally
    and syncs the pending entries here into a central, append-only audit ledger.
    This is the compensating control for `/search` access to minors' records.

    **Idempotent:** each entry carries a client-generated `client_event_id`.
    Re-sending the same entry (the local queue may retry) is a no-op — the
    server de-duplicates on that id and reports it under `duplicates`.

    **Allowed roles:** `doctor`, `nurse` (the point-of-care staff whose devices
    hold the local log).

    **Responses:**
    - `200`: Batch processed. Body reports `received`, `stored`, `duplicates`.
    - `403`: Caller is not `doctor` or `nurse`.
    - `422`: Missing or malformed body fields (e.g. empty `entries`).
    """
    if current_user.role not in {UserRole.doctor, UserRole.nurse}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Only doctors and nurses can sync emergency access logs.",
        )

    logger.info(
        "Emergency access sync request actor_id=%s org_id=%s entries=%d",
        current_user.id,
        current_user.organization_id,
        len(payload.entries),
    )

    stored, duplicates = await asyncio.to_thread(
        store_emergency_access_entries,
        db,
        payload.entries,
        current_user.organization_id,
        current_user.id,
    )

    return EmergencyAccessSyncResponse(
        status="success",
        received=len(payload.entries),
        stored=stored,
        duplicates=duplicates,
    )


@router.post(
    "/nfc-key-versions",
    response_model=NfcKeyVersionSyncResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit(settings.RATE_LIMIT_NFC_TELEMETRY, key_func=user_or_client_ip)
def sync_nfc_key_versions(
    request: Request,
    payload: NfcKeyVersionSyncRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Report which NFC key version each scanned chip was found on.

    Only a device that reads a chip learns which key version it is on (a
    version 0 chip carries no hint at all), so this is the only way to learn
    how far a key rotation has drained. Retiring a version makes
    every chip still on it unreadable offline; without these counts that number
    is unknowable and the decision is a guess.

    **Not idempotent, by design.** Every sighting is appended. The device
    already collapses repeat reads of one chip into a single pending row, and
    the interval between sightings is what a retention period has to be sized
    from — de-duplicating here would discard exactly that.

    **Allowed roles:** `doctor`, `nurse`, `org_admin`. `org_admin` no longer
    receives keys, but a device that signed in before that keeps its ring until
    its session ends; refusing it would make the app retry the batch.

    **Privacy:** entries carry a device UID, a role, a key version and a
    timestamp. A UID resolves to its patient through `/scan`, so the UID is not
    stored: each row keeps an HMAC of it (`device_ref`), enough to count
    distinct chips. Rows are deleted after `NFC_KEY_SIGHTING_RETENTION_DAYS`.
    No clinical data, no key material.

    **Versions that do not exist** (live or revoked) are dropped: no chip can be
    on one. `stored` is then lower than `received`.

    **Rate limit:** `RATE_LIMIT_NFC_TELEMETRY` (60 batches a minute) per
    signed-in user. A refused batch stays pending on the device.

    **Responses:**
    - `202`: Batch accepted. Body reports `received` and `stored`.
    - `403`: Caller is not `doctor`, `nurse` or `org_admin`.
    - `422`: Missing or malformed body fields (e.g. empty `entries`).
    - `429`: Rate limit exceeded.
    """
    if current_user.role not in {
        UserRole.doctor,
        UserRole.nurse,
        UserRole.org_admin,
    }:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Access Denied: Only clinical staff and organization admins "
                "can report NFC key versions."
            ),
        )

    stored = store_key_version_observations(db, payload.entries, current_user)
    return NfcKeyVersionSyncResponse(
        received=len(payload.entries), stored=stored
    )


@router.get(
    "/nfc-key-versions/usage",
    response_model=NfcKeyVersionUsageResponse,
    status_code=status.HTTP_200_OK,
)
def get_nfc_key_version_usage(
    window_days: int = 90,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Summarise which key versions are still in circulation.

    Each chip is counted once, under the version of its most recent sighting —
    the version it is on now. `retirable_versions` lists versions with no
    sighting inside `window_days`.

    **Read that list as a veto, not a clearance.** A version missing from the
    telemetry may still have chips in the field whose patients have not come
    back; absence of sightings is not evidence of absence of chips. It can tell
    you a retirement is obviously unsafe. It cannot tell you one is safe.

    **Allowed roles:** `org_admin`, `superadmin` — this is an operational
    question, not a point-of-care one.

    **Responses:**
    - `200`: Summary returned.
    - `403`: Caller is not an administrator.
    - `422`: `window_days` out of range (1 to `NFC_KEY_SIGHTING_RETENTION_DAYS`:
      older sightings are deleted, so a longer window would look emptier than
      the field is).
    """
    if current_user.role not in {UserRole.org_admin, UserRole.superadmin}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Only administrators can read NFC key version usage.",
        )
    max_window = settings.NFC_KEY_SIGHTING_RETENTION_DAYS
    if window_days < 1 or window_days > max_window:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"window_days must be between 1 and {max_window}.",
        )

    return summarize_key_version_usage(db, window_days=window_days)


@router.post(
    "/nfc-write-metrics",
    response_model=NfcWriteMetricSyncResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit(settings.RATE_LIMIT_NFC_TELEMETRY, key_func=user_or_client_ip)
def sync_nfc_write_metrics(
    payload: NfcWriteMetricSyncRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Report how big each NFC chip write was, against the chip's capacity.

    The app writes an encrypted payload to every chip: a triage summary to the
    patient device and, to the guardian device, a copy of the record bounded to
    what fits. How close those writes come to each chip's capacity, and how often
    the guardian copy has to be trimmed to fit, can only be measured where the
    chips are written. These numbers size the next payload format.

    **Not idempotent, by design.** Every write is appended. An entry carries no
    chip or write identifier to de-duplicate on (that is the privacy design),
    and two writes of the same size are two samples. A batch sent twice is
    counted twice.

    **Allowed roles:** `doctor`, `nurse`, `org_admin`. `org_admin` no longer
    receives keys, but a device that signed in before that keeps its ring until
    its session ends; refusing it would make the app retry the batch.

    **Privacy:** entries carry sizes, the chip's capacity, a role, a payload
    format, a key version, the guardian copy's counts and a timestamp. No chip
    UID, no patient, no clinical content: the schema has no field for them,
    and fields outside it are ignored. The server adds the reporting user, their
    organization, the `X-App-Version` header (`none` when absent, `invalid` when
    malformed) and its own clock. Rows are deleted after
    `NFC_WRITE_METRIC_RETENTION_DAYS`.

    **Entries that contradict themselves** are dropped: a message smaller than
    its payload or larger than the chip, a copy that kept more consultations or
    vaccines than its total, or a kept count without its total (or the
    reverse). No real write produces one. `stored` is then lower than
    `received`, and the log says how many were dropped and why, never the
    values.

    **Rate limit:** `RATE_LIMIT_NFC_TELEMETRY` (60 batches a minute) per
    signed-in user. A refused batch stays pending on the device.

    **Responses:**
    - `202`: Batch accepted. Body reports `received` and `stored`.
    - `403`: Caller is not `doctor`, `nurse` or `org_admin`.
    - `422`: Missing or malformed body fields (e.g. empty `entries`, a
      `written_at` without an offset, a value out of range).
    - `429`: Rate limit exceeded.
    """
    if current_user.role not in {
        UserRole.doctor,
        UserRole.nurse,
        UserRole.org_admin,
    }:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Access Denied: Only clinical staff and organization admins "
                "can report NFC write metrics."
            ),
        )

    stored = store_write_metrics(
        db, payload.entries, current_user, app_version(request)
    )
    return NfcWriteMetricSyncResponse(received=len(payload.entries), stored=stored)


@router.get(
    "/nfc-write-metrics/summary",
    response_model=NfcWriteMetricSummaryResponse,
    status_code=status.HTTP_200_OK,
)
def get_nfc_write_metric_summary(
    window_days: int = Query(
        90,
        ge=1,
        le=MAX_WINDOW_DAYS,
        description="Writes made in the last this many days, by the device's clock",
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Summarise how big NFC writes are against the chips they go to.

    Writes made inside `window_days` are grouped by device role, payload format
    and chip capacity. Each group reports how many writes there were; the
    median, p90 and largest NDEF message, in bytes; the median share of the
    chip's capacity a message filled; and how many writes had consultations or
    vaccines left out by the chip's capacity (kept below total, where total is
    what the copy carries on a chip with room for everything), with how many of
    each.

    Median and p90 are nearest-rank, the size at index `int(q × (n − 1))` of
    the sorted sizes, so always a size some write had; with an even count the
    median is the lower of the two middle ones. `utilization_median_pct` is
    null for chips that reported a capacity of 0.

    **The window is on `written_at`**, the device's clock, as the key-version
    usage window is on `observed_at`: a brigade that was offline for a week
    reports its writes late, and they still count on the days they were made.

    **Scope by role:**
    - `superadmin`: every organization.
    - `org_admin`: the writes reported by users of their own organization.
    - `doctor` / `nurse`: access denied.

    **Responses:**
    - `200`: Summary returned; `groups` is empty when nothing was written in
      the window.
    - `403`: Caller is not an administrator.
    - `422`: `window_days` out of range (1 to 730). Rows older than
      `NFC_WRITE_METRIC_RETENTION_DAYS` are already deleted, so a longer
      window reads the same as that period.
    """
    if current_user.role not in {UserRole.org_admin, UserRole.superadmin}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Only administrators can read NFC write metrics.",
        )

    # An org admin reads its own organization, as in /stats/overview.
    organization_id = (
        current_user.organization_id
        if current_user.role == UserRole.org_admin
        else None
    )
    return summarize_write_metrics(
        db, window_days=window_days, organization_id=organization_id
    )


@router.post(
    "/nfc-keys/revoke",
    response_model=NfcKeyRevokeResponse,
    status_code=status.HTTP_200_OK,
)
def revoke_nfc_key(
    payload: NfcKeyRevokeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Stop serving an NFC key version. **Emergency operation.**

    Use this when a key is believed to be compromised — an extracted device, a
    leaked value. The version stops being delivered to any device, for reading
    as well as writing. It takes the key from legitimate devices, not from
    whoever leaked it: chips written under it stay readable with the leaked
    copy until they are rewritten under a newer version.

    **What it costs.** Chips written under the revoked version become
    *online-only* until they are rewritten. No data is lost: the chip UID is
    unencrypted, resolves the patient through `/patients/scan`, and the next
    save migrates the chip to the current version. If the revoked version was
    the current one, a replacement is generated and becomes current.

    **What it does not do.** Revocation stops *delivery*. A device that already
    holds the ring keeps it until its next refresh — up to an hour online, and
    up to the refresh-token window (7 days) if it is offline. There is no way
    to reach an offline device sooner.

    **Before advancing the current version**, every device must be running a
    build that understands the keyring. An older build takes the current key,
    ignores the ring, and loses the ability to read everything written under the
    previous version. `acknowledge_chip_impact` exists so this is a deliberate
    choice rather than a surprise.

    **Allowed roles:** `superadmin`.

    **Responses:**
    - `200`: Revoked. Body reports the replacement version, if one was created.
    - `400`: Already revoked, or the keyring is served from the environment
      (no `NFC_KEK` configured, so there is nothing to change at runtime).
    - `403`: Caller is not a `superadmin`.
    - `404`: No such key version.
    - `422`: Malformed body, or `acknowledge_chip_impact` not set.
    """
    if current_user.role != UserRole.superadmin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Only superadmins can revoke NFC keys.",
        )
    if not payload.acknowledge_chip_impact:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "acknowledge_chip_impact must be true: revoking makes chips on "
                "this version online-only until they are rewritten."
            ),
        )

    try:
        result = revoke_version(
            db,
            version=payload.version,
            actor_id=current_user.id,
            reason=payload.reason,
        )
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    return NfcKeyRevokeResponse(**result)


@router.get(
    "/nfc-keys",
    response_model=NfcKeyringStatusResponse,
    status_code=status.HTTP_200_OK,
)
def get_nfc_keyring_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    The state of the keyring: which versions exist, which is current, which are
    revoked.

    **Never returns key material** — only version numbers, status, the
    fingerprint of the KEK that wrapped each row, and timestamps.

    `source` reports where the ring comes from: `database` once `NFC_KEK` is
    configured, `environment` otherwise.

    **Allowed roles:** `superadmin`.

    **Responses:**
    - `200`: Status returned.
    - `403`: Caller is not a `superadmin`.
    """
    if current_user.role != UserRole.superadmin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Only superadmins can read the NFC keyring state.",
        )
    return NfcKeyringStatusResponse(**keyring_status(db))


@router.post(
    "/nfc-keys/rotate",
    response_model=NfcKeyRotateResponse,
    status_code=status.HTTP_200_OK,
)
def rotate_nfc_key(
    payload: NfcKeyRotateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Generate a new key version and make it current.

    Rotation limits how long a leaked key stays useful. It does **not**
    re-encrypt existing chips: older versions keep being delivered, so chips
    written under them stay readable offline, and they migrate to the new
    version as they are rewritten.

    This is the manual trigger. The same thing happens on its own once
    `NFC_AUTO_ROTATE` is enabled and the current key reaches
    `NFC_ROTATION_PERIOD_DAYS`.

    **The fleet must be ready.** Advancing the current version breaks reads on
    any device still running a build that predates the keyring: it takes the
    current key, ignores the ring, and can no longer read anything written
    under the previous version. `acknowledge_fleet_updated` exists so this is a
    deliberate act by someone who has checked.

    **Allowed roles:** `superadmin`.

    **Responses:**
    - `200`: Rotated. `new_version` is null when another instance rotated
      first, which is not an error.
    - `400`: The keyring is served from the environment (no `NFC_KEK`), it has
      not been initialised, or version 255 has been reached.
    - `403`: Caller is not a `superadmin`.
    - `422`: Malformed body, or `acknowledge_fleet_updated` not set.
    """
    if current_user.role != UserRole.superadmin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Only superadmins can rotate NFC keys.",
        )
    if not payload.acknowledge_fleet_updated:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "acknowledge_fleet_updated must be true: advancing the current "
                "version breaks reads on devices running an older build."
            ),
        )

    state = keyring_status(db)
    previous = state["current_version"]
    try:
        new_version = rotate_to_new_version(
            db, actor_id=current_user.id, reason=payload.reason
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    return NfcKeyRotateResponse(
        new_version=new_version, previous_version=previous
    )


@router.post("/access-log", response_model=PatientAccessResponse)
async def get_patient_access_log(
    query: PatientAccessQuery,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Who opened or changed a patient's record: every `/scan`, `/search` and
    `/sync`, newest first, with the authenticated actor, their organization at
    the time, the channel, whether the guardian device was presented and the
    reason given (search).

    `emergency_entries` lists the openings without the guardian device that a
    device made offline (break-glass) and synced later, for the patient's
    current and retired patient devices.

    `device_changes` lists the patient and guardian devices retired from the
    record (replaced, lost or damaged): who, their organization, when and why,
    without the UIDs. Any clinician who finds a minor through `/search` may
    replace the minor's devices, because the device-loss flow needs it; this is
    how such a change is seen.

    `identity_corrections` lists the corrections to the patient's identity: who,
    when, why and which fields, without the values.

    Identify the patient by server `patient_id` or by the patient device's current
    `device_uid`, in the body (never the URL).

    **Allowed roles:**
    - `superadmin`: every access.
    - `org_admin`: accesses made by users of their own organization.

    **Responses:**
    - `200`: The entries (at most `limit`, up to 500).
    - `403`: Caller is not `superadmin` or `org_admin`.
    - `404`: No patient with that id or patient device.
    - `422`: Neither or both of `patient_id` / `device_uid` given.
    """
    if current_user.role not in {UserRole.superadmin, UserRole.org_admin}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Only administrators can read the access log.",
        )

    if query.device_uid is not None:
        patient = await asyncio.to_thread(get_patient_by_device_uid, db, query.device_uid)
    else:
        patient = await asyncio.to_thread(
            lambda: db.query(Patient).filter(Patient.id == query.patient_id).first()
        )
    if patient is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found.")

    scope = None if current_user.role == UserRole.superadmin else current_user.organization_id
    rows = await asyncio.to_thread(
        list_patient_access,
        db,
        patient_id=patient.id,
        actor_organization_id=scope,
        limit=query.limit,
    )
    emergencies = await asyncio.to_thread(
        list_emergency_access,
        db,
        patient=patient,
        actor_organization_id=scope,
        limit=query.limit,
    )
    changes = await asyncio.to_thread(
        list_device_changes,
        db,
        patient_id=patient.id,
        actor_organization_id=scope,
        limit=query.limit,
    )
    corrections = await asyncio.to_thread(
        list_identity_corrections,
        db,
        patient_id=patient.id,
        actor_organization_id=scope,
        limit=query.limit,
    )
    logger.info(
        "Access log read actor_id=%s patient_ref=%s entries=%d emergency=%d device_changes=%d",
        current_user.id,
        mask_id(patient.id),
        len(rows),
        len(emergencies),
        len(changes),
    )
    return PatientAccessResponse(
        patient_id=patient.id,
        entries=[PatientAccessEntry.model_validate(row) for row in rows],
        emergency_entries=[EmergencyAccessView.model_validate(row) for row in emergencies],
        device_changes=[
            DeviceChangeView(
                device_role=row.device_role,
                reason=row.reason,
                retired_by=row.retired_by,
                organization_id=organization_id,
                retired_at=row.retired_at,
            )
            for row, organization_id in changes
        ],
        identity_corrections=[
            IdentityCorrectionView(
                actor_id=row.actor_id,
                organization_id=row.organization_id,
                reason=row.reason,
                changed_fields=changed_identity_fields(row.previous, row.corrected),
                record_version=row.record_version,
                corrected_at=row.corrected_at,
            )
            for row in corrections
        ],
    )

