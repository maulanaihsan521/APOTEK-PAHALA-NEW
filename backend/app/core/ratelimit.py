"""Rate limit sliding-window dalam memori proses (iterasi 2).

Dipakai untuk membatasi percobaan login gagal dan endpoint sensitif yang
mahal/berbahaya (latih semua model, impor, backup/restore). Implementasi
sengaja sederhana tanpa dependensi baru: satu proses backend = satu
penghitung. Konsekuensinya penghitung ter-reset saat backend restart dan
tidak terbagi antar-proses; untuk deployment multi-proses/multi-instance
di belakang reverse proxy, tambahkan rate limit di proxy (lihat
docs/PANDUAN_ROTASI_DAN_IMPOR_2026.md). Alamat IP diambil dari koneksi
langsung (``request.client``); header ``X-Forwarded-For`` tidak dipercaya
karena dapat dipalsukan klien.
"""
from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request


class SlidingWindowLimiter:
    """Penghitung kejadian per kunci dalam jendela waktu bergulir."""

    def __init__(self) -> None:
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, window_seconds: float, now: float) -> deque[float]:
        events = self._events[key]
        cutoff = now - window_seconds
        while events and events[0] <= cutoff:
            events.popleft()
        return events

    def retry_after(self, key: str, limit: int, window_seconds: float) -> int | None:
        """Detik tunggu bila kunci sudah mencapai limit, selain itu None."""
        if limit <= 0:
            return None
        now = time.monotonic()
        with self._lock:
            events = self._prune(key, window_seconds, now)
            if len(events) < limit:
                return None
            return max(1, int(events[0] + window_seconds - now) + 1)

    def record(self, key: str, window_seconds: float) -> None:
        now = time.monotonic()
        with self._lock:
            self._prune(key, window_seconds, now).append(now)

    def clear(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)

    def reset_all(self) -> None:
        with self._lock:
            self._events.clear()


limiter = SlidingWindowLimiter()


def reset_rate_limits() -> None:
    """Kosongkan seluruh penghitung (dipakai pengujian)."""
    limiter.reset_all()


def client_ip(request: Request | None) -> str:
    if request is not None and request.client is not None:
        return request.client.host or "unknown"
    return "unknown"


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def login_limits() -> tuple[int, int, int]:
    """(maks gagal per IP+username, maks gagal per IP, jendela detik)."""
    return (
        _env_int("APOTEK_LOGIN_MAX_FAILURES", 5),
        _env_int("APOTEK_LOGIN_MAX_FAILURES_PER_IP", 20),
        _env_int("APOTEK_LOGIN_WINDOW_SECONDS", 300),
    )


def sensitive_limits() -> tuple[int, int]:
    """(maks aksi sensitif per pengguna, jendela detik)."""
    return (
        _env_int("APOTEK_SENSITIVE_MAX_PER_HOUR", 30),
        _env_int("APOTEK_SENSITIVE_WINDOW_SECONDS", 3600),
    )


def _too_many(retry_after: int) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail=(
            "Terlalu banyak percobaan. Silakan tunggu "
            f"{retry_after} detik lalu coba lagi."
        ),
        headers={"Retry-After": str(retry_after)},
    )


def check_login_allowed(request: Request | None, username: str) -> None:
    """Tolak dengan 429 bila kegagalan login sebelumnya sudah mencapai batas."""
    per_user, per_ip, window = login_limits()
    ip = client_ip(request)
    for key, limit in (
        (f"login-fail:{ip}:{username.strip().lower()}", per_user),
        (f"login-fail-ip:{ip}", per_ip),
    ):
        wait = limiter.retry_after(key, limit, window)
        if wait is not None:
            raise _too_many(wait)


def record_login_failure(request: Request | None, username: str) -> None:
    _, _, window = login_limits()
    ip = client_ip(request)
    limiter.record(f"login-fail:{ip}:{username.strip().lower()}", window)
    limiter.record(f"login-fail-ip:{ip}", window)


def clear_login_failures(request: Request | None, username: str) -> None:
    ip = client_ip(request)
    limiter.clear(f"login-fail:{ip}:{username.strip().lower()}")


def check_sensitive_action(user_id: int, action: str) -> None:
    """Batasi aksi mahal/berbahaya per pengguna (latih, impor, backup, restore)."""
    limit, window = sensitive_limits()
    key = f"sensitive:{action}:{user_id}"
    wait = limiter.retry_after(key, limit, window)
    if wait is not None:
        raise _too_many(wait)
    limiter.record(key, window)
