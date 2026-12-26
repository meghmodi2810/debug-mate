"""Pydantic schemas for Debug Mate authentication and user session state."""

from datetime import datetime

from pydantic import BaseModel, Field


class RegisterRequest(BaseModel):
    """Sign-up payload for creating a persistent Debug Mate account."""

    username: str = Field(min_length=2, max_length=80)
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=6, max_length=128)


class LoginRequest(BaseModel):
    """Sign-in payload supporting email or username."""

    identifier: str = Field(min_length=2, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class UserPublic(BaseModel):
    """Public non-sensitive user representation."""

    id: str
    username: str
    email: str
    created_at: datetime


class AuthStatusResponse(BaseModel):
    """Current session authentication state returned by auth endpoints."""

    authenticated: bool
    user: UserPublic | None = None
    access_token: str | None = None
    guest_mode: bool = False
