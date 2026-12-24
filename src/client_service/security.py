import hashlib
import secrets
from fastapi.security import APIKeyHeader

# read the API key from the X-API-Key header created by the user.
# auto_error=False: if the header is missing, return None.
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def generate_api_key() -> str:
    """Random 256-bit key."""
    return secrets.token_urlsafe(32)


def hash_api_key(api_key: str) -> str:
    """
    SHA-256 hex digest of the key.

    A slow password hash (bcrypt) is not needed: the keys are random
    256-bit values, so they cannot be brute-forced from the hash.
    """
    return hashlib.sha256(api_key.encode()).hexdigest()
