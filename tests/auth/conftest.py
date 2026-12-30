import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

PASSWORD = "ParkingPot!123"


@pytest.fixture
def settings(tmp_path):
    return Settings(
        environment="test",
        database_path=tmp_path / "test.sqlite3",
    )


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as client:
        yield client


@pytest.fixture
def service(client):
    return client.app.state.auth_service


@pytest.fixture
def signup(client):
    def register(email="driver@example.com", nickname="운전자", password=PASSWORD):
        response = client.post(
            "/api/auth/signup",
            json={
                "email": email,
                "nickname": nickname,
                "password": password,
                "password_confirm": password,
            },
        )
        assert response.status_code == 201, response.text
        return response.json()["user"]

    return register


@pytest.fixture
def login(client):
    def sign_in(email="driver@example.com", password=PASSWORD):
        response = client.post("/api/auth/login", json={"email": email, "password": password})
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return sign_in
