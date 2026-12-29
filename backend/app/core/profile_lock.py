"""Cegah operasi profil yang saling menimpa dalam satu layanan desktop."""
from threading import Lock

from fastapi import HTTPException


_profile_lock = Lock()


def exclusive_profile():
    if not _profile_lock.acquire(blocking=False):
        raise HTTPException(409, "Sinkronisasi atau pemeliharaan data masih berjalan. Coba lagi setelah selesai.")
    try:
        yield
    finally:
        _profile_lock.release()
