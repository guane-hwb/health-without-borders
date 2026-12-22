"""
FHIR resource ids that are always valid, and bundles that reach the FHIR Store once.

Backend audit 2026-11-04:
- be-nov26-id-patient-fhir-invalido-bloquea-envio: ids were built from typed
  documents and codes ("1023 456 789"), and the FHIR Store rejected the whole
  bundle on every retry.
- be-nov26-reintento-duplica-rda-en-fhir: a retried or overlapping /sync sent
  the same RDA-Consulta again, with a new random identifier each time.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from app.db.models import Patient
from app.schemas.patient import PatientFullRecord
from app.services import fhir_service
from app.services.fhir import fhir_backend
from app.services.fhir.gcp import GCPHealthcareBackend
from app.services.fhir_service import (
    FHIR_ID_PATTERN,
    build_rda_consulta,
    build_rda_paciente,
    convert_to_fhir_rda,
    invalid_resource_ids,
    rda_consulta_bundle_id,
    rda_paciente_bundle_id,
)
from app.services.patient_service import (
    claim_fhir_delivery,
    compute_background_hash,
    record_fhir_delivery,
)
from tests.api.v1.test_fhir_delivery import CONSULTA, FakeStore, _kind, _payload, _sync
from tests.api.v1.test_fhir_service import _make_patient, _make_visit
from tests.api.v1.test_patients import VISIT_1

# ---------------------------------------------------------------------------
# Resource ids
# ---------------------------------------------------------------------------


def _hostile_patient() -> PatientFullRecord:
    """Documents and codes as people type them (G19, G21 of the audit)."""
    record = _make_patient(visit_override=_make_visit(with_payer=True)).model_dump(mode="json")
    record["patientInfo"]["identification"]["documentNumber"] = "VZ 987.6543"
    visit = record["medicalHistory"][0]
    visit["practitioner"]["documentNumber"] = "1023 456 789"
    visit["provider"]["repsCode"] = "5400 154001"
    visit["provider"]["locationSeatCode"] = "SINT/1122"
    visit["payer"]["code"] = "E" * 70
    return PatientFullRecord.model_validate(record)


def _resource_ids(bundle):
    return {e["resource"]["resourceType"]: e["resource"].get("id") for e in bundle["entry"]}


def test_resource_ids_are_valid_fhir_ids():
    patient = _hostile_patient()

    for bundle in (build_rda_paciente(patient), build_rda_consulta(patient, patient.medicalHistory[0])):
        ids = [e["resource"]["id"] for e in bundle["entry"] if "id" in e["resource"]]
        assert all(FHIR_ID_PATTERN.fullmatch(i) for i in ids), ids
        assert FHIR_ID_PATTERN.fullmatch(bundle["id"])
        assert invalid_resource_ids(bundle) == []


def test_the_typed_values_stay_in_the_identifiers():
    patient = _hostile_patient()
    bundle = build_rda_consulta(patient, patient.medicalHistory[0])
    resources = {e["resource"]["resourceType"] + str(i): e["resource"] for i, e in enumerate(bundle["entry"])}
    values = {
        ident.get("value")
        for r in resources.values()
        for ident in (r.get("identifier") or [])
    }

    assert {"VZ 987.6543", "1023 456 789", "5400 154001", "SINT/1122", "E" * 70} <= values


def test_the_same_person_or_place_gets_the_same_id_in_every_bundle():
    patient = _hostile_patient()
    paciente = _resource_ids(build_rda_paciente(patient))
    consulta = _resource_ids(build_rda_consulta(patient, patient.medicalHistory[0]))

    for kind in ("Patient", "Practitioner"):
        assert paciente[kind] == consulta[kind]


def test_references_point_at_the_new_ids():
    patient = _hostile_patient()
    bundle = build_rda_consulta(patient, patient.medicalHistory[0])
    urls = {e["fullUrl"] for e in bundle["entry"]}

    def references(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "reference":
                    yield value
                else:
                    yield from references(value)
        elif isinstance(node, list):
            for item in node:
                yield from references(item)

    refs = list(references(bundle))
    assert refs and all(ref in urls for ref in refs)


def test_an_invalid_id_is_reported_by_type_only(app_log):
    bad = {"entry": [{"resource": {"resourceType": "Practitioner", "id": "CC-1023 456 789"}},
                     {"resource": {"resourceType": "Patient", "id": "ok-1"}},
                     {"resource": {"resourceType": "Composition"}}]}

    assert invalid_resource_ids(bad) == ["Practitioner"]

    with patch.object(fhir_service, "build_rda_paciente", return_value=bad):
        convert_to_fhir_rda(_make_patient())

    assert "resource_types=['Practitioner']" in app_log.text
    assert "1023" not in app_log.text


# ---------------------------------------------------------------------------
# Bundle ids
# ---------------------------------------------------------------------------


def test_an_rda_consulta_has_the_same_id_every_time_it_is_built():
    patient = _make_patient(with_visit=True)
    visit = patient.medicalHistory[0]

    first, again = build_rda_consulta(patient, visit), build_rda_consulta(patient, visit)

    assert first["id"] == again["id"] == rda_consulta_bundle_id(visit.encounterIdentifier)
    assert first["identifier"]["value"] == first["id"]


def test_different_encounters_get_different_bundle_ids():
    assert rda_consulta_bundle_id("enc-a") != rda_consulta_bundle_id("enc-b")


def test_a_visit_without_identifier_still_gets_a_valid_bundle_id():
    patient = _make_patient(with_visit=True)
    visit = patient.medicalHistory[0].model_copy(update={"encounterIdentifier": None})

    assert FHIR_ID_PATTERN.fullmatch(build_rda_consulta(patient, visit)["id"])


def test_an_rda_paciente_id_follows_the_background():
    patient = _make_patient()

    same = build_rda_paciente(patient, "hash-1")["id"]
    assert same == build_rda_paciente(patient, "hash-1")["id"]
    assert same == rda_paciente_bundle_id(patient.patientId, "hash-1")
    assert same != build_rda_paciente(patient, "hash-2")["id"]


# ---------------------------------------------------------------------------
# Conditional create in the GCP backend
# ---------------------------------------------------------------------------


def _gcp():
    return GCPHealthcareBackend(project_id="p", dataset_id="d", fhir_store_id="s")


def _response(status, content=b'{"resourceType": "Bundle"}'):
    response = MagicMock(status_code=status, content=content)
    response.json.return_value = {"resourceType": "Bundle"}
    return response


BUNDLE = {"resourceType": "Bundle", "identifier": {"system": "https://x/bundle-identifier", "value": "b-1"}}


@patch("app.services.fhir.gcp.google.auth.default")
@patch("app.services.fhir.gcp.requests.Session.post")
@pytest.mark.parametrize("status", [200, 201])
def test_a_bundle_is_created_only_if_its_identifier_is_not_stored(mock_post, mock_auth, status):
    mock_auth.return_value = (MagicMock(token="t", valid=True), "p")
    mock_post.return_value = _response(status)

    result = _gcp().send_bundle(BUNDLE)

    assert result["status"] == "success"
    # By value alone: bundles stored before 2026-12 have another system.
    assert mock_post.call_args.kwargs["headers"]["If-None-Exist"] == "identifier=b-1"


@patch("app.services.fhir.gcp.google.auth.default")
@patch("app.services.fhir.gcp.requests.Session.post")
def test_a_bundle_already_stored_twice_counts_as_delivered(mock_post, mock_auth, app_log):
    mock_auth.return_value = (MagicMock(token="t", valid=True), "p")
    mock_post.return_value = _response(412)

    result = _gcp().send_bundle(BUNDLE)

    assert result == {"status": "success", "response": {}}
    assert "more than once" in app_log.text


@patch("app.services.fhir.gcp.google.auth.default")
@patch("app.services.fhir.gcp.requests.Session.post")
def test_a_match_without_body_is_still_a_success(mock_post, mock_auth):
    mock_auth.return_value = (MagicMock(token="t", valid=True), "p")
    mock_post.return_value = _response(200, content=b"")

    assert _gcp().send_bundle(BUNDLE) == {"status": "success", "response": {}}

    unreadable = _response(201)
    unreadable.json.side_effect = ValueError("not json")
    mock_post.return_value = unreadable
    assert _gcp().send_bundle(BUNDLE) == {"status": "success", "response": {}}


@patch("app.services.fhir.gcp.google.auth.default")
@patch("app.services.fhir.gcp.requests.Session.post")
def test_a_bundle_without_identifier_is_sent_without_condition(mock_post, mock_auth):
    mock_auth.return_value = (MagicMock(token="t", valid=True), "p")
    mock_post.return_value = _response(412)

    _gcp().send_bundle({"resourceType": "Bundle"})
    assert "If-None-Exist" not in mock_post.call_args.kwargs["headers"]
    _gcp().send_bundle({"resourceType": "Bundle", "identifier": {"value": "b-2"}})
    assert mock_post.call_args.kwargs["headers"]["If-None-Exist"] == "identifier=b-2"


# ---------------------------------------------------------------------------
# One /sync at a time sends a patient's bundles
# ---------------------------------------------------------------------------


@pytest.fixture
def store():
    fake = FakeStore()
    with patch.object(fhir_backend, "send_bundle", side_effect=fake.send_bundle):
        yield fake


def _stored_patient(client, db_session, store):
    response = _sync(client, _payload())
    assert response.status_code == 201, response.text
    return db_session.query(Patient).one()


def test_a_claim_is_taken_once_and_given_back(client, db_session, store):
    patient = _stored_patient(client, db_session, store)
    now = datetime.now(timezone.utc)

    state = claim_fhir_delivery(db_session, patient.id, now)
    assert state == (list(patient.synced_encounter_ids), patient.background_data_hash, True, 1)
    assert claim_fhir_delivery(db_session, patient.id, now + timedelta(seconds=5)) is None

    record_fhir_delivery(db_session, patient.id, [], None, release_claim=True)
    db_session.refresh(patient)
    assert patient.fhir_delivery_claimed_until is None
    assert claim_fhir_delivery(db_session, patient.id, now) is not None


def test_a_claim_left_by_a_dead_request_expires(client, db_session, store):
    patient = _stored_patient(client, db_session, store)
    now = datetime.now(timezone.utc)
    claim_fhir_delivery(db_session, patient.id, now)

    assert claim_fhir_delivery(db_session, patient.id, now + timedelta(seconds=361)) is not None


def test_a_sync_that_finds_another_one_sending_does_not_send(client, db_session, store):
    patient = _stored_patient(client, db_session, store)
    patient.fhir_delivery_claimed_until = datetime.now(timezone.utc) + timedelta(minutes=5)
    db_session.commit()
    sent_before = len(store.sent)

    response = _sync(client, _payload(medicalHistory=[VISIT_1]))

    assert response.status_code == 201
    assert response.json()["fhir_status"] == "in_progress"
    assert len(store.sent) == sent_before
    db_session.expire_all()
    assert VISIT_1["encounterIdentifier"] not in db_session.query(Patient).one().synced_encounter_ids


def test_the_next_sync_sends_once_the_claim_is_given_back(client, db_session, store):
    _stored_patient(client, db_session, store)

    response = _sync(client, _payload(medicalHistory=[VISIT_1]))

    assert response.json()["fhir_status"] == "success"
    assert [_kind(b) for b in store.bundles].count(CONSULTA) == 1
    db_session.expire_all()
    stored = db_session.query(Patient).one()
    assert stored.fhir_delivery_claimed_until is None
    assert VISIT_1["encounterIdentifier"] in stored.synced_encounter_ids


def test_bundles_are_decided_from_what_the_claim_reads(client, db_session, store):
    """Another request delivered the visit between this one's save and its claim."""
    patient = _stored_patient(client, db_session, store)
    delivered = (
        [VISIT_1["encounterIdentifier"]], patient.background_data_hash, True, 1,
    )

    with patch("app.api.v1.endpoints.patients.claim_fhir_delivery", return_value=delivered):
        response = _sync(client, _payload(medicalHistory=[VISIT_1]))

    assert response.json()["fhir_status"] == "success"
    assert CONSULTA not in [_kind(b) for b in store.bundles]


def test_recording_a_delivery_without_release_keeps_the_claim(client, db_session, store):
    """The claim is only given back when asked; recording keeps it taken."""
    patient = _stored_patient(client, db_session, store)
    now = datetime.now(timezone.utc)
    claim_fhir_delivery(db_session, patient.id, now)

    record_fhir_delivery(db_session, patient.id, ["enc-late"], None)

    db_session.refresh(patient)
    assert patient.fhir_delivery_claimed_until is not None
    assert "enc-late" in patient.synced_encounter_ids
    assert claim_fhir_delivery(db_session, patient.id, now + timedelta(seconds=5)) is None


def test_identity_check_tolerates_a_record_without_json(db_session):
    """A row whose full_record_json is NULL still has its first name to match."""
    from app.services.patient_service import _stored_given_names

    patient = Patient(first_name="Lucía", full_record_json=None)

    assert _stored_given_names(patient) == ("Lucía", None)


# ---------------------------------------------------------------------------
# The latest RDA-Paciente says what HWB holds
# (audit be-22dic26-rda-no-refleja-una-alergia-revertida)
# ---------------------------------------------------------------------------


class ConditionalStore:
    """Creates a bundle only if its identifier is not stored, as FHIR R4 does."""

    def __init__(self):
        self.documents: list[dict] = []
        self.answer_lost = False

    def send_bundle(self, bundle):
        value = bundle["identifier"]["value"]
        if value not in [d["identifier"]["value"] for d in self.documents]:
            self.documents.append(bundle)
        return {"status": "error"} if self.answer_lost else {"status": "success"}

    def latest_allergies(self) -> list[str]:
        return [
            e["resource"]["code"]["text"] for e in self.documents[-1]["entry"]
            if e["resource"]["resourceType"] == "AllergyIntolerance"
        ]


@pytest.fixture
def conditional_store():
    fake = ConditionalStore()
    with patch.object(fhir_backend, "send_bundle", side_effect=fake.send_bundle):
        yield fake


PENICILLIN = [{"category": "01", "allergen": "Penicilina"}]


def _set_allergies(client, db_session, allergies, status="success"):
    """Sync on top of the last version, so an empty list removes what was there."""
    version = getattr(db_session.query(Patient).one_or_none(), "record_version", None)
    response = _sync(client, _payload(allergies=allergies, baseVersion=version))
    assert (response.status_code, response.json()["fhir_status"]) == (201, status)
    db_session.expire_all()
    assert len(db_session.query(Patient).one().full_record_json["allergies"]) == len(allergies)


@pytest.mark.parametrize("first, second", [([], PENICILLIN), (PENICILLIN, [])])
def test_background_that_returns_to_an_earlier_state_is_a_new_document(
    client, db_session, conditional_store, first, second
):
    for allergies in (first, second, first):
        _set_allergies(client, db_session, allergies)

    assert len(conditional_store.documents) == 3
    assert conditional_store.latest_allergies() == [a["allergen"] for a in first]
    assert db_session.query(Patient).one().rda_paciente_seq == 3


def test_a_retry_after_a_lost_answer_is_the_same_document(client, db_session, conditional_store):
    _set_allergies(client, db_session, [])
    conditional_store.answer_lost = True
    _set_allergies(client, db_session, PENICILLIN, "error")
    conditional_store.answer_lost = False

    _set_allergies(client, db_session, PENICILLIN)
    _set_allergies(client, db_session, PENICILLIN)

    assert len(conditional_store.documents) == 2


def test_a_change_undone_after_a_lost_answer_still_reaches_the_store(
    client, db_session, conditional_store
):
    """The Store holds the allergy HWB believes was never delivered."""
    _set_allergies(client, db_session, [])
    conditional_store.answer_lost = True
    _set_allergies(client, db_session, PENICILLIN, "error")
    conditional_store.answer_lost = False

    _set_allergies(client, db_session, [])

    assert conditional_store.latest_allergies() == []


def test_a_first_rda_paciente_keeps_the_id_it_had():
    assert rda_paciente_bundle_id("p", "h", 0) == rda_paciente_bundle_id("p", "h")
    assert len({rda_paciente_bundle_id("p", "h", n) for n in range(4)}) == 4


def _rda_content(record) -> list:
    """What an RDA-Paciente says, without its dates and random references."""
    bundle = build_rda_paciente(PatientFullRecord.model_validate(record), "h")

    def clean(node):
        if isinstance(node, dict):
            return {k: clean(v) for k, v in node.items()
                    if k not in {"reference", "fullUrl", "date", "timestamp", "id", "lastUpdated"}}
        return [clean(n) for n in node] if isinstance(node, list) else node

    return clean(bundle["entry"])


@pytest.mark.parametrize("path, value, in_rda", [
    (("patientInfo", "weight"), 99.0, False),
    (("patientInfo", "height"), 150.0, False),
    (("patientInfo", "bloodType"), "AB-", False),
    (("patientInfo", "nationalityName"), "Otra", False),
    (("patientInfo", "address", "street"), "Calle 2", False),
    (("patientInfo", "address", "state"), "Otro", False),
    (("patientInfo", "address", "zipCode"), "000000", False),
    (("guardianInfo", "phone"), "+573009999999", False),
    (("allergies", 0, "reaction"), "Urticaria", False),
    (("allergies", 0, "notes"), "Leve", False),
    (("backgroundHistory", "personalHistory"), "Otra", False),
    (("backgroundHistory", "familyHistoryNotes"), "Otra", False),
    (("patientInfo", "firstName"), "Otra", True),
    (("patientInfo", "address", "cityCode"), "05001", True),
    (("patientInfo", "address", "zone"), "02", True),
    (("patientInfo", "disabilityCategory"), "02", True),
    (("allergies", 0, "allergen"), "Látex", True),
    (("backgroundHistory", "familyHistory", 0, "conditionDescription"), "Asma", True),
])
def test_the_hash_changes_only_with_what_the_document_says(path, value, in_rda):
    """be-22dic26-rda-duplicado-por-datos-que-no-lleva."""
    before = PatientFullRecord.model_validate(_payload(allergies=PENICILLIN)).model_dump(mode="json")
    after = deepcopy(before)
    target = after
    for key in path[:-1]:
        target = target[key]
    assert target[path[-1]] != value
    target[path[-1]] = value

    assert (_rda_content(before) != _rda_content(after)) is in_rda
    assert (compute_background_hash(before) != compute_background_hash(after)) is in_rda


def test_a_new_weight_sends_no_document(client, db_session, conditional_store):
    _set_allergies(client, db_session, [])
    info = {**_payload()["patientInfo"], "weight": 16.4}

    response = _sync(client, _payload(allergies=[], patientInfo=info, baseVersion=1))

    assert response.json()["fhir_status"] == "success"
    assert len(conditional_store.documents) == 1
