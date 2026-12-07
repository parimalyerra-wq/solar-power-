"""
Prediction API routes.
POST /api/predict       — run SVR regression with strict 9-feature validation
GET  /api/kaggle-sample — auto-fill from unseen test dataset
GET  /api/metrics       — live verified model metrics + reference summary
"""

from typing import Optional
from fastapi import APIRouter, HTTPException, Query

from app.schemas.schemas import PredictRequest, PredictResponse, SUPPORTED_PLANT_IDS
from app.services import ml_service
from app.services.ml_service import (
    run_prediction,
    FEATURES,
    TARGET,
    PLANT_MAPPING,
    ANOMALY_THRESHOLDS,
    MODEL_METRICS,
    compute_live_unseen_metrics,
)

router = APIRouter(prefix="/api", tags=["Machine Learning"])


@router.post("/predict", response_model=PredictResponse)
def predict_solar_power(req: PredictRequest):
    """
    Accepts validated plant telemetry, runs the calibrated SVR model,
    evaluates absolute & percentage deviation against the plant's 95th-percentile
    threshold, and returns a provisional contextual diagnosis.
    """
    if ml_service.calibration_model is None:
        raise HTTPException(status_code=503, detail="ML calibration model is not loaded.")
    try:
        irr_change_val = req.irr_change if req.irr_change is not None else 0.0
        result = run_prediction(
            plant_id=req.plant_id,
            irradiation=req.irradiation,
            module_temperature=req.module_temperature,
            ambient_temperature=req.ambient_temperature,
            irr_change=irr_change_val,
            hour=req.hour,
            timestamp_str=req.timestamp_str,
            actual_ac_power=req.actual_ac_power,
        )
        return PredictResponse(**result)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Prediction execution failed: {e}")


@router.get("/kaggle-sample")
def get_kaggle_sample(
    mode: str = Query("normal", description="'normal' or 'anomaly'"),
    plant_id: Optional[int] = Query(None, description="4135001 or 4136001"),
):
    """
    Returns a real unseen test row for form auto-fill.
    Reads from the chronological test period (after 2020-06-11 10:00:00).
    """
    if mode not in ("normal", "anomaly", "above_expected"):
        raise HTTPException(status_code=400, detail="Parameter 'mode' must be 'normal', 'anomaly', or 'above_expected'.")

    if plant_id is not None and plant_id not in SUPPORTED_PLANT_IDS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported plant_id '{plant_id}'. Supported plants: {list(SUPPORTED_PLANT_IDS)}.",
        )

    if ml_service.unseen_test_df.empty or ml_service.calibration_model is None:
        raise HTTPException(status_code=503, detail="Unseen test dataset or ML model is unavailable.")

    filtered = ml_service.unseen_test_df.copy()
    if plant_id is not None:
        filtered = filtered[filtered["PLANT_ID"] == plant_id]

    if mode == "above_expected":
        subset = filtered[filtered["DEVIATION_TYPE"] == "ABOVE EXPECTED"].sort_values("ERROR_KW", ascending=False)
    elif mode == "anomaly":
        subset = filtered[filtered["IS_ANOMALY"] == True].sort_values("ABS_ERROR_KW", ascending=False)
    else:
        subset = filtered[filtered["IS_ANOMALY"] == False]

    if subset.empty:
        raise HTTPException(status_code=404, detail=f"No unseen records found for mode='{mode}'.")

    row      = subset.iloc[0]
    dt_str   = row["DATE_TIME"].strftime("%Y-%m-%d %H:%M:%S")
    hour_val = round(row["DATE_TIME"].hour + row["DATE_TIME"].minute / 60.0, 2)

    return {
        "mode":                  mode,
        "is_anomaly":            bool(row["IS_ANOMALY"]),
        "plant_id":              int(row["PLANT_ID"]),
        "timestamp_str":         dt_str,
        "hour":                  hour_val,
        "irradiation":           round(float(row["IRRADIATION"]), 4),
        "module_temperature":    round(float(row["MODULE_TEMPERATURE"]), 2),
        "ambient_temperature":   round(float(row["AMBIENT_TEMPERATURE"]), 2),
        "irr_change":            round(float(row["IRR_CHANGE"]), 4),
        "actual_ac_power":       round(float(row["AC_POWER_PLANT"]), 2),
        "expected_predicted_kw": round(float(row["PREDICTED_KW"]), 2),
        "deviation":             round(float(row["ERROR_KW"]), 2),
        "abs_error_kw":          round(float(row["ABS_ERROR_KW"]), 2),
        "pct_deviation":         round(float(row["PCT_DEVIATION"]), 2),
        "threshold_kw":          round(float(row["THRESHOLD_KW"]), 2),
        "status":                str(row["DEVIATION_TYPE"]),
    }


@router.get("/metrics")
def get_model_metrics():
    """
    Returns model validation metrics, feature list, anomaly thresholds,
    and live metrics computed directly from the unseen chronological test dataset.
    """
    live_unseen = compute_live_unseen_metrics()
    metrics_payload = dict(MODEL_METRICS) if MODEL_METRICS else {}

    if live_unseen is not None:
        metrics_payload["unseen_chronological_test"] = {
            **metrics_payload.get("unseen_chronological_test", {}),
            "mae": live_unseen["mae"],
            "rmse": live_unseen["rmse"],
            "r2": live_unseen["r2"],
            "exact_mae": live_unseen["exact_mae"],
            "exact_rmse": live_unseen["exact_rmse"],
            "exact_r2": live_unseen["exact_r2"],
            "records": live_unseen["records"],
            "anomalies": live_unseen["anomalies"],
            "train_records": live_unseen["train_records"],
            "training_cutoff": live_unseen["training_cutoff"],
            "evaluation_period": live_unseen["evaluation_period"],
            "per_plant": live_unseen["per_plant"],
            "computed_live_from_dataset": True,
            "description": (
                f"Live-verified on all {live_unseen['records']} unseen chronological test rows "
                f"({live_unseen['evaluation_period']})"
            ),
        }

    return {
        "model_name":                "Support Vector Regression (TransformedTargetRegressor)",
        "model_loaded":              ml_service.calibration_model is not None,
        "live_evaluation_available": live_unseen is not None,
        "features":                  FEATURES,
        "target":                    TARGET,
        "plant_mapping":             PLANT_MAPPING,
        "anomaly_thresholds_95th":   ANOMALY_THRESHOLDS,
        "metrics":                   metrics_payload,
        "live_unseen_summary":       live_unseen,
    }
