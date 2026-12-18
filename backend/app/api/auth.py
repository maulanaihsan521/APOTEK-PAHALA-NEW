"""Autentikasi, profil, dan perubahan password.

Iterasi 2:
- Login gagal dibatasi rate limit per IP+username dan per IP (HTTP 429).
- Logout mencabut token yang dipakai (daftar cabut per ``jti``); token lain
  milik pengguna yang sama tetap berlaku.
- Ganti kata sandi menaikkan ``token_version`` sehingga seluruh token lama
  ditolak; respons menyertakan token baru untuk sesi ini (field tambahan,
  klien lama yang mengabaikannya akan diminta masuk kembali).
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_current_user_with_payload
from app.core.ratelimit import (
    check_login_allowed,
    clear_login_failures,
    record_login_failure,
)
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    create_access_token,
    hash_password,
    verify_password,
)
from app.database.database import get_db
from app.models.models import RevokedToken, User
from app.schemas.schemas import PasswordChange, Token, UserOut
from app.services.activity_service import log_activity

router = APIRouter(prefix="/auth", tags=["Autentikasi"])


def user_payload(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "full_name": user.full_name,
        "email": user.email,
        "role": user.role.name if user.role else "",
        "is_active": user.is_active,
        "theme": user.theme,
        "font_scale": user.font_scale,
    }


def _issue_token(user: User) -> str:
    return create_access_token(
        user.username,
        user.role.name if user.role else "petugas",
        token_version=int(user.token_version or 0),
    )


@router.post("/login", response_model=Token, summary="Masuk ke aplikasi")
def login(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    username = form_data.username.strip()
    check_login_allowed(request, username)
    user = db.scalar(select(User).where(User.username == username))
    # Verifikasi tetap dijalankan terhadap hash boneka bila akun tidak ada
    # agar waktu respons tidak membocorkan keberadaan username.
    password_ok = verify_password(
        form_data.password, user.password_hash if user else DUMMY_PASSWORD_HASH
    )
    if not user or not password_ok:
        record_login_failure(request, username)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Nama pengguna atau password salah.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        record_login_failure(request, username)
        raise HTTPException(status_code=403, detail="Akun Anda dinonaktifkan. Hubungi Admin.")
    clear_login_failures(request, username)
    user.last_login = datetime.now(timezone.utc).replace(tzinfo=None)
    log_activity(db, user, "login", f"{user.full_name} masuk ke aplikasi.", "user", user.id)
    db.commit()
    return {"access_token": _issue_token(user), "token_type": "bearer", "user": user_payload(user)}


@router.get("/me", response_model=UserOut, summary="Profil pengguna aktif")
def me(user: User = Depends(get_current_user)):
    return user_payload(user)


@router.post("/change-password", summary="Ganti password")
def change_password(
    payload: PasswordChange,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # Kegagalan verifikasi kata sandi lama ikut dibatasi seperti login,
    # agar token curian tidak bisa dipakai menebak kata sandi tanpa batas.
    check_login_allowed(request, user.username)
    if not verify_password(payload.old_password, user.password_hash):
        record_login_failure(request, user.username)
        raise HTTPException(status_code=400, detail="Password lama tidak sesuai.")
    if payload.old_password == payload.new_password:
        raise HTTPException(status_code=400, detail="Password baru harus berbeda dari password lama.")
    clear_login_failures(request, user.username)
    user.password_hash = hash_password(payload.new_password)
    # Cabut seluruh token lama (termasuk token permintaan ini).
    user.token_version = int(user.token_version or 0) + 1
    log_activity(db, user, "account", "Password akun diperbarui.", "user", user.id)
    db.commit()
    return {
        "message": "Password berhasil diperbarui. Sesi lain telah dikeluarkan.",
        "access_token": _issue_token(user),
        "token_type": "bearer",
    }


@router.post("/logout", summary="Keluar aplikasi")
def logout(
    pair: tuple[User, dict] = Depends(get_current_user_with_payload),
    db: Session = Depends(get_db),
):
    user, payload = pair
    jti = payload.get("jti")
    if jti:
        expires_at = None
        if payload.get("exp"):
            expires_at = datetime.fromtimestamp(
                int(payload["exp"]), tz=timezone.utc
            ).replace(tzinfo=None)
        if db.get(RevokedToken, str(jti)) is None:
            db.add(RevokedToken(jti=str(jti), user_id=user.id, expires_at=expires_at))
        # Pembersihan oportunistik baris cabut yang sudah kedaluwarsa.
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        db.execute(
            delete(RevokedToken).where(
                RevokedToken.expires_at.is_not(None),
                RevokedToken.expires_at < now,
            )
        )
    else:
        # Token lama tanpa jti tidak bisa dicabut satu per satu; naikkan
        # versi agar token itu (dan sesi lama lain) benar-benar mati.
        user.token_version = int(user.token_version or 0) + 1
    log_activity(db, user, "logout", f"{user.full_name} keluar dari aplikasi.", "user", user.id)
    db.commit()
    return {"message": "Berhasil keluar."}
