"""
============================================================
Auth Router — Register, Login and Demo endpoints
============================================================
Handles user registration (bcrypt-hashed passwords), login
(returns a JWT access token) and one-click guest demo access.
============================================================
"""

import re as _re
import secrets
from datetime import timedelta
from typing import Optional

import bcrypt
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, field_validator
from sqlalchemy.orm import Session

from core.config import settings
from database.session import get_db
from database.models import User
from auth.jwt_handler import create_access_token, get_current_user
from services.dataset_store import GUEST_PREFIX, create_sample_dataset, purge_expired_guests, suggested_questions
from api.rate_limit import auth_limiter, demo_limiter

router = APIRouter()

_USERNAME_RE = _re.compile(r"^[A-Za-z0-9_.\-]+$")


# ── Password Hashing (using bcrypt directly) ─────────────
def hash_password(password: str) -> str:
    """Hash a password using bcrypt."""
    rounds = max(4, min(settings.BCRYPT_ROUNDS, 16))
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=rounds)).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against its bcrypt hash (False for non-password accounts)."""
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except ValueError:
        # Guest accounts have no password hash; over-long input is simply invalid
        return False


# ── Request / Response Schemas ────────────────────────────
class RegisterRequest(BaseModel):
    username: str
    email: str
    password: str

    @field_validator("password")
    @classmethod
    def password_min_length(cls, v: str) -> str:
        """SDL-1.1: Enforce minimum password length of 6 characters."""
        if len(v) < 6:
            raise ValueError("Password must be at least 6 characters long")
        if len(v.encode("utf-8")) > 72:
            raise ValueError("Password must be at most 72 bytes long")
        return v

    @field_validator("email")
    @classmethod
    def email_format(cls, v: str) -> str:
        """SDL-1.4: Enforce a valid email format using regex."""
        v = v.strip()
        pattern = r"^[a-zA-Z0-9_.+\-]+@[a-zA-Z0-9\-]+\.[a-zA-Z0-9\-.]+$"
        if len(v) > 100 or not _re.match(pattern, v):
            raise ValueError("Invalid email format")
        return v

    @field_validator("username")
    @classmethod
    def username_non_empty(cls, v: str) -> str:
        """SDL-1.3: Username must not be empty or whitespace-only."""
        if not v or not v.strip():
            raise ValueError("Username must not be empty")
        v = v.strip()
        if not 3 <= len(v) <= 50:
            raise ValueError("Username must be 3–50 characters long")
        if not _USERNAME_RE.match(v):
            raise ValueError("Username may only contain letters, numbers, '.', '_' and '-'")
        if v.lower().startswith(GUEST_PREFIX):
            raise ValueError("Usernames starting with 'guest_' are reserved")
        return v


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class DemoResponse(TokenResponse):
    dataset_id: Optional[str] = None
    suggestions: list[str] = []


class UserResponse(BaseModel):
    id: int
    username: str
    email: str
    is_guest: bool = False


# ── Endpoints ─────────────────────────────────────────────

@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(auth_limiter)],
)
def register(req: RegisterRequest, db: Session = Depends(get_db)):
    """Register a new user account and return a JWT."""
    if db.query(User).filter(User.username == req.username).first():
        raise HTTPException(status_code=400, detail="Username already taken")
    if db.query(User).filter(User.email == req.email).first():
        raise HTTPException(status_code=400, detail="Email already registered")

    user = User(
        username=req.username,
        email=req.email,
        hashed_password=hash_password(req.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token(data={"sub": user.username})
    return TokenResponse(access_token=token)


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(auth_limiter)])
def login(req: LoginRequest, db: Session = Depends(get_db)):
    """Authenticate user and return a JWT."""
    user = None
    if 0 < len(req.username) <= 100:
        user = db.query(User).filter(User.username == req.username).first()
    if not user or not verify_password(req.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid username or password")

    token = create_access_token(data={"sub": user.username})
    return TokenResponse(access_token=token)


@router.post("/demo", response_model=DemoResponse, dependencies=[Depends(demo_limiter)])
def demo_login(db: Session = Depends(get_db)):
    """
    One-click demo: create a temporary guest account pre-loaded with a
    sample dataset. Guest accounts and their data are deleted after
    GUEST_TTL_HOURS.
    """
    if not settings.DEMO_MODE_ENABLED:
        raise HTTPException(status_code=404, detail="Demo mode is disabled")

    purge_expired_guests(db)

    username = f"{GUEST_PREFIX}{secrets.token_hex(4)}"
    user = User(
        username=username,
        email=f"{username}@guest.aether.local",
        hashed_password="!",  # not a bcrypt hash → password login impossible
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    dataset = create_sample_dataset(db, user, "retail_sales")
    token = create_access_token(
        data={"sub": user.username},
        expires_delta=timedelta(hours=settings.GUEST_TTL_HOURS),
    )
    return DemoResponse(
        access_token=token,
        dataset_id=str(dataset.id),
        suggestions=suggested_questions(dataset),
    )


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    """Return the currently authenticated user's profile."""
    return UserResponse(
        id=current_user.id,
        username=current_user.username,
        email=current_user.email,
        is_guest=current_user.username.startswith(GUEST_PREFIX),
    )
