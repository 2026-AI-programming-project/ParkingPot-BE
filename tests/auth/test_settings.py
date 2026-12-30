import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.auth.conftest import PASSWORD


def test_production_no_longer_requires_mail_settings(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("AUTH_SECRET", "")
    monkeypatch.setenv("MAIL_BACKEND", "smtp")
    monkeypatch.setenv("SMTP_HOST", "")
    settings = Settings.from_env()
    assert settings.environment == "production"
    with pytest.raises(ValueError, match="CORS origins"):
        Settings(environment="production", cors_origins=("*",))
    with pytest.raises(ValueError, match="SESSION_TTL_SECONDS"):
        Settings(session_ttl_seconds=0)


def test_accounts_and_sessions_survive_restart_with_legacy_verification_tables(settings):
    with TestClient(create_app(settings)) as first:
        response = first.post(
            "/api/auth/signup",
            json={
                "email": "driver@example.com",
                "nickname": "운전자",
                "password": PASSWORD,
                "password_confirm": PASSWORD,
            },
        )
        assert response.status_code == 201
        user = response.json()["user"]
        token = first.post(
            "/api/auth/login", json={"email": user["email"], "password": PASSWORD}
        ).json()["access_token"]
        # Old tables can remain in an existing database; account data stays intact.
        with first.app.state.database.connect(write=True) as db:
            for table in ("email_verifications", "email_deliveries"):
                db.execute(
                    f"CREATE TABLE {table} (email TEXT, "
                    "user_id TEXT REFERENCES users(id) ON DELETE CASCADE)"
                )
                db.execute(f"INSERT INTO {table} VALUES (?, ?)", (user["email"], user["id"]))
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(create_app(settings)) as second:
        assert second.get("/api/users/me", headers=headers).json() == user
        response = second.patch("/api/users/me", headers=headers, json={"email": "new@example.com"})
        assert response.status_code == 200
        assert response.json()["user"] == {**user, "email": "new@example.com"}
        new_token = second.post(
            "/api/auth/login", json={"email": "new@example.com", "password": PASSWORD}
        ).json()["access_token"]
        assert (
            second.delete(
                "/api/users/me", headers={"Authorization": f"Bearer {new_token}"}
            ).status_code
            == 200
        )
