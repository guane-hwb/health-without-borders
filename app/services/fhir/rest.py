"""
Generic FHIR R4 REST implementation of FHIRStoreBackend.

Sends each Bundle to any FHIR R4 server that implements the standard REST API
(``POST [base]/Bundle`` with conditional create), such as HAPI FHIR. This is
the open alternative to the Google Cloud Healthcare API backend: it uses no
vendor SDK, only ``requests``.
"""

import logging
from typing import Optional
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from app.core.config import settings
from app.core.phi_sanitizer import sanitize_error_body
from app.services.fhir.base import FHIRBundleSendResult, FHIRStoreBackend

logger = logging.getLogger(__name__)


class FHIRRestBackend(FHIRStoreBackend):
    """
    Sends FHIR Bundles to a FHIR R4 server over its REST API.

    ``base_url`` is the server's FHIR base (e.g. ``http://hapi:8080/fhir``).
    ``bearer_token``, when set, goes in the Authorization header; servers
    behind other authentication schemes can sit behind a reverse proxy.
    """

    def __init__(self, base_url: Optional[str], bearer_token: Optional[str] = None) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self.bearer_token = bearer_token or None
        self._session = self._build_session()
        if self.base_url and urlparse(self.base_url).scheme != "https":
            logger.warning(
                "FHIR server URL is not HTTPS: patient records travel unencrypted. "
                "Use it only on a private network."
            )

    @staticmethod
    def _build_session() -> requests.Session:
        """
        One pooled session with bounded retries, as in the GCP backend.

        Only responses that mean "not processed, try later" (429, 503) and
        connection failures are retried, twice, honouring Retry-After: a POST
        that may have been stored is never repeated blindly.
        """
        retry = Retry(
            total=2,
            connect=2,
            read=0,
            status=2,
            status_forcelist=(429, 503),
            allowed_methods=frozenset({"POST"}),
            backoff_factor=0.5,
            respect_retry_after_header=True,
            raise_on_status=False,
        )
        session = requests.Session()
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        return session

    @staticmethod
    def _if_none_exist(bundle: dict) -> Optional[str]:
        """
        Conditional create on the bundle's identifier.

        Bundle ids are derived from the encounter (RDA-Consulta) or from the
        patient and its background (RDA-Paciente), so a bundle that was stored
        but whose response never arrived is recognised when it is sent again.

        By value alone, whatever the system: the value is a UUID, and bundles
        stored before 2026-12 carry another identifier system.
        """
        value = (bundle.get("identifier") or {}).get("value")
        return f"identifier={value}" if value else None

    def send_bundle(self, bundle: dict) -> FHIRBundleSendResult:
        if not self.base_url:
            logger.warning("FHIR server URL is not configured. Skipping upload.")
            return {"status": "skipped", "reason": "Missing FHIR_SERVER_URL"}

        try:
            url = f"{self.base_url}/Bundle"
            headers = {"Content-Type": "application/fhir+json; charset=utf-8"}
            if self.bearer_token:
                headers["Authorization"] = f"Bearer {self.bearer_token}"
            condition = self._if_none_exist(bundle)
            if condition:
                headers["If-None-Exist"] = condition

            response = self._session.post(
                url,
                headers=headers,
                json=bundle,
                timeout=(
                    settings.FHIR_CONNECT_TIMEOUT_SECONDS,
                    settings.FHIR_READ_TIMEOUT_SECONDS,
                ),
            )
            if response.status_code == 412 and condition:
                # More than one bundle already has this identifier. It is
                # stored; sending it again would not change that.
                logger.warning("FHIR Bundle already stored more than once; not created again.")
                return {"status": "success", "response": {}}
            response.raise_for_status()

            if response.status_code == 200 and condition:
                logger.info("FHIR Bundle already stored; not created again.")
            else:
                logger.info("FHIR Bundle successfully stored by the FHIR server.")
            # A conditional create that matched may answer without a body.
            try:
                body = response.json() if response.content else {}
            except ValueError:
                body = {}
            return {"status": "success", "response": body}

        except requests.exceptions.RequestException as e:
            error_msg = f"FHIR server error: {type(e).__name__}"
            if e.response is not None:
                error_msg += f" status={e.response.status_code}"
                error_msg += f" | Body: {sanitize_error_body(e.response.text)}"
            logger.error(error_msg)
            return {"status": "error", "error": error_msg}

        except Exception as e:
            logger.critical("Unexpected error in FHIR REST backend: %s", type(e).__name__)
            return {"status": "error", "error": f"Unexpected: {type(e).__name__}"}
