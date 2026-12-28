from __future__ import annotations

from datetime import UTC, datetime, timedelta
import hashlib
import os
import smtplib
from email.message import EmailMessage
from hmac import compare_digest
from secrets import token_urlsafe
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models import AuthToken, PasswordResetToken, User, UserProfile
from app.schemas import (
    EvalTokenRequest,
    LoginRequest,
    ForgotPasswordRequest,
    RegisterRequest,
    ResetPasswordRequest,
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
            expires_at=datetime.now(UTC) + timedelta(hours=24),
        )
    )
    db.commit()
    return token


def revoke_token(db: Session, authorization: str | None) -> bool:
    if authorization is None or not authorization.lower().startswith("bearer "):
        return False
    token = authorization[7:].strip()
    if not token:
        return False
    auth_token = db.get(AuthToken, _token_hash(token))
    if auth_token is None:
        return False
    db.delete(auth_token)
    db.commit()
    return True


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
    now = datetime.now(UTC)
    if auth_token.expires_at is None:
        created_at = auth_token.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        expires_at = created_at + timedelta(hours=24)
        auth_token.expires_at = expires_at
        db.commit()
    else:
        expires_at = auth_token.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
    if expires_at <= now:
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


def create_password_reset(db: Session, request: ForgotPasswordRequest) -> str | None:
    email = request.email.strip().lower()
    user = db.query(User).filter(User.email == email).first()
    if user is None:
        return None

    now = datetime.now(UTC)
    (
        db.query(PasswordResetToken)
        .filter(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
        .update(
            {PasswordResetToken.used_at: now},
            synchronize_session=False,
        )
    )
    raw_token = token_urlsafe(32)
    db.add(
        PasswordResetToken(
            token_hash=_token_hash(raw_token),
            user_id=user.id,
            created_at=now,
            expires_at=now + timedelta(minutes=15),
            used_at=None,
        )
    )
    db.commit()
    return raw_token


def reset_password(db: Session, request: ResetPasswordRequest) -> bool:
    now = datetime.now(UTC)
    token_hash = _token_hash(request.token)
    reset = db.get(PasswordResetToken, token_hash)
    if reset is None:
        return False
    expires_at = reset.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if (
        reset.used_at is not None
        or expires_at <= now
    ):
        return False

    user = db.get(User, reset.user_id)
    if user is None:
        return False
    reserved = (
        db.query(PasswordResetToken)
        .filter(
            PasswordResetToken.token_hash == token_hash,
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.expires_at > now,
        )
        .update(
            {PasswordResetToken.used_at: now},
            synchronize_session=False,
        )
    )
    if reserved != 1:
        return False
    try:
        user.password_hash = password_hash(request.password)
        db.query(AuthToken).filter(AuthToken.user_id == user.id).delete(
            synchronize_session=False
        )
        db.commit()
        return True
    except Exception:
        db.rollback()
        return False


def invalidate_password_reset(db: Session, raw_token: str) -> None:
    reset = db.get(PasswordResetToken, _token_hash(raw_token))
    if reset is None or reset.used_at is not None:
        return
    reset.used_at = datetime.now(UTC)
    db.commit()


def send_password_reset_email(email: str, raw_token: str) -> None:
    host = os.getenv("SMTP_HOST")
    if not host:
        raise RuntimeError("SMTP_HOST is not configured")

    base_url = os.getenv(
        "PASSWORD_RESET_URL_BASE",
        "http://localhost:5173/?reset_token=",
    )
    reset_url = f"{base_url}{raw_token}"
    message = EmailMessage()
    message["Subject"] = "Twiggy Genie password reset"
    message["From"] = os.getenv("SMTP_FROM", "no-reply@twiggy.local")
    message["To"] = email
    message.set_content(
        "Use this one-time link to reset your Twiggy Genie password:\n\n"
        f"{reset_url}\n\n"
        "This link expires in 15 minutes."
    )

    port = int(os.getenv("SMTP_PORT", "587"))
    use_tls = os.getenv("SMTP_USE_TLS", "true").lower() == "true"
    username = os.getenv("SMTP_USER")
    password = os.getenv("SMTP_PASSWORD")
    with smtplib.SMTP(host, port, timeout=10) as smtp:
        if use_tls:
            smtp.starttls()
        if username:
            smtp.login(username, password or "")
        smtp.send_message(message)


def verify_password_reset_email_service() -> None:
    host = os.getenv("SMTP_HOST")
    if not host:
        raise RuntimeError("SMTP_HOST is not configured")

    port = int(os.getenv("SMTP_PORT", "587"))
    use_tls = os.getenv("SMTP_USE_TLS", "true").lower() == "true"
    username = os.getenv("SMTP_USER")
    password = os.getenv("SMTP_PASSWORD")
    with smtplib.SMTP(host, port, timeout=10) as smtp:
        if use_tls:
            smtp.starttls()
        if username:
            smtp.login(username, password or "")
