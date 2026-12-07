"""
Deviation analysis routes.
GET /api/unseen-anomalies — all anomalies in the chronological test period
GET /api/inverter-evidence?timestamp=... — per-inverter drilldown (Plant 2)
"""

import pandas as pd
import numpy as np
from fastapi import APIRouter, HTTPException, Query

from app.services.ml_service import (
    calibration_model, unseen_test_df, df_p2g,
    FEATURES, PLANT_MAPPING, ANOMALY_THRESHOLDS
)
from app.services.deviation_classifier import (
    classify_deviation,
    STATUS_UNDERPERFORMANCE,
    STATUS_ABOVE_EXPECTED,
    STATUS_NORMAL,
)

router = APIRouter(prefix="/api", tags=["Deviation Analysis"])


@router.get("/unseen-anomalies")
def get_unseen_anomalies(include_all: bool = Query(False, description="Include NORMAL records alongside anomalies")):
    """
    Evaluates all 669 unseen chronological test rows using the unified
    classify_deviation() function, merges Plant 2 inverter counts, and returns
    status counts (UNDERPERFORMANCE, ABOVE EXPECTED, NORMAL), plant-wise
    summaries, anomaly rows, and optionally all evaluated records.
    """
    if unseen_test_df.empty or calibration_model is None:
        raise HTTPException(status_code=503, detail="Unseen test data or model is unavailable.")

    eval_df = unseen_test_df.copy()
    raw_preds = calibration_model.predict(eval_df[FEATURES])
    eval_df["PREDICTED_KW"]   = np.maximum(0.0, np.round(raw_preds, 2))
    eval_df["THRESHOLD_KW"]   = eval_df["PLANT_ENC"].map(ANOMALY_THRESHOLDS)
    classified = [
        classify_deviation(a, p, t)
        for a, p, t in zip(eval_df["AC_POWER_PLANT"], eval_df["PREDICTED_KW"], eval_df["THRESHOLD_KW"])
    ]
    eval_df["ERROR_KW"]       = [c["deviation"] for c in classified]
    eval_df["ABS_ERROR_KW"]   = [c["absolute_deviation"] for c in classified]
    eval_df["IS_ANOMALY"]     = [c["is_anomaly"] for c in classified]
    eval_df["DEVIATION_TYPE"] = [c["status"] for c in classified]

    # Merge Plant 2 zero-inverter statistics
    if not df_p2g.empty:
        p2_inv_summary = df_p2g.groupby("DATE_TIME").agg(
            TOTAL_INVERTERS=("SOURCE_KEY", "nunique"),
            ZERO_INVERTERS=("AC_POWER", lambda x: int((x == 0).sum()))
        ).reset_index()
        eval_df = eval_df.merge(p2_inv_summary, on="DATE_TIME", how="left")
    else:
        eval_df["TOTAL_INVERTERS"] = None
        eval_df["ZERO_INVERTERS"]  = None

    def _row_to_dict(r):
        return {
            "timestamp":           r["DATE_TIME"].strftime("%Y-%m-%d %H:%M:%S"),
            "plant_id":            int(r["PLANT_ID"]),
            "plant_enc":           int(r["PLANT_ENC"]),
            "irradiation":         round(float(r["IRRADIATION"]), 4),
            "module_temperature":  round(float(r["MODULE_TEMPERATURE"]), 2),
            "ambient_temperature": round(float(r["AMBIENT_TEMPERATURE"]), 2),
            "actual_kw":           round(float(r["AC_POWER_PLANT"]), 2),
            "predicted_kw":        round(float(r["PREDICTED_KW"]), 2),
            "deviation":           round(float(r["ERROR_KW"]), 2),
            "abs_error_kw":        round(float(r["ABS_ERROR_KW"]), 2),
            "threshold_kw":        round(float(r["THRESHOLD_KW"]), 2),
            "status":              r["DEVIATION_TYPE"],
            "deviation_type":      r["DEVIATION_TYPE"],
            "is_anomaly":          bool(r["IS_ANOMALY"]),
            "zero_inverters":      int(r["ZERO_INVERTERS"]) if pd.notnull(r.get("ZERO_INVERTERS")) else None,
            "total_inverters":     int(r["TOTAL_INVERTERS"]) if pd.notnull(r.get("TOTAL_INVERTERS"))
                                   else (22 if r["PLANT_ID"] == 4136001 else None),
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
            "total":            len(sub),
            "normal":           int((sub["DEVIATION_TYPE"] == STATUS_NORMAL).sum()),
            "underperformance": int((sub["DEVIATION_TYPE"] == STATUS_UNDERPERFORMANCE).sum()),
            "above_expected":   int((sub["DEVIATION_TYPE"] == STATUS_ABOVE_EXPECTED).sum()),
            "anomalies":        int(sub["IS_ANOMALY"].sum()),
            "threshold_kw":     round(float(ANOMALY_THRESHOLDS[enc]), 2),
        }

    response = {
        "evaluation_period":        "2020-06-11 10:15:00 to 2020-06-17 18:30:00",
        "total_test_records":       len(eval_df),
        "total_anomalies_detected": len(anomaly_list),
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


@router.get("/inverter-evidence")
def get_inverter_evidence(
    timestamp: str = Query(..., description="Timestamp in YYYY-MM-DD HH:MM:SS format")
):
    """
    Inspects Plant_2_Generation_Data.csv at the given timestamp and
    across a ±30 min window, returning inverter counts, fleet assessment,
    and per-inverter DC/AC readings.
    """
    if df_p2g.empty:
        raise HTTPException(status_code=503, detail="Plant 2 generation dataset is not available.")

    try:
        target_ts = pd.to_datetime(timestamp)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid timestamp format. Use YYYY-MM-DD HH:MM:SS.")

    exact_df = df_p2g[df_p2g["DATE_TIME"] == target_ts].copy()
    if exact_df.empty:
        nearby = df_p2g[
            (df_p2g["DATE_TIME"] >= target_ts - pd.Timedelta(hours=2)) &
            (df_p2g["DATE_TIME"] <= target_ts + pd.Timedelta(hours=2))
        ]["DATE_TIME"].unique()
        available = [pd.to_datetime(t).strftime("%Y-%m-%d %H:%M:%S") for t in sorted(nearby)[:5]]
        return {
            "error": "No exact Plant 2 inverter readings at this timestamp.",
            "requested_timestamp": timestamp,
            "nearby_available_timestamps": available,
        }

    total_inverters    = int(exact_df["SOURCE_KEY"].nunique())
    zero_ac_inverters  = int((exact_df["AC_POWER"] == 0).sum())
    zero_dc_inverters  = int((exact_df["DC_POWER"] == 0).sum())
    total_ac_power     = round(float(exact_df["AC_POWER"].sum()), 2)
    total_dc_power     = round(float(exact_df["DC_POWER"].sum()), 2)

    if zero_ac_inverters >= 1:
        fleet_status = f"Partial outage — {zero_ac_inverters} of {total_inverters} inverters at zero output"
    elif total_ac_power < 5000.0 and total_dc_power < 5500.0:
        fleet_status = "Fleet-wide curtailment — all inverters connected but output uniformly suppressed"
    else:
        fleet_status = "Nominal fleet generation — all inverters active"

    inverter_breakdown = []
    for _, r in exact_df.sort_values("AC_POWER", ascending=True).iterrows():
        inverter_breakdown.append({
            "inverter_id":  str(r["SOURCE_KEY"]),
            "dc_power_kw":  round(float(r["DC_POWER"]), 2),
            "ac_power_kw":  round(float(r["AC_POWER"]), 2),
            "daily_yield":  round(float(r.get("DAILY_YIELD", 0.0)), 2),
            "is_zero":      bool(r["AC_POWER"] == 0),
        })

    window_df = df_p2g[
        (df_p2g["DATE_TIME"] >= target_ts - pd.Timedelta(minutes=30)) &
        (df_p2g["DATE_TIME"] <= target_ts + pd.Timedelta(minutes=30))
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
        "timestamp":           target_ts.strftime("%Y-%m-%d %H:%M:%S"),
        "plant_id":            4136001,
        "total_inverters":     total_inverters,
        "zero_ac_inverters":   zero_ac_inverters,
        "zero_dc_inverters":   zero_dc_inverters,
        "total_fleet_ac_kw":   total_ac_power,
        "total_fleet_dc_kw":   total_dc_power,
        "fleet_status":        fleet_status,
        "window_timeline":     timeline_list,
        "inverters":           inverter_breakdown,
    }
