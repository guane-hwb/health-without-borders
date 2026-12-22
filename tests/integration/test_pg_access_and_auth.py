"""
Accounts, sessions and the access ledgers against PostgreSQL, with real
tokens end to end.

Audit PoCs: poc03 (deactivated organization), poc18 (sessions), poc10 (emergency
uploader); findings be-v2-lecturas-de-historias-sin-registro-de-acceso,
be-v2-email-sensible-a-mayusculas; (2026-10-02) poc05 and poc14 (simultaneous
refreshes and logouts).
"""
import threading
from copy import deepcopy
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.api.v1.test_patients import MOCK_PATIENT_PAYLOAD
from tests.integration.conftest import PASSWORD, login, make_user

INFO = MOCK_PATIENT_PAYLOAD["patientInfo"]
SEARCH = {
    "document_number": INFO["identification"]["documentNumber"], "birth_date": INFO["dob"],
    "first_name": INFO["firstName"], "last_name": INFO["firstLastName"],
}
GUARDIAN_UID = MOCK_PATIENT_PAYLOAD["guardianInfo"]["device_uid"]


def _register(api, staff):
    doc = staff["tokens"]["doc_a"]
    response = api.post("/api/v1/patients/sync", headers=doc["headers"], json=deepcopy(MOCK_PATIENT_PAYLOAD))
    assert response.status_code == 201


def _sign_in(api, email, password):
    return api.post(
        "/api/v1/login/access-token", data={"username": email, "password": password}
    ).status_code


def _me(api, tokens):
    return api.get("/api/v1/users/me", headers=tokens["headers"])


def _refresh(api, tokens):
    return api.post("/api/v1/login/refresh", json={"refresh_token": tokens["refresh_token"]})


def test_deactivated_organization_is_locked_out(api, staff):
    """poc03: its users kept logging in, refreshing and reading records."""
    sa, doc_b = staff["tokens"]["sa"], staff["tokens"]["doc_b"]
    _register(api, staff)
    url = f"/api/v1/organizations/{staff['ids']['org_b']}"
    assert api.patch(url, headers=sa["headers"], json={"is_active": False}).status_code == 200

    login_attempt = api.post("/api/v1/login/access-token",
                             data={"username": "doc@b.org", "password": PASSWORD})
    assert login_attempt.status_code == 401
    assert login_attempt.json()["code"] == "organization_inactive"
    assert api.post("/api/v1/patients/search", headers=doc_b["headers"], json=SEARCH).status_code == 403

    assert api.patch(url, headers=sa["headers"], json={"is_active": True}).status_code == 200
    assert _refresh(api, doc_b).status_code == 401  # old sessions stay revoked
    assert _me(api, login(api, "doc@b.org")).status_code == 200


def test_session_revocation_end_to_end(api, staff):
    """poc18: reactivation revived a stolen refresh token; reuse went unnoticed."""
    admin, doc = staff["tokens"]["admin_a"], staff["tokens"]["doc_a"]
    user_url = f"/api/v1/users/{staff['ids']['doc_a']}"

    assert api.patch(user_url, headers=admin["headers"], json={"is_active": False}).status_code == 200
    assert api.patch(user_url, headers=admin["headers"], json={"is_active": True}).status_code == 200
    assert _refresh(api, doc).status_code == 401

    fresh = login(api, "DOC@A.ORG")  # e-mail case does not matter
    rotated = _refresh(api, fresh)
    assert rotated.status_code == 200
    latest = _refresh(api, rotated.json())  # the replacement is used
    assert latest.status_code == 200
    assert _refresh(api, fresh).status_code == 401  # reuse: the family dies
    assert _refresh(api, latest.json()).status_code == 401

    again = login(api, "doc@a.org")
    assert api.post(f"{user_url}/revoke-sessions", headers=admin["headers"]).status_code == 204
    assert _me(api, again).status_code == 401


def test_every_read_is_in_the_access_log(api, staff, db):
    _register(api, staff)
    doc_b = staff["tokens"]["doc_b"]

    scan = api.post("/api/v1/patients/scan", headers=doc_b["headers"],
                    json={"device_uid": MOCK_PATIENT_PAYLOAD["device_uid"], "guardian_device_uid": GUARDIAN_UID})
    search = api.post("/api/v1/patients/search", headers=doc_b["headers"],
                      json={**SEARCH, "access_reason": "Urgencias"})
    assert scan.status_code == 200 and search.status_code == 200

    rows = db.execute(text(
        "SELECT channel, actor_id, guardian_factor, reason FROM patient_access_log ORDER BY accessed_at"
    )).all()
    assert [tuple(r) for r in rows] == [
        ("sync", staff["ids"]["doc_a"], False, None),
        ("scan", staff["ids"]["doc_b"], True, None),
        ("search", staff["ids"]["doc_b"], False, "Urgencias"),
    ]

    as_admin_a = api.post("/api/v1/patients/access-log", headers=staff["tokens"]["admin_a"]["headers"],
                          json={"device_uid": MOCK_PATIENT_PAYLOAD["device_uid"]})
    as_superadmin = api.post("/api/v1/patients/access-log", headers=staff["tokens"]["sa"]["headers"],
                             json={"device_uid": MOCK_PATIENT_PAYLOAD["device_uid"]})
    assert [e["channel"] for e in as_admin_a.json()["entries"]] == ["sync"]
    assert [e["channel"] for e in as_superadmin.json()["entries"]] == ["search", "scan", "sync"]


def test_emergency_entries_keep_the_authenticated_uploader(api, staff, db):
    """poc10: the actor was whatever the device declared."""
    doc = staff["tokens"]["doc_a"]
    response = api.post("/api/v1/patients/emergency-access", headers=doc["headers"], json={"entries": [{
        "client_event_id": "evt-1", "patient_uid": "04:AA", "patient_name": "Nino",
        "user_id": staff["ids"]["doc_b"], "reason": "guardian_absent_offline",
        "occurred_at": "2026-09-25T10:00:00",
    }]})

    assert response.status_code == 200
    row = db.execute(text("SELECT uploaded_by, user_id, patient_name FROM emergency_access_log")).one()
    assert tuple(row) == (staff["ids"]["doc_a"], staff["ids"]["doc_b"], None)


def _at_once(count, request):
    """Run ``request(client)`` from ``count`` threads released together."""
    from app.main import app

    barrier = threading.Barrier(count)
    results = []

    def worker():
        client = TestClient(app)
        barrier.wait()
        results.append(request(client))

    threads = [threading.Thread(target=worker) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def test_simultaneous_logouts_all_succeed(api, staff):
    """poc14: the check-then-insert gave the second logout a 500."""
    tokens = login(api, "doc@a.org")

    codes = _at_once(5, lambda client: client.post(
        "/api/v1/logout", headers=tokens["headers"],
        json={"refresh_token": tokens["refresh_token"]},
    ).status_code)

    assert codes == [204] * 5
    assert _me(api, tokens).status_code == 401


def test_simultaneous_refreshes_keep_the_sessions(api, staff):
    """poc05: two refreshes with one token ended every session of the user."""
    tokens = login(api, "doc@a.org")
    other_device = login(api, "doc@a.org")

    responses = _at_once(2, lambda client: client.post(
        "/api/v1/login/refresh", json={"refresh_token": tokens["refresh_token"]},
    ))

    assert sorted(r.status_code for r in responses) == [200, 200]
    assert _me(api, other_device).status_code == 200


def test_simultaneous_failed_logins_are_all_counted(api, staff, db):
    """The per-account count is one atomic upsert: no failure is lost to a race."""
    from app.core.rate_limit import limiter
    from app.services.login_throttle import account_key

    limiter.reset()  # the staff fixture already used part of the per-address limit
    codes = _at_once(5, lambda client: client.post(
        "/api/v1/login/access-token",
        data={"username": "doc@a.org", "password": "no es esta"},
    ).status_code)

    assert codes == [401] * 5
    failures = db.execute(
        text("SELECT failures FROM login_failures WHERE key = :key"), {"key": account_key("doc@a.org")}
    ).scalar_one()
    assert failures == 5
    paused = api.post("/api/v1/login/access-token", data={"username": "doc@a.org", "password": PASSWORD})
    assert paused.status_code == 429
    assert paused.json()["code"] == "login_paused"


def test_a_burst_of_guesses_gets_no_more_evaluations_than_the_limit(api, staff, monkeypatch):
    """
    F1 (security review 2026-10-15): the pause was checked before bcrypt and
    the failure recorded after it, so every guess in a simultaneous burst was
    evaluated. From many addresses the per-address limit does not help either.
    """
    from app.core import security
    from app.core.config import settings

    evaluated = []
    lock = threading.Lock()
    real_verify = security.verify_password

    def counting_verify(plain, hashed):
        with lock:
            evaluated.append(plain)
        return real_verify(plain, hashed)

    monkeypatch.setattr(security, "verify_password", counting_verify)
    addresses = iter(f"198.51.100.{i}" for i in range(1, 13))

    responses = _at_once(12, lambda client: client.post(
        "/api/v1/login/access-token",
        data={"username": "doc@a.org", "password": "no es esta"},
        headers={"X-Forwarded-For": next(addresses)},
    ))

    assert len(evaluated) == settings.LOGIN_FAILURES_BEFORE_DELAY
    assert sorted(r.status_code for r in responses) == (
        [401] * settings.LOGIN_FAILURES_BEFORE_DELAY
        + [429] * (12 - settings.LOGIN_FAILURES_BEFORE_DELAY)
    )
    assert {r.json()["code"] for r in responses if r.status_code == 429} == {"login_paused"}


def test_simultaneous_sign_ins_after_old_failures_neither_fail_nor_deadlock(api, db, staff):
    """be-22dic26-login-500-tras-fallo-antiguo: 8 accounts, each with a streak out of the window."""
    from app.core.config import settings
    from app.core.rate_limit import limiter
    from app.db.models import LoginFailure, UserRole
    from app.services.login_throttle import account_key

    emails = [f"persona{i}@a.org" for i in range(8)]
    for email in emails:
        make_user(db, staff["ids"]["org_a"], email, UserRole.nurse)
    old = datetime.now(timezone.utc) - timedelta(seconds=settings.LOGIN_FAILURE_WINDOW_SECONDS + 60)

    for _ in range(3):
        limiter.reset()  # the limit per address is not what is under test
        db.add_all([
            LoginFailure(key=account_key(email), failures=1, first_failure_at=old, last_failure_at=old)
            for email in emails
        ])
        db.commit()

        barrier = threading.Barrier(len(emails))
        answers = []

        def sign_in(email):
            barrier.wait()
            answers.append(_sign_in(api, email, PASSWORD))

        threads = [threading.Thread(target=sign_in, args=(email,)) for email in emails]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert answers == [200] * len(emails)
