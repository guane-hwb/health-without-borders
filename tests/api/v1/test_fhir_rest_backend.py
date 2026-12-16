"""
Generic FHIR R4 REST backend (FHIR_BACKEND=fhir_rest), the open alternative
to the Google Cloud Healthcare API. The same behaviour is exercised against a
real HAPI FHIR server in tests/fhir_server.
"""
from unittest.mock import MagicMock, patch

import pytest
import requests

from app.core.config import settings
from app.services.fhir.factory import get_fhir_backend
from app.services.fhir.rest import FHIRRestBackend

BASE = "https://fhir.example.org/fhir"
BUNDLE = {
    "resourceType": "Bundle",
    "identifier": {"system": "https://x/bundle-identifier", "value": "b-1"},
}


def _response(status, content=b'{"resourceType": "Bundle"}'):
    response = MagicMock(status_code=status, content=content)
    response.json.return_value = {"resourceType": "Bundle"}
    if status >= 400:
        response.raise_for_status.side_effect = requests.exceptions.HTTPError(response=response)
    return response


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def test_factory_builds_the_rest_backend_from_settings(monkeypatch):
    monkeypatch.setattr(settings, "FHIR_BACKEND", "FHIR_REST")
    monkeypatch.setattr(settings, "FHIR_SERVER_URL", "https://hapi.example.org/fhir/")
    monkeypatch.setattr(settings, "FHIR_SERVER_TOKEN", "secret-token")

    backend = get_fhir_backend()

    assert isinstance(backend, FHIRRestBackend)
    assert backend.base_url == "https://hapi.example.org/fhir"
    assert backend.bearer_token == "secret-token"


def test_without_a_url_bundles_are_skipped():
    with patch("app.services.fhir.rest.requests.Session.post") as post:
        result = FHIRRestBackend(base_url=None).send_bundle(BUNDLE)

    assert result == {"status": "skipped", "reason": "Missing FHIR_SERVER_URL"}
    post.assert_not_called()


def test_a_plain_http_url_is_warned_about(app_log):
    FHIRRestBackend(base_url="http://hapi:8080/fhir")
    assert "not HTTPS" in app_log.text


def test_an_https_url_is_not_warned_about(app_log):
    FHIRRestBackend(base_url=BASE)
    assert "not HTTPS" not in app_log.text


def test_only_not_processed_responses_are_retried_on_both_schemes():
    session = FHIRRestBackend(base_url=BASE)._session
    for url in ("https://x", "http://x"):
        retry = session.get_adapter(url).max_retries
        assert retry.status_forcelist == (429, 503)
        assert retry.read == 0
        assert "POST" in retry.allowed_methods


# ---------------------------------------------------------------------------
# Request
# ---------------------------------------------------------------------------


@patch("app.services.fhir.rest.requests.Session.post")
def test_a_bundle_is_posted_with_a_conditional_create(post):
    post.return_value = _response(201)

    result = FHIRRestBackend(base_url=BASE).send_bundle(BUNDLE)

    assert result == {"status": "success", "response": {"resourceType": "Bundle"}}
    assert post.call_args.args[0] == f"{BASE}/Bundle"
    headers = post.call_args.kwargs["headers"]
    assert headers["If-None-Exist"] == "identifier=https://x/bundle-identifier|b-1"
    assert headers["Content-Type"].startswith("application/fhir+json")
    assert "Authorization" not in headers
    assert post.call_args.kwargs["timeout"] == (
        settings.FHIR_CONNECT_TIMEOUT_SECONDS,
        settings.FHIR_READ_TIMEOUT_SECONDS,
    )


@patch("app.services.fhir.rest.requests.Session.post")
def test_a_token_goes_in_the_authorization_header(post):
    post.return_value = _response(201)

    FHIRRestBackend(base_url=BASE, bearer_token="secret-token").send_bundle(BUNDLE)

    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer secret-token"


@patch("app.services.fhir.rest.requests.Session.post")
def test_a_bundle_without_identifier_is_sent_without_condition(post):
    post.return_value = _response(201)
    backend = FHIRRestBackend(base_url=BASE)

    backend.send_bundle({"resourceType": "Bundle"})
    assert "If-None-Exist" not in post.call_args.kwargs["headers"]
    backend.send_bundle({"resourceType": "Bundle", "identifier": {"value": "b-2"}})
    assert post.call_args.kwargs["headers"]["If-None-Exist"] == "identifier=b-2"


# ---------------------------------------------------------------------------
# Responses
# ---------------------------------------------------------------------------


@patch("app.services.fhir.rest.requests.Session.post")
def test_a_bundle_already_stored_is_not_created_again(post, app_log):
    post.return_value = _response(200)

    assert FHIRRestBackend(base_url=BASE).send_bundle(BUNDLE)["status"] == "success"
    assert "already stored; not created again" in app_log.text


@patch("app.services.fhir.rest.requests.Session.post")
def test_a_200_without_condition_is_a_plain_success(post, app_log):
    post.return_value = _response(200)

    FHIRRestBackend(base_url=BASE).send_bundle({"resourceType": "Bundle"})

    assert "successfully stored" in app_log.text


@patch("app.services.fhir.rest.requests.Session.post")
def test_a_bundle_already_stored_twice_counts_as_delivered(post, app_log):
    post.return_value = _response(412)

    assert FHIRRestBackend(base_url=BASE).send_bundle(BUNDLE) == {
        "status": "success",
        "response": {},
    }
    assert "more than once" in app_log.text


@patch("app.services.fhir.rest.requests.Session.post")
def test_a_412_without_condition_is_an_error(post):
    post.return_value = _response(412, content=b"")
    post.return_value.text = ""

    result = FHIRRestBackend(base_url=BASE).send_bundle({"resourceType": "Bundle"})

    assert result["status"] == "error"
    assert "status=412" in result["error"]


@patch("app.services.fhir.rest.requests.Session.post")
def test_a_response_without_a_readable_body_is_still_a_success(post):
    backend = FHIRRestBackend(base_url=BASE)

    post.return_value = _response(200, content=b"")
    assert backend.send_bundle(BUNDLE) == {"status": "success", "response": {}}

    unreadable = _response(201)
    unreadable.json.side_effect = ValueError("not json")
    post.return_value = unreadable
    assert backend.send_bundle(BUNDLE) == {"status": "success", "response": {}}


# ---------------------------------------------------------------------------
# Errors never carry patient data
# ---------------------------------------------------------------------------


@patch("app.services.fhir.rest.requests.Session.post")
def test_an_error_body_is_sanitized(post):
    response = _response(400)
    response.text = '{"family": "Pérez Rodríguez", "given": ["Juan Carlos"]}'
    post.return_value = response

    result = FHIRRestBackend(base_url=BASE).send_bundle(BUNDLE)

    assert result["status"] == "error"
    assert "status=400" in result["error"]
    assert "REDACTED" in result["error"]
    assert "Pérez" not in result["error"]
    assert "Juan Carlos" not in result["error"]


@patch("app.services.fhir.rest.requests.Session.post")
def test_a_connection_error_has_no_status(post):
    post.side_effect = requests.exceptions.ConnectionError("host unreachable")

    assert FHIRRestBackend(base_url=BASE).send_bundle(BUNDLE) == {
        "status": "error",
        "error": "FHIR server error: ConnectionError",
    }


@pytest.mark.parametrize("token", [None, "secret-token"])
@patch("app.services.fhir.rest.requests.Session.post")
def test_an_unexpected_error_reports_only_its_class(post, token, app_log):
    post.side_effect = RuntimeError("secret internal detail")

    result = FHIRRestBackend(base_url=BASE, bearer_token=token).send_bundle(BUNDLE)

    assert result == {"status": "error", "error": "Unexpected: RuntimeError"}
    assert "secret internal detail" not in app_log.text
