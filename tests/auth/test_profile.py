import pytest

from tests.auth.conftest import PASSWORD


def test_password_change_without_email_verification_revokes_all_sessions(client, signup, login):
    signup()
    first, second = login(), login()
    new_password = "NewParking!456"
    response = client.patch(
        "/api/users/me",
        headers=first,
        json={"password": new_password, "password_confirm": new_password},
    )
    assert response.status_code == 200
    assert response.json()["requires_login"] is True
    assert "password" not in response.json()["user"]
    for headers in (first, second):
        assert client.get("/api/users/me", headers=headers).status_code == 401
    assert (
        client.post(
            "/api/auth/login", json={"email": "driver@example.com", "password": PASSWORD}
        ).status_code
        == 401
    )
    assert login(password=new_password)


def test_email_change_without_verification_preserves_account_and_revokes_sessions(
    client, signup, login
):
    user = signup()
    first, second = login(), login()
    response = client.patch("/api/users/me", headers=first, json={"email": "NEW@example.com"})
    assert response.status_code == 200
    assert response.json()["user"] == {**user, "email": "new@example.com"}
    assert response.json()["requires_login"] is True
    for headers in (first, second):
        assert client.get("/api/users/me", headers=headers).status_code == 401
    assert login(email="new@example.com")


def test_unchanged_email_does_not_revoke_session(client, signup, login):
    user = signup()
    headers = login()
    response = client.patch("/api/users/me", headers=headers, json={"email": "DRIVER@example.com"})
    assert response.json()["user"] == user
    assert response.json()["requires_login"] is False
    assert client.get("/api/users/me", headers=headers).status_code == 200


def test_simultaneous_changes_remain_atomic_without_email_verification(client, signup, login):
    user = signup()
    signup("other@example.com", "다른회원")
    headers = login()
    body = {
        "email": "new@example.com",
        "nickname": "다른회원",
        "password": "NewPassword!123",
        "password_confirm": "NewPassword!123",
    }
    assert client.patch("/api/users/me", headers=headers, json=body).status_code == 409
    assert client.get("/api/users/me", headers=headers).json() == user
    assert login()
    body["nickname"] = "새닉네임"
    response = client.patch("/api/users/me", headers=headers, json=body)
    assert response.status_code == 200
    assert response.json()["requires_login"] is True
    assert login("new@example.com", "NewPassword!123")


@pytest.mark.parametrize(
    "body",
    [
        {"password": "NewPassword!123"},
        {"password": "NewPassword!123", "password_confirm": "Different!123"},
        {"email": "new@example.com", "email_verification_code": "123456"},
        {
            "password": "NewPassword!123",
            "password_confirm": "NewPassword!123",
            "password_verification_code": "123456",
        },
    ],
)
def test_invalid_profile_changes_do_not_change_account(client, signup, login, body):
    user = signup()
    headers = login()
    response = client.patch("/api/users/me", headers=headers, json=body)
    assert response.status_code == 422
    assert "NewPassword!123" not in response.text
    assert client.get("/api/users/me", headers=headers).json() == user


def test_email_change_still_rejects_duplicate_email(client, signup, login):
    user = signup()
    signup("other@example.com", "다른회원")
    headers = login()
    response = client.patch("/api/users/me", headers=headers, json={"email": "OTHER@example.com"})
    assert response.status_code == 409
    assert client.get("/api/users/me", headers=headers).json() == user


def test_email_verification_endpoint_and_schemas_are_removed(client, service):
    assert (
        client.post(
            "/api/auth/email-verifications", json={"email": "driver@example.com"}
        ).status_code
        == 404
    )
    spec = client.get("/openapi.json").json()
    assert "/api/auth/email-verifications" not in spec["paths"]
    schemas = spec["components"]["schemas"]
    assert "EmailCodeRequest" not in schemas
    assert "EmailCodeResponse" not in schemas
    assert "verification_code" not in schemas["SignupRequest"]["properties"]
    assert "email" in schemas["SignupRequest"]["required"]
    assert "email_verification_code" not in schemas["ProfileUpdateRequest"]["properties"]
    assert "password_verification_code" not in schemas["ProfileUpdateRequest"]["properties"]
    with service.database.connect() as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "users" in tables
    assert "email_verifications" not in tables
    assert "email_deliveries" not in tables
