"""Backtest rekursif rolling-origin dan kalibrasi interval (iterasi 2).

Evaluasi satu-langkah iterasi 1 menilai model dengan lag aktual, padahal
prakiraan produksi bersifat rekursif: hasil prediksi pekan ke-1 masuk
kembali sebagai lag pekan ke-2, dan seterusnya (``forecast_recursive``).
Kesalahan karena itu menumpuk mengikuti horizon dan angka satu-langkah
terlalu optimistis untuk keputusan pengadaan multi-pekan.

Modul ini meniru persis jalur produksi pada banyak titik asal (origin) di
wilayah data uji:

- Di setiap origin, model dilatih ulang hanya pada baris fitur dengan
  target sebelum origin (expanding window, tanpa kebocoran masa depan),
  lalu meramal ``horizon`` pekan secara rekursif memakai
  ``forecast_recursive`` yang sama dengan produksi, dengan riwayat dan
  cuaca yang dipotong pada origin.
- Baseline seasonal-naive dinilai pada origin dan horizon yang sama.
- Interval produksi dikalibrasi dari residual backtest per langkah
  horizon dengan kuantil conformal bertanda (split-conformal dua sisi,
  nominal 95%): batas = prediksi + kuantil residual langkah tersebut.
  Lebar interval dipaksa tidak menyusut mengikuti horizon.
- Cakupan empiris dilaporkan jujur dengan pemisahan kronologis: paruh
  origin pertama mengkalibrasi, paruh kedua menilai cakupan. Kalibrasi
  final untuk produksi memakai seluruh origin.

Cuaca backtest selalu skenario normal iklim dari observasi sebelum origin;
arsip prakiraan BMKG historis tidak tersedia sehingga memakai cuaca aktual
masa depan akan menjadi kebocoran.
"""
from __future__ import annotations

import math
from typing import Any, Callable


from app.ml.features import DatasetBundle, forecast_recursive

MAX_BACKTEST_HORIZON = 12
TARGET_ORIGINS = 24
MIN_ORIGINS = 8
NOMINAL_COVERAGE = 0.95
# Backtest melatih ulang model di setiap origin. Untuk Random Forest jumlah
# pohon dibatasi agar seed 20 obat tetap masuk akal; hiperparameter lain
# sama dengan produksi dan batas ini dilaporkan pada payload.
BACKTEST_MAX_ESTIMATORS = 100


def _wape(actual: np.ndarray, predicted: np.ndarray) -> float | None:
    import numpy as np
    total = float(np.abs(actual).sum())
    if total <= 0:
        return None
    return round(float(np.abs(actual - predicted).sum() / total * 100), 2)


def conformal_offsets(residuals: np.ndarray, coverage: float = NOMINAL_COVERAGE) -> tuple[float, float]:
    """Offset bawah/atas conformal dua sisi dari residual (aktual - prediksi).

    Memakai statistik urutan dengan koreksi (n+1) khas split-conformal
    sehingga cakupan marginal minimal nominal pada data yang dapat
    dipertukarkan; residual antar-origin yang tumpang tindih membuat ini
    pendekatan, bukan jaminan eksak, dan karena itu cakupan empiris tetap
    diukur pada paruh origin yang tidak dipakai mengkalibrasi.
    """
    import numpy as np
    values = np.sort(np.asarray(residuals, dtype=float))
    n = len(values)
    if n == 0:
        return 0.0, 0.0
    alpha = 1.0 - coverage
    k_low = max(1, math.floor((n + 1) * (alpha / 2)))
    k_high = min(n, math.ceil((n + 1) * (1 - alpha / 2)))
    return float(values[k_low - 1]), float(values[k_high - 1])


def _monotonic_offsets(
    pairs: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Lebar interval tidak boleh menyusut mengikuti horizon."""
    result: list[tuple[float, float]] = []
    widest = 0.0
    for low, high in pairs:
        width = high - low
        if width < widest:
            expand = (widest - width) / 2
            low -= expand
            high += expand
            width = widest
        widest = max(widest, width)
        result.append((low, high))
    return result


def recursive_backtest(
    bundle: DatasetBundle,
    horizon: int,
    test_start: pd.Timestamp,
    fit_predictor: Callable[[pd.DataFrame], Callable[[pd.DataFrame], np.ndarray]],
) -> dict[str, Any] | None:
    """Rolling-origin backtest rekursif di wilayah uji.

    ``fit_predictor(train_features)`` melatih model pada baris yang diberikan
    dan mengembalikan fungsi prediksi; pemisahan ini membuat modul tidak
    bergantung pada trainer dan memudahkan pengujian anti-kebocoran.
    Mengembalikan None bila origin yang tersedia kurang dari MIN_ORIGINS.
    """
    import numpy as np
    import pandas as pd
    features = bundle.features
    weekly = bundle.weekly
    steps = max(1, min(int(horizon), MAX_BACKTEST_HORIZON))
    last_week = weekly.index.max()
    candidates = [
        origin
        for origin in features.index
        if origin >= test_start
        and origin + pd.Timedelta(days=7 * (steps - 1)) <= last_week
        and origin in weekly.index
    ]
    if len(candidates) < MIN_ORIGINS:
        return None
    step_weeks = max(1, len(candidates) // TARGET_ORIGINS)
    origins = candidates[::step_weeks]

    actual = np.full((len(origins), steps), np.nan)
    predicted = np.full_like(actual, np.nan)
    baseline = np.full_like(actual, np.nan)
    used_origins: list[pd.Timestamp] = []
    for row, origin in enumerate(origins):
        train = features[features.index < origin]
        if len(train) < 40:
            continue
        predict_fn = fit_predictor(train)
        history = weekly[weekly.index < origin]
        sub_bundle = DatasetBundle(
            features=train,
            weekly=history,
            last_week=origin - pd.Timedelta(days=7),
            weather_weekly=bundle.weather_weekly[
                bundle.weather_weekly.index < origin
            ] if not bundle.weather_weekly.empty else bundle.weather_weekly,
            forecast_weather_weekly=None,
            weather_scenario="normal_iklim",
        )
        forecast = forecast_recursive(sub_bundle, steps, predict_fn, start=origin)
        targets = [origin + pd.Timedelta(days=7 * i) for i in range(steps)]
        actual[row] = [float(weekly.loc[target, "demand"]) for target in targets]
        predicted[row] = forecast["predicted"].to_numpy(dtype=float)
        baseline[row] = [
            float(weekly.loc[target - pd.Timedelta(days=7 * 52), "demand"])
            if target - pd.Timedelta(days=7 * 52) in weekly.index else np.nan
            for target in targets
        ]
        used_origins.append(origin)

    keep = ~np.isnan(actual[:, 0])
    actual, predicted, baseline = actual[keep], predicted[keep], baseline[keep]
    if len(used_origins) < MIN_ORIGINS:
        return None
    residuals = actual - predicted

    # Kalibrasi final dari seluruh origin + cakupan jujur dari pemisahan
    # kronologis (kalibrasi paruh pertama, nilai paruh kedua).
    split = max(1, len(used_origins) // 2)
    final_offsets = _monotonic_offsets(
        [conformal_offsets(residuals[:, i]) for i in range(steps)]
    )
    holdout_offsets = _monotonic_offsets(
        [conformal_offsets(residuals[:split, i]) for i in range(steps)]
    )
    eval_actual = actual[split:]
    eval_predicted = predicted[split:]

    per_horizon: list[dict[str, Any]] = []
    covered_total = 0
    evaluated_total = 0
    for i in range(steps):
        low, high = holdout_offsets[i]
        covered = (
            (eval_actual[:, i] >= eval_predicted[:, i] + low)
            & (eval_actual[:, i] <= eval_predicted[:, i] + high)
        )
        covered_total += int(covered.sum())
        evaluated_total += int(len(covered))
        base_valid = ~np.isnan(baseline[:, i])
        per_horizon.append({
            "step": i + 1,
            "wape": _wape(actual[:, i], predicted[:, i]),
            "baseline_wape": _wape(actual[base_valid, i], baseline[base_valid, i]),
            "mae": round(float(np.mean(np.abs(residuals[:, i]))), 2),
            "coverage_holdout": round(float(covered.mean()), 4) if len(covered) else None,
            "interval_width": round(final_offsets[i][1] - final_offsets[i][0], 2),
            "lower_offset": round(final_offsets[i][0], 2),
            "upper_offset": round(final_offsets[i][1], 2),
        })

    base_valid = ~np.isnan(baseline)
    return {
        "available": True,
        "method": "rolling_origin_recursive",
        "horizon_evaluated": steps,
        "origins": len(used_origins),
        "origin_step_weeks": step_weeks,
        "first_origin": used_origins[0].date().isoformat(),
        "last_origin": used_origins[-1].date().isoformat(),
        "nominal_coverage": NOMINAL_COVERAGE,
        "calibration_origins": split,
        "evaluation_origins": len(used_origins) - split,
        "weather_scenario_backtest": "normal_iklim",
        "per_horizon": per_horizon,
        "aggregate": {
            "wape": _wape(actual.ravel(), predicted.ravel()),
            "baseline_wape": _wape(actual[base_valid], baseline[base_valid]),
            "mae": round(float(np.mean(np.abs(residuals))), 2),
            "coverage_holdout": (
                round(covered_total / evaluated_total, 4) if evaluated_total else None
            ),
        },
        "calibration": {
            "method": "split_conformal_signed_residual_per_horizon",
            "lower_offsets": [round(low, 2) for low, _ in final_offsets],
            "upper_offsets": [round(high, 2) for _, high in final_offsets],
        },
        "note": (
            "WAPE rekursif menilai prakiraan multi-pekan seperti produksi "
            "(prediksi masuk kembali sebagai lag), sehingga wajar lebih "
            "besar daripada WAPE uji satu-langkah. Cakupan interval diukur "
            "pada paruh origin terakhir dengan kalibrasi dari paruh pertama."
        ),
    }


def fallback_offsets(
    one_step_residuals: np.ndarray, horizon: int
) -> list[tuple[float, float]]:
    """Offset cadangan bila origin backtest tidak cukup.

    Kuantil conformal residual uji satu-langkah diskalakan akar langkah
    horizon. Tetap kalibrasi empiris per horizon, bukan kelipatan RMSE
    konstan seperti sebelum iterasi 2.
    """
    import numpy as np
    low, high = conformal_offsets(np.asarray(one_step_residuals, dtype=float))
    pairs = []
    for step in range(1, max(1, int(horizon)) + 1):
        scale = math.sqrt(step)
        pairs.append((low * scale, high * scale))
    return _monotonic_offsets(pairs)


def offsets_for_horizon(
    backtest_result: dict[str, Any] | None,
    one_step_residuals: np.ndarray,
    horizon: int,
) -> tuple[list[tuple[float, float]], str]:
    """Offset interval per langkah produksi + nama metode yang dipakai."""
    horizon = max(1, int(horizon))
    if backtest_result and backtest_result.get("available"):
        calibration = backtest_result["calibration"]
        pairs = list(zip(calibration["lower_offsets"], calibration["upper_offsets"]))
        if len(pairs) < horizon:
            # Horizon produksi melampaui horizon backtest maksimum: pakai
            # lebar langkah terakhir (paling lebar) untuk langkah sisanya.
            pairs = pairs + [pairs[-1]] * (horizon - len(pairs))
        return _monotonic_offsets(pairs[:horizon]), calibration["method"]
    return (
        fallback_offsets(one_step_residuals, horizon),
        "fallback_conformal_one_step_scaled_sqrt_horizon",
    )
