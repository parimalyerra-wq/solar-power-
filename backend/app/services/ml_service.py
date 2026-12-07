"""
ML Model service: loads the solar_model_bundle.pkl and provides
prediction and anomaly detection functions.
Preserves all original preprocessing, feature engineering, and threshold logic.
"""

import os
import pickle
import json
from datetime import datetime
from typing import Optional, Dict, Any, Tuple

import pandas as pd
import numpy as np

from app.services.deviation_classifier import (
    classify_deviation,
    get_threshold_for_plant,
    STATUS_UNDERPERFORMANCE,
    STATUS_ABOVE_EXPECTED,
    STATUS_NORMAL,
)

# ── Paths ──────────────────────────────────────────────────────────────────────
BASE_DIR           = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODEL_BUNDLE_PATH  = os.path.join(BASE_DIR, "ml_models", "solar_model_bundle.pkl")
METRICS_PATH       = os.path.join(BASE_DIR, "ml_models", "model_metrics.json")
DAYTIME_CSV_PATH   = os.path.join(BASE_DIR, "..", "datasets", "training", "solar_daytime_training_dataset.csv")
PLANT2_CSV_PATH    = os.path.join(BASE_DIR, "..", "datasets", "raw", "Plant_2_Generation_Data.csv")

# ── Load Model Bundle ──────────────────────────────────────────────────────────
try:
    with open(MODEL_BUNDLE_PATH, "rb") as f:
        _bundle = pickle.load(f)
    calibration_model   = _bundle["model"]
    FEATURES            = _bundle["features"]
    TARGET              = _bundle["target"]
    PLANT_MAPPING       = _bundle["plant_mapping"]           # {4135001: 0, 4136001: 1}
    ANOMALY_THRESHOLDS  = {int(k): float(v) for k, v in _bundle["anomaly_thresholds"].items()}
    print(f"[ML] Model loaded. Features: {FEATURES}")
except Exception as e:
    print(f"[ML] ERROR loading model bundle: {e}")
    calibration_model  = None
    FEATURES           = ["IRRADIATION","MODULE_TEMPERATURE","AMBIENT_TEMPERATURE","TEMP_GAP",
                          "IRRAD_X_MODTEMP","HOUR_SIN","HOUR_COS","PLANT_ENC","IRR_CHANGE"]
    TARGET             = "AC_POWER_PLANT"
    PLANT_MAPPING      = {4135001: 0, 4136001: 1}
    ANOMALY_THRESHOLDS = {0: 2168.70, 1: 4673.13}

# ── Load Metrics ───────────────────────────────────────────────────────────────
try:
    with open(METRICS_PATH, "r", encoding="utf-8") as f:
        MODEL_METRICS = json.load(f)
except Exception as e:
    print(f"[ML] WARNING: Could not load metrics file: {e}")
    MODEL_METRICS = {}

# ── Load & Preprocess Datasets ─────────────────────────────────────────────────
print("[ML] Loading solar datasets…")

try:
    df_daytime = pd.read_csv(DAYTIME_CSV_PATH)
    df_daytime["DATE_TIME"] = pd.to_datetime(df_daytime["DATE_TIME"])
    df_daytime = df_daytime.sort_values(["PLANT_ID", "DATE_TIME"]).reset_index(drop=True)
    df_daytime["DATE"] = df_daytime["DATE_TIME"].dt.date

    # Reproduce the exact IRR_CHANGE engineering from the notebook
    gap    = df_daytime.groupby(["PLANT_ID", "DATE"])["DATE_TIME"].diff()
    change = df_daytime.groupby(["PLANT_ID", "DATE"])["IRRADIATION"].diff()
    df_daytime["IRR_CHANGE"] = change.where(gap == pd.Timedelta("15min"), 0.0)

    df_daytime["TEMP_GAP"]        = df_daytime["MODULE_TEMPERATURE"] - df_daytime["AMBIENT_TEMPERATURE"]
    df_daytime["IRRAD_X_MODTEMP"] = df_daytime["IRRADIATION"] * df_daytime["MODULE_TEMPERATURE"]

    # Unseen chronological test period (after training cutoff)
    unseen_test_df = df_daytime[df_daytime["DATE_TIME"] > "2020-06-11 10:00:00"].copy()
    if calibration_model is not None and not unseen_test_df.empty:
        raw_preds = calibration_model.predict(unseen_test_df[FEATURES])
        unseen_test_df["PREDICTED_KW"]    = np.maximum(0.0, np.round(raw_preds, 2))
        unseen_test_df["THRESHOLD_KW"]    = unseen_test_df["PLANT_ENC"].map(ANOMALY_THRESHOLDS)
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
        unseen_test_df["IS_ANOMALY"]     = [c["is_anomaly"] for c in classified]
        unseen_test_df["DEVIATION_TYPE"] = [c["status"] for c in classified]

    print(f"[ML] Daytime dataset: {len(df_daytime)} rows | Unseen test rows: {len(unseen_test_df)}")
except Exception as e:
    print(f"[ML] ERROR loading daytime dataset: {e}")
    df_daytime     = pd.DataFrame()
    unseen_test_df = pd.DataFrame()

try:
    df_p2g = pd.read_csv(PLANT2_CSV_PATH)
    df_p2g["DATE_TIME"] = pd.to_datetime(df_p2g["DATE_TIME"])
    print(f"[ML] Plant 2 inverter dataset: {len(df_p2g)} rows")
except Exception as e:
    print(f"[ML] ERROR loading Plant 2 generation dataset: {e}")
    df_p2g = pd.DataFrame()


# ── Prediction Function ────────────────────────────────────────────────────────

def build_diagnosis(pred_kw: float, actual: Optional[float], abs_error: Optional[float],
                    is_anomaly: Optional[bool], deviation_type: Optional[str],
                    threshold_kw: float, irradiation: float, module_temperature: float,
                    ambient_temperature: float, plant_id: int) -> str:
    """Generate a contextual diagnosis without premature hardware fault labelling."""
    temp_gap = module_temperature - ambient_temperature

    if actual is None:
        return (
            f"Expected AC output is {pred_kw:.1f} kW for Plant {plant_id} given "
            f"{irradiation:.3f} kW/m² irradiance and {module_temperature:.1f}°C module temperature. "
            f"Calibrated anomaly threshold: {threshold_kw:.1f} kW."
        )

    if is_anomaly:
        if deviation_type == STATUS_UNDERPERFORMANCE:
            if irradiation > 0.4 and temp_gap > 15.0:
                return (
                    f"Significant underperformance deviation ({abs_error:.1f} kW deficit) under strong irradiance "
                    f"({irradiation:.3f} kW/m²) and elevated thermal differential (+{temp_gap:.1f}°C). "
                    f"Exceeds the plant 95th-percentile threshold ({threshold_kw:.1f} kW). "
                    f"Possible causes: string disconnection, extreme cell thermal derating, or grid curtailment. "
                    f"Inverter-level telemetry is recommended before attributing to equipment failure."
                )
            elif irradiation > 0.4:
                return (
                    f"Actual generation ({actual:.1f} kW) substantially below expectation ({pred_kw:.1f} kW) "
                    f"despite solid solar availability ({irradiation:.3f} kW/m²). "
                    f"Deviation exceeds threshold ({threshold_kw:.1f} kW). "
                    f"Possible causes: grid export limitations, sub-interval cloud transients, or equipment trip. "
                    f"Inverter telemetry inspection is recommended."
                )
            else:
                return (
                    f"Generation deficit ({abs_error:.1f} kW) during low or variable irradiance "
                    f"({irradiation:.3f} kW/m²). Exceeds {threshold_kw:.1f} kW boundary. "
                    f"Diffuse irradiance dynamics or localized cloud transients may account for this deviation."
                )
        elif deviation_type == STATUS_ABOVE_EXPECTED:
            return (
                f"Generation exceeds model forecast by {abs_error:.1f} kW under "
                f"{irradiation:.3f} kW/m² irradiance (above +{threshold_kw:.1f} kW threshold). "
                f"Typically driven by cloud-edge reflection enhancement or superior module wind cooling."
            )
    return (
        f"Operation is NORMAL. Signed deviation ({actual - pred_kw:+.1f} kW, absolute {abs_error:.1f} kW) "
        f"is within the plant's 95th-percentile calibration boundary (±{threshold_kw:.1f} kW). "
        f"Generation tracks solar resource dynamics as expected."
    )


def run_prediction(
    plant_id: int,
    irradiation: float,
    module_temperature: float,
    ambient_temperature: float,
    irr_change: float = 0.0,
    hour: Optional[float] = None,
    timestamp_str: Optional[str] = None,
    actual_ac_power: Optional[float] = None,
) -> Dict[str, Any]:
    """Core prediction function. Builds all 9 features and runs the SVR model."""

    if calibration_model is None:
        raise RuntimeError("ML calibration model is not loaded.")

    threshold_exact = get_threshold_for_plant(plant_id, PLANT_MAPPING, ANOMALY_THRESHOLDS)
    plant_enc = PLANT_MAPPING[plant_id]

    # Resolve hour and display timestamp
    if hour is not None:
        hour_val      = float(hour)
        time_display  = timestamp_str or f"Hour {hour_val:.2f}"
    elif timestamp_str:
        try:
            dt           = pd.to_datetime(timestamp_str)
            hour_val     = dt.hour + (dt.minute / 60.0)
            time_display = dt.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            hour_val     = 12.0
            time_display = timestamp_str
    else:
        hour_val     = 12.0
        time_display = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    hour_sin = float(np.sin(2 * np.pi * hour_val / 24.0))
    hour_cos = float(np.cos(2 * np.pi * hour_val / 24.0))

    temp_gap        = module_temperature - ambient_temperature
    irrad_x_modtemp = irradiation * module_temperature

    feature_dict = {
        "IRRADIATION":         float(irradiation),
        "MODULE_TEMPERATURE":  float(module_temperature),
        "AMBIENT_TEMPERATURE": float(ambient_temperature),
        "TEMP_GAP":            float(temp_gap),
        "IRRAD_X_MODTEMP":     float(irrad_x_modtemp),
        "HOUR_SIN":            float(hour_sin),
        "HOUR_COS":            float(hour_cos),
        "PLANT_ENC":           int(plant_enc),
        "IRR_CHANGE":          float(irr_change),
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

    diagnosis = build_diagnosis(
        pred_kw, actual_ac_power, abs_error, is_anomaly, deviation_type,
        threshold_kw, irradiation, module_temperature, ambient_temperature, plant_id
    )

    return {
        "plant_id":              plant_id,
        "plant_enc":             plant_enc,
        "timestamp":             time_display,
        "features":              feature_dict,
        "predicted_ac_power":    pred_kw,
        "actual_ac_power":       actual_ac_power,
        "deviation":             classification["deviation"],
        "absolute_deviation":    abs_error,
        "threshold":             threshold_kw,
        "status":                deviation_type,
        "performance_type":      deviation_type,
        "is_anomaly":            is_anomaly,
        "predicted_ac_power_kw": pred_kw,
        "actual_ac_power_kw":    actual_ac_power,
        "abs_error_kw":          abs_error,
        "threshold_kw":          threshold_kw,
        "deviation_type":        deviation_type,
        "diagnosis":             diagnosis,
    }
