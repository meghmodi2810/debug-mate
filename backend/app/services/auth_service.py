"""Authentication, guest-session rules, and encrypted custom API key storage."""

import base64
import hashlib
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

import bcrypt
import jwt
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.redis_client import get_redis_store
from app.database.models import User
from app.database.session import get_db
from app.schemas.llm import ProviderHealthInfo, ProviderName

logger = get_logger(__name__)

AUTH_COOKIE_NAME = "dm_auth_token"
GUEST_COOKIE_NAME = "dm_guest"
KEY_SCOPE_COOKIE_NAME = "dm_key_scope"
GUEST_MAX_FILES = 10
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
CUSTOM_KEY_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days


def _derive_fernet(secret: str) -> Fernet:
    digest = hashlib.sha256(secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            password_hash.encode("utf-8"),
        )
    except Exception:
        return False


def validate_registration_fields(username: str, email: str, password: str) -> tuple[str, str]:
    """Normalize and validate registration fields; raises HTTPException(400) on invalid input."""
    clean_name = " ".join(username.strip().split())
    clean_email = email.strip().lower()
    if len(clean_name) < 2 or len(clean_name) > 80:
        raise HTTPException(status_code=400, detail="Name must be between 2 and 80 characters.")
    if not EMAIL_PATTERN.match(clean_email):
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    if len(password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters long.")
    return clean_name, clean_email


def create_access_token(user: User, settings: Settings | None = None) -> str:
    """Issue a signed JWT identifying the authenticated user."""
    cfg = settings or get_settings()
    now = datetime.now(UTC)
    exp = now + timedelta(minutes=max(15, cfg.access_token_expire_minutes))
    payload = {
        "sub": user.id,
        "username": user.username,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return str(jwt.encode(payload, cfg.jwt_secret_key, algorithm=cfg.jwt_algorithm))


def decode_access_token(token: str, settings: Settings | None = None) -> str | None:
    """Validate JWT and return the user ID, or None if invalid/expired."""
    cfg = settings or get_settings()
    try:
        decoded = jwt.decode(token, cfg.jwt_secret_key, algorithms=[cfg.jwt_algorithm])
        sub = decoded.get("sub")
        return str(sub) if sub else None
    except jwt.PyJWTError:
        return None


def _extract_token(request: Request) -> str | None:
    auth_header = (request.headers.get("authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        candidate = auth_header[7:].strip()
        if candidate:
            return candidate
    cookie_val = (request.cookies.get(AUTH_COOKIE_NAME) or "").strip()
    return cookie_val or None


def is_https_request(request: Request) -> bool:
    """Detect HTTPS behind reverse proxies such as AWS ALB."""
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return proto == "https" or request.url.scheme == "https"


def set_auth_cookie(response: Response, request: Request, token: str, settings: Settings) -> None:
    """Persist JWT in an HttpOnly SameSite=Lax cookie and clear guest mode cookie."""
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=is_https_request(request),
        max_age=max(900, settings.access_token_expire_minutes * 60),
        path="/",
    )
    response.delete_cookie(key=GUEST_COOKIE_NAME, path="/")


def clear_auth_cookie(response: Response) -> None:
    """Clear the authentication cookie on logout."""
    response.delete_cookie(key=AUTH_COOKIE_NAME, path="/")


def set_guest_cookie(response: Response, request: Request) -> None:
    """Mark the current browser session explicitly as Guest mode."""
    response.delete_cookie(key=AUTH_COOKIE_NAME, path="/")
    response.set_cookie(
        key=GUEST_COOKIE_NAME,
        value="1",
        httponly=False,
        samesite="lax",
        secure=is_https_request(request),
        max_age=60 * 60 * 24,
        path="/",
    )


async def get_optional_current_user(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> User | None:
    """Resolve authenticated User from Bearer token or cookie without failing anonymous calls."""
    token = _extract_token(request)
    if not token:
        return None
    user_id = decode_access_token(token)
    if not user_id:
        return None
    return db.get(User, user_id)


def find_user_by_identifier(db: Session, identifier: str) -> User | None:
    """Find a User by email or username (case-insensitive)."""
    cleaned = identifier.strip().lower()
    if not cleaned:
        return None
    return (
        db.query(User)
        .filter(
            (func.lower(User.email) == cleaned) | (func.lower(User.username) == cleaned)
        )
        .first()
    )


def is_guest_browser_request(request: Request, current_user: User | None) -> bool:
    """Return True when the caller is an explicit unauthenticated Guest browser session."""
    if current_user is not None:
        return False
    return (
        request.headers.get("x-debugmate-guest") == "1"
        or request.cookies.get(GUEST_COOKIE_NAME) == "1"
    )


def resolve_key_scope_id(
    request: Request,
    current_user: User | None,
    *,
    response: Response | None = None,
) -> str | None:
    """Resolve a stable scope ID for user-supplied custom LLM API keys."""
    if current_user is not None:
        return f"user:{current_user.id}"
    cookie_scope = (request.cookies.get(KEY_SCOPE_COOKIE_NAME) or "").strip()
    if cookie_scope and re.fullmatch(r"[A-Za-z0-9_-]{12,64}", cookie_scope):
        return f"session:{cookie_scope}"
    if response is not None:
        new_scope = uuid.uuid4().hex
        response.set_cookie(
            key=KEY_SCOPE_COOKIE_NAME,
            value=new_scope,
            httponly=True,
            samesite="lax",
            secure=is_https_request(request),
            max_age=CUSTOM_KEY_TTL_SECONDS,
            path="/",
        )
        return f"session:{new_scope}"
    return None


async def get_custom_api_keys(
    scope_id: str | None,
    settings: Settings | None = None,
) -> dict[ProviderName, str]:
    """Decrypt and return any custom API keys saved for ``scope_id`` (never logged/returned)."""
    if not scope_id:
        return {}
    cfg = settings or get_settings()
    stored = await get_redis_store().get_json(f"dm:user_keys:{scope_id}")
    if not isinstance(stored, dict):
        return {}

    fernet = _derive_fernet(cfg.jwt_secret_key)
    resolved: dict[ProviderName, str] = {}
    for provider in ("gemini", "openai", "groq"):
        token_str = stored.get(provider)
        if not isinstance(token_str, str) or not token_str:
            continue
        try:
            decrypted = fernet.decrypt(token_str.encode("utf-8")).decode("utf-8").strip()
            if decrypted:
                resolved[provider] = decrypted
        except InvalidToken:
            logger.warning("custom_api_key_decrypt_skipped", provider=provider)
    return resolved


async def save_custom_api_keys(
    scope_id: str,
    updates: dict[ProviderName, str],
    settings: Settings | None = None,
) -> None:
    """Encrypt and store (or clear when empty string) custom provider API keys in Redis/store."""
    cfg = settings or get_settings()
    store = get_redis_store()
    cache_key = f"dm:user_keys:{scope_id}"
    stored = await store.get_json(cache_key)
    payload: dict[str, str] = dict(stored) if isinstance(stored, dict) else {}

    fernet = _derive_fernet(cfg.jwt_secret_key)
    for provider, raw_value in updates.items():
        cleaned = raw_value.strip()
        if cleaned:
            payload[provider] = fernet.encrypt(cleaned.encode("utf-8")).decode("utf-8")
        else:
            payload.pop(provider, None)

    if payload:
        await store.set_json(cache_key, payload, ttl_seconds=CUSTOM_KEY_TTL_SECONDS)
    else:
        await store.delete_keys(cache_key)


async def resolve_scoped_settings(
    request: Request,
    current_user: User | None,
    base_settings: Settings | None = None,
) -> tuple[Settings, dict[ProviderName, Literal["custom", "server", "none"]]]:
    """Return effective Settings overlaid with user-supplied API keys plus non-secret sources."""
    cfg = base_settings or get_settings()
    scope_id = resolve_key_scope_id(request, current_user)
    custom_keys = await get_custom_api_keys(scope_id, cfg)

    env_map: dict[ProviderName, str] = {
        "gemini": cfg.google_api_key,
        "openai": cfg.openai_api_key,
        "groq": cfg.groq_api_key,
    }
    sources: dict[ProviderName, Literal["custom", "server", "none"]] = {}
    for p in ("gemini", "openai", "groq"):
        if custom_keys.get(p):
            sources[p] = "custom"
        elif env_map[p].strip():
            sources[p] = "server"
        else:
            sources[p] = "none"

    if not custom_keys:
        return cfg, sources

    update_fields: dict[str, str] = {}
    if "gemini" in custom_keys:
        update_fields["google_api_key"] = custom_keys["gemini"]
    if "openai" in custom_keys:
        update_fields["openai_api_key"] = custom_keys["openai"]
    if "groq" in custom_keys:
        update_fields["groq_api_key"] = custom_keys["groq"]

    return cfg.model_copy(update=update_fields), sources


def build_provider_health_with_sources(
    effective_settings: Settings,
    sources: dict[ProviderName, Literal["custom", "server", "none"]],
) -> list[ProviderHealthInfo]:
    """Build key-redacted ProviderHealthInfo entries annotated with key source."""
    return [
        ProviderHealthInfo(
            provider="gemini",
            configured=bool(effective_settings.google_api_key.strip()),
            primary_model=effective_settings.gemini_model,
            fast_model=effective_settings.gemini_fast_model,
            source=sources.get("gemini", "none"),
        ),
        ProviderHealthInfo(
            provider="openai",
            configured=bool(effective_settings.openai_api_key.strip()),
            primary_model=effective_settings.openai_model,
            fast_model=effective_settings.openai_fast_model,
            source=sources.get("openai", "none"),
        ),
        ProviderHealthInfo(
            provider="groq",
            configured=bool(effective_settings.groq_api_key.strip()),
            primary_model=effective_settings.groq_model,
            fast_model=effective_settings.groq_fast_model,
            source=sources.get("groq", "none"),
        ),
    ]
