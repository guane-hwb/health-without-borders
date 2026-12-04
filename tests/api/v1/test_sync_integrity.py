"""
/sync integrity without a schema change.

Audit findings: x-v2-consultas-sin-id-se-duplican-en-cada-sync (poc06),
x-v2-sync-sin-control-de-versiones-pierde-datos-clinicos (poc05 + row lock),
be-v2-tarjeta-acudiente-reemplazable-con-solo-uid-pulsera (poc04),
x-v2-evidencia-consentimiento-mal-atribuida (poc09),
x-v2-409-sin-codigo-bloquea-registros,
x-oct26-edicion-de-visita-descartada (poc02 of the 2026-10-02 audit).
"""
from copy import deepcopy

import pytest

from app.api.deps import get_current_user
from app.db.models import Patient, RetiredDeviceUid
from app.main import app
from app.schemas.patient import (
    DERIVED_ID_PREFIX,
    PatientFullRecord,
    derived_item_id,
)
from app.services.patient_service import (
    ConcurrentSyncError,
    DeviceRetiredError,
    IdentityMismatchError,
    _find_patient_for_sync,
    create_or_update_patient,
)
from app.services.record_merger import (
    _edited_fields,
    _same_guardian,
    _union_background,
    adopt_stored_item_ids,
    merge_patient_records,
)
from tests.api.v1.test_patients import (
    MOCK_PATIENT_PAYLOAD,
    VISIT_1,
    MockNurse,
    MockUser,
)

GUARDIAN_UID = MOCK_PATIENT_PAYLOAD["guardianInfo"]["device_uid"]


def _sync(client, payload):
    app.dependency_overrides[get_current_user] = lambda: MockUser()
    return client.post("/api/v1/patients/sync", json=payload)


def _stored(db_session):
    return db_session.query(Patient).one()


def _payload(**top):
    payload = deepcopy(MOCK_PATIENT_PAYLOAD)
    payload.update(deepcopy(top))
    return payload


def _vaccine(vaccination_id=None):
    vaccine = {
        "date": "2026-09-01", "vaccineName": "Triple viral", "vaccineCode": "03",
        "dose": 1, "administratedBy": "Enfermera", "administratedAt": "Albergue",
        "status": "completed",
    }
    if vaccination_id:
        vaccine["vaccinationId"] = vaccination_id
    return vaccine


# ---------------------------------------------------------------------------
# Deterministic ids (poc06)
# ---------------------------------------------------------------------------


def test_items_without_id_get_a_stable_derived_id():
    visit = {k: v for k, v in VISIT_1.items() if k != "encounterIdentifier"}
    payload = _payload(medicalHistory=[visit], vaccinationRecord=[_vaccine()])

    first = PatientFullRecord.model_validate(deepcopy(payload))
    second = PatientFullRecord.model_validate(deepcopy(payload))

    encounter_id = first.medicalHistory[0].encounterIdentifier
    assert encounter_id.startswith(DERIVED_ID_PREFIX)
    assert encounter_id == second.medicalHistory[0].encounterIdentifier
    assert encounter_id == derived_item_id(
        "medicalHistory", "TEST-UNIT-001", VISIT_1["startDateTime"]
    )
    assert first.vaccinationRecord[0].vaccinationId == second.vaccinationRecord[0].vaccinationId


def test_items_with_ids_and_odd_shapes_are_left_alone():
    payload = _payload(medicalHistory=[deepcopy(VISIT_1)], vaccinationRecord="not-a-list")
    before = deepcopy(payload)

    assert PatientFullRecord._derive_missing_item_ids(payload) == before
    assert PatientFullRecord._derive_missing_item_ids("raw") == "raw"


def test_edited_visit_without_id_is_not_duplicated(client, db_session):
    """poc06: 2, 3, 4 visits after three syncs of the same edited record."""
    assert _sync(client, _payload(medicalHistory=[deepcopy(VISIT_1)])).status_code == 201

    edited = {k: v for k, v in VISIT_1.items() if k not in ("encounterIdentifier", "diagnosis")}
    edited["clinicalEvaluation"] = {"historyOfCurrentIllness": "Nota corregida"}
    for _ in range(3):
        assert _sync(client, _payload(medicalHistory=[deepcopy(edited)])).status_code == 201

    visits = _stored(db_session).full_record_json["medicalHistory"]
    assert [v["encounterIdentifier"] for v in visits] == ["enc-visit-001"]


def test_new_visit_without_id_is_added_once(client, db_session):
    visit = {k: v for k, v in VISIT_1.items() if k != "encounterIdentifier"}
    for _ in range(3):
        assert _sync(client, _payload(medicalHistory=[deepcopy(visit)])).status_code == 201

    visits = _stored(db_session).full_record_json["medicalHistory"]
    assert len(visits) == 1
    assert visits[0]["encounterIdentifier"].startswith(DERIVED_ID_PREFIX)


def test_vaccine_without_id_adopts_the_stored_one(client, db_session):
    assert _sync(client, _payload(vaccinationRecord=[_vaccine("VAC-1")])).status_code == 201
    assert _sync(client, _payload(vaccinationRecord=[_vaccine()])).status_code == 201

    vaccines = _stored(db_session).full_record_json["vaccinationRecord"]
    assert [v["vaccinationId"] for v in vaccines] == ["VAC-1"]


def test_ambiguous_matches_keep_the_derived_id():
    stored = {
        "medicalHistory": [
            {"encounterIdentifier": "A", "startDateTime": VISIT_1["startDateTime"]},
            {"encounterIdentifier": "B", "startDateTime": VISIT_1["startDateTime"]},
            {"encounterIdentifier": "C", "startDateTime": "not-a-date"},
            {"startDateTime": VISIT_1["startDateTime"]},
        ],
        "vaccinationRecord": [{"vaccinationId": "V", "date": 20260901}, {"date": "2026-09-01"}],
    }
    visit = {k: v for k, v in VISIT_1.items() if k != "encounterIdentifier"}
    patient = PatientFullRecord.model_validate(
        _payload(medicalHistory=[visit], vaccinationRecord=[_vaccine()])
    )
    derived = patient.medicalHistory[0].encounterIdentifier

    adopt_stored_item_ids(patient, stored)
    adopt_stored_item_ids(patient, None)

    assert patient.medicalHistory[0].encounterIdentifier == derived
    assert patient.vaccinationRecord[0].vaccinationId.startswith(DERIVED_ID_PREFIX)


def test_bad_stored_dates_are_ignored():
    stored = {"vaccinationRecord": [{"vaccinationId": "V", "date": "31/12/2026"}]}
    patient = PatientFullRecord.model_validate(_payload(vaccinationRecord=[_vaccine()]))

    adopt_stored_item_ids(patient, stored)

    assert patient.vaccinationRecord[0].vaccinationId.startswith(DERIVED_ID_PREFIX)


# ---------------------------------------------------------------------------
# Stale offline copy (poc05)
# ---------------------------------------------------------------------------


def test_stale_payload_keeps_allergy_and_current_patient_device(client, db_session):
    """poc05: an old offline copy erased an allergy and re-activated the lost
    patient device; now it only contributes its new visit."""
    old_copy = _payload(allergies=[])
    assert _sync(client, old_copy).status_code == 201

    # Device 2: the patient device was lost and replaced, and an allergy recorded.
    replaced = _payload(
        device_uid="UID-PULSERA-NUEVA",
        retiredDeviceReason="lost",
        allergies=[{"category": "01", "allergen": "Penicilina"}],
    )
    assert _sync(client, replaced).status_code == 201

    # Device 1 comes back online with its old copy plus a new visit.
    old_copy["medicalHistory"] = [deepcopy(VISIT_1)]
    response = _sync(client, old_copy)

    assert response.status_code == 201
    assert response.json()["conflicts"] == ["stale_payload_retired_device_uid"]
    patient = _stored(db_session)
    assert patient.device_uid == "UID-PULSERA-NUEVA"
    record = patient.full_record_json
    assert record["device_uid"] == "UID-PULSERA-NUEVA"
    assert [a["allergen"] for a in record["allergies"]] == ["Penicilina"]
    assert [v["encounterIdentifier"] for v in record["medicalHistory"]] == ["enc-visit-001"]

    guardian = "GUARDIAN-UID-001"
    assert client.post("/api/v1/patients/scan", json={
        "device_uid": "UID-PULSERA-NUEVA",
        "guardian_device_uid": guardian,
    }).status_code == 200
    assert client.post("/api/v1/patients/scan", json={
        "device_uid": "04:A2:TEST:UID",
        "guardian_device_uid": guardian,
    }).status_code == 410


def test_stale_guardian_card_does_not_come_back(client, db_session):
    assert _sync(client, _payload()).status_code == 201
    new_card = _payload()
    new_card["guardianInfo"]["device_uid"] = "GUARDIAN-UID-002"
    assert _sync(client, new_card).status_code == 201

    response = _sync(client, _payload())  # still carries GUARDIAN-UID-001

    assert response.json()["conflicts"] == ["stale_payload_retired_device_uid"]
    guardian = _stored(db_session).full_record_json["guardianInfo"]
    assert guardian["device_uid"] == "GUARDIAN-UID-002"
    retired = db_session.query(RetiredDeviceUid.device_uid).all()
    assert [row[0] for row in retired] == ["GUARDIAN-UID-001"]


def test_new_patient_on_a_retired_patient_device_is_refused(client, db_session):
    db_session.add(RetiredDeviceUid(
        device_uid="UID-PERDIDA", patient_id="otro-paciente", reason="lost", device_role="patient",
    ))
    db_session.commit()

    response = _sync(client, _payload(device_uid="UID-PERDIDA"))

    assert response.status_code == 409
    assert response.json()["code"] == "device_retired"
    assert db_session.query(Patient).count() == 0


def test_the_write_still_refuses_a_device_retired_after_the_pre_check(db_session):
    """/sync refuses a retired device before the LLM (check_sync_admissible), but
    the write is what decides: a retirement committed in between is caught there."""
    db_session.add(RetiredDeviceUid(
        device_uid="UID-PERDIDA", patient_id="otro-paciente", reason="lost", device_role="patient",
    ))
    db_session.commit()

    with pytest.raises(DeviceRetiredError):
        create_or_update_patient(
            db_session, PatientFullRecord(**_payload(device_uid="UID-PERDIDA")), "org-1",
        )


def test_stale_merge_unites_background_lists():
    server = {
        "chronicConditions": [{"chronicDescription": "Asma"}],
        "familyHistory": [{"conditionDescription": "Diabetes", "relationship": "04"}],
        "medications": [{"medicationName": "Salbutamol"}],
        "personalHistory": "Prematuro",
        "familyHistoryNotes": None,
    }
    incoming = {
        "chronicConditions": [{"chronicDescription": " asma "}, {"chronicDescription": "Epilepsia"}],
        "familyHistory": [],
        "medications": ["not-a-dict"],
        "personalHistory": "",
        "familyHistoryNotes": "Abuela",
    }

    merged = _union_background(server, incoming)

    assert [c["chronicDescription"] for c in merged["chronicConditions"]] == ["Asma", "Epilepsia"]
    assert len(merged["familyHistory"]) == 1
    assert merged["medications"] == [{"medicationName": "Salbutamol"}]
    assert merged["personalHistory"] == "Prematuro"
    assert merged["familyHistoryNotes"] == "Abuela"
    assert _union_background(None, incoming) is incoming
    assert _union_background(server, None) is server


def test_row_lock_is_requested_for_the_upsert(db_session):
    """The lock is what serialises concurrent syncs on PostgreSQL (poc15);
    SQLite ignores FOR UPDATE, so only the query path is exercised here."""
    create_or_update_patient(db_session, PatientFullRecord.model_validate(_payload()), "org-1")

    found = _find_patient_for_sync(db_session, "TEST-UNIT-001", None, lock=True)
    by_tag = _find_patient_for_sync(db_session, "OTRO", "04:A2:TEST:UID", lock=True)

    assert found is not None and by_tag is not None and found.id == by_tag.id


# ---------------------------------------------------------------------------
# Tag-resolved syncs (poc04)
# ---------------------------------------------------------------------------


def _attacker_payload(**patient_info):
    payload = _payload(patientId="PID-ATACANTE")
    payload["patientInfo"]["identification"]["documentNumber"] = ""
    payload["patientInfo"].update(patient_info)
    payload["guardianInfo"] = {
        "name": "Falso Acudiente", "relationship": "Tio", "phone": "3000000000",
        "device_uid": "UID-TARJETA-ATACANTE",
    }
    return payload


def test_guardian_device_cannot_be_replaced_with_only_the_patient_device_uid(client, db_session):
    """poc04: an empty document let anyone who read the patient device UID install
    their own device as the guardian's second factor."""
    assert _sync(client, _payload()).status_code == 201

    response = _sync(client, _attacker_payload())

    assert response.status_code == 409
    assert response.json()["code"] == "identity_mismatch"
    legit = client.post("/api/v1/patients/scan", json={
        "device_uid": "04:A2:TEST:UID",
        "guardian_device_uid": GUARDIAN_UID,
    })
    assert legit.status_code == 200
    assert legit.json()["guardianInfo"]["name"] == "María Pérez"


def test_same_child_resolved_by_tag_adds_visits_but_keeps_guardians(client, db_session):
    assert _sync(client, _payload()).status_code == 201
    payload = _payload(patientId="PID-OTRO-DISPOSITIVO", medicalHistory=[deepcopy(VISIT_1)])
    payload["guardianInfo"] = _attacker_payload()["guardianInfo"]

    response = _sync(client, payload)

    assert response.status_code == 201
    assert response.json()["conflicts"] == ["guardians_not_changed_by_tag_resolved_sync"]
    # Matched by the patient device, not by its own patientId: the stored record is
    # not sent back, or the patient device UID would read a minor's record without
    # the guardian device.
    assert response.json()["record"] is None
    record = _stored(db_session).full_record_json
    assert record["guardianInfo"]["device_uid"] == "GUARDIAN-UID-001"
    assert len(record["medicalHistory"]) == 1
    assert db_session.query(RetiredDeviceUid).count() == 0


def test_tag_resolved_sync_with_same_guardians_reports_nothing(client, db_session):
    assert _sync(client, _payload()).status_code == 201

    response = _sync(client, _payload(patientId="PID-OTRO-DISPOSITIVO"))

    assert response.status_code == 201
    assert response.json()["conflicts"] == []


@pytest.mark.parametrize(
    ("doc_type", "doc_number", "patient_info", "same"),
    [
        ("PT", "VZ-9876543", {}, True),
        ("PT", "VZ 9876543", {}, True),
        ("PT", "OTRO-123", {}, False),
        # A stored real document is never matched by an empty one, even with
        # the right birth date and names.
        ("PT", "", {}, False),
    ],
)
def test_identity_check_for_tag_resolved_syncs(db_session, doc_type, doc_number, patient_info, same):
    create_or_update_patient(db_session, PatientFullRecord.model_validate(_payload()), "org-1")
    _assert_identity_check(db_session, doc_type, doc_number, patient_info, same)


@pytest.mark.parametrize(
    ("doc_type", "doc_number", "patient_info", "same"),
    [
        ("MS", "LOCAL-2", {}, True),
        ("PT", "", {}, True),
        ("MS", "LOCAL-2", {"dob": "2019-01-01"}, False),
        ("MS", "LOCAL-2", {"firstName": "Otro"}, False),
    ],
)
def test_undocumented_patients_fall_back_to_birth_date_and_names(
    db_session, doc_type, doc_number, patient_info, same
):
    stored = _payload()
    stored["patientInfo"]["identification"] = {"documentType": "MS", "documentNumber": "LOCAL-1"}
    create_or_update_patient(db_session, PatientFullRecord.model_validate(stored), "org-1")
    _assert_identity_check(db_session, doc_type, doc_number, patient_info, same)


def _assert_identity_check(db_session, doc_type, doc_number, patient_info, same):
    payload = _payload(patientId="PID-OTRO-DISPOSITIVO")
    payload["patientInfo"]["identification"] = {"documentType": doc_type, "documentNumber": doc_number}
    payload["patientInfo"].update(patient_info)
    record = PatientFullRecord.model_validate(payload)

    if same:
        create_or_update_patient(db_session, record, "org-2")
    else:
        with pytest.raises(IdentityMismatchError):
            create_or_update_patient(db_session, record, "org-2")


# ---------------------------------------------------------------------------
# Consent evidence (poc09)
# ---------------------------------------------------------------------------


def _guardian(name, doc=None, uid=None, consent=None):
    guardian = {"name": name, "relationship": "Tia", "phone": "300"}
    if doc:
        guardian["documentNumber"] = doc
    if uid:
        guardian["device_uid"] = uid
    if consent:
        guardian["consent"] = consent
    return guardian


SIGNED = {"accepted": True, "acceptedAt": "2026-09-22T10:00:00", "signatureBase64": "FIRMA-UNO"}


def test_signature_not_carried_to_a_different_guardian():
    server = {"guardianInfo": _guardian("Acudiente Uno", doc="ACU-0001", consent=SIGNED)}
    inherited = {k: v for k, v in SIGNED.items() if k != "signatureBase64"}
    incoming = {"guardianInfo": _guardian("Acudiente Dos", doc="ACU-0002", consent=inherited)}

    merged = merge_patient_records(server, incoming)

    assert merged["guardianInfo"]["consent"] is None


def test_new_guardian_keeps_their_own_consent():
    server = {"guardianInfo": _guardian("Acudiente Uno", doc="ACU-0001", consent=SIGNED)}
    own = {"accepted": True, "acceptedAt": "2026-09-23T08:00:00"}
    incoming = {"guardianInfo": _guardian("Acudiente Dos", doc="ACU-0002", consent=own)}

    merged = merge_patient_records(server, incoming)

    assert merged["guardianInfo"]["consent"] == own


def test_same_guardian_resync_keeps_the_signature():
    server = {"guardianInfo": _guardian("Acudiente Uno", uid="CARD-1", consent=SIGNED)}
    incoming = {"guardianInfo": _guardian("Acudiente Uno", uid="CARD-1")}

    merged = merge_patient_records(server, incoming)

    assert merged["guardianInfo"]["consent"]["signatureBase64"] == "FIRMA-UNO"


@pytest.mark.parametrize(
    ("server", "incoming", "same"),
    [
        (_guardian("A", doc="1"), _guardian("B", doc="1"), True),
        (_guardian("A", doc="1"), _guardian("A", doc="2"), False),
        (_guardian("A", uid="C1"), _guardian("B", uid="C1"), True),
        (_guardian("A", uid="C1"), _guardian("A", uid="C2"), False),
        (_guardian("Ana María"), _guardian(" ana  maría "), True),
        (_guardian(""), _guardian(""), False),
    ],
)
def test_same_guardian_uses_the_strongest_shared_identifier(server, incoming, same):
    assert _same_guardian(server, incoming) is same


# ---------------------------------------------------------------------------
# Edits of items the server already holds (x-oct26-edicion-de-visita-descartada)
# ---------------------------------------------------------------------------


def _scan(client):
    app.dependency_overrides[get_current_user] = lambda: MockUser()
    return client.post("/api/v1/patients/scan", json={
        "device_uid": MOCK_PATIENT_PAYLOAD["device_uid"],
        "guardian_device_uid": GUARDIAN_UID,
    }).json()


def test_edit_of_a_synced_visit_is_reported(client, db_session, app_log):
    """poc02: the app edits the last visit in place; the edit was dropped with 'success'."""
    assert _sync(client, _payload(medicalHistory=[deepcopy(VISIT_1)])).status_code == 201
    edited = deepcopy(VISIT_1)
    edited["clinicalEvaluation"]["treatmentPlanObservations"] = "Amoxicilina NO: alergia"
    edited["diagnosisType"] = "02"

    response = _sync(client, _payload(medicalHistory=[edited]))

    assert response.status_code == 201
    assert response.json()["conflicts"] == ["visit_edit_not_applied:enc-visit-001"]
    stored = _stored(db_session).full_record_json["medicalHistory"]
    assert [v["diagnosisType"] for v in stored] == ["01"]  # the stored version is kept
    log = " ".join(r.getMessage() for r in app_log.records)
    assert "differs in: clinicalEvaluation, diagnosisType" in log
    assert "Amoxicilina" not in log


def test_edit_of_a_stored_vaccination_is_reported(client, db_session):
    assert _sync(client, _payload(vaccinationRecord=[_vaccine("VAC-1")])).status_code == 201
    corrected = _vaccine("VAC-1")
    corrected["dose"] = 2

    response = _sync(client, _payload(vaccinationRecord=[corrected]))

    assert response.json()["conflicts"] == ["vaccination_edit_not_applied:VAC-1"]
    assert _stored(db_session).full_record_json["vaccinationRecord"][0]["dose"] == 1


def test_resending_the_record_as_scan_returned_it_reports_nothing(client, db_session):
    """The scan copy carries the server's stamps and the AI provenance."""
    visit = deepcopy(VISIT_1)
    visit["diagnosis"] = []
    _sync(client, _payload(medicalHistory=[visit], vaccinationRecord=[_vaccine("VAC-1")]))
    record = _scan(client)
    record.pop("recordVersion")

    response = _sync(client, record)

    assert response.status_code == 201
    assert response.json()["conflicts"] == []


def test_the_devices_copy_without_the_server_coded_diagnosis_reports_nothing(client, db_session):
    visit = deepcopy(VISIT_1)
    visit["diagnosis"] = []
    _sync(client, _payload(medicalHistory=[visit]))
    assert _stored(db_session).full_record_json["medicalHistory"][0]["diagnosis"]

    response = _sync(client, _payload(medicalHistory=[visit], vaccinationRecord=[_vaccine("VAC-1")]))

    assert response.json()["conflicts"] == []


def test_a_diagnosis_resent_without_its_source_reports_nothing(client, db_session):
    """Builds before the provenance fields drop `source`; the server stamped 'clinician'."""
    _sync(client, _payload(medicalHistory=[deepcopy(VISIT_1)]))
    stored = _stored(db_session).full_record_json["medicalHistory"][0]
    assert stored["diagnosis"][0]["source"] == "clinician"

    response = _sync(client, _payload(medicalHistory=[deepcopy(VISIT_1)]))

    assert response.json()["conflicts"] == []


def test_what_counts_as_an_edit():
    stored = deepcopy(VISIT_1)
    stored["recordedByUserId"] = "user-1"
    same = deepcopy(VISIT_1)
    same.update(diagnosis=[], endDateTime=None)  # left empty: not an edit
    cleared = deepcopy(VISIT_1)
    cleared["clinicalEvaluation"]["treatmentPlanObservations"] = None  # inside a field: an edit

    assert _edited_fields(stored, same, "encounterIdentifier") == []
    assert _edited_fields(stored, cleared, "encounterIdentifier") == ["clinicalEvaluation"]


def test_merging_without_a_conflicts_list_still_keeps_the_stored_item():
    server = _payload(medicalHistory=[deepcopy(VISIT_1)])
    edited = deepcopy(VISIT_1)
    edited["diagnosisType"] = "02"

    merged = merge_patient_records(server, _payload(medicalHistory=[edited]))

    assert merged["medicalHistory"][0]["diagnosisType"] == "01"


# ---------------------------------------------------------------------------
# The accepted policy's version (consent.policyVersion)
# ---------------------------------------------------------------------------

ACCEPTED = "2026-09-25T10:15:30-05:00"


def _consenting_guardian(policy_version=None, accepted_at=ACCEPTED):
    consent = {"accepted": True, "acceptedAt": accepted_at, "signatureBase64": "iVBORw0KGgo="}
    if policy_version:
        consent["policyVersion"] = policy_version
    return _guardian("Maria Perez", doc="CC-1", uid="CARD-1", consent=consent)


def test_an_older_build_resending_the_consent_keeps_its_policy_version():
    server = {"guardianInfo": _consenting_guardian("v1.1")}
    incoming = {"guardianInfo": _consenting_guardian()}  # no policyVersion

    merged = merge_patient_records(server, incoming)

    assert merged["guardianInfo"]["consent"]["policyVersion"] == "v1.1"


def test_a_new_acceptance_does_not_inherit_the_previous_policy_version():
    server = {"guardianInfo": _consenting_guardian("v1.1")}
    incoming = {"guardianInfo": _consenting_guardian(accepted_at="2026-10-08T09:00:00-05:00")}

    merged = merge_patient_records(server, incoming)

    assert "policyVersion" not in merged["guardianInfo"]["consent"]


def test_a_sent_policy_version_wins_and_a_missing_consent_is_left_alone():
    server = {"guardianInfo": _consenting_guardian("v1.0")}

    sent = merge_patient_records(server, {"guardianInfo": _consenting_guardian("v1.1")})
    assert sent["guardianInfo"]["consent"]["policyVersion"] == "v1.1"
    assert merge_patient_records(server, {"guardianInfo": None})["guardianInfo"] is None
    no_stored_consent = {"guardianInfo": {**_consenting_guardian(), "consent": None}}
    incoming = {"guardianInfo": _consenting_guardian()}
    assert merge_patient_records(no_stored_consent, incoming)["guardianInfo"] == incoming["guardianInfo"]


def test_the_policy_version_does_not_change_the_rda_paciente_hash():
    from app.services.patient_service import compute_background_hash

    record = deepcopy(MOCK_PATIENT_PAYLOAD)
    record["guardianInfo"]["consent"] = {"accepted": True, "acceptedAt": ACCEPTED}
    before = compute_background_hash(record)

    record["guardianInfo"]["consent"]["policyVersion"] = "v1.1"

    assert compute_background_hash(record) == before


def _other_new_patient(patient_id):
    """A different child, new to the server, sent with ``patient_id``."""
    payload = _payload(patientId=patient_id, device_uid="UID-OTRO-NINO")
    payload["patientInfo"]["identification"]["documentNumber"] = "OTRO-123"
    payload["patientInfo"]["firstName"] = "Otro"
    payload["guardianInfo"]["device_uid"] = "GUARDIAN-OTRO"
    return PatientFullRecord.model_validate(payload)


def test_a_sync_whose_target_changes_before_the_write_is_retried(client, db_session, monkeypatch):
    """
    F4 (security review 2026-10-15): the checks read the target without a lock,
    before the LLM calls; the write resolves it again under a lock. A nurse's
    sync reuses a child's device with a new patientId and that child's known
    visit, and while it waits a second sync creates a patient with that
    patientId. The write used to land on the new patient, appending the
    "known" visit with the client's attribution: a nurse adding a visit. An old
    baseVersion makes the payload stale, which skips the device replacement
    that would otherwise have refused it.
    """
    from app.api.v1.endpoints import patients as endpoints

    assert _sync(client, _payload(medicalHistory=[deepcopy(VISIT_1)])).status_code == 201
    visit = deepcopy(VISIT_1)
    visit.update(recordedByOrganizationId="org-elegida", recordedByUserId="usuario-elegido")
    nurse_payload = _payload(patientId="PID-CARRERA", medicalHistory=[visit], baseVersion=1)

    real_coding = endpoints._apply_llm_coding

    async def a_second_sync_lands_meanwhile(*args, **kwargs):
        other = _other_new_patient("PID-CARRERA")
        create_or_update_patient(db_session, other, org_id="org-123")
        create_or_update_patient(db_session, other, org_id="org-123")  # now at version 2
        return await real_coding(*args, **kwargs)

    monkeypatch.setattr(endpoints, "_apply_llm_coding", a_second_sync_lands_meanwhile)
    app.dependency_overrides[get_current_user] = lambda: MockNurse()

    response = client.post("/api/v1/patients/sync", json=nurse_payload)

    assert response.status_code == 503
    assert response.json()["code"] == "sync_in_progress"
    db_session.expire_all()
    created = db_session.query(Patient).filter(Patient.frontend_patient_id == "PID-CARRERA").one()
    assert created.full_record_json["medicalHistory"] == []

    # The app retries: the checks now see the real target, where the visit is new.
    monkeypatch.setattr(endpoints, "_apply_llm_coding", real_coding)
    retry = client.post("/api/v1/patients/sync", json=nurse_payload)
    assert retry.status_code == 403


def test_the_write_refuses_a_target_other_than_the_one_checked(db_session):
    first, *_ = create_or_update_patient(
        db_session, PatientFullRecord.model_validate(_payload()), org_id="org-123"
    )
    again = PatientFullRecord.model_validate(_payload())

    # Checked as a new patient, but by the write it exists.
    with pytest.raises(ConcurrentSyncError):
        create_or_update_patient(db_session, again, org_id="org-123", expected_patient_id=None)
    db_session.rollback()
    with pytest.raises(ConcurrentSyncError):
        create_or_update_patient(db_session, again, org_id="org-123", expected_patient_id="otro-id")
    db_session.rollback()

    saved, *_ = create_or_update_patient(
        db_session, again, org_id="org-123", expected_patient_id=first.id
    )
    assert saved.id == first.id
