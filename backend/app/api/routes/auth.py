"""Authentication routes (register, login, logout, guest session, current user)."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.models import User
from app.database.session import get_db
from app.schemas.auth import AuthStatusResponse, LoginRequest, RegisterRequest, UserPublic
from app.services.auth_service import (
    clear_auth_cookie,
    create_access_token,
    find_user_by_identifier,
    get_optional_current_user,
    hash_password,
    is_guest_browser_request,
    set_auth_cookie,
    set_guest_cookie,
    validate_registration_fields,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _to_public_user(user: User) -> UserPublic:
    return UserPublic(
        id=user.id,
        username=user.username,
        email=user.email,
        created_at=user.created_at,
    )


@router.get("/me", response_model=AuthStatusResponse, summary="Inspect current login session")
async def auth_me(
    request: Request,
    current_user: Annotated[User | None, Depends(get_optional_current_user)],
) -> AuthStatusResponse:
    """Return authenticated user profile or current Guest status."""
    if current_user is not None:
        return AuthStatusResponse(
            authenticated=True,
            user=_to_public_user(current_user),
            guest_mode=False,
        )
    return AuthStatusResponse(
        authenticated=False,
        user=None,
        guest_mode=is_guest_browser_request(request, None),
    )


@router.post(
    "/register",
    response_model=AuthStatusResponse,
    status_code=201,
    summary="Create account",
)
async def register_user(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> AuthStatusResponse:
    """Register a new Debug Mate user, hash password cleanly, and set auth session cookie."""
    clean_name, clean_email = validate_registration_fields(
        payload.username, payload.email, payload.password
    )

    existing_email = (
        db.query(User).filter(func.lower(User.email) == clean_email).first()
    )
    if existing_email is not None:
        raise HTTPException(status_code=409, detail="An account with that email already exists.")

    existing_name = (
        db.query(User).filter(func.lower(User.username) == clean_name.lower()).first()
    )
    if existing_name is not None:
        raise HTTPException(status_code=409, detail="That name is already taken. Try another.")

    user = User(
        username=clean_name,
        email=clean_email,
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    cfg = get_settings()
    token = create_access_token(user, cfg)
    set_auth_cookie(response, request, token, cfg)
    return AuthStatusResponse(
        authenticated=True,
        user=_to_public_user(user),
        access_token=token,
        guest_mode=False,
    )


@router.post("/login", response_model=AuthStatusResponse, summary="Sign in with email or name")
async def login_user(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> AuthStatusResponse:
    """Authenticate an existing Debug Mate user and set an HttpOnly JWT cookie."""
    user = find_user_by_identifier(db, payload.identifier)
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email/name or password.")

    cfg = get_settings()
    token = create_access_token(user, cfg)
    set_auth_cookie(response, request, token, cfg)
    return AuthStatusResponse(
        authenticated=True,
        user=_to_public_user(user),
        access_token=token,
        guest_mode=False,
    )


@router.post("/guest", response_model=AuthStatusResponse, summary="Continue in Guest mode")
async def enter_guest_mode(request: Request, response: Response) -> AuthStatusResponse:
    """Explicitly enter transient Guest mode (Quick check only, max 10 files, no DB storage)."""
    set_guest_cookie(response, request)
    return AuthStatusResponse(authenticated=False, user=None, guest_mode=True)


@router.post("/logout", response_model=AuthStatusResponse, summary="Sign out of Debug Mate")
async def logout_user(response: Response) -> AuthStatusResponse:
    """Clear auth cookie and return unauthenticated status."""
    clear_auth_cookie(response)
    return AuthStatusResponse(authenticated=False, user=None, guest_mode=False)
