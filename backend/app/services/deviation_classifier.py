"""
Unified Deviation Classification Module
Single source of truth for calculating and classifying solar power deviations
across the ML service, FastAPI endpoints, SQL database, and frontend.

Formula:
    deviation = actual_ac_power - predicted_ac_power
    absolute_deviation = abs(deviation)

Classification:
    deviation < -threshold               -> UNDERPERFORMANCE (is_anomaly = True)
    deviation > threshold                -> ABOVE EXPECTED   (is_anomaly = True)
    -threshold <= deviation <= threshold -> NORMAL           (is_anomaly = False)
"""

from typing import Optional, Dict, Any

STATUS_UNDERPERFORMANCE = "UNDERPERFORMANCE"
STATUS_ABOVE_EXPECTED = "ABOVE EXPECTED"
STATUS_NORMAL = "NORMAL"
STATUS_UNAVAILABLE = "UNAVAILABLE"


def get_threshold_for_plant(
    plant_id: int,
    plant_mapping: Dict[int, int],
    anomaly_thresholds: Dict[int, float],
) -> float:
    """
    Resolve the calibrated 95th-percentile threshold for a given plant_id.
    Raises ValueError if plant_id is not in plant_mapping or has no threshold.
    """
    if plant_id not in plant_mapping:
        valid_ids = ", ".join(str(pid) for pid in sorted(plant_mapping.keys()))
        raise ValueError(f"Invalid plant_id {plant_id}. Expected one of: {valid_ids}.")
    plant_enc = plant_mapping[plant_id]
    if plant_enc not in anomaly_thresholds:
        raise ValueError(f"No calibrated anomaly threshold found for plant_id {plant_id} (enc={plant_enc}).")
    return float(anomaly_thresholds[plant_enc])


def classify_deviation(
    actual_ac_power: Optional[float],
    predicted_ac_power: Optional[float],
    threshold: Optional[float],
) -> Dict[str, Any]:
    """
    Calculate deviation and classify performance into UNDERPERFORMANCE,
    ABOVE EXPECTED, or NORMAL.

    Returns None fields when actual_ac_power, predicted_ac_power, or threshold
    is missing so missing actual readings never produce false classifications.
    """
    if actual_ac_power is None or predicted_ac_power is None or threshold is None:
        return {
            "deviation": None,
            "absolute_deviation": None,
            "threshold": round(float(threshold), 6) if threshold is not None else None,
            "status": None,
            "performance_type": None,
            "is_anomaly": None,
        }

    actual_val = float(actual_ac_power)
    pred_val = float(predicted_ac_power)
    thresh_val = round(float(threshold), 6)

    deviation = round(actual_val - pred_val, 6)
    abs_deviation = abs(deviation)

    if deviation < -thresh_val:
        status = STATUS_UNDERPERFORMANCE
        is_anomaly = True
    elif deviation > thresh_val:
        status = STATUS_ABOVE_EXPECTED
        is_anomaly = True
    else:
        # Covers -thresh_val <= deviation <= thresh_val (including exact boundaries)
        status = STATUS_NORMAL
        is_anomaly = False

    return {
        "deviation": round(deviation, 2),
        "absolute_deviation": round(abs_deviation, 2),
        "threshold": round(thresh_val, 2),
        "status": status,
        "performance_type": status,
        "is_anomaly": is_anomaly,
    }
