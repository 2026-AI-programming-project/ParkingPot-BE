import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_CORS_ORIGINS = (
    "http://localhost:3000",
    "http://localhost:5173",
    "http://localhost:8081",
    "http://localhost:8082",
    "http://127.0.0.1:8081",
    "http://127.0.0.1:8082",
)


@dataclass(frozen=True)
class Settings:
    environment: str = "development"
    database_path: Path = Path("data/parkingpot.sqlite3")
    session_ttl_seconds: int = 604800
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS

    def __post_init__(self):
        if self.environment not in {"development", "production", "test"}:
            raise ValueError("APP_ENV must be development, production, or test")
        if self.session_ttl_seconds < 1:
            raise ValueError("SESSION_TTL_SECONDS must be positive")
        if self.environment == "production":
            if "*" in self.cors_origins:
                raise ValueError("Production requires explicit CORS origins")

    @classmethod
    def from_env(cls):
        load_dotenv()
        environment = os.getenv("APP_ENV", "development")
        return cls(
            environment=environment,
            database_path=Path(os.getenv("DATABASE_PATH", "data/parkingpot.sqlite3")),
            session_ttl_seconds=int(os.getenv("SESSION_TTL_SECONDS", "604800")),
            cors_origins=tuple(
                x.strip()
                for x in os.getenv("CORS_ORIGINS", ",".join(DEFAULT_CORS_ORIGINS)).split(",")
                if x.strip()
            ),
        )
