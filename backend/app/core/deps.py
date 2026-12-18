"""Dependency autentikasi dan otorisasi role.

Iterasi 2: token ditolak bila ``jti``-nya ada di daftar cabut (logout) atau
``ver``-nya tidak sama dengan ``users.token_version`` (ganti kata sandi /
reset oleh Admin / penonaktifan menaikkan versi). Token lama tanpa
``jti``/``ver`` diperlakukan sebagai versi 0 sehingga tetap berlaku sampai
pengguna logout atau mengganti kata sandi pertama kali sesudah upgrade.
"""
from __future__ import annotations

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import decode_token
from app.database.database import get_db
from app.models.models import RevokedToken, User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")

_CREDENTIALS_ERROR = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Sesi Anda telah berakhir. Silakan masuk kembali.",
    headers={"WWW-Authenticate": "Bearer"},
)


def get_current_user_with_payload(
    token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)
) -> tuple[User, dict]:
    try:
        payload = decode_token(token)
        username = payload.get("sub")
    except jwt.PyJWTError as exc:
        raise _CREDENTIALS_ERROR from exc
    if not username:
        raise _CREDENTIALS_ERROR
    user = db.scalar(select(User).where(User.username == username))
    if user is None or not user.is_active:
        raise _CREDENTIALS_ERROR
    try:
        token_version = int(payload.get("ver") or 0)
    except (TypeError, ValueError):
        raise _CREDENTIALS_ERROR
    if token_version != int(user.token_version or 0):
        raise _CREDENTIALS_ERROR
    jti = payload.get("jti")
    if jti and db.get(RevokedToken, str(jti)) is not None:
        raise _CREDENTIALS_ERROR
    return user, payload


def get_current_user(
    pair: tuple[User, dict] = Depends(get_current_user_with_payload),
) -> User:
    return pair[0]


def require_admin(user: User = Depends(get_current_user)) -> User:
    if not user.role or user.role.name != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Akses ditolak. Fitur ini hanya tersedia untuk Admin.",
        )
    return user
