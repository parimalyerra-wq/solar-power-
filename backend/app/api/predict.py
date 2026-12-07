"""
Prediction API routes.
POST /api/predict — run SVR regression with 9-feature vector
GET  /api/kaggle-sample — auto-fill from unseen test dataset
GET  /api/metrics — model validation metrics
"""

from typing import Optional
from fastapi import APIRouter, HTTPException, Query

from app.schemas.schemas import PredictRequest, PredictResponse
from app.services.ml_service import (
    run_prediction, calibration_model, unseen_test_df,
    FEATURES, TARGET, PLANT_MAPPING, ANOMALY_THRESHOLDS, MODEL_METRICS
)

router = APIRouter(prefix="/api", tags=["Machine Learning"])


@router.post("/predict", response_model=PredictResponse)
def predict_solar_power(req: PredictRequest):
    """
    Accepts 9-feature plant telemetry, runs calibrated SVR model,
    compares against 95th-percentile anomaly threshold, and returns
    a contextual diagnosis without premature hardware fault labelling.
    """
    if calibration_model is None:
        raise HTTPException(status_code=500, detail="ML calibration model is not loaded.")
    try:
        result = run_prediction(
            plant_id=req.plant_id,
            irradiation=req.irradiation,
            module_temperature=req.module_temperature,
            ambient_temperature=req.ambient_temperature,
            irr_change=req.irr_change or 0.0,
            hour=req.hour,
            timestamp_str=req.timestamp_str,
            actual_ac_power=req.actual_ac_power,
        )
        return PredictResponse(**result)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/kaggle-sample")
def get_kaggle_sample(
    mode: str = Query("normal", description="'normal' or 'anomaly'"),
    plant_id: Optional[int] = Query(None, description="4135001 or 4136001")
):
    """
    Returns a real unseen test row for form auto-fill.
    Reads from the chronological test period (after 2020-06-11 10:00:00).
    """
    if unseen_test_df.empty or calibration_model is None:
        raise HTTPException(status_code=503, detail="Unseen test dataset is not initialised.")

    filtered = unseen_test_df.copy()
    if isinstance(plant_id, int):
        filtered = filtered[filtered["PLANT_ID"] == plant_id]

    if mode == "above_expected":
        subset = filtered[filtered["DEVIATION_TYPE"] == "ABOVE EXPECTED"].sort_values("ERROR_KW", ascending=False)
    elif mode == "anomaly":
        subset = filtered[filtered["IS_ANOMALY"] == True].sort_values("ABS_ERROR_KW", ascending=False)
    else:
        subset = filtered[filtered["IS_ANOMALY"] == False]

    if subset.empty:
        raise HTTPException(status_code=404, detail=f"No unseen records found for mode='{mode}'.")

    row     = subset.iloc[0]
    dt_str  = row["DATE_TIME"].strftime("%Y-%m-%d %H:%M:%S")
    hour_val = round(row["DATE_TIME"].hour + row["DATE_TIME"].minute / 60.0, 2)

    return {
        "mode":                mode,
        "is_anomaly":          bool(row["IS_ANOMALY"]),
        "plant_id":            int(row["PLANT_ID"]),
        "timestamp_str":       dt_str,
        "hour":                hour_val,
        "irradiation":         round(float(row["IRRADIATION"]), 4),
        "module_temperature":  round(float(row["MODULE_TEMPERATURE"]), 2),
        "ambient_temperature": round(float(row["AMBIENT_TEMPERATURE"]), 2),
        "irr_change":          round(float(row["IRR_CHANGE"]), 4),
        "actual_ac_power":     round(float(row["AC_POWER_PLANT"]), 2),
        "expected_predicted_kw": round(float(row["PREDICTED_KW"]), 2),
        "deviation":             round(float(row["ERROR_KW"]), 2),
        "abs_error_kw":        round(float(row["ABS_ERROR_KW"]), 2),
        "threshold_kw":        round(float(row["THRESHOLD_KW"]), 2),
        "status":              str(row["DEVIATION_TYPE"]),
    }


@router.get("/metrics")
def get_model_metrics():
    """Returns model validation metrics, feature list, and anomaly thresholds."""
    return {
        "model_name":              "Support Vector Regression (TransformedTargetRegressor)",
        "features":                FEATURES,
        "target":                  TARGET,
        "plant_mapping":           PLANT_MAPPING,
        "anomaly_thresholds_95th": ANOMALY_THRESHOLDS,
        "metrics":                 MODEL_METRICS,
    }
