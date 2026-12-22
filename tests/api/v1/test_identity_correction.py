"""
POST /patients/identity-correction: an org_admin corrects who a patient is.

Audit finding: be-22dic26-identidad-no-se-puede-corregir. Synthetic data only.
"""
from copy import deepcopy
from unittest.mock import patch

import pytest

from app.api.deps import get_current_user
from app.db.models import (
    Organization,
    Patient,
    PatientIdentityCorrection,
    User,
    UserRole,
)
from app.main import app
from tests.api.v1.test_patients import MOCK_PATIENT_PAYLOAD, MOCK_PATIENT_WITH_VISIT

URL = "/api/v1/patients/identity-correction"
SEND = "app.api.v1.endpoints.patients.fhir_backend.send_bundle"
INFO = MOCK_PATIENT_PAYLOAD["patientInfo"]
PATIENT_ID = MOCK_PATIENT_PAYLOAD["patientId"]
REASON = "El registro civil dice otra fecha de nacimiento"
IDENTITY_FIELDS = (
    "identification", "firstName", "secondName", "firstLastName", "secondLastName",
    "dob", "biologicalSex",
)
ROLES = {
    "doc_a": UserRole.doctor, "nurse_a": UserRole.nurse, "admin_a": UserRole.org_admin,
    "admin_b": UserRole.org_admin, "sa": UserRole.superadmin,
}


@pytest.fixture
def people(client, db_session):
    orgs = {name: Organization(name=name, is_active=True) for name in ("a", "b")}
    db_session.add_all(orgs.values())
    db_session.commit()
    people = {}
    for who, role in ROLES.items():
        user = User(
            email=f"{who}@example.org", full_name="Persona Sintetica", hashed_password="x",
            role=role, is_active=True, organization_id=orgs["b" if who[-1] == "b" else "a"].id,
        )
        db_session.add(user)
        db_session.commit()
        people[who] = (user.id, user.organization_id)
    return people


def _as(people, who):
    user_id, org_id = people[who]
    user = User(id=user_id, organization_id=org_id, is_active=True, role=ROLES[who])
    app.dependency_overrides[get_current_user] = lambda: user


def _sync(client, people, payload, who="doc_a"):
    _as(people, who)
    return client.post("/api/v1/patients/sync", json=payload)


def _identity(**changes):
    return {**{f: deepcopy(INFO.get(f)) for f in IDENTITY_FIELDS}, **changes}


def _correct(client, people, who="admin_a", version=1, reason=REASON, patient_id=PATIENT_ID,
             **changes):
    _as(people, who)
    return client.post(URL, json={
        "patientId": patient_id, "recordVersion": version, "reason": reason,
        "identity": _identity(**changes),
    })


def _document(number, kind="RC"):
    return {"documentType": kind, "documentNumber": number}


ALL_NEW = {
    "identification": _document("SINT-000777", "PT"), "firstName": "Nombre Nuevo",
    "secondName": "Otro", "firstLastName": "Apellido Nuevo", "secondLastName": "Segundo",
    "dob": "2019-02-03", "biologicalSex": "I",
}


def test_every_identity_field_is_corrected_and_nothing_else_changes(client, db_session, people):
    payload = deepcopy(MOCK_PATIENT_WITH_VISIT)
    payload["patientId"] = PATIENT_ID
    assert _sync(client, people, payload).status_code == 201
    before = deepcopy(db_session.query(Patient).one().full_record_json)

    response = _correct(client, people, **ALL_NEW)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "success"
    assert body["record_version"] == 2
    assert set(body["changed_fields"]) == set(IDENTITY_FIELDS)
    db_session.expire_all()
    patient = db_session.query(Patient).one()
    expected = deepcopy(before)
    expected["patientInfo"].update(ALL_NEW)
    assert patient.full_record_json == expected
    assert (patient.document_type, patient.document_number) == ("PT", "SINT-000777")
    assert (patient.first_name, patient.last_name, patient.second_last_name) == (
        "Nombre Nuevo", "Apellido Nuevo", "Segundo")
    assert patient.birth_date.isoformat() == "2019-02-03"
    assert patient.biological_sex == "I"
    assert patient.record_version == 2


@pytest.mark.parametrize("field", IDENTITY_FIELDS)
def test_each_field_alone(client, people, field):
    _sync(client, people, MOCK_PATIENT_PAYLOAD)
    response = _correct(client, people, **{field: ALL_NEW[field]})
    assert response.json()["changed_fields"] == [field]


def test_the_ledger_keeps_who_why_before_and_after(client, db_session, people):
    _sync(client, people, MOCK_PATIENT_PAYLOAD)
    _correct(client, people, reason=f"  {REASON}  ", dob="2019-02-03")

    row = db_session.query(PatientIdentityCorrection).one()
    assert (row.actor_id, row.organization_id) == people["admin_a"]
    assert row.patient_id == db_session.query(Patient).one().id
    assert row.reason == REASON
    assert row.previous["dob"] == INFO["dob"]
    assert row.corrected["dob"] == "2019-02-03"
    assert row.previous["identification"] == INFO["identification"]
    assert row.record_version == 2
    assert row.corrected_at is not None


def test_a_second_name_can_be_removed_and_an_accent_added(client, db_session, people):
    payload = deepcopy(MOCK_PATIENT_PAYLOAD)
    payload["patientInfo"].update(firstName="Jose", secondName="Sobra")
    _sync(client, people, payload)

    response = _correct(client, people, firstName="José", secondName=None)

    assert response.json()["changed_fields"] == ["firstName", "secondName"]
    assert db_session.query(Patient).one().full_record_json["patientInfo"]["secondName"] is None


@pytest.mark.parametrize("who", ["doc_a", "nurse_a", "sa"])
def test_only_an_org_admin(client, db_session, people, who):
    _sync(client, people, MOCK_PATIENT_PAYLOAD)
    assert _correct(client, people, who=who, dob="2019-02-03").status_code == 403
    assert db_session.query(PatientIdentityCorrection).count() == 0


def test_only_the_organization_that_registered_the_patient(client, db_session, people):
    _sync(client, people, MOCK_PATIENT_PAYLOAD)
    response = _correct(client, people, who="admin_b", dob="2019-02-03")
    assert (response.status_code, response.json()["code"]) == (403, "other_organization")
    assert db_session.query(Patient).one().record_version == 1


def test_unknown_patient(client, people):
    assert _correct(client, people, patient_id="no-existe").status_code == 404


def test_a_document_of_another_patient_is_refused(client, db_session, people):
    _sync(client, people, MOCK_PATIENT_PAYLOAD)
    other = deepcopy(MOCK_PATIENT_PAYLOAD)
    other.update(patientId="SINT-OTRO", device_uid="04:SINT:OTRO")
    other["patientInfo"]["identification"] = _document("SINT-999")
    assert _sync(client, people, other).status_code == 201

    response = _correct(client, people, identification=_document("sint 999"))

    assert (response.status_code, response.json()["code"]) == (409, "duplicate_identity")
    assert db_session.query(PatientIdentityCorrection).count() == 0


def test_the_format_of_the_own_document_can_be_corrected(client, db_session, people):
    payload = deepcopy(MOCK_PATIENT_PAYLOAD)
    payload["patientInfo"]["identification"] = _document("SINT777")
    _sync(client, people, payload)
    assert _correct(client, people, identification=_document("SINT-777")).status_code == 200
    assert db_session.query(Patient).one().document_number == "SINT-777"


def test_a_changed_record_and_an_unchanged_identity_are_refused(client, people):
    _sync(client, people, MOCK_PATIENT_PAYLOAD)
    unchanged = _correct(client, people)
    assert (unchanged.status_code, unchanged.json()["code"]) == (409, "identity_unchanged")
    assert _correct(client, people, dob="2019-02-03").status_code == 200
    again = _correct(client, people, dob="2019-02-03")
    assert (again.status_code, again.json()["code"]) == (409, "record_changed")


@pytest.mark.parametrize("changes", [
    {"dob": "2999-01-01"}, {"dob": "1899-12-31"}, {"firstName": "   "},
    {"firstLastName": "a\nb"}, {"firstName": "x" * 101}, {"biologicalSex": "X"},
    {"identification": _document(" - ")}, {"identification": _document("1\t2")},
    {"identification": _document("1" * 65)}, {"identification": _document("1", "ZZ")},
    {"nationalityCode": "COL"},
])
def test_impossible_values_are_refused(client, people, changes):
    _sync(client, people, MOCK_PATIENT_PAYLOAD)
    assert _correct(client, people, **changes).status_code == 422


@pytest.mark.parametrize("reason", [None, "", "          ", "corto", "x" * 501])
def test_the_reason_is_mandatory(client, people, reason):
    _sync(client, people, MOCK_PATIENT_PAYLOAD)
    assert _correct(client, people, reason=reason, dob="2019-02-03").status_code == 422


def test_a_field_left_out_is_not_a_field_erased(client, people):
    _sync(client, people, MOCK_PATIENT_PAYLOAD)
    _as(people, "admin_a")
    identity = _identity(dob="2019-02-03")
    del identity["secondName"]
    response = client.post(URL, json={
        "patientId": PATIENT_ID, "recordVersion": 1, "reason": REASON, "identity": identity,
    })
    assert response.status_code == 422


def test_a_stored_record_that_does_not_validate_is_left_alone(client, db_session, people):
    _sync(client, people, MOCK_PATIENT_PAYLOAD)
    patient = db_session.query(Patient).one()
    patient.full_record_json = None
    db_session.commit()

    response = _correct(client, people, dob="2019-02-03")

    assert (response.status_code, response.json()["code"]) == (500, "stored_record_invalid")
    assert db_session.query(PatientIdentityCorrection).count() == 0


def test_the_new_rda_paciente_carries_the_corrected_identity(client, people):
    with patch(SEND, return_value={"status": "success"}) as send:
        _sync(client, people, MOCK_PATIENT_PAYLOAD)
        send.reset_mock()
        response = _correct(client, people, identification=_document("SINT-777"))
        assert response.json()["fhir_status"] == "success"
        assert send.call_count == 1
        sent = str(send.call_args.args[0])
        assert "SINT-777" in sent
        assert INFO["identification"]["documentNumber"] not in sent
        # Delivered: the next sync has nothing to send again.
        send.reset_mock()
        _sync(client, people, MOCK_PATIENT_PAYLOAD)
        assert send.call_count == 0


def test_a_failed_delivery_keeps_the_correction_and_the_next_sync_sends_it(client, people):
    with patch(SEND, return_value={"status": "success"}):
        _sync(client, people, MOCK_PATIENT_PAYLOAD)
    with patch(SEND, return_value={"status": "error"}):
        response = _correct(client, people, identification=_document("SINT-777"))
    assert (response.status_code, response.json()["fhir_status"]) == (200, "error")
    with patch(SEND, return_value={"status": "success"}) as send:
        _sync(client, people, MOCK_PATIENT_PAYLOAD)
    assert send.call_count == 1
    assert "SINT-777" in str(send.call_args.args[0])


def test_an_old_copy_does_not_take_the_correction_back(client, db_session, people):
    _sync(client, people, MOCK_PATIENT_PAYLOAD)
    _correct(client, people, **ALL_NEW)

    response = _sync(client, people, {**deepcopy(MOCK_PATIENT_PAYLOAD), "baseVersion": 1})

    assert response.status_code == 201
    assert "identity_edit_not_applied" in response.json()["conflicts"]
    assert response.json()["record"]["patientInfo"]["dob"] == "2019-02-03"
    db_session.expire_all()
    assert db_session.query(Patient).one().document_number == "SINT-000777"


@pytest.mark.parametrize("stored_document", [
    INFO["identification"], _document("SIN-000001", "MS"),
])
def test_a_chip_with_the_old_identity_still_adds_its_visits(
    client, db_session, people, stored_document
):
    """Found by the device, with another patientId: the old identity proves who it is."""
    first = deepcopy(MOCK_PATIENT_PAYLOAD)
    first["patientInfo"]["identification"] = stored_document
    _sync(client, people, first)
    _correct(client, people, **ALL_NEW)
    chip = deepcopy(MOCK_PATIENT_WITH_VISIT)
    chip.update(patientId="SINT-OTRO-TELEFONO", device_uid=first["device_uid"])
    chip["patientInfo"] = deepcopy(first["patientInfo"])

    response = _sync(client, people, chip)

    assert response.status_code == 201, response.text
    db_session.expire_all()
    patient = db_session.query(Patient).one()
    assert patient.document_number == "SINT-000777"
    assert len(patient.full_record_json["medicalHistory"]) == 1


def test_a_chip_with_an_identity_the_patient_never_had_is_refused(client, people):
    _sync(client, people, MOCK_PATIENT_PAYLOAD)
    _correct(client, people, **ALL_NEW)
    other = deepcopy(MOCK_PATIENT_PAYLOAD)
    other["patientId"] = "SINT-OTRO-TELEFONO"
    other["patientInfo"]["identification"] = _document("SINT-NUNCA")
    response = _sync(client, people, other)
    assert (response.status_code, response.json()["code"]) == (409, "identity_mismatch")


def test_the_access_log_lists_the_corrections_without_the_values(client, db_session, people):
    _sync(client, people, MOCK_PATIENT_PAYLOAD)
    _correct(client, people, dob="2019-02-03")
    _correct(client, people, version=2, dob="2019-02-03", firstName="Nombre Nuevo")
    query = {"patient_id": db_session.query(Patient).one().id}

    for who, expected in (("admin_a", 2), ("sa", 2), ("admin_b", 0)):
        _as(people, who)
        response = client.post("/api/v1/patients/access-log", json=query)
        rows = response.json()["identity_corrections"]
        assert len(rows) == expected
        assert "Nombre Nuevo" not in response.text
        assert "2019-02-03" not in response.text
    _as(people, "sa")
    rows = client.post("/api/v1/patients/access-log", json=query).json()["identity_corrections"]
    assert [r["changed_fields"] for r in rows] == [["firstName"], ["dob"]]
    assert rows[0]["reason"] == REASON
    assert rows[0]["actor_id"] == people["admin_a"][0]


def test_the_log_names_fields_not_values(client, people, app_log):
    _sync(client, people, MOCK_PATIENT_PAYLOAD)
    app_log.clear()
    _correct(client, people, **ALL_NEW)
    assert "Patient identity corrected" in app_log.text
    for value in ("Nombre Nuevo", "SINT-000777", "2019-02-03", REASON, PATIENT_ID):
        assert value not in app_log.text
