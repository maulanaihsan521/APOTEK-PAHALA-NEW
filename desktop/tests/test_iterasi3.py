import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
os.environ.setdefault("APOTEK_DESKTOP_INI",str(Path(tempfile.mkdtemp()) / 'prefs.ini'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication
from app.core.backend import BackendLauncher
from app.core.utils import forecast_end, past_period

app = QApplication.instance() or QApplication([])


class Iterasi3Test(unittest.TestCase):
    def test_logout_cancels_initial_notifications(self):
        from app.main import AppShell, AsyncRunner, ApiClient
        shell = AppShell(ApiClient(), AsyncRunner(), {"role": "petugas"})
        self.addCleanup(shell.deleteLater)
        self.assertTrue(shell._first_notifications.isActive())
        shell.stop_timers()
        self.assertFalse(shell._first_notifications.isActive())
        self.assertFalse(shell._notif_timer.isActive())

    def test_empty_medicine_options_can_recover(self):
        from app.pages.prediction import PredictionPage
        page = PredictionPage(None, None, {})
        self.addCleanup(page.deleteLater)
        with patch.object(page, "_load_medicine") as load:
            page._options_ready([])
            self.assertFalse(page.run_button.isEnabled())
            self.assertFalse(page._options_loaded)
            self.assertFalse(page.notice.isHidden())
            load.assert_not_called()
            page._options_ready([{"id": 1}, {"id": 2, "is_priority": True}])
            load.assert_called_once_with(2)

    def test_draft_warning_shows_incomplete_and_expired_periods(self):
        from app.pages.procurement import draft_warning
        self.assertEqual(draft_warning({"forecast_end": "2999-12-31"}), "")
        self.assertIn("tidak tersedia", draft_warning({}))
        warning = draft_warning({
            "forecast_end": "2000-01-31",
            "assumptions": {"mixed_periods": True, "missing_forecasts": 2},
        })
        self.assertIn("berakhir", warning)
        self.assertIn("berbeda", warning)
        self.assertIn("2 obat", warning)

    def test_last_day_inclusive(self):
        last = forecast_end("2026-01-05",4)
        self.assertEqual(last, date(2026,2,1))
        self.assertFalse(past_period(last,date(2026,2,1)))
        self.assertTrue(past_period(last,date(2026,2,2)))
        self.assertFalse(past_period(None))

    def test_initial_training_extends_wait_without_showing_secrets(self):
        launcher = BackendLauncher()
        self.addCleanup(launcher.stop)
        launcher._timer.start()
        status,errors=[],[]
        launcher.status.connect(status.append)
        launcher.failed.connect(errors.append)
        with patch("app.core.backend.time.monotonic",return_value=100):
            launcher._progress("[5/6] Melatih model ...")
            launcher._progress("[seed] password rahasia")
            launcher._progress("4/20 Obat")
            launcher._probe_missed()
        self.assertEqual(len(status),2)
        self.assertIn("4 dari 20",status[-1])
        self.assertFalse(errors)
        with patch("app.core.backend.time.monotonic",return_value=401):
            launcher._probe_missed()
        self.assertEqual(len(errors),1)
        self.assertNotIn("rahasia",str(status+errors))

    def test_stop_discards_pending_probe(self):
        launcher=BackendLauncher()
        ready=[]
        launcher.ready.connect(ready.append)
        with patch.object(launcher._runner,'submit') as submit:
            launcher._probe()
            launcher.stop()
            submit.call_args.args[1](True)
        self.assertFalse(ready)
