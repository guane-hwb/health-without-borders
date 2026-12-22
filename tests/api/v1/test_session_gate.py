"""
No body is read without a session (audit be-22dic26-cuerpo-grande-sin-sesion-agota-memoria).
"""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.core import security
from app.main import app

SYNC = "/api/v1/patients/sync"


def _token(token_type="access", minutes=5):
    return security._create_token("user-1", timedelta(minutes=minutes), token_type)


async def _call(path, authorization=None, headers=((b"content-length", b"9900000"),), method="POST"):
    """Send a request whose body cannot be read; return the messages sent back."""
    sent = []

    async def receive():
        raise AssertionError("the body was read")

    async def send(message):
        sent.append(message)

    headers = [*headers, (b"content-type", b"application/json")]
    if authorization is not None:
        headers.append((b"authorization", authorization.encode()))
    await app(
        {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
            "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
            "root_path": "", "headers": headers, "client": ("127.0.0.1", 1), "server": ("test", 80),
        },
        receive, send,
    )
    return sent


@pytest.mark.anyio
@pytest.mark.parametrize("authorization", [
    None, "Basic abc", "Bearer ", "Bearer invented",
    pytest.param(lambda: f"Bearer {_token(minutes=-1)}", id="expired"),
    pytest.param(lambda: f"Bearer {_token('refresh')}", id="refresh"),
])
async def test_a_body_without_a_session_is_not_read(authorization):
    if callable(authorization):
        authorization = authorization()

    sent = await _call(SYNC, authorization)

    assert sent[0]["status"] == 401
    headers = dict(sent[0]["headers"])
    assert headers[b"www-authenticate"] == b"Bearer"
    assert headers[b"cache-control"] == b"no-store"


@pytest.mark.anyio
async def test_a_body_of_unknown_length_is_not_read_either():
    sent = await _call(SYNC, headers=((b"transfer-encoding", b"chunked"),))

    assert sent[0]["status"] == 401


@pytest.mark.parametrize("authorization", [None, "Bearer invented"])
def test_the_answer_is_the_same_as_without_a_body(client: TestClient, authorization):
    headers = {"Authorization": authorization} if authorization else {}

    with_body = client.post("/api/v1/users/", headers=headers, json={"email": "x"})
    without_body = client.get("/api/v1/users/", headers=headers)

    assert with_body.status_code == without_body.status_code == 401
    assert with_body.json() == without_body.json()
    assert with_body.headers["www-authenticate"] == without_body.headers["www-authenticate"]


def test_a_valid_token_reaches_the_route(client: TestClient):
    """The user does not exist: the route, not the gate, refuses it."""
    response = client.post(SYNC, headers={"Authorization": f"Bearer {_token()}"}, content=b"{}")

    assert response.status_code == 401
    assert response.json()["detail"] == "Could not validate credentials"


def test_public_routes_need_no_token(client: TestClient):
    login = client.post("/api/v1/login/access-token", data={"username": "x@y.org", "password": "z"})
    refresh = client.post("/api/v1/login/refresh", json={"refresh_token": "invented"})
    logout = client.post("/api/v1/logout", json={})
    elsewhere = client.post("/not-the-api", json={})

    assert login.json()["detail"] == "Incorrect email or password"
    assert refresh.json()["detail"] != "Not authenticated"
    assert logout.json()["detail"] == "Missing Bearer token"
    assert elsewhere.status_code == 404
