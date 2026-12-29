"""Klien HTTP untuk backend FastAPI Apotek Pahala."""
from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote

import requests

from app.core.config import DEFAULT_API_BASE, PREFS


class _BackupUpload:
    """Multipart berukuran pasti agar requests tidak menyalin ZIP besar ke RAM."""
    def __init__(self, stream, suffix):
        self.stream = stream
        self.boundary = uuid.uuid4().hex
        self.header = (
            f'--{self.boundary}\r\nContent-Disposition: form-data; name="file"; '
            f'filename="backup{suffix}"\r\nContent-Type: application/octet-stream\r\n\r\n'
        ).encode()
        self.footer = f"\r\n--{self.boundary}--\r\n".encode()
        self.size = len(self.header) + Path(stream.name).stat().st_size + len(self.footer)

    def __len__(self):
        return self.size

    def __iter__(self):
        yield self.header
        while chunk := self.stream.read(1024 * 1024):
            yield chunk
        yield self.footer


class ApiError(RuntimeError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


def _extract_filename(header: str | None, fallback: str) -> str:
    if not header:
        return fallback
    match = re.search(r"filename\*=UTF-8''([^;]+)", header, re.IGNORECASE)
    if match:
        return unquote(match.group(1).strip())
    match = re.search(r"filename=\"?([^\";]+)\"?", header, re.IGNORECASE)
    if match:
        return unquote(match.group(1).strip())
    return fallback


def _detail_message(payload: Any) -> str:
    if isinstance(payload, dict):
        detail = payload.get("detail")
        if isinstance(detail, str):
            return detail
        if isinstance(detail, list):
            parts = []
            for item in detail:
                if isinstance(item, dict):
                    location = ".".join(str(part) for part in item.get("loc", []) if part not in {"body", "query"})
                    message = str(item.get("msg", "Nilai tidak valid"))
                    parts.append(f"{location}: {message}" if location else message)
                else:
                    parts.append(str(item))
            return "; ".join(parts) or "Permintaan tidak valid."
        message = payload.get("message")
        if isinstance(message, str):
            return message
    if isinstance(payload, str) and payload.strip():
        return payload.strip()
    return "Permintaan tidak dapat diproses oleh server."


class ApiClient:
    def __init__(self, base_url: str | None = None) -> None:
        self.base_url = (base_url or PREFS.base_url or DEFAULT_API_BASE).rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json", "User-Agent": "ApotekPahala-Desktop/1.0"})
        self.token = PREFS.token
        self.on_unauthorized: Callable[[], None] | None = None
        if self.token:
            self.session.headers["Authorization"] = f"Bearer {self.token}"

    # -- utilitas -------------------------------------------------------
    def set_base_url(self, value: str) -> None:
        self.base_url = value.strip().rstrip("/") or DEFAULT_API_BASE
        PREFS.base_url = self.base_url

    @property
    def server_root(self) -> str:
        if self.base_url.endswith("/api"):
            return self.base_url[:-4]
        return self.base_url

    def set_token(self, token: str | None) -> None:
        self.token = token or ""
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"
        else:
            self.session.headers.pop("Authorization", None)

    def _url(self, path: str) -> str:
        if path.startswith("http://") or path.startswith("https://"):
            return path
        if path == "/health":
            return f"{self.server_root}/health"
        if not path.startswith("/"):
            path = "/" + path
        if path.startswith("/api/"):
            return f"{self.server_root}{path}"
        return f"{self.base_url}{path}"

    def _handle(self, response: requests.Response) -> Any:
        if response.status_code == 401:
            if self.on_unauthorized:
                self.on_unauthorized()
            raise ApiError("Sesi Anda berakhir. Silakan masuk kembali.", 401)
        if response.status_code >= 400:
            try:
                payload = response.json()
            except ValueError:
                payload = response.text
            raise ApiError(_detail_message(payload), response.status_code)
        if response.status_code == 204:
            return None
        if "application/json" in response.headers.get("Content-Type", ""):
            return response.json()
        try:
            return response.json()
        except ValueError:
            return response.text

    # Endpoint tulis yang mengubah isi Ringkasan (penjualan, stok, obat, impor, model).
    _OPERATIONAL_WRITE_PREFIXES = (
        "/sales",
        "/imports/commit",
        "/inventory",
        "/medicines",
        "/predictions/run",
        "/predictions/train-all",
        "/procurement",
        "/settings/database/restore",
    )
    _OPERATIONAL_WRITE_EXCLUDED = ("/procurement/simulate",)

    @classmethod
    def _is_operational_write(cls, method: str, path: str) -> bool:
        if method.upper() in {"GET", "HEAD", "OPTIONS"}:
            return False
        clean = path.split("?", 1)[0]
        if not clean.startswith("/"):
            clean = "/" + clean
        if clean.startswith("/api/"):
            clean = clean[4:]
        if any(clean == p or clean.startswith(p + "/") for p in cls._OPERATIONAL_WRITE_EXCLUDED):
            return False
        return any(
            clean == p or clean.startswith(p + "/")
            for p in cls._OPERATIONAL_WRITE_PREFIXES
        )

    def _request(self, method: str, path: str, timeout: float = 45, **kwargs: Any) -> Any:
        try:
            response = self.session.request(method, self._url(path), timeout=timeout, **kwargs)
        except requests.exceptions.ConnectionError as exc:
            raise ApiError(
                "Tidak dapat terhubung ke server Apotek Pahala. Pastikan backend berjalan di "
                f"{self.server_root}.",
                0,
            ) from exc
        except requests.exceptions.Timeout as exc:
            raise ApiError("Server tidak merespons tepat waktu. Coba lagi beberapa saat.", 0) from exc
        except requests.exceptions.RequestException as exc:
            raise ApiError(f"Gagal menghubungi server: {exc}", 0) from exc
        result = self._handle(response)
        if self._is_operational_write(method, path):
            from app.core.events import EVENTS
            EVENTS.operational_changed.emit()
        return result

    # -- metode HTTP ----------------------------------------------------
    def get(self, path: str, params: dict | None = None, timeout: float = 45) -> Any:
        return self._request("GET", path, params=params, timeout=timeout)

    def post(self, path: str, json: dict | None = None, timeout: float = 90) -> Any:
        return self._request("POST", path, json=json, timeout=timeout)

    def put(self, path: str, json: dict | None = None, timeout: float = 45) -> Any:
        return self._request("PUT", path, json=json, timeout=timeout)

    def patch(self, path: str, json: dict | None = None, timeout: float = 45) -> Any:
        return self._request("PATCH", path, json=json, timeout=timeout)

    def delete(self, path: str, timeout: float = 45) -> Any:
        return self._request("DELETE", path, timeout=timeout)

    def post_form(self, path: str, data: dict, files: dict | None = None, timeout: float = 90) -> Any:
        return self._request("POST", path, data=data, files=files, timeout=timeout)

    # -- autentikasi ----------------------------------------------------
    def login(self, username: str, password: str) -> dict:
        payload = self._request(
            "POST",
            "/auth/login",
            data={"username": username.strip(), "password": password},
            timeout=20,
        )
        token = payload.get("access_token", "")
        self.set_token(token)
        return payload

    def me(self) -> dict:
        return self._request("GET", "/auth/me", timeout=15)

    def health(self, timeout: float = 5, base_url: str | None = None) -> dict:
        """Periksa kesehatan server tanpa mengirim token sesi.

        ``base_url`` menguji alamat calon server (mis. dari dialog ganti
        server) tanpa mengubah alamat aktif dan tanpa header Authorization,
        sehingga token pengguna tidak pernah terkirim ke alamat baru yang
        belum terverifikasi. Respons calon server juga divalidasi sebagai
        payload health Apotek Pahala sebelum diterima.
        """
        root = self.server_root
        if base_url:
            candidate = base_url.strip().rstrip("/")
            root = candidate[:-4] if candidate.endswith("/api") else candidate
        try:
            response = requests.get(
                f"{root}/health",
                headers={"Accept": "application/json", "User-Agent": "ApotekPahala-Desktop/1.0"},
                timeout=timeout,
            )
        except requests.exceptions.ConnectionError as exc:
            raise ApiError(
                "Tidak dapat terhubung ke server Apotek Pahala. Pastikan backend berjalan di "
                f"{root}.",
                0,
            ) from exc
        except requests.exceptions.Timeout as exc:
            raise ApiError("Server tidak merespons tepat waktu. Coba lagi beberapa saat.", 0) from exc
        except requests.exceptions.RequestException as exc:
            raise ApiError(f"Gagal menghubungi server: {exc}", 0) from exc
        if base_url:
            # Jangan picu on_unauthorized untuk alamat yang belum terverifikasi.
            if response.status_code >= 400:
                try:
                    payload = response.json()
                except ValueError:
                    payload = response.text
                raise ApiError(_detail_message(payload), response.status_code)
            try:
                payload = response.json()
            except ValueError:
                payload = None
            if not isinstance(payload, dict) or payload.get("status") != "ok":
                raise ApiError(
                    "Alamat tersebut merespons, tetapi bukan server Apotek Pahala yang valid.",
                    response.status_code,
                )
            return payload
        return self._handle(response)

    def logout_remote(self) -> None:
        try:
            self._request("POST", "/auth/logout", timeout=8)
        except ApiError:
            pass

    def clear_session(self, forget_token: bool = True) -> None:
        self.set_token("")
        if forget_token:
            PREFS.token = ""

    # -- unduhan & unggahan --------------------------------------------
    def download(self, path: str, fallback_name: str, params: dict | None = None) -> tuple[bytes, str]:
        try:
            response = self.session.get(self._url(path), params=params, timeout=120)
        except requests.exceptions.RequestException as exc:
            raise ApiError("Unduhan gagal: koneksi ke server terputus.") from exc
        if response.status_code >= 400:
            try:
                payload = response.json()
            except ValueError:
                payload = response.text
            raise ApiError(_detail_message(payload), response.status_code)
        name = _extract_filename(response.headers.get("Content-Disposition"), fallback_name)
        return response.content, name

    def upload(self, path: str, file_path: str | Path, fields: dict | None = None, timeout: float = 180) -> Any:
        source = Path(file_path)
        try:
            with source.open("rb") as handle:
                if path.split("?")[0] == "/settings/database/restore" and not fields:
                    body = _BackupUpload(handle, source.suffix.lower())
                    return self._request("POST", path, data=body, timeout=timeout, headers={
                        "Content-Type": f"multipart/form-data; boundary={body.boundary}"
                    })
                files = {"file": (source.name, handle, "application/octet-stream")}
                return self._request("POST", path, data=fields or {}, files=files, timeout=timeout)
        except OSError as exc:
            raise ApiError(f"Berkas tidak dapat dibaca: {exc}") from exc


def save_download(content: bytes, target_dir: Path, suggested_name: str) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / suggested_name
    stem, suffix = target.stem, target.suffix
    counter = 2
    while target.exists():
        target = target_dir / f"{stem} ({counter}){suffix}"
        counter += 1
    target.write_bytes(content)
    return target
