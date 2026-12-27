from __future__ import annotations

from datetime import UTC, datetime
import hashlib
from hmac import compare_digest
from secrets import token_urlsafe
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models import AuthToken, User, UserProfile
from app.schemas import (
    EvalTokenRequest,
    LoginRequest,
    RegisterRequest,
)


def _hash_password(password: str, salt: str) -> str:
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        120_000,
    )
    return digest.hex()


def password_hash(password: str) -> str:
    salt = token_urlsafe(16)
    return f"{salt}${_hash_password(password, salt)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, expected = stored.split("$", 1)
    except ValueError:
        return False
    return compare_digest(_hash_password(password, salt), expected)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_token(db: Session, user_id: str) -> str:
    token = token_urlsafe(32)
    db.add(
        AuthToken(
            token_hash=_token_hash(token),
            user_id=user_id,
            created_at=datetime.now(UTC),
        )
    )
    db.commit()
    return token


def authenticate(db: Session, authorization: str | None) -> User:
    if authorization is None or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = authorization[7:].strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    auth_token = db.get(AuthToken, _token_hash(token))
    if auth_token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if auth_token.expires_at is not None and auth_token.expires_at <= datetime.now(UTC):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Expired bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user = db.get(User, auth_token.user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def create_eval_token(db: Session, request: EvalTokenRequest) -> str:
    user = User(
        id=uuid4().hex,
        email=f"eval-{uuid4().hex}@example.invalid",
        password_hash="",
        created_at=datetime.now(UTC),
    )
    db.add(user)
    db.flush()
    db.add(
        UserProfile(
            user_id=user.id,
            name="Evaluation User",
            diet=request.diet,
            allergens=request.allergens,
            city=request.city,
            default_budget=request.budget,
            address="",
        )
    )
    db.commit()
    return issue_token(db, user.id)


def register(db: Session, request: RegisterRequest) -> str:
    email = request.email.strip().lower()
    if db.query(User).filter(User.email == email).first() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )
    user = User(
        id=uuid4().hex,
        email=email,
        password_hash=password_hash(request.password),
        created_at=datetime.now(UTC),
    )
    db.add(user)
    db.flush()
    db.add(
        UserProfile(
            user_id=user.id,
            name=request.name.strip(),
            diet=request.diet,
            allergens=request.allergens,
            city=request.city,
            default_budget=request.budget,
            address="",
        )
    )
    db.commit()
    return issue_token(db, user.id)


def login(db: Session, request: LoginRequest) -> str:
    user = (
        db.query(User)
        .filter(User.email == request.email.strip().lower())
        .first()
    )
    if user is None or not verify_password(request.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    return issue_token(db, user.id)
