"""Jendela utama dan kerangka aplikasi desktop Apotek Pahala."""
from __future__ import annotations

from typing import Any

import requests
from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QIcon, QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QSizeGrip,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from app.components.dialogs import ConfirmDialog
from app.components.layout import NotificationDialog, Sidebar, TitleBar, TopBar
from app.components.widgets import ToastManager
from app.core.api import ApiClient
from app.core.async_worker import AsyncRunner
from app.core.backend import BackendLauncher
from app.core.config import APP_NAME, APP_SUBTITLE, PREFS, PROFILE_LABEL
from app.core.icons import icon
from app.core.theme import theme
from app.core.utils import format_date, initials
from app.pages.dashboard import DashboardPage
from app.pages.login import LoginPage
from app.pages.prediction import PredictionPage
from app.pages.procurement import ProcurementPage
from app.pages.reports import ReportsPage
from app.pages.sales import SalesPage
from app.pages.settings import SettingsPage
from app.pages.stock import StockPage
from app.pages.weather import WeatherPage

PAGE_META: dict[str, tuple[str, str]] = {
    "dashboard": (
        "Ringkasan Apotek",
        "Pantau permintaan, persediaan, dan prediksi kebutuhan apotek.",
    ),
    "prediction": (
        "Prediksi Permintaan",
        "Prakiraan kebutuhan obat dari permintaan historis dan cuaca.",
    ),
    "sales": (
        "Data Penjualan",
        "Kelola data permintaan, transaksi manual, impor, dan ekspor laporan.",
    ),
    "weather": (
        "Data Cuaca",
        "Prakiraan BMKG untuk Krandegan, Banjarnegara dan riwayat cuaca apotek.",
    ),
    "stock": (
        "Manajemen Stok",
        "Pantau persediaan, batas minimum, dan pergerakan stok obat.",
    ),
    "procurement": (
        "Rekomendasi Pengadaan",
        "Tinjau prakiraan dan stok tercatat sebelum memesan.",
    ),
    "reports": (
        "Laporan",
        "Susun, tinjau, dan ekspor laporan operasional apotek.",
    ),
    "settings": (
        "Pengaturan",
        "Profil, tampilan, model, database, dan akun pengguna.",
    ),
}

ROLE_LABELS = {"admin": "Admin", "petugas": "Petugas"}


class AppShell(QWidget):
    """Kerangka setelah login: sidebar, top bar, dan seluruh halaman modul."""

    logout_requested = Signal()
    theme_requested = Signal(str)
    font_scale_requested = Signal(str)
    profile_changed = Signal(dict)
    server_changed = Signal()

    def __init__(self, api: ApiClient, runner: AsyncRunner, user: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AppRoot")
        self.api = api
        self.runner = runner
        self.user = dict(user)
        self.is_admin = str(self.user.get("role", "")).lower() == "admin"
        self._notif_serial = 0

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.sidebar = Sidebar(self)
        outer.addWidget(self.sidebar)

        right = QWidget(self)
        right.setObjectName("AppRoot")
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        self.topbar = TopBar(right)
        right_layout.addWidget(self.topbar)
        self.stack = QStackedWidget(right)
        self.stack.setObjectName("PageStack")
        right_layout.addWidget(self.stack, 1)
        outer.addWidget(right, 1)

        self._factories = {
            "dashboard": DashboardPage, "prediction": PredictionPage, "sales": SalesPage,
            "weather": WeatherPage, "stock": StockPage, "procurement": ProcurementPage,
            "reports": ReportsPage, "settings": SettingsPage,
        }
        self.pages = {}
        self.dashboard = self._page("dashboard")
        for i, key in enumerate(self._factories, 1):
            shortcut = QShortcut(QKeySequence(f"Ctrl+{i}"), self)
            shortcut.activated.connect(lambda route=key: self.navigate(route))
        QShortcut(QKeySequence("F5"), self).activated.connect(self._reload_current)

        self.sidebar.set_mode(PREFS.theme)
        self.topbar.set_user(
            self.user.get("full_name") or self.user.get("username", "Pengguna"),
            ROLE_LABELS.get(str(self.user.get("role", "")).lower(), str(self.user.get("role", "")).title()),
            initials(self.user.get("full_name") or self.user.get("username", "")),
        )
        self.sidebar.nav_selected.connect(self.navigate)
        self.sidebar.theme_mode_changed.connect(self._theme_from_sidebar)
        self.topbar.period_clicked.connect(self._open_period)
        self.topbar.notifications_clicked.connect(self._open_notifications)
        self.topbar.user_menu_requested.connect(self._open_user_menu)
        self.dashboard.navigate.connect(self.navigate)
        self.dashboard.monthly_requested.connect(self.open_monthly)
        self.dashboard.sync_uploaded.connect(self.sync_uploaded_archive)
        self._sync_busy = False
        self._sync_pending: list[tuple[str, int]] = []
        self.dashboard.period_changed.connect(self._period_ready)
        from app.core.events import EVENTS
        EVENTS.operational_changed.connect(
            self._on_operational_changed, Qt.ConnectionType.QueuedConnection
        )
        self.topbar.set_period(f"{self.dashboard.weeks} minggu terakhir")
        self.topbar.set_page(*PAGE_META["dashboard"])

        self._notif_timer = QTimer(self)
        self._notif_timer.setInterval(60_000)
        self._notif_timer.timeout.connect(self.refresh_notifications)
        self._notif_timer.start()
        self._first_notifications = QTimer(self)
        self._first_notifications.setSingleShot(True)
        self._first_notifications.timeout.connect(self.refresh_notifications)
        self._first_notifications.start(700)

    # ------------------------------------------------------------------
    # Navigasi
    # ------------------------------------------------------------------
    def _page(self, key):
        if key not in self._factories:
            return None
        if key not in self.pages:
            page = self._factories[key](self.api, self.runner, self.user, self)
            self.pages[key] = page
            if key == "prediction":
                page.navigate.connect(self.navigate)
                if page.monthly is not None:
                    page.monthly.installed.connect(self.dashboard.refresh_monthly)
            if key == "settings":
                page.theme_changed.connect(self._theme_from_settings)
                page.font_scale_changed.connect(self.font_scale_requested.emit)
                page.logout_requested.connect(self.logout_requested.emit)
                page.profile_changed.connect(self._profile_saved)
                page.server_changed.connect(self.server_changed.emit)
            self.stack.addWidget(page)
        return self.pages[key]

    def open_monthly(self, path=""):
        if self.user.get("role") != "admin":
            return
        page = self._page("prediction")
        page.change_mode("monthly")
        self.navigate("prediction")
        if path:
            page.monthly.import_file(path)

    def navigate(self, key: str) -> None:
        page = self._page(key)
        if page is None:
            return
        self.stack.setCurrentWidget(page)
        self.sidebar.set_active(key)
        self.topbar.set_page(*PAGE_META.get(key, ("Apotek Pahala", "")))
        self.topbar.period.setVisible(key == "dashboard")
        if key == "dashboard":
            self._period_ready(getattr(self.dashboard, "_period", {}) or {})

    def _open_period(self) -> None:
        self.dashboard.period_clicked()
        if self.stack.currentWidget() is self.dashboard:
            self.topbar.set_period(f"{self.dashboard.weeks} minggu terakhir")

    def sync_uploaded_archive(self, kind: str, key: int) -> None:
        """Sinkronkan unggahan baru ke tabel operasional di latar belakang."""
        if self._sync_busy:
            if (kind, key) not in self._sync_pending:
                self._sync_pending.append((kind, key))
            return
        self._sync_busy = True
        self.dashboard.sync_progress.show()
        self.dashboard.sync_button.setEnabled(False)
        banner = getattr(self.dashboard, "sync_banner", None)
        if banner is not None:
            banner.set_message(
                "Menyinkronkan unggahan ke Data Penjualan, Manajemen Stok, Data Cuaca, Rekomendasi Pengadaan, "
                "dan Laporan… Proses berjalan di latar belakang; Anda tetap bisa membuka menu lain.",
                "info",
            )
            banner.show()

        payload = {
            "ai_id": int(key) if kind == "ai" else None,
            "dbf_id": int(key) if kind == "dbf" else None,
            "include_latest_dbf_stock": False,
        }

        def task():
            return self.api.post("/imports/sync-operational", json=payload, timeout=600)

        def ok(summary: dict) -> None:
            self.dashboard.show_sync_time(summary.get("synced_at"))
            if self.stack.currentWidget() is not self.dashboard:
                self._reload_current()
            elif PREFS.dashboard_source == "active":
                self.dashboard.load()
            self.refresh_notifications()
            notes = " ".join(summary.get("notes") or [])
            message = (
                f"{summary.get('sales_inserted', 0):,} penjualan baru · "
                f"{summary.get('sales_updated', 0):,} koreksi · "
                f"{summary.get('medicines_total', 0):,} obat · "
                f"{summary.get('stock_updated', 0):,} stok diperbarui"
            ).replace(",", ".")
            level = "warning" if notes else "success"
            banner.set_message(f"{message}. {notes}".strip(), level)
            banner.show()
            self._toast("Sinkronisasi selesai." if not notes else "Sinkronisasi selesai dengan catatan.", level)

        def bad(message: str, _status: int) -> None:
            if banner is not None:
                banner.set_message(
                    f"Ringkasan unggahan sudah tampil, tetapi sinkronisasi ke menu lain belum berhasil: {message}",
                    "warning",
                )
                banner.show()

        def done() -> None:
            self._sync_busy = False
            if self._sync_pending:
                self.sync_uploaded_archive(*self._sync_pending.pop(0))
            else:
                self.dashboard.sync_progress.hide()
                self.dashboard.sync_button.setEnabled(True)

        self.runner.submit(task, ok, bad, done)

    def _on_operational_changed(self) -> None:
        """Tampilkan data operasional terbaru setelah input/impor, bukan arsip lama."""
        PREFS.dashboard_source = "active"
        if self.stack.currentWidget() is self.dashboard:
            self.dashboard.load()
        else:
            self.dashboard.refresh_monthly()
        self.refresh_notifications()

    def _period_ready(self, period: dict) -> None:
        if not isinstance(period, dict):
            return
        start = format_date(period.get("start")) if period.get("start") else ""
        end = format_date(period.get("end")) if period.get("end") else ""
        text = f"{start} – {end}" if start and end else period.get("label") or f"{self.dashboard.weeks} minggu terakhir"
        if self.stack.currentWidget() is self.dashboard:
            self.topbar.set_period(text)

    # ------------------------------------------------------------------
    # Tema dan profil
    # ------------------------------------------------------------------
    def _theme_from_sidebar(self, mode: str) -> None:
        if "settings" in self.pages and hasattr(self.pages["settings"], "theme_segment"):
            self.pages["settings"].theme_segment.set_value(mode)
        self.theme_requested.emit(mode)

    def _theme_from_settings(self, mode: str) -> None:
        self.sidebar.set_mode(mode)
        self.theme_requested.emit(mode)

    def _profile_saved(self, payload: dict) -> None:
        self.user.update(payload or {})
        if self.pages["settings"].hero_name:
            self.pages["settings"].hero_name.setText(self.user.get("full_name", ""))
        self.topbar.set_user(
            self.user.get("full_name") or self.user.get("username", "Pengguna"),
            ROLE_LABELS.get(str(self.user.get("role", "")).lower(), str(self.user.get("role", "")).title()),
            initials(self.user.get("full_name") or self.user.get("username", "")),
        )
        self.profile_changed.emit(payload)

    # ------------------------------------------------------------------
    # Notifikasi dan menu pengguna
    # ------------------------------------------------------------------
    def refresh_notifications(self) -> None:
        self._notif_serial += 1
        serial = self._notif_serial
        self.runner.submit(
            lambda: self.api.get("/notifications", params={"unread_only": True, "limit": 1}, timeout=20),
            lambda payload: self._notifications_ready(payload, serial),
            lambda _message, _status: None,
        )

    def _notifications_ready(self, payload: dict, serial: int) -> None:
        if serial != self._notif_serial:
            return
        self.topbar.set_count(int(payload.get("unread", 0) or 0))

    def _open_notifications(self) -> None:
        dialog = NotificationDialog(self.api, self)
        dialog.changed.connect(self.refresh_notifications)
        dialog.exec()
        self.refresh_notifications()

    def _open_user_menu(self, position: QPoint) -> None:
        tokens = theme.tokens
        menu = QMenu(self)
        name = QLabel(self.user.get("full_name") or self.user.get("username", "Pengguna"))
        name.setStyleSheet(f"color: {tokens['text']}; font-size: 13px; font-weight: 800; padding: 4px 10px;")
        role = QLabel(
            f"@{self.user.get('username', '-')} · "
            f"{ROLE_LABELS.get(str(self.user.get('role', '')).lower(), str(self.user.get('role', '')).title())}"
        )
        role.setStyleSheet(f"color: {tokens['muted']}; font-size: 11px; padding: 0 10px 5px 10px;")
        name_action = QWidgetAction(menu)
        name_action.setDefaultWidget(name)
        menu.addAction(name_action)
        role_action = QWidgetAction(menu)
        role_action.setDefaultWidget(role)
        menu.addAction(role_action)
        menu.addSeparator()
        profile = menu.addAction(icon("user-round", tokens["text_soft"], 16), "Profil & Pengaturan")
        profile.triggered.connect(lambda: self.navigate("settings"))
        reload_action = menu.addAction(icon("refresh-cw", tokens["text_soft"], 16), "Muat Ulang Halaman")
        reload_action.triggered.connect(self._reload_current)
        health = menu.addAction(icon("activity", tokens["text_soft"], 16), "Periksa Koneksi Server")
        health.triggered.connect(self._check_health)
        menu.addSeparator()
        logout = menu.addAction(icon("log-out", tokens["danger"], 16), "Keluar dari Aplikasi")
        logout.triggered.connect(self._confirm_logout)
        menu.exec(position)

    def _reload_current(self) -> None:
        page = self.stack.currentWidget()
        if hasattr(page, "on_show"):
            page.on_show()  # type: ignore[call-arg]
            self._toast("Halaman dimuat ulang.", "info")

    def _check_health(self) -> None:
        self.runner.submit(
            self.api.health,
            lambda payload: self._toast(
                f"Server terhubung · {payload.get('medicines', 0)} obat aktif · "
                f"database {payload.get('database', '-')}.",
                "success",
            ),
            lambda message, _status: self._toast(message, "error"),
        )

    def _confirm_logout(self) -> None:
        if ConfirmDialog.ask(
            self,
            "Keluar dari aplikasi?",
            "Sesi akan diakhiri dan Anda perlu masuk kembali untuk menggunakan aplikasi.",
            "Ya, keluar",
            danger=False,
        ):
            self.logout_requested.emit()

    def _toast(self, message: str, tone: str = "success") -> None:
        manager = getattr(self.window(), "toast", None)
        if callable(manager):
            manager(message, tone)

    def stop_timers(self) -> None:
        self._first_notifications.stop()
        self._notif_timer.stop()
        for page in self.pages.values():
            for timer in page.findChildren(QTimer):
                timer.stop()


class MainWindow(QMainWindow):
    """Jendela frameless yang menggabungkan login dan aplikasi utama."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} — {APP_SUBTITLE}")
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setMinimumSize(1024, 610)
        self.setObjectName("MainWindow")

        self.api = ApiClient()
        self.runner = AsyncRunner(self, max_threads=6)
        self.api.on_unauthorized = self._queue_unauthorized
        self.launcher = BackendLauncher(self)
        self.launcher.ready.connect(self._backend_ready)
        self.launcher.failed.connect(self._backend_failed)
        self.launcher.status.connect(self._backend_status)

        self.user: dict = {}
        self.shell: AppShell | None = None
        self.shell_active = False
        self.login_page: LoginPage | None = None
        self._backend_started = False
        self._restore_attempted = False
        self._session_closing = False

        root = QWidget(self)
        root.setObjectName("AppRoot")
        self.setCentralWidget(root)
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.titlebar = TitleBar(self)
        root_layout.addWidget(self.titlebar)

        self.content = QStackedWidget(root)
        self.content.setObjectName("PageStack")
        root_layout.addWidget(self.content, 1)

        self.toast_manager = ToastManager(root)
        self.toast = self.toast_manager.show

        self.grip = QSizeGrip(root)
        self.grip.setFixedSize(18, 18)
        self.grip.setToolTip("Ubah ukuran jendela")
        self.grip.raise_()

        if not PREFS.remember_session:
            self.api.clear_session()

        self._build_login()
        self._restore_window()
        QTimer.singleShot(0, self._boot_backend)

    # ------------------------------------------------------------------
    # Siklus hidup
    # ------------------------------------------------------------------
    def _build_login(self) -> None:
        self.login_page = LoginPage(self.api, self.runner, self)
        self.login_page.login_succeeded.connect(self._enter_shell)
        self.login_page.server_changed.connect(self._server_changed)
        self.login_page.start_backend_requested.connect(self._restart_backend)
        self.content.addWidget(self.login_page)
        self.content.setCurrentWidget(self.login_page)

    def _boot_backend(self) -> None:
        if self._backend_started:
            return
        self._backend_started = True
        if BackendLauncher.is_local(self.api.base_url):
            self.launcher.start(self.api.base_url)
        else:
            self._backend_ready(self.api.server_root)

    def _restart_backend(self) -> None:
        if self.launcher.resume():
            return
        self.launcher.stop()
        self._backend_started = False
        self._boot_backend()

    # ------------------------------------------------------------------
    # Status backend dan sesi
    # ------------------------------------------------------------------
    def _backend_ready(self, _root: str) -> None:
        import os
        os.environ.pop("APOTEK_ADMIN_PASSWORD", None)
        if self.login_page is not None:
            self.login_page.submit.setEnabled(True)
            self.login_page.retry.setEnabled(True)
            self.login_page.check_health()
            self.login_page.status_text.setText("Server siap. Memeriksa sesi...")
        self._restore_session()

    def _backend_failed(self, message: str) -> None:
        if self.login_page is not None:
            self.login_page._on_health_error(message, 0)
            self.login_page.status_text.setText(message)
            self.login_page.retry.setEnabled(True)
        if self.shell_active:
            self.toast(message, "error")

    def _backend_status(self, message: str) -> None:
        if self.login_page is not None and not self.shell_active:
            self.login_page.status_text.setText(message)
            self.login_page.submit.setEnabled(False)
            self.login_page.retry.setEnabled(False)

    def _restore_session(self) -> None:
        if self._restore_attempted or self.shell is not None:
            return
        self._restore_attempted = True
        if not PREFS.remember_session or not self.api.token:
            return
        if self.login_page is not None:
            self.login_page.status_text.setText("Memulihkan sesi tersimpan...")
        self.runner.submit(
            self.api.me,
            lambda user: self._session_restored(user),
            self._session_restore_failed,
        )

    def _session_restored(self, user: dict) -> None:
        if self.content.currentWidget() is not self.login_page:
            return
        self._enter_shell(user, restored=True)

    def _session_restore_failed(self, _message: str, status: int) -> None:
        if status in {401, 403}:
            self.api.clear_session()
            PREFS.token = ""
            if self.login_page is not None:
                self.login_page.status_text.setText("Sesi tersimpan berakhir. Silakan masuk kembali.")
        elif status == 0:
            self._restore_attempted = False
        if self.login_page is not None:
            self.login_page.check_health()

    def _enter_shell(self, user: dict, restored: bool = False) -> None:
        if not user:
            self.toast("Data pengguna tidak lengkap. Silakan masuk kembali.", "error")
            return
        old = self.shell
        if old is not None:
            self.content.removeWidget(old)
            old.deleteLater()
            self.shell = None
        self.user = dict(user)
        self.user.setdefault("role", "petugas")
        server_theme = str(self.user.get("theme") or "").lower()
        server_scale = str(self.user.get("font_scale") or "").lower()
        if server_theme in ("light", "dark", "auto"):
            PREFS.theme = server_theme
        if server_scale in ("small", "normal", "large"):
            PREFS.font_scale = server_scale
        running_app = QApplication.instance()
        if running_app is not None:
            theme.apply(running_app, PREFS.theme, PREFS.font_scale)
        if PREFS.remember_session:
            PREFS.token = self.api.token
        else:
            PREFS.token = ""
        PREFS.last_username = self.user.get("username", PREFS.last_username)
        PREFS.sync()

        self.shell = AppShell(self.api, self.runner, self.user, self)
        self.shell.logout_requested.connect(self._logout)
        self.shell.theme_requested.connect(self._apply_theme)
        self.shell.font_scale_requested.connect(self._apply_font_scale)
        self.shell.profile_changed.connect(self._profile_updated)
        self.shell.server_changed.connect(self._server_changed)
        self.content.addWidget(self.shell)
        self.content.setCurrentWidget(self.shell)
        self.shell_active = True
        self.setWindowTitle(
            f"{APP_NAME} — {self.user.get('full_name') or self.user.get('username', 'Pengguna')}{PROFILE_LABEL}"
        )
        if restored:
            self.toast(
                f"Selamat datang kembali, {self.user.get('full_name') or self.user.get('username', '')}.",
                "success",
            )
        else:
            self.toast(
                f"Berhasil masuk sebagai "
                f"{ROLE_LABELS.get(str(self.user.get('role', '')).lower(), str(self.user.get('role', '')).title())}.",
                "success",
            )
        import sys
        if self.shell.is_admin and "--folder-dbf" in sys.argv:
            index = sys.argv.index("--folder-dbf")
            if index + 1 < len(sys.argv):
                folder = sys.argv[index + 1]
                del sys.argv[index:index+2]
                page = self.shell.dashboard
                QTimer.singleShot(450, page, lambda: page.open_dbf(folder))

    def _profile_updated(self, payload: dict) -> None:
        self.user.update(payload or {})
        if self.shell is not None:
            self.shell.user.update(payload or {})

    def _detach_shell(self, message: str | None = None) -> None:
        if self.shell is None:
            return
        self.shell.stop_timers()
        self.shell_active = False
        self.content.setCurrentWidget(self.login_page)
        self.setWindowTitle(f"{APP_NAME} — {APP_SUBTITLE}")
        self._restore_attempted = True
        if self.login_page is not None:
            self.login_page.check_health()
        if message:
            self.toast(message, "warning")

    def _logout(self) -> None:
        token = self.api.token
        root = self.api.server_root
        if token:
            self.runner.submit(lambda: self._remote_logout(root, token))
        self.api.clear_session()
        PREFS.token = ""
        PREFS.sync()
        self._detach_shell("Anda telah keluar dari aplikasi.")

    @staticmethod
    def _remote_logout(root: str, token: str) -> None:
        try:
            requests.post(
                f"{root}/api/auth/logout",
                headers={"Authorization": f"Bearer {token}"},
                timeout=4,
            )
        except requests.RequestException:
            pass

    def _queue_unauthorized(self) -> None:
        QTimer.singleShot(0, self, self._handle_unauthorized)

    def _handle_unauthorized(self) -> None:
        if not self.shell_active or self._session_closing:
            return
        self._session_closing = True
        try:
            self.api.clear_session()
            PREFS.token = ""
            self._detach_shell("Sesi Anda berakhir. Silakan masuk kembali.")
        finally:
            self._session_closing = False

    # ------------------------------------------------------------------
    # Tema, server, dan jendela
    # ------------------------------------------------------------------
    def _apply_theme(self, mode: str) -> None:
        if mode not in {"light", "dark", "auto"}:
            return
        PREFS.theme = mode
        PREFS.sync()
        app = QApplication.instance()
        if app is not None:
            theme.apply(app, mode, theme.font_scale)
        if self.shell is not None:
            self.shell.sidebar.set_mode(mode)
        if self.api.token:
            payload = {"theme": mode, "font_scale": PREFS.font_scale}
            self.runner.submit(
                lambda: self.api.put("/settings/display", payload, timeout=20),
                lambda _result: None,
                lambda _message, _status: None,
            )


    def _apply_font_scale(self, scale: str) -> None:
        PREFS.font_scale = scale
        PREFS.sync()
        app = QApplication.instance()
        if app is not None:
            theme.apply(app, PREFS.theme, scale)

    def _server_changed(self) -> None:
        was_active = self.shell_active
        self.api.clear_session()
        PREFS.token = ""
        PREFS.sync()
        self._restore_attempted = True
        self._backend_started = False
        self.launcher.stop()
        if was_active:
            self._detach_shell("Koneksi server diubah. Silakan masuk kembali.")
        else:
            if self.login_page is not None:
                self.login_page.check_health()
        QTimer.singleShot(0, self._boot_backend)

    def _restore_window(self) -> None:
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        geometry = PREFS.geometry
        restored = False
        if geometry:
            restored = self.restoreGeometry(geometry)
        if available is not None:
            # Geometri tersimpan bisa berasal dari monitor yang lebih besar.
            # Batasi ke layar aktif agar sisi kanan/bawah tidak terpotong.
            max_width = max(self.minimumWidth(), available.width() - 24)
            max_height = max(self.minimumHeight(), available.height() - 24)
            if not restored:
                # Tampilan pertama dibuat lebih lega, tetapi tetap menyisakan
                # ruang di sekitar jendela agar tidak menutupi taskbar.
                width = min(1600, max(self.minimumWidth(), available.width() - 64))
                height = min(970, max(self.minimumHeight(), available.height() - 64))
                self.resize(width, height)
            elif self.width() > max_width or self.height() > max_height:
                self.resize(min(self.width(), max_width), min(self.height(), max_height))
            frame = self.frameGeometry()
            if not restored or not available.contains(frame):
                self.move(available.center() - self.rect().center())
        elif not restored:
            self.resize(1460, 900)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.grip.move(self.width() - self.grip.width() - 2, self.height() - self.grip.height() - 2)
        self.grip.raise_()

    def closeEvent(self, event: QCloseEvent) -> None:
        PREFS.geometry = bytes(self.saveGeometry())
        PREFS.sync()
        if self.shell is not None:
            self.shell.stop_timers()
        self.runner.shutdown()
        self.launcher.stop()
        event.accept()
