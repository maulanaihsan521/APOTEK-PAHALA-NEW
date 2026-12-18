"""Deteksi dan jalankan backend lokal dari aplikasi desktop."""
from __future__ import annotations

import re
import socket
import sys
import time
from urllib.parse import urlparse

import requests
from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from app.core.async_worker import AsyncRunner
from app.core.config import BACKEND_DIR


class BackendLauncher(QObject):
    ready = Signal(str)
    failed = Signal(str)
    status = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.process: QProcess | None = None
        self._deadline = 0.0
        self._line_buffer = ""
        self._generation = 0
        self._timer = QTimer(self)
        self._timer.setInterval(900)
        self._timer.timeout.connect(self._probe)
        self._base_root = "http://127.0.0.1:8000"
        self._runner = AsyncRunner(self)
        self._probing = False
        self._host = "127.0.0.1"
        self._port = 8000

    @staticmethod
    def is_local(url: str) -> bool:
        try:
            host = (urlparse(url).hostname or "").lower()
        except ValueError:
            return False
        return host in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}

    @staticmethod
    def healthy(url: str, timeout: float = 2.0) -> bool:
        try:
            parsed = urlparse(url)
            root = f"{parsed.scheme or 'http'}://{parsed.netloc or '127.0.0.1:8000'}"
            response = requests.get(f"{root}/api/health", timeout=timeout)
            return response.status_code == 200 and response.json().get("status") == "ok"
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def port_open(host: str = "127.0.0.1", port: int = 8000, timeout: float = 0.35) -> bool:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            return False

    def start(self, api_url: str) -> None:
        parsed = urlparse(api_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 8000
        self._host = host
        self._port = port
        self._base_root = f"{parsed.scheme or 'http'}://{host}:{port}"
        self._generation += 1
        self._probing = False
        self._deadline = time.monotonic() + 30
        self._line_buffer = ""
        self._initial_check()

    def resume(self) -> bool:
        """Periksa kembali proses lokal yang masih menyiapkan basis data."""
        if self.process is None or self.process.state() == QProcess.ProcessState.NotRunning:
            return False
        self._deadline = time.monotonic() + 30
        self.status.emit("Menunggu server lokal...")
        self._timer.start()
        return True

    def _initial_check(self) -> None:
        if self._probing:
            return
        self._probing = True
        root = self._base_root
        generation = self._generation

        def task() -> bool:
            return BackendLauncher.healthy(f"{root}/api", timeout=1.0)

        def ok(is_healthy: bool) -> None:
            if generation != self._generation:
                return
            self._probing = False
            if is_healthy:
                self.status.emit("Backend sudah berjalan.")
                self.ready.emit(root)
            else:
                self._start_local_or_wait()

        def bad(_message: str, _status: int) -> None:
            if generation != self._generation:
                return
            self._probing = False
            self._start_local_or_wait()

        self._runner.submit(task, ok, bad)

    def _start_local_or_wait(self) -> None:
        host = getattr(self, "_host", "127.0.0.1")
        port = getattr(self, "_port", 8000)
        if self.port_open(host, port):
            self.status.emit("Menunggu backend selesai memuat...")
            self._timer.start()
            return
        run_script = BACKEND_DIR / "run.py"
        if not run_script.exists():
            self.failed.emit(
                f"Berkas backend tidak ditemukan di {run_script}. Jalankan backend secara manual."
            )
            return
        if self.process is None:
            self.process = QProcess(self)
            self.process.setWorkingDirectory(str(BACKEND_DIR))
            self.process.setProgram(sys.executable)
            self.process.setArguments(["-B", "-u", "run.py", "--host", host, "--port", str(port)])
            self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
            self.process.readyReadStandardOutput.connect(self._read_output)
            self.process.finished.connect(self._on_process_finished)
            self.process.errorOccurred.connect(self._process_error)
        self.status.emit("Menjalankan backend lokal...")
        self._timer.start()
        self.process.start()

    def _probe(self) -> None:
        if self._probing:
            return
        self._probing = True
        root = self._base_root
        generation = self._generation

        def task() -> bool:
            return BackendLauncher.healthy(f"{root}/api", timeout=1.2)

        def ok(is_healthy: bool) -> None:
            if generation != self._generation:
                return
            self._probing = False
            if is_healthy:
                self._timer.stop()
                self.status.emit("Backend siap digunakan.")
                self.ready.emit(root)
                return
            self._probe_missed()

        def bad(_message: str, _status: int) -> None:
            if generation != self._generation:
                return
            self._probing = False
            self._probe_missed()

        self._runner.submit(task, ok, bad)

    def _probe_missed(self) -> None:
        if time.monotonic() >= self._deadline:
            self._timer.stop()
            self.failed.emit("Server belum siap. Periksa ulang koneksi.")

    def _progress(self, line: str) -> None:
        # Hanya tahap yang dikenali boleh memperpanjang waktu tunggu.
        # Jangan teruskan keluaran mentah seed (bisa memuat kata sandi).
        if not self._timer.isActive():
            return
        stage = re.match(r"\[([1-6])/6\]", line)
        count = re.match(r"(\d+)/(\d+)\s+", line)
        if stage:
            label = ("akun", "obat", "penjualan", "cuaca", "model prediksi", "rekomendasi")
            step = int(stage[1])
            message = f"Menyiapkan {label[step-1]} · tahap {step}/6"
        elif count:
            message = f"Melatih model · {count[1]} dari {count[2]} obat selesai"
        else:
            return
        self._deadline = time.monotonic() + 300
        self.status.emit(message)

    def _read_output(self) -> None:
        if not self.process:
            return
        data = bytes(self.process.readAllStandardOutput()).decode("utf-8", "replace")
        lines = (self._line_buffer + data).split("\n")
        self._line_buffer = lines.pop()
        for line in lines:
            if line.strip():
                self._progress(line.strip())

    def _process_error(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._timer.stop()
            self.failed.emit("Server lokal gagal dijalankan. Periksa instalasi Python.")

    def _on_process_finished(self, code: int, _status) -> None:
        if self._timer.isActive():
            self._timer.stop()
            self._generation += 1
            self._probing = False
            self.failed.emit(f"Server lokal berhenti sebelum siap (kode {code}).")

    def stop(self) -> None:
        self._generation += 1
        self._probing = False
        self._timer.stop()
        if self.process:
            self.process.terminate()
            if not self.process.waitForFinished(1000):
                self.process.kill()
            self.process = None
