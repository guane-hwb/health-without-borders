"""
Record versions and baseVersion (audit x-v2-sync-sin-control-de-versiones-pierde-datos-clinicos).

Decision (2026-09-24, option (b)): a payload WITHOUT baseVersion — every app
build before this contract — behaved exactly as before; the conservative merge
applied only when the device said its copy was older.

Revised 2026-11 (backend audit be-nov26-copia-sin-baseversion-borra-alergias,
PoC-6): such a copy could erase an allergy recorded since. Now, when it would
remove part of the declarative lists, those lists are united and the response
says ``missing_base_version``; a copy that removes nothing applies as before.
"""
from copy import deepcopy
from unittest.mock import patch

from pydantic import ValidationError

from app.api.deps import get_current_user
from app.db.models import Patient
from app.main import app
from app.schemas.patient import PatientFullRecord
from tests.api.v1.test_patients import MOCK_PATIENT_PAYLOAD, VISIT_1, MockUser

UID = MOCK_PATIENT_PAYLOAD["device_uid"]
GUARDIAN_UID = MOCK_PATIENT_PAYLOAD["guardianInfo"]["device_uid"]
PENICILINA = [{"category": "01", "allergen": "Penicilina"}]


def _sync(client, **top):
    app.dependency_overrides[get_current_user] = lambda: MockUser()
    payload = deepcopy(MOCK_PATIENT_PAYLOAD)
    payload.update(deepcopy(top))
    return client.post("/api/v1/patients/sync", json=payload)


def _stored(db_session):
    return db_session.query(Patient).one()


def test_versions_start_at_one_and_grow_with_each_sync(client, db_session):
    first = _sync(client)
    second = _sync(client)

    assert first.json()["record_version"] == 1
    assert second.json()["record_version"] == 2
    assert _stored(db_session).record_version == 2


def test_scan_and_search_return_the_version_without_storing_it(client, db_session):
    _sync(client)
    _sync(client, baseVersion=1)

    scan = client.post("/api/v1/patients/scan", json={
        "device_uid": UID,
        "guardian_device_uid": GUARDIAN_UID,
    })
    info = MOCK_PATIENT_PAYLOAD["patientInfo"]
    search = client.post("/api/v1/patients/search", json={
        "document_number": info["identification"]["documentNumber"], "birth_date": info["dob"],
        "first_name": info["firstName"], "last_name": info["firstLastName"],
    })

    assert scan.json()["recordVersion"] == 2
    assert search.json()["recordVersion"] == 2
    stored = _stored(db_session).full_record_json
    assert "recordVersion" not in stored and "baseVersion" not in stored


def _allergens(allergies):
    return [allergy["allergen"] for allergy in allergies]


def test_without_base_version_an_allergy_is_not_removed(client, db_session):
    """PoC-6: an old copy, without baseVersion and without the allergy."""
    _sync(client, allergies=PENICILINA)

    response = _sync(client, allergies=[], vaccinationRecord=[])

    assert response.status_code == 201
    assert response.json()["conflicts"] == ["missing_base_version"]
    assert _allergens(response.json()["record"]["allergies"]) == ["Penicilina"]  # its own copy
    assert _allergens(_stored(db_session).full_record_json["allergies"]) == ["Penicilina"]


def test_without_base_version_additions_and_edits_still_apply(client, db_session):
    _sync(client, allergies=PENICILINA)
    edited = [{"category": "01", "allergen": "Penicilina", "reaction": "Urticaria"},
              {"category": "02", "allergen": "Mani"}]

    response = _sync(client, allergies=edited)

    assert response.json()["conflicts"] == []
    stored = _stored(db_session).full_record_json["allergies"]
    assert [(a["allergen"], a["reaction"]) for a in stored] == [("Penicilina", "Urticaria"), ("Mani", None)]


def test_current_base_version_applies_the_change(client, db_session):
    version = _sync(client, allergies=PENICILINA).json()["record_version"]

    response = _sync(client, allergies=[], baseVersion=version)

    assert response.json()["conflicts"] == []
    assert _stored(db_session).full_record_json["allergies"] == []


def test_stale_payload_keeps_allergy_and_current_patient_device(client, db_session):
    """poc05 without a retired UID: device 1 works on version 1 while device 2
    records an allergy and a new guardian device (version 2)."""
    _sync(client)  # version 1, both devices start here
    device_2 = deepcopy(MOCK_PATIENT_PAYLOAD["guardianInfo"])
    device_2["device_uid"] = "GUARDIAN-UID-NUEVA"
    assert _sync(client, allergies=PENICILINA, guardianInfo=device_2, baseVersion=1).status_code == 201

    response = _sync(
        client, allergies=[], medicalHistory=[deepcopy(VISIT_1)], baseVersion=1,
    )

    assert response.status_code == 201
    # Its copy also still carries the guardian device that device 2 replaced.
    assert response.json()["conflicts"] == [
        "stale_payload_retired_device_uid", "stale_payload_base_version",
    ]
    assert response.json()["record_version"] == 3
    record = _stored(db_session).full_record_json
    assert [a["allergen"] for a in record["allergies"]] == ["Penicilina"]
    assert record["guardianInfo"]["device_uid"] == "GUARDIAN-UID-NUEVA"
    assert [v["encounterIdentifier"] for v in record["medicalHistory"]] == ["enc-visit-001"]


def test_a_new_patient_ignores_base_version(client, db_session):
    response = _sync(client, baseVersion=7)

    assert response.status_code == 201
    assert response.json()["record_version"] == 1


def test_version_alone_flags_a_stale_copy(client, db_session):
    _sync(client)
    _sync(client, allergies=PENICILINA, baseVersion=1)

    response = _sync(client, allergies=[], baseVersion=1)

    assert response.json()["conflicts"] == ["stale_payload_base_version"]
    assert [a["allergen"] for a in _stored(db_session).full_record_json["allergies"]] == [
        "Penicilina"
    ]


def test_a_retry_of_a_saved_sync_is_not_a_stale_copy(client, db_session):
    """The first attempt was saved but its answer never reached the device (a
    client timeout): the retry carries the same copy on the same base, and
    nothing the stale rule protects differs from what is stored."""
    _sync(client)
    first = _sync(client, allergies=PENICILINA, baseVersion=1)

    retry = _sync(client, allergies=PENICILINA, baseVersion=1)

    assert first.json()["conflicts"] == []
    assert retry.json()["conflicts"] == []
    assert retry.json()["record"] is None
    assert retry.json()["record_version"] == 3


def test_a_stale_copy_gets_the_stored_record_back(client, db_session):
    _sync(client)
    _sync(client, allergies=PENICILINA, baseVersion=1)

    body = _sync(client, allergies=[], baseVersion=1).json()

    assert body["conflicts"] == ["stale_payload_base_version"]
    assert body["record"]["patientId"] == MOCK_PATIENT_PAYLOAD["patientId"]
    assert body["record"]["recordVersion"] == body["record_version"] == 3
    assert [a["allergen"] for a in body["record"]["allergies"]] == ["Penicilina"]


def test_no_record_without_conflicts(client, db_session):
    assert _sync(client).json()["record"] is None
    assert _sync(client, baseVersion=1).json()["record"] is None


def test_no_record_when_the_stored_copy_does_not_validate(client, db_session):
    _sync(client)
    _sync(client, allergies=PENICILINA, baseVersion=1)
    try:
        PatientFullRecord.model_validate({})
    except ValidationError as exc:
        invalid = exc

    with patch(
        "app.api.v1.endpoints.patients.PatientFullRecord.model_validate",
        side_effect=invalid,
    ):
        response = _sync(client, allergies=[], baseVersion=1)

    assert response.status_code == 201
    assert response.json()["conflicts"] == ["stale_payload_base_version"]
    assert response.json()["record"] is None


# --- patientInfo on a copy based on an older version (backend audit
# 2026-11-30, x-30nov26-copia-antigua-revierte-signos-vitales) ---------------

PENICILINA_ONLY = [{"category": "01", "allergen": "Penicilina"}]


def _info(**fields):
    info = deepcopy(MOCK_PATIENT_PAYLOAD["patientInfo"])
    info.update(fields)
    return info


def _measures(db_session):
    info = _stored(db_session).full_record_json["patientInfo"]
    return info.get("muac"), info.get("weight")


def test_an_old_copy_does_not_undo_a_newer_measurement(client, db_session):
    """PoC-1: A registers MUAC 14.0; B measures 11.0 (red) later; A's copy,
    still on version 1 and otherwise unchanged, syncs afterwards."""
    _sync(client, patientInfo=_info(muac=14.0, weight=18.4))
    _sync(client, patientInfo=_info(muac=11.0, weight=16.2), baseVersion=1)

    response = _sync(client, patientInfo=_info(muac=14.0, weight=18.4), baseVersion=1)

    assert response.status_code == 201
    assert response.json()["conflicts"] == ["patient_info_kept:weight", "patient_info_kept:muac"]
    assert _measures(db_session) == (11.0, 16.2)
    # The device gets the server's copy back, to show it and rewrite its chips.
    assert response.json()["record"]["patientInfo"]["muac"] == 11.0


def test_a_measurement_on_an_old_copy_applies_when_the_server_did_not_change_it(
    client, db_session,
):
    """The opposite case, which the audit's own proposal broke: A measures red
    offline on version 1 while B only added an allergy."""
    _sync(client, patientInfo=_info(muac=14.0, weight=18.4))
    _sync(client, patientInfo=_info(muac=14.0, weight=18.4), allergies=PENICILINA_ONLY,
          baseVersion=1)

    response = _sync(client, patientInfo=_info(muac=11.0, weight=16.2), baseVersion=1)

    assert response.json()["conflicts"] == ["stale_payload_base_version"]  # the allergy
    assert _measures(db_session) == (11.0, 16.2)
    assert _allergens(_stored(db_session).full_record_json["allergies"]) == ["Penicilina"]


def test_when_both_changed_a_measurement_the_server_keeps_its_value(client, db_session):
    """Decided 2026-12-02: the server's value stays and the app is told."""
    _sync(client, patientInfo=_info(muac=14.0))
    _sync(client, patientInfo=_info(muac=13.0), baseVersion=1)

    response = _sync(client, patientInfo=_info(muac=11.0), baseVersion=1)

    assert response.json()["conflicts"] == ["patient_info_kept:muac"]
    assert _measures(db_session)[0] == 13.0


def test_a_retry_of_a_saved_measurement_is_no_conflict(client, db_session):
    _sync(client, patientInfo=_info(muac=14.0))
    _sync(client, patientInfo=_info(muac=11.0), baseVersion=1)

    retry = _sync(client, patientInfo=_info(muac=11.0), baseVersion=1)

    assert retry.json()["conflicts"] == []
    assert _measures(db_session)[0] == 11.0


def test_a_group_is_kept_whole(client, db_session):
    """Blood type and its certification, nationality code and name, go together."""
    _sync(client, patientInfo=_info(bloodType="O+", nationalityCode="VEN",
                                    nationalityName="Venezuela"))
    _sync(client, patientInfo=_info(bloodType="A+", nationalityCode="COL",
                                    nationalityName="Colombia"), baseVersion=1)

    response = _sync(client, patientInfo=_info(bloodType="O+", nationalityCode="VEN",
                                               nationalityName="Venezuela"), baseVersion=1)

    assert response.json()["conflicts"] == [
        "patient_info_kept:bloodType", "patient_info_kept:nationality",
    ]
    info = _stored(db_session).full_record_json["patientInfo"]
    assert (info["bloodType"], info["nationalityCode"], info["nationalityName"]) == (
        "A+", "COL", "Colombia",
    )


def test_a_certified_blood_type_reports_its_own_conflict_only(client, db_session):
    _sync(client)
    _sync(client, patientInfo=_info(bloodType="A+", isBloodTypeCertified=True), baseVersion=1)

    response = _sync(client, patientInfo=_info(bloodType="O+", isBloodTypeCertified=True),
                     baseVersion=1)

    assert response.json()["conflicts"] == ["blood_type_certified_not_changed"]


def test_without_base_version_the_copy_still_applies(client, db_session):
    """The server cannot tell such a copy's age: patientInfo applies as before."""
    _sync(client, patientInfo=_info(muac=14.0))
    _sync(client, patientInfo=_info(muac=11.0), baseVersion=1)

    response = _sync(client, patientInfo=_info(muac=14.0))

    assert response.json()["conflicts"] == []
    assert _measures(db_session)[0] == 14.0


def test_a_record_stored_before_the_versions_behaves_as_before(client, db_session):
    _sync(client, patientInfo=_info(muac=14.0))
    _sync(client, patientInfo=_info(muac=11.0), baseVersion=1)
    patient = _stored(db_session)
    patient.patient_info_versions = None  # as migration 0014 leaves existing rows
    db_session.commit()

    response = _sync(client, patientInfo=_info(muac=14.0), baseVersion=1)

    assert response.json()["conflicts"] == []
    assert _measures(db_session)[0] == 14.0


def test_each_save_records_the_version_of_the_groups_it_changed(client, db_session):
    _sync(client, patientInfo=_info(muac=14.0))
    assert _stored(db_session).patient_info_versions is None  # a new patient

    _sync(client, patientInfo=_info(muac=12.0, weight=17.0), baseVersion=1)
    _sync(client, patientInfo=_info(muac=12.0, weight=17.5), baseVersion=2)

    assert _stored(db_session).patient_info_versions == {"muac": 2, "weight": 3}


def test_a_missing_certification_flag_counts_as_false():
    from app.services.patient_service import _patient_info_versions

    assert _patient_info_versions(
        {"bloodType": "O+"}, {"bloodType": "O+", "isBloodTypeCertified": False}, None, 4,
    ) == {}
