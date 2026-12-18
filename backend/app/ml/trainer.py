"""Training dan evaluasi model Random Forest, Decision Tree, Linear Regression.

Pembagian data dilakukan kronologis (tanpa pengacakan) agar tidak ada
kebocoran informasi masa depan ke data latih. Sejak iterasi 1 data dibagi
tiga bagian kronologis: latih awal, validasi, dan uji. Mode ``auto``
memilih algoritma berdasarkan WAPE pada data **validasi**, lalu kandidat
dilatih ulang pada latih awal + validasi dan dinilai pada data **uji**
yang tidak dipakai untuk pemilihan. Dengan begitu metrik uji yang
dilaporkan tidak lagi optimistis karena selection bias. Baseline
seasonal-naive (permintaan pekan yang sama tahun lalu, lag_52) selalu
dihitung sebagai pembanding minimum yang harus dikalahkan model.

Sejak iterasi 2 hasil juga menyertakan backtest rekursif rolling-origin di
wilayah uji (app.ml.backtest) yang meniru prakiraan produksi multi-pekan,
dan interval prakiraan dikalibrasi dari residual backtest per langkah
horizon (conformal), menggantikan lebar konstan berbasis RMSE uji
satu-langkah yang tidak membedakan horizon.
"""
from __future__ import annotations

import math
from typing import Any

from app.ml.backtest import (
    BACKTEST_MAX_ESTIMATORS,
    offsets_for_horizon,
    recursive_backtest,
)
from app.ml.features import (
    FEATURE_COLUMNS,
    DatasetBundle,
    forecast_recursive,
)

MODEL_LABELS = {
    "random_forest": "Random Forest Regression",
    "decision_tree": "Decision Tree Regression",
    "linear_regression": "Linear Regression",
}

BASELINE_NAME = "seasonal_naive"
BASELINE_LABEL = "Baseline Seasonal-Naive (lag 52 pekan)"
# Label semua baris evaluasi, termasuk baseline pembanding.
ALL_MODEL_LABELS = {**MODEL_LABELS, BASELINE_NAME: BASELINE_LABEL}

FEATURE_LABELS = {
    "lag_1": "Permintaan 1 pekan lalu",
    "lag_2": "Permintaan 2 pekan lalu",
    "lag_3": "Permintaan 3 pekan lalu",
    "lag_4": "Permintaan 4 pekan lalu",
    "lag_5": "Permintaan 5 pekan lalu",
    "lag_6": "Permintaan 6 pekan lalu",
    "lag_7": "Permintaan 7 pekan lalu",
    "lag_8": "Permintaan 8 pekan lalu",
    "lag_52": "Permintaan pekan sama tahun lalu",
    "roll_mean_4": "Rata-rata 4 pekan terakhir",
    "roll_mean_8": "Rata-rata 8 pekan terakhir",
    "roll_mean_12": "Rata-rata 12 pekan terakhir",
    "roll_std_4": "Fluktuasi 4 pekan terakhir",
    "week_of_year": "Pekan ke berapa dalam tahun",
    "sin_week": "Pola musiman (sinus)",
    "cos_week": "Pola musiman (cosinus)",
    "month": "Bulan",
    "temperature": "Suhu rata-rata",
    "rainfall": "Curah hujan",
    "humidity": "Kelembapan",
}


def build_model(name: str, config: dict[str, Any]):
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.linear_model import LinearRegression
    from sklearn.tree import DecisionTreeRegressor

    random_state = int(config.get("random_state", 42))
    if name == "random_forest":
        depth = int(config.get("max_depth", 0)) or None
        return RandomForestRegressor(
            n_estimators=int(config.get("n_estimators", 400)),
            max_depth=depth,
            min_samples_leaf=int(config.get("min_samples_leaf", 2)),
            random_state=random_state,
            n_jobs=int(config.get("n_jobs", -1)),
        )
    if name == "decision_tree":
        depth = int(config.get("max_depth", 0)) or 10
        return DecisionTreeRegressor(
            max_depth=depth,
            min_samples_leaf=int(config.get("min_samples_leaf", 2)),
            random_state=random_state,
        )
    return LinearRegression()


def compute_metrics(actual: np.ndarray, predicted: np.ndarray) -> dict[str, Any]:
    import numpy as np
    actual = np.asarray(actual, dtype=float)
    predicted = np.maximum(0, np.asarray(predicted, dtype=float))
    from sklearn.metrics import mean_absolute_error, mean_squared_error
    mae = float(mean_absolute_error(actual, predicted))
    rmse = float(math.sqrt(mean_squared_error(actual, predicted)))
    nonzero = actual > 0
    zero_count = int((~nonzero).sum())
    if nonzero.sum() == 0:
        mape = None
    else:
        mape = float(np.mean(np.abs((actual[nonzero] - predicted[nonzero]) / actual[nonzero])) * 100)
    # WAPE = total error / total permintaan aktual. Metrik ini dipakai sebagai
    # ukuran utama karena MAPE meledak pada pekan dengan permintaan sangat
    # rendah (mis. pekan ketika stok hampir kosong), bukan karena model buruk.
    total_actual = float(actual.sum())
    wape = (
        float(np.abs(actual - predicted).sum() / total_actual * 100)
        if total_actual > 0 else None
    )
    return {
        "mae": round(mae, 2),
        "rmse": round(rmse, 2),
        "mape": round(mape, 2) if mape is not None else None,
        "wape": round(wape, 2) if wape is not None else None,
        "mape_zero_actual": zero_count,
        "accuracy_indikatif": round(max(0.0, 100 - wape), 2) if wape is not None else None,
    }


def feature_importance(model, name: str) -> list[dict[str, Any]]:
    import numpy as np
    if name == "linear_regression":
        raw = np.abs(np.asarray(model.coef_, dtype=float)).ravel()
    else:
        raw = np.asarray(model.feature_importances_, dtype=float)
    total = raw.sum() or 1.0
    pairs = [
        {"feature": col, "label": FEATURE_LABELS.get(col, col), "importance": round(float(value / total), 4)}
        for col, value in zip(FEATURE_COLUMNS, raw)
    ]
    return sorted(pairs, key=lambda item: item["importance"], reverse=True)


def _seasonal_naive(frame: pd.DataFrame) -> np.ndarray:
    """Baseline: prakiraan = permintaan pekan yang sama tahun lalu."""
    import numpy as np
    return np.maximum(0, frame["lag_52"].to_numpy(dtype=float))


def train_and_evaluate(
    bundle: DatasetBundle,
    config: dict[str, Any],
    horizon: int,
    start_date: pd.Timestamp | None = None,
    primary_model: str | None = None,
) -> dict[str, Any]:
    import numpy as np
    import pandas as pd
    features = bundle.features
    requested = primary_model or config.get("primary_model", "auto")
    test_ratio = float(config.get("test_ratio", 0.2))
    if len(features) < 64:
        raise ValueError(
            "Data fitur tidak cukup untuk pemisahan latih/validasi/uji "
            "kronologis (minimal 64 baris)."
        )
    # Ukuran uji sama seperti sebelum iterasi 1 (test_ratio dari data);
    # validasi memakai ukuran yang sama, diambil tepat sebelum data uji.
    test_size = max(8, int(round(len(features) * test_ratio)))
    test_size = min(test_size, (len(features) - 40) // 2)
    if test_size < 8:
        raise ValueError("Data tidak cukup untuk membentuk data validasi dan uji kronologis.")
    validation_size = test_size

    test = features.iloc[-test_size:]
    validation = features.iloc[-(test_size + validation_size):-test_size]
    train_core = features.iloc[:-(test_size + validation_size)]
    # Data latih untuk penilaian uji = latih awal + validasi (setara data
    # latih 80% pada skema lama), sehingga metrik uji sebanding.
    train = features.iloc[:-test_size]
    y_validation = validation["demand"].to_numpy(dtype=float)
    y_test = test["demand"].to_numpy(dtype=float)

    # 1) Pemilihan model pada data validasi (model dilatih hanya pada
    #    latih awal, belum pernah melihat validasi maupun uji).
    validation_metrics: dict[str, dict[str, Any]] = {}
    for name in MODEL_LABELS:
        model = build_model(name, config)
        model.fit(train_core[FEATURE_COLUMNS], train_core["demand"].to_numpy(dtype=float))
        pred = np.maximum(0, model.predict(validation[FEATURE_COLUMNS]))
        validation_metrics[name] = compute_metrics(y_validation, pred)
    validation_metrics[BASELINE_NAME] = compute_metrics(
        y_validation, _seasonal_naive(validation)
    )

    if requested == "auto":
        primary = min(
            MODEL_LABELS,
            key=lambda name: (
                validation_metrics[name].get("wape")
                if validation_metrics[name].get("wape") is not None else float("inf"),
                validation_metrics[name].get("mae", float("inf")),
            ),
        )
        selection_basis = "validation_wape"
    else:
        primary = requested
        selection_basis = "manual"

    # 2) Penilaian akhir pada data uji (tidak dipakai memilih model).
    trained: dict[str, Any] = {}
    predictions: dict[str, np.ndarray] = {}
    metrics: dict[str, dict[str, Any]] = {}
    for name in MODEL_LABELS:
        model = build_model(name, config)
        model.fit(train[FEATURE_COLUMNS], train["demand"].to_numpy(dtype=float))
        pred = np.maximum(0, model.predict(test[FEATURE_COLUMNS]))
        trained[name] = model
        predictions[name] = pred
        metrics[name] = compute_metrics(y_test, pred)
        metrics[name]["validation_wape"] = validation_metrics[name].get("wape")
        metrics[name]["validation_mae"] = validation_metrics[name].get("mae")

    baseline_test_metrics = compute_metrics(y_test, _seasonal_naive(test))
    baseline_test_metrics["validation_wape"] = validation_metrics[BASELINE_NAME].get("wape")
    baseline_test_metrics["validation_mae"] = validation_metrics[BASELINE_NAME].get("mae")
    metrics[BASELINE_NAME] = baseline_test_metrics
    predictions[BASELINE_NAME] = _seasonal_naive(test)

    # Backtest rekursif rolling-origin di wilayah uji untuk model terpilih:
    # meniru prakiraan produksi (prediksi masuk kembali sebagai lag) dan
    # menjadi dasar kalibrasi interval per langkah horizon.
    backtest_config = dict(config)
    if primary == "random_forest":
        backtest_config["n_estimators"] = min(
            int(config.get("n_estimators", 400)), BACKTEST_MAX_ESTIMATORS
        )

    def _fit_predictor(train_frame: pd.DataFrame):
        model = build_model(primary, backtest_config)
        model.fit(
            train_frame[FEATURE_COLUMNS],
            train_frame["demand"].to_numpy(dtype=float),
        )
        return lambda X: model.predict(X[FEATURE_COLUMNS])

    recursive = recursive_backtest(
        bundle, horizon, test.index.min(), _fit_predictor
    )
    if recursive is not None:
        recursive["model_name"] = primary
        recursive["backtest_n_estimators"] = (
            backtest_config.get("n_estimators") if primary == "random_forest" else None
        )

    # Model final dilatih pada seluruh data untuk prakiraan ke depan.
    final_model = build_model(primary, config)
    final_model.fit(features[FEATURE_COLUMNS], features["demand"].to_numpy(dtype=float))
    forecast = forecast_recursive(
        bundle, horizon, lambda X: final_model.predict(X[FEATURE_COLUMNS]), start_date
    )
    one_step_residuals = y_test - predictions[primary]
    offsets, interval_method = offsets_for_horizon(
        recursive, one_step_residuals, horizon
    )
    forecast["lower_bound"] = [
        max(0.0, float(value) + offsets[i][0])
        for i, value in enumerate(forecast["predicted"])
    ]
    forecast["upper_bound"] = [
        float(value) + offsets[i][1]
        for i, value in enumerate(forecast["predicted"])
    ]

    backtest = pd.DataFrame({
        "week": test.index,
        "actual": y_test,
        "predicted": predictions[primary],
    })

    return {
        "primary_model": primary,
        "requested_model": requested,
        "model_label": MODEL_LABELS[primary],
        "selection_basis": selection_basis,
        "metrics": metrics,
        "primary_metrics": metrics[primary],
        "validation_metrics": validation_metrics,
        "baseline": {
            "name": BASELINE_NAME,
            "label": BASELINE_LABEL,
            "validation_metrics": validation_metrics[BASELINE_NAME],
            "test_metrics": baseline_test_metrics,
            "primary_beats_baseline_test": (
                metrics[primary].get("wape") is not None
                and baseline_test_metrics.get("wape") is not None
                and metrics[primary]["wape"] < baseline_test_metrics["wape"]
            ),
        },
        "backtest": backtest,
        "recursive_backtest": recursive,
        "interval_method": interval_method,
        "interval_nominal_coverage": 0.95,
        "forecast": forecast[["predicted", "lower_bound", "upper_bound"]],
        "feature_importance": feature_importance(final_model, primary),
        "train_size": int(len(train)),
        "validation_size": int(len(validation)),
        "test_size": int(len(test)),
        "train_start": train.index.min(),
        "train_end": train.index.max(),
        "validation_start": validation.index.min(),
        "validation_end": validation.index.max(),
        "test_start": test.index.min(),
        "test_end": test.index.max(),
        "horizon": horizon,
    }
