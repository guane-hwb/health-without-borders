"""
/sync against PostgreSQL: the behaviours SQLite cannot show (column lengths,
foreign keys, row locks, connections held while waiting on the LLM / FHIR).

Audit PoCs: poc01, poc05, poc08, poc15, poc20.
"""
import threading
import time
from copy import deepcopy

from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.api.v1.test_patients import MOCK_PATIENT_PAYLOAD, VISIT_1

UID = MOCK_PATIENT_PAYLOAD["device_uid"]
GUARDIAN_UID = MOCK_PATIENT_PAYLOAD["guardianInfo"]["device_uid"]


def _payload(**top):
    payload = deepcopy(MOCK_PATIENT_PAYLOAD)
    payload.update(deepcopy(top))
    return payload


def _sync(api, tokens, payload):
    return api.post("/api/v1/patients/sync", headers=tokens["headers"], json=payload)


def _scan(api, tokens, uid=UID):
    return api.post("/api/v1/patients/scan", headers=tokens["headers"],
                    json={"device_uid": uid, "guardian_device_uid": GUARDIAN_UID})


def test_other_nationality_fits_the_column(api, staff, db):
    """poc01: 'OTHER' did not fit VARCHAR(3) and the patient never synced."""
    doc = staff["tokens"]["doc_a"]
    payload = _payload()
    payload["patientInfo"]["nationalityCode"] = "OTHER"

    assert _sync(api, doc, payload).status_code == 201

    stored = db.execute(text("SELECT nationality_code FROM patients")).scalar_one()
    assert stored == "UNK"


def test_concurrent_syncs_keep_every_visit(api, staff):
    """poc15: without the row lock, concurrent syncs overwrote each other."""
    doc = staff["tokens"]["doc_a"]
    assert _sync(api, doc, _payload()).status_code == 201
    base = _scan(api, doc).json()
    barrier = threading.Barrier(10)
    codes = []

    def device(i):
        payload = deepcopy(base)
        visit = deepcopy(VISIT_1)
        visit["encounterIdentifier"] = f"CONC-{i}"
        visit["startDateTime"] = f"2026-09-21T{10 + i}:00:00"
        payload["medicalHistory"] = [visit]
        payload.pop("recordVersion", None)
        from app.main import app

        client = TestClient(app)
        barrier.wait()
        codes.append(client.post("/api/v1/patients/sync", headers=doc["headers"], json=payload).status_code)

    threads = [threading.Thread(target=device, args=(i,)) for i in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert set(codes) == {201}
    visits = _scan(api, doc).json()["medicalHistory"]
    assert sorted(v["encounterIdentifier"] for v in visits) == [f"CONC-{i}" for i in range(10)]


def test_stale_offline_copy_keeps_allergy_and_patient_device(api, staff):
    """poc05 on PostgreSQL, through the retired-UID signal."""
    doc = staff["tokens"]["doc_a"]
    old_copy = _payload(allergies=[])
    assert _sync(api, doc, old_copy).status_code == 201
    replaced = _payload(
        device_uid="UID-PULSERA-NUEVA", retiredDeviceReason="lost",
        allergies=[{"category": "01", "allergen": "Penicilina"}],
    )
    assert _sync(api, doc, replaced).status_code == 201

    old_copy["medicalHistory"] = [deepcopy(VISIT_1)]
    response = _sync(api, doc, old_copy)

    assert response.json()["conflicts"] == ["stale_payload_retired_device_uid"]
    record = _scan(api, doc, "UID-PULSERA-NUEVA").json()
    assert [a["allergen"] for a in record["allergies"]] == ["Penicilina"]
    assert len(record["medicalHistory"]) == 1
    assert _scan(api, doc).status_code == 410


def test_payload_without_base_version_keeps_newer_allergy(api, staff):
    """PoC-6 of the 2026-11-04 audit: device B's copy predates the allergy
    device A recorded, and carries no baseVersion."""
    doc = staff["tokens"]["doc_a"]
    version = _sync(api, doc, _payload()).json()["record_version"]
    device_b = _payload()  # an old build: no baseVersion
    device_a = _payload(baseVersion=version)
    device_a["allergies"].append({"category": "02", "allergen": "Mani"})
    assert _sync(api, doc, device_a).json()["conflicts"] == []

    device_b["medicalHistory"] = [deepcopy(VISIT_1)]
    response = _sync(api, doc, device_b)

    assert response.status_code == 201
    assert response.json()["conflicts"] == ["missing_base_version"]
    record = _scan(api, doc).json()
    assert "Mani" in [a["allergen"] for a in record["allergies"]]
    assert len(record["medicalHistory"]) == 1  # what B brings is still taken


def test_base_version_protects_a_stale_copy(api, staff):
    doc = staff["tokens"]["doc_a"]
    version = _sync(api, doc, _payload()).json()["record_version"]
    _sync(api, doc, _payload(allergies=[{"category": "01", "allergen": "Mani"}], baseVersion=version))

    response = _sync(api, doc, _payload(allergies=[], baseVersion=version))

    assert response.json()["conflicts"] == ["stale_payload_base_version"]
    assert [a["allergen"] for a in _scan(api, doc).json()["allergies"]] == ["Mani"]


def test_stale_copy_keeps_the_newer_arm_circumference(api, staff, db):
    """Audit 2026-11-30 PoC-1: an old copy took MUAC 11.0 back to 14.0."""
    doc = staff["tokens"]["doc_a"]
    measured = _payload()
    measured["patientInfo"].update(muac=14.0, weight=18.4)
    assert _sync(api, doc, measured).status_code == 201
    newer = deepcopy(measured)
    newer["patientInfo"].update(muac=11.0, weight=16.2)
    assert _sync(api, doc, {**newer, "baseVersion": 1}).status_code == 201

    response = _sync(api, doc, {**measured, "baseVersion": 1})

    assert response.status_code == 201
    assert response.json()["conflicts"] == ["patient_info_kept:weight", "patient_info_kept:muac"]
    info = _scan(api, doc).json()["patientInfo"]
    assert (info["muac"], info["weight"]) == (11.0, 16.2)
    versions = db.execute(text("SELECT patient_info_versions FROM patients")).scalar_one()
    assert versions == {"weight": 2, "muac": 2}


def test_deleting_a_user_with_audit_rows_is_a_409(api, staff):
    """poc08: the foreign keys from the access log made it a 500."""
    doc, admin = staff["tokens"]["doc_a"], staff["tokens"]["admin_a"]
    assert _sync(api, doc, _payload()).status_code == 201  # writes an access-log row

    response = api.delete(f"/api/v1/users/{staff['ids']['doc_a']}", headers=admin["headers"])

    assert response.status_code == 409
    assert "Deactivate the account instead" in response.json()["detail"]


def test_deleting_an_organization_whose_user_sent_telemetry_is_a_409(api, staff, monkeypatch):
    """poc08: NFC telemetry references the user; the cascade used to 500."""
    from app.core.config import settings

    # Sightings of versions that do not exist are dropped: give the ring version 0.
    monkeypatch.setattr(settings, "NFC_KEK", "")
    monkeypatch.setattr(settings, "NFC_MASTER_KEY", "11" * 32)
    telemetry = api.post(
        "/api/v1/patients/nfc-key-versions", headers=staff["tokens"]["doc_b"]["headers"],
        json={"entries": [{"device_uid": "04:AA", "key_version": 0,
                           "observed_at": "2026-09-25T10:00:00+00:00"}]},
    )
    assert telemetry.status_code == 202
    assert telemetry.json()["stored"] == 1

    response = api.delete(
        f"/api/v1/organizations/{staff['ids']['org_b']}", headers=staff["tokens"]["sa"]["headers"]
    )

    assert response.status_code == 409
    assert "Deactivate the organization instead" in response.json()["detail"]


def test_no_connection_is_held_while_waiting_on_the_llm_or_fhir(api, staff, db, monkeypatch):
    """poc20: every slow /sync held a pooled connection 'idle in transaction'."""
    from app.api.v1.endpoints import patients as endpoints
    from app.services.fhir import fhir_backend

    real_llm = endpoints.medical_llm_processor

    class SlowLLM:
        model_name = "slow-fake"

        def extract_diagnoses(self, **kwargs):
            time.sleep(2)
            return real_llm.extract_diagnoses(**kwargs)

        def code_family_history_item(self, text):
            return real_llm.code_family_history_item(text)

        def code_chronic_condition(self, text):
            return real_llm.code_chronic_condition(text)

    def slow_send(bundle):
        time.sleep(1)
        return {"status": "success"}

    monkeypatch.setattr(endpoints, "medical_llm_processor", SlowLLM())
    monkeypatch.setattr(fhir_backend, "send_bundle", slow_send)
    doc = staff["tokens"]["doc_a"]
    database = db.execute(text("SELECT current_database()")).scalar_one()
    db.commit()

    def device(i):
        payload = _payload(patientId=f"PID-{i}", device_uid=f"UID-{i}")
        payload["patientInfo"]["identification"]["documentNumber"] = f"DOC-{i}"
        visit = deepcopy(VISIT_1)
        visit["diagnosis"] = []
        payload["medicalHistory"] = [visit]
        from app.main import app

        TestClient(app).post("/api/v1/patients/sync", headers=doc["headers"], json=payload)

    threads = [threading.Thread(target=device, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    samples = []
    for _ in range(6):
        time.sleep(0.5)
        # A transaction is briefly idle between two of its statements; that is
        # normal and a sample can land on it (audit be-oct26-ci-integracion-
        # rota-por-fecha: intermittent). Holding one across the 2 s LLM call
        # is the defect, so count only connections idle for over 0.5 s.
        samples.append(db.execute(text(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = :db "
            "AND state = 'idle in transaction' AND pid <> pg_backend_pid() "
            "AND clock_timestamp() - state_change > interval '500 milliseconds'"
        ), {"db": database}).scalar_one())
        db.commit()
    for thread in threads:
        thread.join()

    assert samples == [0] * 6


def test_concurrent_retry_sends_each_encounter_once(api, staff, monkeypatch):
    """Audit 2026-11-04 PoC-4 (be-nov26-reintento-duplica-rda-en-fhir): a retry
    that arrived while the first /sync was still sending sent the same
    RDA-Consulta again."""
    from app.services.fhir import fhir_backend

    consulta = "51845-6"
    sent = []
    lock = threading.Lock()

    def slow_send(bundle):
        time.sleep(1.5)  # the FHIR Store is slow; the retry arrives meanwhile
        kind = bundle["entry"][0]["resource"]["type"]["coding"][0]["code"]
        if kind == consulta:
            with lock:
                sent.append(bundle["identifier"]["value"])
        return {"status": "success"}

    monkeypatch.setattr(fhir_backend, "send_bundle", slow_send)
    doc = staff["tokens"]["doc_a"]
    assert _sync(api, doc, _payload()).status_code == 201
    visit = deepcopy(VISIT_1)
    visit["diagnosis"] = []
    payload = _payload(medicalHistory=[visit])
    statuses = []

    def device(delay):
        from app.main import app

        time.sleep(delay)
        response = TestClient(app).post(
            "/api/v1/patients/sync", headers=doc["headers"], json=payload
        )
        statuses.append((response.status_code, response.json()["fhir_status"]))

    threads = [threading.Thread(target=device, args=(d,)) for d in (0, 0.4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(sent) == 1
    assert sorted(statuses) == [(201, "in_progress"), (201, "success")]

    # The app's next attempt finds the visit delivered and sends nothing.
    assert _sync(api, doc, payload).json()["fhir_status"] == "success"
    assert len(sent) == 1


def test_simultaneous_registrations_of_one_document_make_one_patient(api, staff, db, monkeypatch):
    """Audit 2026-11-04 be-nov26-guardia-de-identidad-duplicada-sin-restriccion:
    two devices registering the same child at the same time both passed the
    duplicate check and created two patients."""
    from app.services import patient_service

    real_lookup = patient_service.get_patient_by_document

    def slow_lookup(*args, **kwargs):
        # Widen the gap between the check and the insert, so both requests
        # are inside it at once every time instead of now and then.
        owner = real_lookup(*args, **kwargs)
        time.sleep(0.5)
        return owner

    monkeypatch.setattr(patient_service, "get_patient_by_document", slow_lookup)
    doc = staff["tokens"]["doc_a"]
    barrier = threading.Barrier(2)
    codes = []

    def device(i):
        payload = _payload(patientId=f"PID-SAME-DOC-{i}", device_uid=f"UID-SAME-DOC-{i}")
        payload["patientInfo"]["identification"]["documentNumber"] = "SINT-DOC-777"
        payload["guardianInfo"]["device_uid"] = f"GUARD-SAME-DOC-{i}"
        from app.main import app

        client = TestClient(app)
        barrier.wait()
        response = client.post("/api/v1/patients/sync", headers=doc["headers"], json=payload)
        codes.append((response.status_code, (response.json().get("error") or {}).get("code")
                      if isinstance(response.json(), dict) else None))

    threads = [threading.Thread(target=device, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(code for code, _ in codes) == [201, 409], codes
    count = db.execute(text(
        "SELECT count(*) FROM patients WHERE document_number = 'SINT-DOC-777'"
    )).scalar_one()
    assert count == 1


def test_integrity_errors_name_the_constraints_the_code_expects(api, staff, db):
    """be-oct26-integrityerror-mal-clasificado: the names checked on PostgreSQL are real."""
    import pytest
    from sqlalchemy.exc import IntegrityError

    from app.db.errors import violates

    doc = staff["tokens"]["doc_a"]
    assert _sync(api, doc, _payload()).status_code == 201
    org = staff["ids"]["org_a"]

    cases = [
        ("INSERT INTO patients (id, frontend_patient_id, organization_id, device_uid, full_record_json) "
         "VALUES ('p2', 'OTHER', :org, :uid, '{}')", "ix_patients_device_uid", "patients.device_uid"),
        ("INSERT INTO patients (id, frontend_patient_id, organization_id, device_uid, full_record_json) "
         "VALUES ('p3', :pid, :org, 'UID-NEW', '{}')", "uq_patient_frontend_id_org", "-"),
        ("INSERT INTO emergency_access_log (id, client_event_id, patient_uid, organization_id, reason, "
         "occurred_at) VALUES ('e1', 'evt', 'u', :org, 'r', 't'), ('e2', 'evt', 'u', :org, 'r', 't')",
         "ix_emergency_access_log_client_event_id", "-"),
    ]
    for statement, constraint, columns in cases:
        with pytest.raises(IntegrityError) as caught:
            db.execute(text(statement), {"org": org, "uid": UID, "pid": MOCK_PATIENT_PAYLOAD["patientId"]})
        db.rollback()
        assert violates(caught.value, constraint, columns)


def test_key_version_usage_is_aggregated_in_postgres(api, staff, monkeypatch):
    """
    be-30nov26-telemetria-nfc-sin-tope-de-volumen: the usage report groups in
    SQL. A chip that moved to version 1 counts there, even with an older
    client timestamp; version 0 keeps its veto while its sighting is recent.
    """
    from datetime import datetime, timedelta, timezone

    from app.core.config import settings

    monkeypatch.setattr(settings, "NFC_KEK", "")
    monkeypatch.setattr(settings, "NFC_MASTER_KEY", "11" * 32)
    monkeypatch.setenv("NFC_KEY_V1", "22" * 32)
    now = datetime.now(timezone.utc)

    def report(uid, version, days_ago):
        response = api.post(
            "/api/v1/patients/nfc-key-versions",
            headers=staff["tokens"]["doc_b"]["headers"],
            json={"entries": [{
                "device_uid": uid, "key_version": version,
                "observed_at": (now - timedelta(days=days_ago)).isoformat(),
            }]},
        )
        assert response.json()["stored"] == 1

    report("04:AA", 0, days_ago=1)
    report("04:AA", 1, days_ago=30)  # migrated; the phone's clock is behind
    report("04:BB", 0, days_ago=2)

    usage = api.get(
        "/api/v1/patients/nfc-key-versions/usage?window_days=10",
        headers=staff["tokens"]["sa"]["headers"],
    ).json()

    counts = {(c["key_version"], c["device_role"]): c["devices"] for c in usage["counts"]}
    assert counts == {(0, "patient"): 1, (1, "patient"): 1}
    # Version 1 was last seen 30 days ago by the device's clock: outside a
    # 10-day window. Version 0 was seen yesterday: vetoed.
    assert usage["retirable_versions"] == [1]
