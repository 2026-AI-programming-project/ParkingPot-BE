import secrets
import time
from uuid import uuid4

from app.common.errors import failure
from app.core.config import Settings
from app.db.database import Database
from app.modules.auth.schemas import ProfileUpdateRequest, SignupRequest, public_user
from app.modules.auth.security import hash_token, password_hasher


class AuthService:
    def __init__(self, settings: Settings, database: Database):
        self.settings = settings
        self.database = database
        self.now = time.time
        # Unknown addresses take the same password verification path as known ones.
        self.dummy_password_hash = password_hasher.hash(secrets.token_urlsafe(32))

    def rate_limit(self, key: str, limit: int, window: int):
        now = int(self.now())
        bucket = hash_token(key)
        blocked = False
        retry_after = window
        with self.database.connect(write=True) as db:
            db.execute("DELETE FROM rate_limits WHERE reset_at <= ?", (now,))
            db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            row = db.execute("SELECT * FROM rate_limits WHERE bucket = ?", (bucket,)).fetchone()
            if row is None:
                db.execute("INSERT INTO rate_limits VALUES (?, 1, ?)", (bucket, now + window))
            elif row["count"] >= limit:
                blocked = True
                retry_after = max(1, row["reset_at"] - now)
            else:
                db.execute("UPDATE rate_limits SET count = count + 1 WHERE bucket = ?", (bucket,))
        if blocked:
            raise failure(
                429,
                "요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.",
                **{"Retry-After": str(retry_after)},
            )

    def authenticate(self, token: str | None):
        if not token or len(token) > 256:
            raise failure(401, "로그인이 필요합니다.", **{"WWW-Authenticate": "Bearer"})
        with self.database.connect() as db:
            user = db.execute(
                "SELECT users.* FROM sessions JOIN users ON users.id = sessions.user_id "
                "WHERE token_hash = ? AND expires_at > ?",
                (hash_token(token), int(self.now())),
            ).fetchone()
        if user is None:
            raise failure(
                401, "로그인이 만료되었거나 유효하지 않습니다.", **{"WWW-Authenticate": "Bearer"}
            )
        return dict(user)

    def signup(self, data: SignupRequest, ip: str):
        self.rate_limit(f"signup:ip:{ip}", 20, 600)
        encoded_password = password_hasher.hash(data.password)
        now = int(self.now())
        with self.database.connect(write=True) as db:
            if db.execute("SELECT 1 FROM users WHERE email = ?", (data.email,)).fetchone():
                raise failure(409, "이미 사용 중인 이메일입니다.")
            if db.execute("SELECT 1 FROM users WHERE nickname = ?", (data.nickname,)).fetchone():
                raise failure(409, "이미 사용 중인 닉네임입니다.")
            user_id = str(uuid4())
            db.execute(
                "INSERT INTO users VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, data.email, data.nickname, encoded_password, now, now),
            )
        return {"id": user_id, "email": data.email, "nickname": data.nickname}

    def login(self, email: str, password: str, ip: str):
        self.rate_limit(f"login:ip:{ip}", 50, 300)
        self.rate_limit(f"login:email:{email}", 10, 300)
        with self.database.connect() as db:
            user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        digest = user["password_hash"] if user else self.dummy_password_hash
        valid = password_hasher.verify(password, digest)
        if not user or not valid:
            raise failure(
                401, "이메일 또는 비밀번호가 올바르지 않습니다.", **{"WWW-Authenticate": "Bearer"}
            )
        token = secrets.token_urlsafe(32)
        with self.database.connect(write=True) as db:
            # Account/password may have changed while Argon2 was verifying.
            current = db.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
            if current is None or current["password_hash"] != digest or current["email"] != email:
                raise failure(401, "계정 정보가 변경되었습니다. 다시 로그인해 주세요.")
            db.execute(
                "INSERT INTO sessions VALUES (?, ?, ?)",
                (
                    hash_token(token),
                    user["id"],
                    int(self.now()) + self.settings.session_ttl_seconds,
                ),
            )
        return token, public_user(current)

    def logout(self, token: str):
        with self.database.connect(write=True) as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(token),))

    def verify_password(self, user: dict, password: str, ip: str):
        self.rate_limit(f"password-verify:{user['id']}:{ip}", 10, 300)
        if not password_hasher.verify(password, user["password_hash"]):
            raise failure(400, "비밀번호가 일치하지 않습니다.")

    def update_profile(self, user: dict, data: ProfileUpdateRequest):
        encoded_password = password_hasher.hash(data.password) if data.password else None
        with self.database.connect(write=True) as db:
            current = db.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
            if current is None:
                raise failure(401, "로그인이 필요합니다.")
            email = data.email or current["email"]
            nickname = data.nickname or current["nickname"]
            email_changed = email != current["email"]
            duplicate = db.execute(
                "SELECT 1 FROM users WHERE id != ? AND (email = ? OR nickname = ?)",
                (user["id"], email, nickname),
            ).fetchone()
            if duplicate:
                raise failure(409, "이미 사용 중인 이메일 또는 닉네임입니다.")
            db.execute(
                "UPDATE users SET email = ?, nickname = ?, password_hash = ?, updated_at = ? "
                "WHERE id = ?",
                (
                    email,
                    nickname,
                    encoded_password or current["password_hash"],
                    int(self.now()),
                    user["id"],
                ),
            )
            if email_changed or encoded_password:
                db.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
        return {"id": user["id"], "email": email, "nickname": nickname}, bool(
            email_changed or encoded_password
        )

    def delete_account(self, user: dict):
        with self.database.connect(write=True) as db:
            db.execute("DELETE FROM users WHERE id = ?", (user["id"],))
