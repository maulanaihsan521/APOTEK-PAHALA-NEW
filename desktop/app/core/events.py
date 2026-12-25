"""Sinyal perubahan data yang dipakai bersama antarhalaman."""
from PySide6.QtCore import QObject, Signal


class DataEvents(QObject):
    """Dipancarkan setelah data operasional tersimpan lewat API backend."""

    operational_changed = Signal()


EVENTS = DataEvents()
