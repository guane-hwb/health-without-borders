"""
Tests against a real FHIR R4 server (HAPI FHIR), the open alternative to the
Google Cloud Healthcare API.

They run only when HWB_TEST_FHIR_SERVER_URL names the server's FHIR base, e.g.
http://localhost:8080/fhir; otherwise every test here is skipped. CI runs them
in the "fhir-server" job against the hapiproject/hapi image. Data is synthetic.
"""
import os

import pytest

FHIR_SERVER_URL = os.environ.get("HWB_TEST_FHIR_SERVER_URL", "").rstrip("/")


def pytest_collection_modifyitems(config, items):
    skip = pytest.mark.skip(reason="needs HWB_TEST_FHIR_SERVER_URL (a FHIR R4 server)")
    for item in items:
        if "tests/fhir_server/" in str(item.fspath).replace(os.sep, "/"):
            item.add_marker(pytest.mark.fhir_server)
            if not FHIR_SERVER_URL:
                item.add_marker(skip)
