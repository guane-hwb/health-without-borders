"""
Tests for the authentication endpoints.

Covers:
- POST /api/v1/login/access-token (login)
- POST /api/v1/login/refresh (H4: token rotation)
- POST /api/v1/logout (H4: token revocation)
- JWT protection on protected endpoints
"""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.models import Organization, RevokedToken, User, UserRole

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _create_org(db, name: str = "Test Clinic") -> Organization:
    org = Organization(id="org-login-test", name=name, is_active=True)
    db.add(org)
    db.commit()
    db.refresh(org)
    return org


def _create_user(db, org_id: str, email: str, password: str, is_active: bool = True) -> User:
    user = User(
        id="user-login-test",
        organization_id=org_id,
        full_name="Doctor Login Test",
        email=email,
        hashed_password=get_password_hash(password),
        role=UserRole.doctor,
        is_active=is_active,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _login(client, email="doctor@hwb.org", password="SecurePass123"):
    """Helper: log in and return the full response JSON."""
    return client.post(
        "/api/v1/login/access-token",
        data={"username": email, "password": password},
    )


# ---------------------------------------------------------------------------
# Tests: POST /api/v1/login/access-token
# ---------------------------------------------------------------------------

class TestLoginSuccess:
    def test_returns_token_pair(self, client: TestClient, db_session):
        """H4: A valid login returns access_token + refresh_token + expires_in."""
        org = _create_org(db_session)
        _create_user(db_session, org.id, "doctor@hwb.org", "SecurePass123")

        response = _login(client)

        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert "refresh_token" in data
        assert data["token_type"] == "bearer"
        assert data["expires_in"] > 0
        assert len(data["access_token"]) > 20
        assert len(data["refresh_token"]) > 20


class TestLoginFailures:
    def test_wrong_password_returns_401(self, client: TestClient, db_session):
        org = _create_org(db_session)
        _create_user(db_session, org.id, "doctor@hwb.org", "CorrectPassword")

        response = client.post(
            "/api/v1/login/access-token",
            data={"username": "doctor@hwb.org", "password": "WrongPassword"},
        )

        assert response.status_code == 401
        assert "Incorrect email or password" in response.json()["detail"]

    def test_nonexistent_user_returns_401(self, client: TestClient, db_session):
        response = client.post(
            "/api/v1/login/access-token",
            data={"username": "ghost@hwb.org", "password": "AnyPassword"},
        )

        assert response.status_code == 401
        assert "Incorrect email or password" in response.json()["detail"]

    def test_inactive_user_returns_401_with_code(self, client: TestClient, db_session):
        org = _create_org(db_session)
        _create_user(db_session, org.id, "inactive@hwb.org", "ValidPass123", is_active=False)

        response = client.post(
            "/api/v1/login/access-token",
            data={"username": "inactive@hwb.org", "password": "ValidPass123"},
        )

        assert response.status_code == 401
        assert response.json() == {"detail": "Inactive user", "code": "user_inactive"}

    def test_empty_credentials_returns_422(self, client: TestClient, db_session):
        response = client.post("/api/v1/login/access-token", data={})
        assert response.status_code == 422

    def test_wrong_password_does_not_leak_user_existence(self, client: TestClient, db_session):
        org = _create_org(db_session)
        _create_user(db_session, org.id, "real@hwb.org", "CorrectPassword")

        response_wrong_pass = client.post(
            "/api/v1/login/access-token",
            data={"username": "real@hwb.org", "password": "Wrong"},
        )
        response_no_user = client.post(
            "/api/v1/login/access-token",
            data={"username": "fake@hwb.org", "password": "Wrong"},
        )

        assert response_wrong_pass.json()["detail"] == response_no_user.json()["detail"]


# ---------------------------------------------------------------------------
# H4: Tests for token refresh rotation
# ---------------------------------------------------------------------------

class TestTokenRefresh:
    def _setup_and_login(self, client, db_session):
        org = _create_org(db_session)
        _create_user(db_session, org.id, "doctor@hwb.org", "SecurePass123")
        resp = _login(client)
        return resp.json()

    def test_refresh_returns_new_token_pair(self, client: TestClient, db_session):
        """H4: A valid refresh token exchanges for a new access + refresh pair."""
        tokens = self._setup_and_login(client, db_session)

        response = client.post(
            "/api/v1/login/refresh",
            json={"refresh_token": tokens["refresh_token"]},
        )

        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert "refresh_token" in data
        # New tokens must be different from the originals (rotation)
        assert data["access_token"] != tokens["access_token"]
        assert data["refresh_token"] != tokens["refresh_token"]

    def test_refresh_revokes_old_token(self, client: TestClient, db_session):
        """H4: After refresh, the old refresh token cannot be reused."""
        tokens = self._setup_and_login(client, db_session)
        old_refresh = tokens["refresh_token"]

        # First refresh succeeds
        client.post("/api/v1/login/refresh", json={"refresh_token": old_refresh})
        # Past the retry grace period (a lost response may be retried within it)
        db_session.query(RevokedToken).update(
            {RevokedToken.revoked_at: datetime.now(timezone.utc) - timedelta(minutes=5)}
        )
        db_session.commit()

        # Second attempt with same token fails (revoked)
        response = client.post(
            "/api/v1/login/refresh",
            json={"refresh_token": old_refresh},
        )
        assert response.status_code == 401

    def test_refresh_rejects_access_token(self, client: TestClient, db_session):
        """H4: An access token cannot be used as a refresh token."""
        tokens = self._setup_and_login(client, db_session)

        response = client.post(
            "/api/v1/login/refresh",
            json={"refresh_token": tokens["access_token"]},  # wrong token type
        )
        assert response.status_code == 401

    def test_refresh_rejects_garbage(self, client: TestClient, db_session):
        """H4: Random strings are rejected."""
        response = client.post(
            "/api/v1/login/refresh",
            json={"refresh_token": "not.a.jwt"},
        )
        assert response.status_code == 401

    def test_refresh_rejects_inactive_user(self, client: TestClient, db_session):
        """Refresh is rejected if the user was deactivated after login."""
        tokens = self._setup_and_login(client, db_session)

        # Deactivate the user after they logged in
        user = db_session.query(User).filter(User.email == "doctor@hwb.org").first()
        user.is_active = False
        db_session.commit()

        response = client.post(
            "/api/v1/login/refresh",
            json={"refresh_token": tokens["refresh_token"]},
        )
        assert response.status_code == 401


# ---------------------------------------------------------------------------
# H4: Tests for logout / token revocation
# ---------------------------------------------------------------------------

class TestAppVersionLogging:
    """N5: login and refresh log the build the client reports in X-App-Version."""

    def _logged(self, app_log, prefix):
        return [r.getMessage() for r in app_log.records if r.getMessage().startswith(prefix)]

    def test_login_and_refresh_log_the_app_version(self, client: TestClient, db_session, app_log):
        org = _create_org(db_session)
        _create_user(db_session, org.id, "doctor@hwb.org", "SecurePass123")
        headers = {"X-App-Version": "1.2.3+45 (android)"}

        tokens = client.post(
            "/api/v1/login/access-token",
            data={"username": "doctor@hwb.org", "password": "SecurePass123"},
            headers=headers,
        ).json()
        client.post(
            "/api/v1/login/refresh",
            json={"refresh_token": tokens["refresh_token"]},
            headers=headers,
        )

        assert self._logged(app_log, "Login ") == [
            "Login user_id=user-login-test role=doctor app_version=1.2.3+45 (android)"
        ]
        assert self._logged(app_log, "Refresh user_id") == [
            "Refresh user_id=user-login-test role=doctor app_version=1.2.3+45 (android)"
        ]

    def test_a_missing_header_is_logged_as_none(self, client: TestClient, db_session, app_log):
        org = _create_org(db_session)
        _create_user(db_session, org.id, "doctor@hwb.org", "SecurePass123")

        assert _login(client).status_code == 200
        assert self._logged(app_log, "Login ") == [
            "Login user_id=user-login-test role=doctor app_version=none"
        ]

    def test_a_failed_login_logs_no_version(self, client: TestClient, db_session, app_log):
        org = _create_org(db_session)
        _create_user(db_session, org.id, "doctor@hwb.org", "SecurePass123")

        assert _login(client, password="wrong").status_code == 401
        assert self._logged(app_log, "Login ") == []


class TestLogout:
    def _setup_and_login(self, client, db_session):
        org = _create_org(db_session)
        # Use org_admin role because /api/v1/users/ requires org_admin or superadmin
        user = User(
            id="user-logout-test",
            organization_id=org.id,
            full_name="Admin Logout Test",
            email="admin-logout@hwb.org",
            hashed_password=get_password_hash("SecurePass123"),
            role=UserRole.org_admin,
            is_active=True,
        )
        db_session.add(user)
        db_session.commit()
        resp = _login(client, email="admin-logout@hwb.org", password="SecurePass123")
        return resp.json()

    def test_logout_revokes_access_token(self, client: TestClient, db_session):
        """H4: After logout, the access token is rejected on subsequent requests."""
        tokens = self._setup_and_login(client, db_session)
        access_token = tokens["access_token"]

        # Access works before logout
        response = client.get(
            "/api/v1/users/",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # Logout
        response = client.post(
            "/api/v1/logout",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 204

        # Access token is now revoked
        response = client.get(
            "/api/v1/users/",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 401
        assert "revoked" in response.json()["detail"].lower()

    def test_logout_revokes_refresh_token(self, client: TestClient, db_session):
        """Sending the refresh token in the logout body revokes it too."""
        tokens = self._setup_and_login(client, db_session)
        access_token = tokens["access_token"]
        refresh_token = tokens["refresh_token"]

        response = client.post(
            "/api/v1/logout",
            headers={"Authorization": f"Bearer {access_token}"},
            json={"refresh_token": refresh_token},
        )
        assert response.status_code == 204

        # The refresh token can no longer mint new access tokens
        response = client.post(
            "/api/v1/login/refresh",
            json={"refresh_token": refresh_token},
        )
        assert response.status_code == 401

    def test_logout_without_refresh_keeps_it_valid(self, client: TestClient, db_session):
        """Logout without a body revokes only the access token; refresh still works."""
        tokens = self._setup_and_login(client, db_session)

        response = client.post(
            "/api/v1/logout",
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
        )
        assert response.status_code == 204

        response = client.post(
            "/api/v1/login/refresh",
            json={"refresh_token": tokens["refresh_token"]},
        )
        assert response.status_code == 200

    def test_logout_ignores_invalid_refresh_token(self, client: TestClient, db_session):
        """A malformed refresh token in the body must not break logout."""
        tokens = self._setup_and_login(client, db_session)

        response = client.post(
            "/api/v1/logout",
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
            json={"refresh_token": "not.a.valid.jwt"},
        )
        assert response.status_code == 204

    def test_logout_purges_expired_revoked_tokens(self, client: TestClient, db_session):
        """Logout removes revocation rows whose tokens have already expired."""
        from datetime import datetime, timedelta, timezone

        db_session.add(RevokedToken(
            jti="expired-jti",
            expires_at=datetime.now(timezone.utc) - timedelta(days=1),
        ))
        db_session.add(RevokedToken(
            jti="future-jti",
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        ))
        db_session.commit()

        tokens = self._setup_and_login(client, db_session)
        response = client.post(
            "/api/v1/logout",
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
        )
        assert response.status_code == 204

        db_session.expire_all()
        remaining = {t.jti for t in db_session.query(RevokedToken).all()}
        assert "expired-jti" not in remaining  # purged
        assert "future-jti" in remaining       # kept

    def test_logout_is_idempotent(self, client: TestClient, db_session):
        """H4: Logging out twice with the same token returns 204 both times."""
        tokens = self._setup_and_login(client, db_session)

        for _ in range(2):
            response = client.post(
                "/api/v1/logout",
                headers={"Authorization": f"Bearer {tokens['access_token']}"},
            )
            assert response.status_code == 204

    def test_logout_without_bearer_prefix(self, client: TestClient, db_session):
        """Logout without 'Bearer ' prefix returns 401."""
        response = client.post(
            "/api/v1/logout",
            headers={"Authorization": "Token some-random-value"},
        )
        assert response.status_code == 401
        assert "Missing Bearer token" in response.json()["detail"]

    def test_logout_with_invalid_token(self, client: TestClient, db_session):
        """Logout with a malformed JWT returns 401."""
        response = client.post(
            "/api/v1/logout",
            headers={"Authorization": "Bearer not.a.valid.jwt"},
        )
        assert response.status_code == 401
        assert "Invalid token" in response.json()["detail"]

    def test_logout_with_token_missing_jti(self, client: TestClient, db_session):
        """Logout with a valid JWT that has no jti claim returns 401."""
        from datetime import datetime, timedelta, timezone

        import jwt

        from app.core.config import settings

        # Craft a valid JWT without the jti claim
        token = jwt.encode(
            {"sub": "test@hwb.org", "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
            settings.SECRET_KEY,
            algorithm=settings.ALGORITHM,
        )
        response = client.post(
            "/api/v1/logout",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 401
        assert "Token missing JTI claim" in response.json()["detail"]


# ---------------------------------------------------------------------------
# Tests: Protected endpoint behaviour with JWT
# ---------------------------------------------------------------------------

    def test_logout_ignores_a_non_refresh_token_in_the_body(
        self, client: TestClient, db_session
    ):
        """
        Only a refresh token is revoked from the body: an access token sent
        there by mistake (here, another session's) is left alone.
        """
        tokens = self._setup_and_login(client, db_session)
        other = _login(client, email="admin-logout@hwb.org", password="SecurePass123").json()

        response = client.post(
            "/api/v1/logout",
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
            json={"refresh_token": other["access_token"]},
        )
        assert response.status_code == 204

        response = client.get(
            "/api/v1/users/",
            headers={"Authorization": f"Bearer {other['access_token']}"},
        )
        assert response.status_code == 200


class TestJWTProtection:
    def _get_token(self, client: TestClient, db_session, role: UserRole = UserRole.org_admin) -> str:
        org = _create_org(db_session)
        user = User(
            id="user-jwt-test",
            organization_id=org.id,
            full_name="JWT Tester",
            email="jwt@hwb.org",
            hashed_password=get_password_hash("JwtPass123"),
            role=role,
            is_active=True,
        )
        db_session.add(user)
        db_session.commit()

        response = client.post(
            "/api/v1/login/access-token",
            data={"username": "jwt@hwb.org", "password": "JwtPass123"},
        )
        return response.json()["access_token"]

    def test_valid_token_grants_access(self, client: TestClient, db_session):
        token = self._get_token(client, db_session)

        response = client.get(
            "/api/v1/users/",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert response.status_code == 200

    def test_missing_token_returns_401(self, client: TestClient, db_session):
        response = client.get("/api/v1/users/")
        assert response.status_code == 401

    def test_malformed_token_returns_401(self, client: TestClient, db_session):
        response = client.get(
            "/api/v1/users/",
            headers={"Authorization": "Bearer this.is.not.a.valid.jwt"},
        )
        assert response.status_code == 401

    def test_wrong_scheme_returns_401(self, client: TestClient, db_session):
        token = self._get_token(client, db_session)

        response = client.get(
            "/api/v1/users/",
            headers={"Authorization": f"Basic {token}"},
        )
        assert response.status_code == 401

    def test_tampered_token_returns_401(self, client: TestClient, db_session):
        token = self._get_token(client, db_session)
        header, payload, _ = token.rsplit(".", 2)
        fake_signature = "aW52YWxpZHNpZ25hdHVyZWZvcnRlc3Rpbmcx"
        tampered_token = f"{header}.{payload}.{fake_signature}"

        response = client.get(
            "/api/v1/users/",
            headers={"Authorization": f"Bearer {tampered_token}"},
        )
        assert response.status_code == 401

    def test_refresh_token_rejected_on_protected_endpoint(self, client: TestClient, db_session):
        """H4: A refresh token cannot be used to access protected API endpoints."""
        org = _create_org(db_session)
        _create_user(db_session, org.id, "doctor@hwb.org", "SecurePass123")
        tokens = _login(client).json()

        response = client.get(
            "/api/v1/users/",
            headers={"Authorization": f"Bearer {tokens['refresh_token']}"},
        )
        assert response.status_code == 401

    def _encode(self, claims: dict) -> str:
        from datetime import datetime, timedelta, timezone

        import jwt

        from app.core.config import settings

        return jwt.encode(
            {"exp": datetime.now(timezone.utc) + timedelta(hours=1), **claims},
            settings.SECRET_KEY,
            algorithm=settings.ALGORITHM,
        )

    def test_token_without_exp_returns_401(self, client: TestClient, db_session):
        """A signed token with no expiry must not be accepted forever."""
        import jwt

        from app.core.config import settings

        org = _create_org(db_session)
        _create_user(db_session, org.id, "noexp@hwb.org", "ValidPass123")
        token = jwt.encode(
            {"sub": "noexp@hwb.org", "type": "access", "jti": "no-exp-jti"},
            settings.SECRET_KEY,
            algorithm=settings.ALGORITHM,
        )

        response = client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {token}"})

        assert response.status_code == 401

    def test_token_without_subject_returns_401(self, client: TestClient, db_session):
        token = self._encode({"type": "access", "jti": "no-sub-jti"})

        response = client.get(
            "/api/v1/users/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 401

    def test_token_for_unknown_user_returns_401(self, client: TestClient, db_session):
        from app.core.security import create_access_token

        token = create_access_token("ghost@hwb.org")

        response = client.get(
            "/api/v1/users/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 401
        assert response.json()["detail"] == "Could not validate credentials"

    def test_token_for_inactive_user_returns_403(self, client: TestClient, db_session):
        """A user deactivated after login can no longer use their access token."""
        from app.core.security import create_access_token

        org = _create_org(db_session)
        _create_user(db_session, org.id, "inactive@hwb.org", "ValidPass123", is_active=False)
        token = create_access_token("inactive@hwb.org")

        response = client.get(
            "/api/v1/users/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        # 403, not 401: the app must not try to refresh, and must keep (and
        # later retry) its pending records instead of marking them blocked.
        assert response.status_code == 403
        assert response.json() == {"detail": "Inactive user", "code": "user_inactive"}

    def test_token_without_jti_skips_revocation_check(self, client: TestClient, db_session):
        """Tokens minted before JTI support still authenticate an active user."""
        org = _create_org(db_session)
        _create_user(db_session, org.id, "legacy@hwb.org", "ValidPass123")
        token = self._encode({"sub": "legacy@hwb.org", "type": "access"})

        response = client.get(
            "/api/v1/users/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert response.json()["email"] == "legacy@hwb.org"
