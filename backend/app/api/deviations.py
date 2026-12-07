"""
Deviation analysis & evaluation time-series routes.
GET /api/unseen-anomalies                  — anomalies in the chronological test period
GET /api/test-series                       — complete chronological unseen test readings (normal + anomalous)
GET /api/inverter-evidence?timestamp=...   — per-inverter drilldown (Plant 2) & model context
"""

from typing import Optional
import pandas as pd
import numpy as np
from fastapi import APIRouter, HTTPException, Query

from app.schemas.schemas import SUPPORTED_PLANT_IDS, parse_strict_timestamp
from app.services import ml_service
from app.services.ml_service import (
    FEATURES,
    PLANT_MAPPING,
    ANOMALY_THRESHOLDS,
    PLANT_NAMES,
    get_unseen_test_series,
)
from app.services.deviation_classifier import (
    classify_deviation,
    STATUS_UNDERPERFORMANCE,
    STATUS_ABOVE_EXPECTED,
    STATUS_NORMAL,
)

router = APIRouter(prefix="/api", tags=["Deviation Analysis"])


def _build_flag_reason(row: pd.Series) -> str:
    actual    = float(row["AC_POWER_PLANT"])
    predicted = float(row["PREDICTED_KW"])
    abs_err   = float(row["ABS_ERROR_KW"])
    pct_dev   = float(row["PCT_DEVIATION"])
    thresh    = float(row["THRESHOLD_KW"])
    plant_id  = int(row["PLANT_ID"])
    direction = "below" if actual < predicted else "above"
    return (
        f"Actual ({actual:.1f} kW) is {abs_err:.1f} kW ({abs(pct_dev):.1f}% {direction} "
        f"predicted {predicted:.1f} kW), exceeding Plant {plant_id}'s 95th-percentile threshold ({thresh:.1f} kW)."
    )


@router.get("/unseen-anomalies")
def get_unseen_anomalies(include_all: bool = Query(False, description="Include NORMAL records alongside anomalies")):
    """
    Evaluates all 669 unseen chronological test rows using the unified
    classify_deviation() function, merges Plant 2 inverter counts, and returns
    status counts (UNDERPERFORMANCE, ABOVE EXPECTED, NORMAL), plant-wise
    summaries, provisional anomaly rows, and optionally all evaluated records.
    """
    if ml_service.unseen_test_df.empty or ml_service.calibration_model is None:
        raise HTTPException(status_code=503, detail="Unseen test data or ML model is unavailable.")

    eval_df = ml_service.unseen_test_df.copy()
    if "PREDICTED_KW" not in eval_df.columns:
        raw_preds = ml_service.calibration_model.predict(eval_df[FEATURES])
        eval_df["PREDICTED_KW"] = np.maximum(0.0, np.round(raw_preds, 2))
        eval_df["THRESHOLD_KW"] = eval_df["PLANT_ENC"].map(ANOMALY_THRESHOLDS)
        classified = [
            classify_deviation(a, p, t)
            for a, p, t in zip(eval_df["AC_POWER_PLANT"], eval_df["PREDICTED_KW"], eval_df["THRESHOLD_KW"])
        ]
        eval_df["ERROR_KW"]       = [c["deviation"] for c in classified]
        eval_df["ABS_ERROR_KW"]   = [c["absolute_deviation"] for c in classified]
        eval_df["PCT_DEVIATION"]  = np.where(
            eval_df["PREDICTED_KW"] > 0,
            (eval_df["ERROR_KW"] / eval_df["PREDICTED_KW"]) * 100.0,
            0.0,
        )
        eval_df["IS_ANOMALY"]     = [c["is_anomaly"] for c in classified]
        eval_df["DEVIATION_TYPE"] = [c["status"] for c in classified]

    # Merge Plant 2 zero-inverter statistics (only valid for Plant 4136001)
    if not ml_service.df_p2g.empty:
        p2_inv_summary = ml_service.df_p2g.groupby("DATE_TIME").agg(
            TOTAL_INVERTERS=("SOURCE_KEY", "nunique"),
            ZERO_INVERTERS=("AC_POWER", lambda x: int((x == 0).sum())),
        ).reset_index()
        eval_df = eval_df.merge(p2_inv_summary, on="DATE_TIME", how="left")
    else:
        eval_df["TOTAL_INVERTERS"] = None
        eval_df["ZERO_INVERTERS"]  = None

    def _row_to_dict(r):
        pid = int(r["PLANT_ID"])
        has_inv = (pid == 4136001) and (not ml_service.df_p2g.empty) and pd.notnull(r.get("ZERO_INVERTERS"))
        zero_inv = int(r["ZERO_INVERTERS"]) if has_inv else None
        total_inv = int(r["TOTAL_INVERTERS"]) if has_inv else None

        if pid == 4136001 and zero_inv is not None and zero_inv > 0:
            provisional_note = (
                f"Provisional anomaly: {zero_inv} of {total_inv} inverters reported 0.0 kW AC output; "
                f"operator inspection required to confirm outage vs maintenance."
            )
        elif pid == 4136001 and zero_inv == 0:
            provisional_note = (
                "Provisional anomaly: all 22 inverters active (non-zero AC); "
                "requires review for curtailment, cloud transient, or thermal derating."
            )
        else:
            provisional_note = (
                "Provisional anomaly at plant aggregate level (per-inverter CSV unavailable for Plant 1); "
                "requires operator review."
            )

        return {
            "timestamp":              r["DATE_TIME"].strftime("%Y-%m-%d %H:%M:%S"),
            "plant_id":               pid,
            "plant_name":             PLANT_NAMES.get(pid, f"Plant {pid}"),
            "plant_enc":              int(r["PLANT_ENC"]),
            "irradiation":            round(float(r["IRRADIATION"]), 4),
            "module_temperature":     round(float(r["MODULE_TEMPERATURE"]), 2),
            "ambient_temperature":    round(float(r["AMBIENT_TEMPERATURE"]), 2),
            "actual_kw":              round(float(r["AC_POWER_PLANT"]), 2),
            "predicted_kw":           round(float(r["PREDICTED_KW"]), 2),
            "deviation":              round(float(r["ERROR_KW"]), 2),
            "abs_error_kw":           round(float(r["ABS_ERROR_KW"]), 2),
            "pct_deviation":          round(float(r["PCT_DEVIATION"]), 2) if "PCT_DEVIATION" in r else None,
            "threshold_kw":           round(float(r["THRESHOLD_KW"]), 2),
            "status":                 str(r["DEVIATION_TYPE"]),
            "deviation_type":         str(r["DEVIATION_TYPE"]),
            "is_anomaly":             bool(r["IS_ANOMALY"]),
            "flag_reason":            _build_flag_reason(r) if bool(r["IS_ANOMALY"]) else None,
            "provisional_status":     "PENDING_OPERATOR_REVIEW" if bool(r["IS_ANOMALY"]) else "NORMAL",
            "provisional_assessment": provisional_note if bool(r["IS_ANOMALY"]) else None,
            "has_inverter_telemetry": bool(pid == 4136001),
            "zero_inverters":         zero_inv,
            "total_inverters":        total_inv,
        }

    anomalies_df = eval_df[eval_df["IS_ANOMALY"]].sort_values("ABS_ERROR_KW", ascending=False)
    anomaly_list = [_row_to_dict(r) for _, r in anomalies_df.iterrows()]

    under_count  = int((eval_df["DEVIATION_TYPE"] == STATUS_UNDERPERFORMANCE).sum())
    above_count  = int((eval_df["DEVIATION_TYPE"] == STATUS_ABOVE_EXPECTED).sum())
    normal_count = int((eval_df["DEVIATION_TYPE"] == STATUS_NORMAL).sum())

    p1_count = sum(1 for a in anomaly_list if a["plant_id"] == 4135001)
    p2_count = sum(1 for a in anomaly_list if a["plant_id"] == 4136001)

    plant_summary = {}
    for pid, enc in PLANT_MAPPING.items():
        sub = eval_df[eval_df["PLANT_ID"] == pid]
        plant_summary[str(pid)] = {
            "plant_id":         pid,
            "total":            int(len(sub)),
            "normal":           int((sub["DEVIATION_TYPE"] == STATUS_NORMAL).sum()),
            "underperformance": int((sub["DEVIATION_TYPE"] == STATUS_UNDERPERFORMANCE).sum()),
            "above_expected":   int((sub["DEVIATION_TYPE"] == STATUS_ABOVE_EXPECTED).sum()),
            "anomalies":        int(sub["IS_ANOMALY"].sum()),
            "threshold_kw":     round(float(ANOMALY_THRESHOLDS[enc]), 2),
        }

    eval_period = (
        f"{eval_df['DATE_TIME'].min().strftime('%Y-%m-%d %H:%M:%S')} to "
        f"{eval_df['DATE_TIME'].max().strftime('%Y-%m-%d %H:%M:%S')}"
    )

    response = {
        "evaluation_period":        eval_period,
        "total_test_records":       int(len(eval_df)),
        "total_anomalies_detected": int(len(anomaly_list)),
        "underperformance_count":   under_count,
        "above_expected_count":     above_count,
        "normal_count":             normal_count,
        "plant_1_anomalies":        p1_count,
        "plant_2_anomalies":        p2_count,
        "plant_summary":            plant_summary,
        "anomalies":                anomaly_list,
    }
    if include_all:
        all_sorted = eval_df.sort_values("DATE_TIME", ascending=False)
        response["records"] = [_row_to_dict(r) for _, r in all_sorted.iterrows()]
    return response


@router.get("/test-series")
def get_test_series(
    plant_id: Optional[int] = Query(4136001, description="Filter by Plant ID (4135001 or 4136001)"),
    max_points: Optional[int] = Query(None, ge=10, le=1000, description="Optional max chronological points to return"),
):
    """
    Returns chronological actual vs predicted AC power readings across the
    complete unseen test period, including both normal and anomalous intervals.
    """
    if plant_id is not None and plant_id not in SUPPORTED_PLANT_IDS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported plant_id '{plant_id}'. Supported plants: {list(SUPPORTED_PLANT_IDS)}.",
        )
    try:
        return get_unseen_test_series(plant_id=plant_id, max_points=max_points)
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/inverter-evidence")
def get_inverter_evidence(
    timestamp: str = Query(..., description="Timestamp in YYYY-MM-DD HH:MM:SS format"),
    plant_id: int = Query(4136001, description="Plant ID (per-inverter telemetry is available for Plant 2: 4136001)"),
):
    """
    Inspects Plant_2_Generation_Data.csv at the given timestamp and across a
    ±30 min window, returning inverter counts, provisional fleet assessment,
    matching SVR model observation, and per-inverter DC/AC readings.
    """
    if plant_id not in SUPPORTED_PLANT_IDS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported plant_id '{plant_id}'. Supported plants: {list(SUPPORTED_PLANT_IDS)}.",
        )

    try:
        target_dt = parse_strict_timestamp(timestamp)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    target_ts = pd.Timestamp(target_dt)

    # Fetch matching unseen-test model observation (real values only, never fabricated)
    model_obs = None
    if not ml_service.unseen_test_df.empty:
        match = ml_service.unseen_test_df[
            (ml_service.unseen_test_df["DATE_TIME"] == target_ts) & (ml_service.unseen_test_df["PLANT_ID"] == plant_id)
        ]
        if not match.empty:
            mr = match.iloc[0]
            model_obs = {
                "timestamp":           mr["DATE_TIME"].strftime("%Y-%m-%d %H:%M:%S"),
                "plant_id":            int(mr["PLANT_ID"]),
                "irradiation":         round(float(mr["IRRADIATION"]), 4),
                "module_temperature":  round(float(mr["MODULE_TEMPERATURE"]), 2),
                "ambient_temperature": round(float(mr["AMBIENT_TEMPERATURE"]), 2),
                "actual_kw":           round(float(mr["AC_POWER_PLANT"]), 2),
                "predicted_kw":        round(float(mr["PREDICTED_KW"]), 2) if "PREDICTED_KW" in mr else None,
                "abs_error_kw":        round(float(mr["ABS_ERROR_KW"]), 2) if "ABS_ERROR_KW" in mr else None,
                "pct_deviation":       round(float(mr["PCT_DEVIATION"]), 2) if "PCT_DEVIATION" in mr else None,
                "threshold_kw":        round(float(mr["THRESHOLD_KW"]), 2) if "THRESHOLD_KW" in mr else None,
                "is_anomaly":          bool(mr["IS_ANOMALY"]) if "IS_ANOMALY" in mr else None,
                "deviation_type":      str(mr["DEVIATION_TYPE"]) if "DEVIATION_TYPE" in mr else None,
                "flag_reason":         _build_flag_reason(mr) if "PREDICTED_KW" in mr else None,
            }

    if plant_id == 4135001:
        return {
            "has_inverter_telemetry": False,
            "timestamp": target_ts.strftime("%Y-%m-%d %H:%M:%S"),
            "plant_id": 4135001,
            "message": (
                "Per-inverter telemetry (22-inverter CSV) is available only for Plant 2 (4136001) in this dataset. "
                "Plant 1 (4135001) is monitored at the aggregate plant level."
            ),
            "model_observation": model_obs,
        }

    if ml_service.df_p2g.empty:
        raise HTTPException(status_code=503, detail="Plant 2 inverter generation dataset is unavailable.")

    exact_df = ml_service.df_p2g[ml_service.df_p2g["DATE_TIME"] == target_ts].copy()
    if exact_df.empty:
        nearby = ml_service.df_p2g[
            (ml_service.df_p2g["DATE_TIME"] >= target_ts - pd.Timedelta(hours=2)) &
            (ml_service.df_p2g["DATE_TIME"] <= target_ts + pd.Timedelta(hours=2))
        ]["DATE_TIME"].unique()
        available = [pd.to_datetime(t).strftime("%Y-%m-%d %H:%M:%S") for t in sorted(nearby)[:5]]
        raise HTTPException(
            status_code=404,
            detail={
                "message": f"No Plant 2 inverter readings found at {target_ts.strftime('%Y-%m-%d %H:%M:%S')}.",
                "nearby_available_timestamps": available,
            },
        )

    total_inverters   = int(exact_df["SOURCE_KEY"].nunique())
    zero_ac_inverters = int((exact_df["AC_POWER"] == 0).sum())
    zero_dc_inverters = int((exact_df["DC_POWER"] == 0).sum())
    total_ac_power    = round(float(exact_df["AC_POWER"].sum()), 2)
    total_dc_power    = round(float(exact_df["DC_POWER"].sum()), 2)

    if zero_ac_inverters >= 1:
        fleet_status = (
            f"Provisional finding: {zero_ac_inverters} of {total_inverters} inverters reporting 0.0 kW AC output — "
            f"requires operator verification (possible breaker trip, DC disconnect, or scheduled isolation)"
        )
    elif model_obs and model_obs.get("is_anomaly") and model_obs.get("deviation_type") == "UNDERPERFORMANCE":
        fleet_status = (
            f"Provisional finding: all {total_inverters} inverters active (non-zero AC) while fleet output "
            f"({total_ac_power:.1f} kW) is below SVR forecast — requires verification for grid curtailment, "
            f"cloud transients, or thermal derating"
        )
    else:
        fleet_status = f"All {total_inverters} inverters active with non-zero AC output"

    inverter_breakdown = []
    for _, r in exact_df.sort_values("AC_POWER", ascending=True).iterrows():
        ac_val = round(float(r["AC_POWER"]), 2)
        dc_val = round(float(r["DC_POWER"]), 2)
        inverter_breakdown.append({
            "inverter_id": str(r["SOURCE_KEY"]),
            "dc_power_kw": dc_val,
            "ac_power_kw": ac_val,
            "daily_yield": round(float(r.get("DAILY_YIELD", 0.0)), 2),
            "is_zero":     bool(ac_val == 0.0),
        })

    window_df = ml_service.df_p2g[
        (ml_service.df_p2g["DATE_TIME"] >= target_ts - pd.Timedelta(minutes=30)) &
        (ml_service.df_p2g["DATE_TIME"] <= target_ts + pd.Timedelta(minutes=30))
    ]
    timeline_summary = (
        window_df.groupby("DATE_TIME")
        .agg(
            TOTAL_INVERTERS=("SOURCE_KEY", "nunique"),
            ZERO_INVERTERS=("AC_POWER", lambda x: int((x == 0).sum())),
            TOTAL_AC_POWER=("AC_POWER", "sum"),
            TOTAL_DC_POWER=("DC_POWER", "sum"),
        )
        .reset_index()
    )

    timeline_list = [
        {
            "timestamp":       tr["DATE_TIME"].strftime("%Y-%m-%d %H:%M:%S"),
            "total_inverters": int(tr["TOTAL_INVERTERS"]),
            "zero_inverters":  int(tr["ZERO_INVERTERS"]),
            "total_ac_kw":     round(float(tr["TOTAL_AC_POWER"]), 2),
            "total_dc_kw":     round(float(tr["TOTAL_DC_POWER"]), 2),
        }
        for _, tr in timeline_summary.iterrows()
    ]

    return {
        "has_inverter_telemetry": True,
        "timestamp":              target_ts.strftime("%Y-%m-%d %H:%M:%S"),
        "plant_id":               4136001,
        "total_inverters":        total_inverters,
        "zero_ac_inverters":      zero_ac_inverters,
        "zero_dc_inverters":      zero_dc_inverters,
        "total_fleet_ac_kw":      total_ac_power,
        "total_fleet_dc_kw":      total_dc_power,
        "fleet_status":           fleet_status,
        "provisional_status":     "PENDING_OPERATOR_REVIEW",
        "model_observation":      model_obs,
        "window_timeline":        timeline_list,
        "inverters":              inverter_breakdown,
    }
