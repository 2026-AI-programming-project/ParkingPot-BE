from concurrent.futures import ThreadPoolExecutor

import pytest

from app.api.dependencies import CurrentUser, DatabaseDep
from app.core.config import DEFAULT_CORS_ORIGINS
from app.modules.auth.security import hash_token, password_hasher
from tests.auth.conftest import PASSWORD


def signup_body(**changes):
    return {
        "email": "driver@example.com",
        "nickname": "운전자",
        "password": PASSWORD,
        "password_confirm": PASSWORD,
        **changes,
    }


def test_full_membership_flow(client, signup, login, service):
    user = signup()
    headers = login()
    response = client.get("/api/users/me", headers=headers)
    assert response.json() == user
    assert response.headers["cache-control"] == "no-store"
    with service.database.connect() as db:
        stored = db.execute("SELECT * FROM users").fetchone()
        assert stored["password_hash"] != PASSWORD
        assert password_hasher.verify(PASSWORD, stored["password_hash"])
        token = headers["Authorization"].removeprefix("Bearer ")
        assert db.execute("SELECT token_hash FROM sessions").fetchone()[0] == hash_token(token)
    verified = client.post(
        "/api/users/me/password/verify", headers=headers, json={"password": PASSWORD}
    )
    assert verified.json() == {"message": "비밀번호가 확인되었습니다."}
    assert (
        client.post(
            "/api/users/me/password/verify", headers=headers, json={"password": "wrong"}
        ).status_code
        == 400
    )
    response = client.patch("/api/users/me", headers=headers, json={"nickname": "주차왕"})
    assert response.json() == {
        "message": "수정이 완료 되었습니다",
        "user": {**user, "nickname": "주차왕"},
        "requires_login": False,
    }
    assert client.get("/api/users/me", headers=headers).json()["nickname"] == "주차왕"
    assert client.post("/api/auth/logout", headers=headers).json() == {
        "message": "로그아웃이 되었습니다."
    }
    assert client.get("/api/users/me", headers=headers).status_code == 401
    headers = login()
    assert client.delete("/api/users/me", headers=headers).json() == {
        "message": "회원 탈퇴가 완료되었습니다"
    }
    assert client.get("/api/users/me", headers=headers).status_code == 401
    assert (
        client.post(
            "/api/auth/login", json={"email": user["email"], "password": PASSWORD}
        ).status_code
        == 401
    )
    with service.database.connect() as db:
        assert db.execute("SELECT count(*) FROM users").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0


def test_signup_without_email_verification_requires_password_confirmation(client):
    response = client.post("/api/auth/signup", json=signup_body(password_confirm="Different!123"))
    assert response.status_code == 422
    assert PASSWORD not in response.text
    assert "Different!123" not in response.text
    assert client.post("/api/auth/signup", json=signup_body()).status_code == 201
    assert client.post("/api/auth/signup", json=signup_body()).status_code == 409


@pytest.mark.parametrize("email", [None, "", "invalid-email"])
def test_signup_still_requires_valid_email(client, email):
    response = client.post("/api/auth/signup", json=signup_body(email=email))
    assert response.status_code == 422


def test_duplicate_email_and_nickname(client, signup, login):
    signup()
    assert (
        client.post(
            "/api/auth/signup", json=signup_body(email="DRIVER@example.com", nickname="새회원")
        ).status_code
        == 409
    )
    response = client.post("/api/auth/signup", json=signup_body(email="other@example.com"))
    assert response.status_code == 409
    response = client.post(
        "/api/auth/signup",
        json=signup_body(email="other@example.com", nickname="다른회원"),
    )
    assert response.status_code == 201
    assert (
        client.patch("/api/users/me", headers=login(), json={"nickname": "다른회원"}).status_code
        == 409
    )


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("get", "/api/users/me", None),
        ("patch", "/api/users/me", {"nickname": "변경닉네임"}),
        ("delete", "/api/users/me", None),
        ("post", "/api/auth/logout", None),
        ("post", "/api/users/me/password/verify", {"password": PASSWORD}),
    ],
)
def test_protected_routes_require_login(client, method, path, body):
    kwargs = {"json": body} if body is not None else {}
    assert client.request(method, path, **kwargs).status_code == 401
    assert (
        client.request(
            method, path, headers={"Authorization": "Bearer invalid"}, **kwargs
        ).status_code
        == 401
    )


def test_expired_session_and_logout_only_current_device(client, signup, login, service):
    signup()
    first, second = login(), login()
    assert client.post("/api/auth/logout", headers=first).status_code == 200
    assert client.get("/api/users/me", headers=second).status_code == 200
    original_time = service.now()
    service.now = lambda: original_time + service.settings.session_ttl_seconds
    assert client.get("/api/users/me", headers=second).status_code == 401


def test_delete_revokes_other_devices(client, signup, login, service):
    signup()
    first, second = login(), login()
    assert client.delete("/api/users/me", headers=first).status_code == 200
    assert client.get("/api/users/me", headers=second).status_code == 401
    with service.database.connect() as db:
        assert db.execute("SELECT count(*) FROM users").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0


def test_login_rate_limit(client):
    for _ in range(10):
        assert (
            client.post(
                "/api/auth/login", json={"email": "missing@example.com", "password": "invalid"}
            ).status_code
            == 401
        )
    response = client.post(
        "/api/auth/login", json={"email": "missing@example.com", "password": "invalid"}
    )
    assert response.status_code == 429
    assert int(response.headers["retry-after"]) > 0


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"nickname": " "},
        {"email": "invalid"},
        {"email": None},
        {"id": "someone-else", "nickname": "주차왕"},
        {"password": "short"},
        {"password_confirm": PASSWORD},
        {"email_verification_code": "123456"},
    ],
)
def test_invalid_updates(client, signup, login, body):
    signup()
    assert client.patch("/api/users/me", headers=login(), json=body).status_code == 422


def test_concurrent_signup_cannot_create_two_accounts(client, service):
    def attempt():
        return client.post("/api/auth/signup", json=signup_body()).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: attempt(), range(2))) == [201, 409]
    with service.database.connect() as db:
        assert db.execute("SELECT count(*) FROM users").fetchone()[0] == 1


@pytest.mark.parametrize("origin", DEFAULT_CORS_ORIGINS)
def test_signup_preflight_allows_local_frontend_origins(client, origin):
    response = client.options(
        "/api/auth/signup",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin


def test_signup_preflight_rejects_unconfigured_origin(client):
    response = client.options(
        "/api/auth/signup",
        headers={
            "Origin": "https://unconfigured.example.com",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert response.status_code == 400
    assert response.text == "Disallowed CORS origin"


def test_openapi_and_cors(client):
    spec = client.get("/openapi.json").json()
    assert "/api/users/me" in spec["paths"]
    assert "password" not in spec["components"]["schemas"]["UserResponse"]["properties"]
    response = client.options(
        "/api/users/me",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "Authorization,Content-Type",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert client.get("/health").json() == {"status": "ok"}


def test_other_domains_can_use_shared_identity_and_database(client, signup, login):
    user = signup()
    headers = login()

    @client.app.get("/_test/account", include_in_schema=False)
    def account(current: CurrentUser, database: DatabaseDep):
        with database.connect() as connection:
            row = connection.execute("SELECT id FROM users WHERE id = ?", (current["id"],))
            assert row.fetchone()["id"] == current["id"]
        return current

    assert client.get("/_test/account").status_code == 401
    response = client.get("/_test/account", headers=headers)
    assert response.status_code == 200
    assert response.json() == user
