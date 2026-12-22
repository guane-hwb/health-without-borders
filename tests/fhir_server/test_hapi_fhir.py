"""
A /sync delivers its RDA bundles to HAPI FHIR with FHIR_BACKEND=fhir_rest,
with no other change to the application. Synthetic data only.
"""
import uuid
from copy import deepcopy

import requests

from app.services.fhir.rest import FHIRRestBackend
from tests.api.v1.test_patients import (
    MOCK_PATIENT_WITH_VISIT,
    _clear_overrides,
    _override_doctor,
)
from tests.fhir_server.conftest import FHIR_SERVER_URL


def _stored(bundle: dict) -> dict:
    """Search the server for bundles with this bundle's identifier."""
    identifier = bundle["identifier"]
    response = requests.get(
        f"{FHIR_SERVER_URL}/Bundle",
        params={"identifier": f"{identifier['system']}|{identifier['value']}"},
        headers={"Accept": "application/fhir+json"},
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def _unique_payload() -> dict:
    """The test patient with a fresh document and encounter, so each run creates."""
    run = uuid.uuid4().hex[:12]
    payload = deepcopy(MOCK_PATIENT_WITH_VISIT)
    payload["patientId"] = f"SINT-{run}"
    payload["device_uid"] = f"04:SINT:{run}"
    payload["patientInfo"]["identification"]["documentNumber"] = f"SINT-{run}"
    payload["medicalHistory"][0]["encounterIdentifier"] = f"enc-sint-{run}"
    return payload


def test_a_sync_stores_its_rda_bundles_once(client, monkeypatch):
    backend = FHIRRestBackend(base_url=FHIR_SERVER_URL)
    sent: list[dict] = []
    deliver = backend.send_bundle

    def recording(bundle: dict):
        sent.append(bundle)
        return deliver(bundle)

    monkeypatch.setattr(backend, "send_bundle", recording)
    monkeypatch.setattr("app.api.v1.endpoints.patients.fhir_backend", backend)

    _override_doctor()
    try:
        response = client.post("/api/v1/patients/sync", json=_unique_payload())
    finally:
        _clear_overrides()

    assert response.status_code == 201
    assert response.json()["fhir_status"] == "success"
    # RDA-Paciente and the RDA-Consulta of the visit.
    assert len(sent) == 2
    for bundle in sent:
        found = _stored(bundle)
        assert found["total"] == 1
        stored = found["entry"][0]["resource"]
        assert stored["type"] == bundle["type"] == "document"
        assert len(stored["entry"]) == len(bundle["entry"])

    # A bundle sent again (e.g. its response was lost) is recognised, not duplicated.
    for bundle in sent:
        assert deliver(bundle)["status"] == "success"
        assert _stored(bundle)["total"] == 1


def test_a_bundle_stored_with_the_old_identifier_system_is_not_duplicated():
    """Until 2026-12 the identifier had another system; the value is the same UUID."""
    backend = FHIRRestBackend(base_url=FHIR_SERVER_URL)
    value = str(uuid.uuid4())

    def bundle(system: str) -> dict:
        return {
            "resourceType": "Bundle", "type": "collection",
            "identifier": {"system": f"https://fhir.minsalud.gov.co/rda/{system}", "value": value},
        }

    old, new = bundle("bundle-identifier"), bundle("NamingSystem/identifier-RDA")
    assert backend.send_bundle(old)["status"] == "success"
    assert backend.send_bundle(new)["status"] == "success"

    assert _stored(old)["total"] == 1
    assert _stored(new)["total"] == 0


def test_the_latest_document_does_not_keep_an_allergy_added_by_mistake(client, monkeypatch):
    """be-22dic26-rda-no-refleja-una-alergia-revertida, on a real conditional create."""
    backend = FHIRRestBackend(base_url=FHIR_SERVER_URL)
    sent: list[dict] = []
    deliver = backend.send_bundle

    def recording(bundle: dict):
        sent.append(bundle)
        return deliver(bundle)

    monkeypatch.setattr(backend, "send_bundle", recording)
    monkeypatch.setattr("app.api.v1.endpoints.patients.fhir_backend", backend)
    payload = {**_unique_payload(), "medicalHistory": []}

    _override_doctor()
    try:
        for version, allergies in enumerate(([], [{"category": "01", "allergen": "Penicilina"}], [])):
            response = client.post("/api/v1/patients/sync", json={
                **payload, "allergies": allergies, "baseVersion": version or None,
            })
            assert response.json()["fhir_status"] == "success"
    finally:
        _clear_overrides()

    assert len({bundle["identifier"]["value"] for bundle in sent}) == 3
    latest = _stored(sent[-1])
    assert latest["total"] == 1
    kinds = [e["resource"]["resourceType"] for e in latest["entry"][0]["resource"]["entry"]]
    assert "AllergyIntolerance" not in kinds
