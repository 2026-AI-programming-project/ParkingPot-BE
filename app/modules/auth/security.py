import hashlib

from pwdlib import PasswordHash

password_hasher = PasswordHash.recommended()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
