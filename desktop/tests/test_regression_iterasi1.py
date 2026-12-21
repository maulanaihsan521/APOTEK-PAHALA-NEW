"""Regression test headless iterasi-1 desktop Apotek Pahala.

Jalankan dari folder desktop:
    QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -v

Membuktikan perbaikan:
1. Menu pengguna topbar tidak lagi NameError (QLabel terimpor).
2. Dialog ganti server tidak TypeError dan tidak mengirim token sesi ke
   alamat calon server; alamat aktif hanya berubah setelah uji berhasil.
3. BackendLauncher._probe terdefinisi sekali dan berjalan async
   (tidak memblokir thread UI).
4. Layar login bersih: tanpa tombol isi otomatis/prefill kredensial,
   narasi data generasi terkini (kasir harian KZ + Open-Meteo).
5. Label akurasi menjadi "akurasi indikatif" (100% - WAPE).
"""
from __future__ import annotations

import ast
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("XDG_CONFIG_HOME", tempfile.mkdtemp(prefix="apotek-test-config-"))

DESKTOP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DESKTOP_DIR))

import requests  # noqa: E402
from PySide6.QtCore import QPoint, QTimer  # noqa: E402
from PySide6.QtGui import QAction  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget  # noqa: E402

import app.core.api as api_module  # noqa: E402
import app.main as main_module  # noqa: E402
from app.components.dialogs import ServerDialog  # noqa: E402
from app.core.api import ApiClient, ApiError  # noqa: E402
from app.core.async_worker import AsyncRunner  # noqa: E402
from app.core.backend import BackendLauncher  # noqa: E402
from app.main import AppShell  # noqa: E402
from app.pages.login import LoginPage  # noqa: E402

APP = QApplication.instance() or QApplication([])
APP.setOrganizationName("ApotekPahalaTest")
APP.setApplicationName("DesktopRegressionTest")


def spin_until(predicate, timeout_s: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        APP.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    APP.processEvents()
    return predicate()


def make_api() -> ApiClient:
    api = ApiClient(base_url="http://127.0.0.1:8000/api")
    api.set_token("token-uji-bukan-rahasia")
    return api


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.headers = {"Content-Type": "application/json"}
        self.text = ""

    def json(self):
        return self._payload


class StructureTest(unittest.TestCase):
    def test_probe_defined_once(self):
        source = (DESKTOP_DIR / "app/core/backend.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        probes = [
            node.name
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "_probe"
        ]
        self.assertEqual(len(probes), 1, "_probe harus terdefinisi tepat sekali")

    def test_main_imports_qlabel(self):
        self.assertTrue(hasattr(main_module, "QLabel"))
        self.assertTrue(hasattr(main_module, "QWidgetAction"))


class UserMenuTest(unittest.TestCase):
    def test_shell_constructs_and_user_menu_opens(self):
        api = make_api()
        runner = AsyncRunner()
        shell = AppShell(
            api,
            runner,
            {"full_name": "Pengguna Uji", "username": "pengguna-uji", "role": "admin"},
        )
        self.addCleanup(shell.deleteLater)
        self.addCleanup(shell.stop_timers)

        captured = {}

        class FakeMenu(QWidget):
            def __init__(self, parent=None):
                super().__init__(parent)
                self.items = []

            def addAction(self, *args):  # noqa: N802 - meniru API QMenu
                if len(args) == 1:
                    self.items.append(args[0])
                    return args[0]
                action = QAction(args[1], self)
                self.items.append(action)
                return action

            def addSeparator(self):  # noqa: N802
                return None

            def exec(self, position=None):
                captured["menu"] = self
                return None

        with mock.patch.object(main_module, "QMenu", FakeMenu):
            # Jalur yang dulu crash NameError karena QLabel tidak diimpor.
            shell._open_user_menu(QPoint(10, 10))

        menu = captured["menu"]
        texts = [a.text() for a in menu.items if isinstance(a, QAction)]
        self.assertIn("Profil & Pengaturan", texts)
        self.assertIn("Keluar dari Aplikasi", texts)
        from PySide6.QtWidgets import QWidgetAction
        labels = [
            a.defaultWidget().text()
            for a in menu.items
            if isinstance(a, QWidgetAction) and isinstance(a.defaultWidget(), QLabel)
        ]
        self.assertIn("Pengguna Uji", labels)

    def test_accuracy_labels_are_indikatif(self):
        api = make_api()
        runner = AsyncRunner()
        shell = AppShell(api, runner, {"full_name": "Uji", "username": "uji", "role": "petugas"})
        self.addCleanup(shell.deleteLater)
        self.addCleanup(shell.stop_timers)
        self.assertEqual(list(shell.pages), ["dashboard"])
        shell.navigate("prediction")
        self.assertIs(shell.stack.currentWidget(), shell.pages["prediction"])
        label_texts = [w.text() for w in shell.findChildren(QLabel)]
        self.assertIn("Akurasi Indikatif", label_texts)   # dashboard KPI
        self.assertIn("Akurasi indikatif", label_texts)   # halaman prediksi
        self.assertNotIn("Akurasi Prediksi", label_texts)
        self.assertNotIn("Akurasi prediksi", label_texts)


class ServerDialogTest(unittest.TestCase):
    def test_health_accepts_timeout_and_sends_no_token(self):
        api = make_api()
        seen = {}

        def fake_get(url, headers=None, timeout=None):
            seen["url"] = url
            seen["headers"] = headers or {}
            seen["timeout"] = timeout
            return FakeResponse({"status": "ok", "version": "uji", "medicines": 3})

        with mock.patch.object(api_module.requests, "get", fake_get):
            payload = api.health(timeout=5, base_url="http://192.0.2.10:9000/api")
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(seen["url"], "http://192.0.2.10:9000/health")
        self.assertEqual(seen["timeout"], 5)
        self.assertNotIn("Authorization", seen["headers"])
        # Alamat aktif tidak berubah hanya karena pengujian.
        self.assertEqual(api.base_url, "http://127.0.0.1:8000/api")

    def test_health_rejects_non_apotek_server(self):
        api = make_api()
        with mock.patch.object(
            api_module.requests, "get",
            lambda *a, **k: FakeResponse({"status": "halo"}),
        ):
            with self.assertRaises(ApiError):
                api.health(timeout=5, base_url="http://192.0.2.10:9000/api")

    def test_dialog_success_updates_url_only_after_probe(self):
        api = make_api()
        dialog = ServerDialog(api)
        self.addCleanup(dialog.deleteLater)
        dialog.url.setText("http://192.0.2.10:9000/api")
        seen_headers = {}

        def fake_get(url, headers=None, timeout=None):
            seen_headers.update(headers or {})
            return FakeResponse({"status": "ok", "version": "uji", "medicines": 3})

        with mock.patch.object(api_module.requests, "get", fake_get):
            dialog._save_server()  # dulu: TypeError health(timeout=5)
            ok = spin_until(lambda: api.base_url == "http://192.0.2.10:9000/api")
        self.assertTrue(ok, "base_url harus berubah setelah uji berhasil")
        self.assertNotIn("Authorization", seen_headers)

    def test_dialog_failure_keeps_old_url(self):
        api = make_api()
        dialog = ServerDialog(api)
        self.addCleanup(dialog.deleteLater)
        dialog.url.setText("http://192.0.2.10:9000/api")

        def fake_get(url, headers=None, timeout=None):
            raise requests.exceptions.ConnectionError("tidak terhubung")

        with mock.patch.object(api_module.requests, "get", fake_get):
            dialog._save_server()
            # Tunggu banner error muncul.
            shown = spin_until(
                lambda: "Tidak dapat terhubung" in dialog.status.text.text()
            )
        self.assertTrue(shown)
        self.assertEqual(api.base_url, "http://127.0.0.1:8000/api")


class ProbeAsyncTest(unittest.TestCase):
    def test_probe_does_not_block_ui_thread(self):
        launcher = BackendLauncher()
        self.addCleanup(launcher.stop)
        ready = []
        launcher.ready.connect(ready.append)

        def slow_healthy(url, timeout=2.0):
            time.sleep(0.6)
            return True

        with mock.patch.object(BackendLauncher, "healthy", staticmethod(slow_healthy)):
            start = time.monotonic()
            launcher._probe()
            elapsed = time.monotonic() - start
            self.assertLess(elapsed, 0.3, "_probe memblokir thread UI")
            self.assertTrue(spin_until(lambda: bool(ready), timeout_s=3))
        self.assertEqual(ready, [launcher._base_root])


class LoginCleanTest(unittest.TestCase):
    def test_login_has_no_prefill_or_autofill_buttons(self):
        api = make_api()
        runner = AsyncRunner()
        page = LoginPage(api, runner)
        self.addCleanup(page.deleteLater)
        self.assertEqual(page.username.text(), "")
        self.assertEqual(page.password.text(), "")
        button_texts = [b.text() for b in page.findChildren(QPushButton)]
        for text in button_texts:
            self.assertNotIn("Isi ", text)
        label_texts = [w.text() for w in page.findChildren(QLabel)]
        joined = "\n".join(label_texts)
        self.assertNotIn("AKUN " + "BAWAAN", joined)
        # Narasi generasi terkini, bukan estimasi opname.
        self.assertIn("kasir harian (KZ)", joined)
        self.assertIn("Data Penjualan Perhari hanya memakai transaksi kasir harian (KZ)", joined)
        self.assertNotIn("Open-Meteo", joined)
        self.assertNotIn("bukan transaksi kasir", joined)
        self.assertNotIn("stok opname", joined)


if __name__ == "__main__":
    unittest.main(verbosity=2)
