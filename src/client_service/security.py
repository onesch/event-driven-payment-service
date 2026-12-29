import hashlib
import secrets
import base64
from cryptography.fernet import Fernet
from fastapi.security import APIKeyHeader

from src.settings import WEBHOOK_SECRET_ENCRYPTION_KEY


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


def generate_webhook_secret() -> str:
    """Random 256-bit secret in the Standard Webhooks format."""
    return "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()


def _get_fernet() -> Fernet:
    if not WEBHOOK_SECRET_ENCRYPTION_KEY:
        raise RuntimeError("WEBHOOK_SECRET_ENCRYPTION_KEY is not set")
    return Fernet(WEBHOOK_SECRET_ENCRYPTION_KEY)


def encrypt_webhook_secret(secret: str) -> str:
    """
    Encrypt the secret for storage.

    Unlike an API key it cannot be hashed: signing needs the original value.
    """
    return _get_fernet().encrypt(secret.encode()).decode()


def decrypt_webhook_secret(encrypted_secret: str) -> str:
    """Return the original secret from its stored form."""
    return _get_fernet().decrypt(encrypted_secret.encode()).decode()
