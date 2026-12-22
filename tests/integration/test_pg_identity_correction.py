"""
/patients/identity-correction against PostgreSQL: the locks SQLite cannot show.
"""
import threading
from copy import deepcopy

from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.api.v1.test_patients import MOCK_PATIENT_PAYLOAD, VISIT_1

URL = "/api/v1/patients/identity-correction"
FIELDS = ("identification", "firstName", "secondName", "firstLastName", "secondLastName",
          "dob", "biologicalSex")


def _patient(n):
    payload = deepcopy(MOCK_PATIENT_PAYLOAD)
    payload.update(patientId=f"SINT-{n}", device_uid=f"04:SINT:{n}")
    payload["patientInfo"]["identification"] = {"documentType": "RC", "documentNumber": f"S-{n}"}
    return payload


def _correction(payload, **changes):
    identity = {f: payload["patientInfo"].get(f) for f in FIELDS}
    return {"patientId": payload["patientId"], "recordVersion": 1,
            "reason": "Correccion de prueba", "identity": {**identity, **changes}}


def _at_once(calls):
    """Send every (url, headers, body) at the same time; the responses, in order."""
    from app.main import app

    barrier, responses = threading.Barrier(len(calls)), [None] * len(calls)

    def send(i, url, headers, body):
        client = TestClient(app)
        barrier.wait()
        responses[i] = client.post(url, headers=headers, json=body)

    threads = [threading.Thread(target=send, args=(i, *c)) for i, c in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return responses


def test_an_identity_correction_keeps_the_history(api, staff, db):
    """Visits that sync while the identity is corrected are all kept."""
    doc, admin = staff["tokens"]["doc_a"]["headers"], staff["tokens"]["admin_a"]["headers"]
    payload = _patient(1)
    assert api.post("/api/v1/patients/sync", headers=doc, json=payload).status_code == 201
    calls = []
    for i in range(6):
        visit = {**deepcopy(VISIT_1), "encounterIdentifier": f"CONC-{i}",
                 "startDateTime": f"2026-09-21T{10 + i}:00:00"}
        calls.append(("/api/v1/patients/sync", doc, {**payload, "medicalHistory": [visit]}))
    body = _correction(payload, dob="2019-02-03")

    responses = _at_once([(URL, admin, body), *calls])

    assert {r.status_code for r in responses[1:]} == {201}
    if responses[0].status_code == 409:  # a visit got there first: search again
        assert responses[0].json()["code"] == "record_changed"
        body["recordVersion"] = db.execute(text("SELECT record_version FROM patients")).scalar_one()
        assert api.post(URL, headers=admin, json=body).status_code == 200
    db.rollback()
    record, birth_date = db.execute(
        text("SELECT full_record_json, birth_date FROM patients")).one()
    assert len(record["medicalHistory"]) == 6
    assert record["patientInfo"]["dob"] == birth_date.isoformat() == "2019-02-03"
    assert db.execute(text("SELECT count(*) FROM patient_identity_corrections")).scalar_one() == 1


def test_two_patients_corrected_to_the_same_document_at_once(api, staff, db):
    """The advisory lock lets one through; the other is told it is taken."""
    doc, admin = staff["tokens"]["doc_a"]["headers"], staff["tokens"]["admin_a"]["headers"]
    patients = [_patient(n) for n in range(4)]
    for payload in patients:
        assert api.post("/api/v1/patients/sync", headers=doc, json=payload).status_code == 201
    document = {"documentType": "RC", "documentNumber": "S-UNICO"}

    responses = _at_once([(URL, admin, _correction(p, identification=document)) for p in patients])

    assert sorted(r.status_code for r in responses) == [200, 409, 409, 409]
    assert {r.json()["code"] for r in responses if r.status_code == 409} == {"duplicate_identity"}
    owners = db.execute(
        text("SELECT count(*) FROM patients WHERE document_number = 'S-UNICO'")).scalar_one()
    assert owners == 1
