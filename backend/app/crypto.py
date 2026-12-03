from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings


def _get_fernet() -> Fernet:
    raw = (settings.key_encryption_secret or "").strip()
    if raw:
        try:
            return Fernet(raw.encode("utf-8"))
        except Exception:
            # Derive a valid 32-byte url-safe base64 Fernet key from arbitrary string
            digest = hashlib.sha256(raw.encode("utf-8")).digest()
            return Fernet(base64.urlsafe_b64encode(digest))
    # Fallback: deterministic key derived from JWT secret (dev / demo convenience)
    digest = hashlib.sha256(f"protoforge-byok:{settings.jwt_secret}".encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_api_key(plaintext: str) -> str:
    return _get_fernet().encrypt(plaintext.strip().encode("utf-8")).decode("utf-8")


def decrypt_api_key(ciphertext: str) -> str:
    try:
        return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("个人 API Key 解密失败，请在右上角重新保存密钥") from exc


def mask_api_key(plaintext: str) -> str:
    s = plaintext.strip()
    if len(s) <= 8:
        return "****" + s[-2:] if len(s) >= 2 else "****"
    prefix = s[:3] if s.startswith("sk-") else s[:2]
    return f"{prefix}****{s[-4:]}"
