"""Tes regresi importer kasir harian dan fitur ML."""
from __future__ import annotations

import struct
from datetime import date

import pandas as pd

from app.ml.features import DatasetBundle, _feature_row
from app.seed.daily_sales import (
    aggregate_daily_sales,
    iter_dbf_rows,
    parse_date8,
    parse_qty,
    weekly_from_daily,
)

FIELDS = [
    ("TR_URUT", "C", 5), ("TR_CODE", "C", 13), ("TR_QTTY", "C", 5),
    ("TR_JUML", "N", 12), ("TR_DATE", "D", 8), ("TR_TIME", "C", 5),
    ("TR_OPER", "C", 5), ("TR_ECRN", "C", 2), ("TR_STAT", "C", 2),
    ("TR_HJL", "N", 12), ("TR_HBL", "N", 12), ("TR_DESC", "C", 30),
    ("TR_NFAKTUR", "C", 10), ("TR_SATUAN", "C", 10),
]


def _dbf_bytes(rows):
    header_len = 32 + 32 * len(FIELDS) + 1
    record_len = 1 + sum(length for _, _, length in FIELDS)
    header = bytearray(32)
    header[0] = 0x03
    struct.pack_into("<I", header, 4, len(rows))
    struct.pack_into("<HH", header, 8, header_len, record_len)
    descriptors = bytearray()
    for name, ftype, length in FIELDS:
        chunk = bytearray(32)
        encoded = name.encode("ascii")[:11]
        chunk[0:len(encoded)] = encoded
        chunk[11] = ord(ftype)
        chunk[16] = length
        descriptors += chunk
    descriptors += b"\x0d"
    body = bytearray()
    for row in rows:
        record = bytearray(b" " * record_len)
        record[0] = 0x20
        offset = 1
        for name, _, length in FIELDS:
            value = str(row.get(name, "")).encode("cp1252")[:length]
            record[offset:offset + len(value)] = value
            offset += length
        body += record
    return bytes(header + descriptors + body)


def _row(**overrides):
    row = {
        "TR_URUT": "00001", "TR_CODE": "40100", "TR_QTTY": "10",
        "TR_JUML": "4000.00", "TR_DATE": "20250106", "TR_TIME": "08:00",
        "TR_OPER": "00001", "TR_ECRN": "01", "TR_STAT": "TR",
        "TR_HJL": "400.00", "TR_HBL": "300.00", "TR_DESC": "AMLODIPINE 5MG",
        "TR_NFAKTUR": "", "TR_SATUAN": "",
    }
    row.update(overrides)
    return row


def test_parse_qty_and_date():
    assert parse_qty("0  10") == 10
    assert parse_qty("1,5") == 1.5
    assert parse_qty("i10") is None
    assert parse_qty("") is None
    assert parse_date8("20250106") == date(2025, 1, 6)
    assert parse_date8("20250230") is None


def test_iter_dbf_rows_skips_deleted():
    raw = bytearray(_dbf_bytes([_row(), _row(TR_URUT="00002")]))
    header_len = struct.unpack("<H", raw[8:10])[0]
    record_len = struct.unpack("<H", raw[10:12])[0]
    raw[header_len] = ord("*")  # tandai record pertama terhapus
    rows = list(iter_dbf_rows(bytes(raw)))
    assert len(rows) == 1
    assert rows[0]["TR_URUT"] == "00002"


def test_aggregate_dedup_void_return_and_bad_qty():
    rows = [
        ("a.001", 0, _row()),
        ("a.001", 1, _row()),  # duplikat persis -> dibuang
        ("a.001", 2, _row(TR_URUT="00002", TR_TIME="09:00", TR_QTTY="2", TR_JUML="800.00", TR_STAT="RT")),
        ("a.001", 3, _row(TR_URUT="00003", TR_TIME="10:00", TR_QTTY="100", TR_STAT="VD")),
        ("a.001", 4, _row(TR_URUT="00004", TR_TIME="11:00", TR_QTTY="i10")),
        ("a.001", 5, _row(TR_URUT="00005", TR_TIME="12:00", TR_CODE="9999")),
        ("a.001", 6, _row(TR_URUT="00006", TR_TIME="13:00", TR_CODE="", TR_STAT="BY")),
    ]
    result = aggregate_daily_sales(rows, {"40100"})
    day = result["daily"]["40100"][date(2025, 1, 6)]
    assert day["quantity"] == 8.0
    assert day["revenue"] == 3200.0
    assert result["quality"]["duplicate_rows_dropped"] == 1
    assert result["quality"]["bad_qty_rows"] == 1
    assert result["quality"]["non_target_rows"] == 1
    assert result["by_status_qty"]["40100"]["VD"] == 100.0
    assert result["by_status_qty"]["40100"]["DUPLICATE"] == 10.0


def test_weekly_from_daily_zero_fills_gap():
    weekly = weekly_from_daily({
        date(2025, 1, 6): 10.0,
        date(2025, 1, 8): 5.0,
        date(2025, 1, 20): 7.0,
    })
    assert list(weekly.index.astype(str)) == ["2025-01-06", "2025-01-13", "2025-01-20"]
    assert weekly.tolist() == [15.0, 0.0, 7.0]


def test_feature_row_uses_previous_week_climate_and_ddof1():
    weather = pd.DataFrame(
        {"temperature": [20.0, 30.0], "rainfall": [1.0, 99.0], "humidity": [80.0, 50.0]},
        index=pd.DatetimeIndex(["2025-01-06", "2025-01-13"]),
    )
    # Pekan target 2025-01-20; cuaca laten harus pekan 2025-01-13 (30/99/50),
    # bukan pekan target itu sendiri.
    weather.loc[pd.Timestamp("2025-01-20")] = [35.0, 123.0, 40.0]
    bundle = DatasetBundle(
        features=pd.DataFrame(),
        weekly=pd.DataFrame({"demand": [10.0, 20.0, 30.0, 40.0]}),
        last_week=pd.Timestamp("2025-01-13"),
        weather_weekly=weather,
    )
    history = pd.Series([10.0, 20.0, 30.0, 40.0])
    row = _feature_row(history, pd.Timestamp("2025-01-20"), bundle)
    assert row["temperature"] == 30.0
    assert row["rainfall"] == 99.0
    assert row["humidity"] == 50.0
    # std ddof=1 untuk [10,20,30,40]
    assert abs(row["roll_std_4"] - 12.909944487358056) < 1e-9
