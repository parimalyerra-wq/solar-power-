"""
ML Model service: loads solar_model_bundle.pkl and solar datasets,
provides strict prediction, live test-set metric verification,
and chronological evaluation series.
"""

import os
import pickle
import json
from datetime import datetime
from typing import Optional, Dict, Any, List

import pandas as pd
import numpy as np
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

from app.schemas.schemas import parse_strict_timestamp

from app.services.deviation_classifier import (
    classify_deviation,
    get_threshold_for_plant,
    STATUS_UNDERPERFORMANCE,
    STATUS_ABOVE_EXPECTED,
    STATUS_NORMAL,
)

# ── Paths ──────────────────────────────────────────────────────────────────────
BASE_DIR          = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODEL_BUNDLE_PATH = os.path.join(BASE_DIR, "ml_models", "solar_model_bundle.pkl")
METRICS_PATH      = os.path.join(BASE_DIR, "ml_models", "model_metrics.json")
DAYTIME_CSV_PATH  = os.path.join(BASE_DIR, "..", "datasets", "training", "solar_daytime_training_dataset.csv")
PLANT2_CSV_PATH   = os.path.join(BASE_DIR, "..", "datasets", "raw", "Plant_2_Generation_Data.csv")

TRAIN_CUTOFF_STR  = "2020-06-11 10:00:00"
PLANT_NAMES       = {
    4135001: "Plant 1 (4135001)",
    4136001: "Plant 2 (4136001)",
}

# ── Load Model Bundle ──────────────────────────────────────────────────────────
model_error: Optional[str] = None
try:
    with open(MODEL_BUNDLE_PATH, "rb") as f:
        _bundle = pickle.load(f)
    calibration_model  = _bundle["model"]
    FEATURES           = _bundle["features"]
    TARGET             = _bundle["target"]
    PLANT_MAPPING      = {int(k): int(v) for k, v in _bundle["plant_mapping"].items()}
    ANOMALY_THRESHOLDS = {int(k): float(v) for k, v in _bundle["anomaly_thresholds"].items()}
    print(f"[ML] Model loaded. Features: {FEATURES}")
except Exception as e:
    model_error        = str(e)
    print(f"[ML] ERROR loading model bundle: {e}")
    calibration_model  = None
    FEATURES           = [
        "IRRADIATION", "MODULE_TEMPERATURE", "AMBIENT_TEMPERATURE", "TEMP_GAP",
        "IRRAD_X_MODTEMP", "HOUR_SIN", "HOUR_COS", "PLANT_ENC", "IRR_CHANGE",
    ]
    TARGET             = "AC_POWER_PLANT"
    PLANT_MAPPING      = {4135001: 0, 4136001: 1}
    ANOMALY_THRESHOLDS = {0: 2168.6972538302575, 1: 4673.128173573306}

# ── Load Static Reference Metrics ──────────────────────────────────────────────
try:
    with open(METRICS_PATH, "r", encoding="utf-8") as f:
        MODEL_METRICS = json.load(f)
except Exception as e:
    print(f"[ML] WARNING: Could not load metrics file: {e}")
    MODEL_METRICS = {}

# ── Load & Preprocess Datasets ─────────────────────────────────────────────────
print("[ML] Loading solar datasets…")

daytime_error: Optional[str] = None
try:
    df_daytime = pd.read_csv(DAYTIME_CSV_PATH)
    df_daytime["DATE_TIME"] = pd.to_datetime(df_daytime["DATE_TIME"])
    df_daytime = df_daytime.sort_values(["PLANT_ID", "DATE_TIME"]).reset_index(drop=True)
    df_daytime["DATE"] = df_daytime["DATE_TIME"].dt.date

    # Reproduce exact feature engineering from training notebook
    gap    = df_daytime.groupby(["PLANT_ID", "DATE"])["DATE_TIME"].diff()
    change = df_daytime.groupby(["PLANT_ID", "DATE"])["IRRADIATION"].diff()
    df_daytime["IRR_CHANGE"]      = change.where(gap == pd.Timedelta("15min"), 0.0)
    df_daytime["TEMP_GAP"]        = df_daytime["MODULE_TEMPERATURE"] - df_daytime["AMBIENT_TEMPERATURE"]
    df_daytime["IRRAD_X_MODTEMP"] = df_daytime["IRRADIATION"] * df_daytime["MODULE_TEMPERATURE"]

    # Unseen chronological test period (strictly after training cutoff)
    unseen_test_df = df_daytime[df_daytime["DATE_TIME"] > TRAIN_CUTOFF_STR].copy()
    if calibration_model is not None and not unseen_test_df.empty:
        raw_preds = calibration_model.predict(unseen_test_df[FEATURES])
        unseen_test_df["PREDICTED_KW"]   = np.maximum(0.0, np.round(raw_preds, 2))
        unseen_test_df["THRESHOLD_KW"]   = unseen_test_df["PLANT_ENC"].map(ANOMALY_THRESHOLDS)
        classified = [
            classify_deviation(a, p, t)
            for a, p, t in zip(
                unseen_test_df["AC_POWER_PLANT"],
                unseen_test_df["PREDICTED_KW"],
                unseen_test_df["THRESHOLD_KW"],
            )
        ]
        unseen_test_df["ERROR_KW"]       = [c["deviation"] for c in classified]
        unseen_test_df["ABS_ERROR_KW"]   = [c["absolute_deviation"] for c in classified]
        unseen_test_df["PCT_DEVIATION"]  = np.where(
            unseen_test_df["PREDICTED_KW"] > 0,
            (unseen_test_df["ERROR_KW"] / unseen_test_df["PREDICTED_KW"]) * 100.0,
            0.0,
        )
        unseen_test_df["IS_ANOMALY"]     = [c["is_anomaly"] for c in classified]
        unseen_test_df["DEVIATION_TYPE"] = [c["status"] for c in classified]

    print(f"[ML] Daytime dataset: {len(df_daytime)} rows | Unseen test rows: {len(unseen_test_df)}")
except Exception as e:
    daytime_error  = str(e)
    print(f"[ML] ERROR loading daytime dataset: {e}")
    df_daytime     = pd.DataFrame()
    unseen_test_df = pd.DataFrame()

plant2_error: Optional[str] = None
try:
    df_p2g = pd.read_csv(PLANT2_CSV_PATH)
    df_p2g["DATE_TIME"] = pd.to_datetime(df_p2g["DATE_TIME"])
    print(f"[ML] Plant 2 inverter dataset: {len(df_p2g)} rows")
except Exception as e:
    plant2_error = str(e)
    print(f"[ML] ERROR loading Plant 2 generation dataset: {e}")
    df_p2g = pd.DataFrame()


# ── Health & Live Evaluation Helpers ───────────────────────────────────────────

def get_ml_health_status() -> Dict[str, Any]:
    """Return structured availability and record counts for ML model & datasets."""
    model_ok   = calibration_model is not None
    daytime_ok = not df_daytime.empty and not unseen_test_df.empty
    plant2_ok  = not df_p2g.empty

    return {
        "model_loaded": model_ok,
        "model_error": model_error,
        "datasets": {
            "daytime_available": daytime_ok,
            "daytime_records": int(len(df_daytime)),
            "unseen_test_records": int(len(unseen_test_df)),
            "daytime_error": daytime_error,
            "plant2_inverter_available": plant2_ok,
            "plant2_inverter_records": int(len(df_p2g)),
            "plant2_error": plant2_error,
            "all_available": daytime_ok and plant2_ok,
        },
    }


def _calc_metrics_for_frame(frame: pd.DataFrame) -> Dict[str, Any]:
    y_true = frame[TARGET].to_numpy(dtype=float)
    y_pred = frame["PREDICTED_KW"].to_numpy(dtype=float)
    mae    = float(mean_absolute_error(y_true, y_pred))
    rmse   = float(np.sqrt(mean_squared_error(y_true, y_pred)))
    r2     = float(r2_score(y_true, y_pred))
    anom_count = int(frame["IS_ANOMALY"].sum()) if "IS_ANOMALY" in frame.columns else 0
    return {
        "records": int(len(frame)),
        "anomalies": anom_count,
        "mae": round(mae, 3),
        "rmse": round(rmse, 3),
        "r2": round(r2, 4),
        "exact_mae": mae,
        "exact_rmse": rmse,
        "exact_r2": r2,
    }


def compute_live_unseen_metrics() -> Optional[Dict[str, Any]]:
    """
    Compute genuine MAE, RMSE, and R² directly from the unseen chronological
    test dataset using the loaded SVR calibration model (never hardcoded).
    """
    if calibration_model is None or unseen_test_df.empty:
        return None

    eval_df = unseen_test_df.copy()
    if "PREDICTED_KW" not in eval_df.columns:
        eval_df["PREDICTED_KW"] = calibration_model.predict(eval_df[FEATURES])
        eval_df["ERROR_KW"]     = eval_df[TARGET] - eval_df["PREDICTED_KW"]
        eval_df["ABS_ERROR_KW"] = eval_df["ERROR_KW"].abs()
        eval_df["THRESHOLD_KW"] = eval_df["PLANT_ENC"].map(ANOMALY_THRESHOLDS)
        eval_df["IS_ANOMALY"]   = eval_df["ABS_ERROR_KW"] > eval_df["THRESHOLD_KW"]

    overall = _calc_metrics_for_frame(eval_df)
    overall["evaluation_period"] = (
        f"{eval_df['DATE_TIME'].min().strftime('%Y-%m-%d %H:%M:%S')} to "
        f"{eval_df['DATE_TIME'].max().strftime('%Y-%m-%d %H:%M:%S')}"
    )
    overall["training_cutoff"] = TRAIN_CUTOFF_STR
    overall["train_records"]   = int((df_daytime["DATE_TIME"] <= TRAIN_CUTOFF_STR).sum())
    overall["per_plant"]       = {}

    for pid in sorted(PLANT_MAPPING.keys()):
        sub = eval_df[eval_df["PLANT_ID"] == pid]
        if not sub.empty:
            m = _calc_metrics_for_frame(sub)
            m["plant_id"] = pid
            m["plant_name"] = PLANT_NAMES.get(pid, f"Plant {pid}")
            m["threshold_kw"] = round(ANOMALY_THRESHOLDS[PLANT_MAPPING[pid]], 2)
            overall["per_plant"][str(pid)] = m

    return overall


def get_unseen_test_series(
    plant_id: Optional[int] = None,
    max_points: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Return chronological actual vs predicted readings from the complete unseen
    test period (including both normal and anomalous timestamps).
    """
    if calibration_model is None or unseen_test_df.empty:
        raise RuntimeError("Unseen test dataset or calibration model is unavailable.")

    if plant_id is not None and plant_id not in PLANT_MAPPING:
        raise ValueError(
            f"Unsupported plant_id '{plant_id}'. Supported plants: {sorted(PLANT_MAPPING.keys())}"
        )

    df = unseen_test_df.copy()
    if "PREDICTED_KW" not in df.columns:
        raw_preds = calibration_model.predict(df[FEATURES])
        df["PREDICTED_KW"]  = np.maximum(0.0, np.round(raw_preds, 2))
        df["THRESHOLD_KW"]  = df["PLANT_ENC"].map(ANOMALY_THRESHOLDS)
        classified = [
            classify_deviation(a, p, t)
            for a, p, t in zip(df[TARGET], df["PREDICTED_KW"], df["THRESHOLD_KW"])
        ]
        df["ERROR_KW"]       = [c["deviation"] for c in classified]
        df["ABS_ERROR_KW"]   = [c["absolute_deviation"] for c in classified]
        df["PCT_DEVIATION"]  = np.where(df["PREDICTED_KW"] > 0, (df["ERROR_KW"] / df["PREDICTED_KW"]) * 100.0, 0.0)
        df["IS_ANOMALY"]     = [c["is_anomaly"] for c in classified]
        df["DEVIATION_TYPE"] = [c["status"] for c in classified]

    if plant_id is not None:
        df = df[df["PLANT_ID"] == plant_id]

    df = df.sort_values(["DATE_TIME", "PLANT_ID"]).reset_index(drop=True)
    total_available = len(df)

    sampled = False
    if max_points is not None and max_points > 0 and total_available > max_points:
        indices = np.linspace(0, total_available - 1, num=max_points, dtype=int)
        df = df.iloc[indices]
        sampled = True

    series: List[Dict[str, Any]] = []
    for _, r in df.iterrows():
        series.append({
            "timestamp":          r["DATE_TIME"].strftime("%Y-%m-%d %H:%M:%S"),
            "plant_id":           int(r["PLANT_ID"]),
            "irradiation":        round(float(r["IRRADIATION"]), 4),
            "module_temperature": round(float(r["MODULE_TEMPERATURE"]), 2),
            "ambient_temperature": round(float(r["AMBIENT_TEMPERATURE"]), 2),
            "actual_kw":          round(float(r[TARGET]), 2),
            "predicted_kw":       round(float(r["PREDICTED_KW"]), 2),
            "abs_error_kw":       round(float(r["ABS_ERROR_KW"]), 2),
            "pct_deviation":      round(float(r["PCT_DEVIATION"]), 2),
            "threshold_kw":       round(float(r["THRESHOLD_KW"]), 2),
            "is_anomaly":         bool(r["IS_ANOMALY"]),
            "deviation_type":     str(r["DEVIATION_TYPE"]),
        })

    anom_in_series = sum(1 for pt in series if pt["is_anomaly"])
    return {
        "plant_id": plant_id,
        "evaluation_period": (
            f"{unseen_test_df['DATE_TIME'].min().strftime('%Y-%m-%d %H:%M:%S')} to "
            f"{unseen_test_df['DATE_TIME'].max().strftime('%Y-%m-%d %H:%M:%S')}"
        ),
        "total_unseen_points": total_available,
        "returned_points": len(series),
        "sampled": sampled,
        "normal_points": len(series) - anom_in_series,
        "anomaly_points": anom_in_series,
        "series": series,
    }


# ── Prediction Function ────────────────────────────────────────────────────────

def build_diagnosis(
    pred_kw: float,
    actual: Optional[float],
    abs_error: Optional[float],
    pct_deviation: Optional[float],
    is_anomaly: Optional[bool],
    deviation_type: Optional[str],
    threshold_kw: float,
    irradiation: float,
    module_temperature: float,
    ambient_temperature: float,
    plant_id: int,
) -> str:
    """Generate a contextual diagnosis without premature hardware fault labelling."""
    temp_gap = module_temperature - ambient_temperature

    if actual is None:
        return (
            f"Expected AC output is {pred_kw:.2f} kW for Plant {plant_id} given "
            f"{irradiation:.3f} kW/m² irradiance and {module_temperature:.1f}°C module temperature. "
            f"Calibrated anomaly threshold: {threshold_kw:.2f} kW. Provide Observed Actual AC Power to evaluate deviations."
        )

    pct_text = f" ({pct_deviation:+.1f}%)" if pct_deviation is not None else ""

    if is_anomaly:
        if deviation_type == STATUS_UNDERPERFORMANCE:
            if irradiation > 0.4 and temp_gap > 15.0:
                return (
                    f"Provisional underperformance deviation: actual {actual:.2f} kW vs predicted {pred_kw:.2f} kW "
                    f"({abs_error:.2f} kW deficit{pct_text}) under strong irradiance ({irradiation:.3f} kW/m²) "
                    f"and elevated thermal differential (+{temp_gap:.1f}°C). Exceeds Plant {plant_id}'s 95th-percentile "
                    f"threshold ({threshold_kw:.2f} kW). Possible factors include thermal derating, curtailment, or inverter trip; "
                    f"verify inverter-level telemetry before confirming an equipment fault."
                )
            elif irradiation > 0.4:
                return (
                    f"Provisional underperformance deviation: actual {actual:.2f} kW is below predicted {pred_kw:.2f} kW "
                    f"({abs_error:.2f} kW deficit{pct_text}) despite solid irradiance ({irradiation:.3f} kW/m²). "
                    f"Exceeds Plant {plant_id}'s threshold ({threshold_kw:.2f} kW). Possible causes include grid export limits, "
                    f"sub-interval cloud transients, or inverter disconnect; inspect inverter telemetry before attributing fault."
                )
            else:
                return (
                    f"Provisional underperformance deviation ({abs_error:.2f} kW deficit{pct_text}) during low or variable "
                    f"irradiance ({irradiation:.3f} kW/m²), exceeding Plant {plant_id}'s {threshold_kw:.2f} kW threshold. "
                    f"Diffuse irradiance dynamics or localized cloud cover should be checked before confirming hardware issues."
                )
        elif deviation_type == STATUS_ABOVE_EXPECTED:
            return (
                f"Generation exceeds SVR forecast by {abs_error:.2f} kW{pct_text} under "
                f"{irradiation:.3f} kW/m² irradiance (above +{threshold_kw:.2f} kW threshold). "
                f"Often associated with cloud-edge irradiance enhancement or wind cooling; review sensor calibration if persistent."
            )
    return (
        f"Operation is NORMAL. Residual error ({abs_error:.2f} kW{pct_text}) is within "
        f"Plant {plant_id}'s 95th-percentile calibration boundary (±{threshold_kw:.2f} kW)."
    )


def run_prediction(
    plant_id: int,
    irradiation: float,
    module_temperature: float,
    ambient_temperature: float,
    irr_change: Optional[float] = 0.0,
    hour: Optional[float] = None,
    timestamp_str: Optional[str] = None,
    actual_ac_power: Optional[float] = None,
) -> Dict[str, Any]:
    """Core prediction function. Validates inputs, builds all 9 features, and runs the SVR model."""

    if calibration_model is None:
        raise RuntimeError("ML calibration model is not loaded.")

    threshold_exact = get_threshold_for_plant(plant_id, PLANT_MAPPING, ANOMALY_THRESHOLDS)
    plant_enc = PLANT_MAPPING[plant_id]

    # Validate timestamp strictly if supplied
    parsed_dt: Optional[datetime] = None
    if timestamp_str is not None and str(timestamp_str).strip() != "":
        parsed_dt = parse_strict_timestamp(str(timestamp_str))

    # Resolve hour (preserving valid 0.0!)
    if hour is not None:
        hour_val = float(hour)
        if not (0.0 <= hour_val < 24.0):
            raise ValueError(f"Invalid hour '{hour_val}'. Must satisfy 0.0 <= hour < 24.0.")
        time_display = parsed_dt.strftime("%Y-%m-%d %H:%M:%S") if parsed_dt else f"Hour {hour_val:.2f}"
    elif parsed_dt is not None:
        hour_val = parsed_dt.hour + (parsed_dt.minute / 60.0) + (parsed_dt.second / 3600.0)
        time_display = parsed_dt.strftime("%Y-%m-%d %H:%M:%S")
    else:
        now = datetime.now()
        hour_val = now.hour + (now.minute / 60.0)
        time_display = now.strftime("%Y-%m-%d %H:%M:%S")

    irr_change_val = float(irr_change) if irr_change is not None else 0.0

    hour_sin = float(np.sin(2 * np.pi * hour_val / 24.0))
    hour_cos = float(np.cos(2 * np.pi * hour_val / 24.0))
    temp_gap = float(module_temperature) - float(ambient_temperature)
    irrad_x_modtemp = float(irradiation) * float(module_temperature)

    feature_dict = {
        "IRRADIATION":         float(irradiation),
        "MODULE_TEMPERATURE":  float(module_temperature),
        "AMBIENT_TEMPERATURE": float(ambient_temperature),
        "TEMP_GAP":            float(temp_gap),
        "IRRAD_X_MODTEMP":     float(irrad_x_modtemp),
        "HOUR_SIN":            float(hour_sin),
        "HOUR_COS":            float(hour_cos),
        "PLANT_ENC":           int(plant_enc),
        "IRR_CHANGE":          float(irr_change_val),
    }

    X_input  = pd.DataFrame([feature_dict])[FEATURES]
    raw_pred = float(calibration_model.predict(X_input)[0])
    # Physically invalid negative AC power predictions are clamped to 0.0 kW
    pred_kw  = max(0.0, round(raw_pred, 2))

    classification = classify_deviation(actual_ac_power, pred_kw, threshold_exact)
    threshold_kw   = round(threshold_exact, 2)
    abs_error      = classification["absolute_deviation"]
    is_anomaly     = classification["is_anomaly"]
    deviation_type = classification["status"]
    pct_deviation  = (
        round((classification["deviation"] / pred_kw) * 100.0, 2)
        if (classification["deviation"] is not None and pred_kw > 0)
        else None
    )
    flag_reason = None
    if actual_ac_power is not None:
        actual_val = float(actual_ac_power)
        pct_str = f" ({pct_deviation:+.1f}%)" if pct_deviation is not None else ""
        if is_anomaly:
            flag_reason = (
                f"Flagged ({deviation_type}): actual ({actual_val:.2f} kW) - predicted ({pred_kw:.2f} kW) = "
                f"{classification['deviation']:+.2f} kW{pct_str} exceeds Plant {plant_id} threshold (±{threshold_kw:.2f} kW)."
            )
        else:
            flag_reason = (
                f"Within bounds (NORMAL): deviation {classification['deviation']:+.2f} kW{pct_str} within "
                f"Plant {plant_id} threshold (±{threshold_kw:.2f} kW)."
            )

    diagnosis = build_diagnosis(
        pred_kw,
        actual_ac_power,
        abs_error,
        pct_deviation,
        is_anomaly,
        deviation_type,
        threshold_kw,
        float(irradiation),
        float(module_temperature),
        float(ambient_temperature),
        plant_id,
    )

    return {
        "plant_id":              plant_id,
        "plant_enc":             plant_enc,
        "timestamp":             time_display,
        "features":              feature_dict,
        "predicted_ac_power":    pred_kw,
        "actual_ac_power":       float(actual_ac_power) if actual_ac_power is not None else None,
        "deviation":             classification["deviation"],
        "absolute_deviation":    abs_error,
        "threshold":             threshold_kw,
        "status":                deviation_type,
        "performance_type":      deviation_type,
        "is_anomaly":            is_anomaly,
        "predicted_ac_power_kw": pred_kw,
        "actual_ac_power_kw":    float(actual_ac_power) if actual_ac_power is not None else None,
        "abs_error_kw":          abs_error,
        "pct_deviation":         pct_deviation,
        "threshold_kw":          threshold_kw,
        "deviation_type":        deviation_type,
        "flag_reason":           flag_reason,
        "diagnosis":             diagnosis,
    }
