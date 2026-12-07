"""
Pydantic schemas for request/response validation.
Includes both canonical deviation classification fields and strict
plant ID, physical sensor range, hour, and timestamp validation.
"""

import math
from datetime import datetime
from typing import Optional, Dict, Any
from pydantic import BaseModel, Field, field_validator

SUPPORTED_PLANT_IDS = (4135001, 4136001)
ALLOWED_DEVIATION_TYPES = {
    "UNDERPERFORMANCE",
    "ABOVE EXPECTED",
    "ABOVE_EXPECTED",
    "NORMAL",
    "NOMINAL",
    "UNAVAILABLE",
}
ALLOWED_VERIFICATION_STATUSES = {
    # Provisional & lifecycle workflow statuses
    "PENDING_OPERATOR_REVIEW",
    "IN_PROGRESS",
    "RESOLVED",
    "NORMAL_VERIFIED",
    # Legacy / domain-specific statuses preserved for backward compatibility
    "UNDER_REVIEW",
    "CONFIRMED_CURTAILMENT",
    "CONFIRMED_INVERTER_OUTAGE",
    "CONFIRMED_STRING_DEGRADATION",
    "CONFIRMED_THERMAL_TRANSIENT",
    "DISMISSED",
}

ACCEPTED_TIMESTAMP_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
)


def parse_strict_timestamp(value: str) -> datetime:
    """Parse timestamp string strictly using accepted formats; raises ValueError otherwise."""
    text = value.strip()
    if not text:
        raise ValueError("Timestamp cannot be blank.")
    for fmt in ACCEPTED_TIMESTAMP_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(
        f"Invalid timestamp '{value}'. Expected YYYY-MM-DD HH:MM:SS (e.g. 2020-06-17 13:45:00)."
    )


def _ensure_finite(v: Optional[float], field_name: str) -> Optional[float]:
    if v is not None and not math.isfinite(v):
        raise ValueError(f"{field_name} must be a finite number.")
    return v


class PredictRequest(BaseModel):
    plant_id: int = Field(..., description="Supported Plant ID: 4135001 (Plant 1) or 4136001 (Plant 2)")
    timestamp_str: Optional[str] = Field(None, description="Timestamp in YYYY-MM-DD HH:MM:SS format")
    hour: Optional[float] = Field(None, ge=0.0, lt=24.0, description="Hour of day (0.0 <= hour < 24.0)")
    irradiation: float = Field(..., ge=0.0, le=1.5, description="Solar irradiance in kW/m² (0.0 to 1.5)")
    module_temperature: float = Field(..., ge=-40.0, le=110.0, description="PV module temperature in °C (-40 to 110)")
    ambient_temperature: float = Field(..., ge=-50.0, le=70.0, description="Ambient air temperature in °C (-50 to 70)")
    irr_change: Optional[float] = Field(0.0, ge=-1.5, le=1.5, description="15-minute irradiance gradient in kW/m² (-1.5 to 1.5)")
    actual_ac_power: Optional[float] = Field(None, ge=0.0, le=100000.0, description="Observed fleet AC generation in kW (>= 0)")

    @field_validator("plant_id")
    @classmethod
    def validate_plant_id(cls, v: int) -> int:
        if v not in SUPPORTED_PLANT_IDS:
            raise ValueError(
                f"Unsupported plant_id '{v}'. Supported plants are 4135001 (Plant 1) and 4136001 (Plant 2)."
            )
        return v

    @field_validator("timestamp_str")
    @classmethod
    def validate_timestamp_str(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        text = v.strip()
        if not text:
            return None
        dt = parse_strict_timestamp(text)
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    @field_validator("hour", "irradiation", "module_temperature", "ambient_temperature", "irr_change", "actual_ac_power")
    @classmethod
    def validate_finite_numbers(cls, v: Optional[float], info) -> Optional[float]:
        return _ensure_finite(v, info.field_name)


class PredictResponse(BaseModel):
    plant_id: int
    plant_enc: int
    timestamp: str
    features: Dict[str, float]
    # Canonical fields
    predicted_ac_power: float
    actual_ac_power: Optional[float]
    deviation: Optional[float]
    absolute_deviation: Optional[float]
    threshold: float
    status: Optional[str]
    performance_type: Optional[str]
    is_anomaly: Optional[bool]
    # Backwards-compatible aliases
    predicted_ac_power_kw: float
    actual_ac_power_kw: Optional[float]
    abs_error_kw: Optional[float]
    pct_deviation: Optional[float] = None
    threshold_kw: float
    deviation_type: Optional[str]
    flag_reason: Optional[str] = None
    diagnosis: str


class InvestigationCreate(BaseModel):
    plant_id: int
    timestamp_recorded: str
    irradiation: float = Field(..., ge=0.0, le=1.5)
    module_temp: float = Field(..., ge=-40.0, le=110.0)
    ambient_temp: float = Field(..., ge=-50.0, le=70.0)
    actual_kw: float = Field(..., ge=0.0, le=100000.0)
    predicted_kw: float = Field(..., ge=0.0, le=100000.0)
    abs_error_kw: Optional[float] = Field(None, ge=0.0, le=100000.0)
    threshold_kw: Optional[float] = Field(None, gt=0.0, le=100000.0)
    deviation: Optional[float] = None
    deviation_type: Optional[str] = None
    is_anomaly: Optional[bool] = None
    weather_association: str = Field(..., min_length=1, max_length=255)
    zero_inverters: int = Field(0, ge=0, le=500)
    investigator_role: str = Field(..., min_length=1, max_length=100)
    supporting_evidence: str = Field(..., min_length=1)
    verification_status: str = Field("PENDING_OPERATOR_REVIEW")
    operator_notes: Optional[str] = ""

    @field_validator("plant_id")
    @classmethod
    def validate_plant_id(cls, v: int) -> int:
        if v not in SUPPORTED_PLANT_IDS:
            raise ValueError(
                f"Unsupported plant_id '{v}'. Supported plants are 4135001 and 4136001."
            )
        return v

    @field_validator("timestamp_recorded")
    @classmethod
    def validate_timestamp_recorded(cls, v: str) -> str:
        dt = parse_strict_timestamp(v)
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    @field_validator("deviation_type")
    @classmethod
    def validate_deviation_type(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        val = v.strip().upper()
        if val not in ALLOWED_DEVIATION_TYPES:
            raise ValueError(f"Invalid deviation_type '{v}'. Allowed: {sorted(ALLOWED_DEVIATION_TYPES)}")
        return val

    @field_validator("verification_status")
    @classmethod
    def validate_verification_status(cls, v: str) -> str:
        val = v.strip().upper()
        if val not in ALLOWED_VERIFICATION_STATUSES:
            raise ValueError(
                f"Invalid verification_status '{v}'. Allowed: {sorted(ALLOWED_VERIFICATION_STATUSES)}"
            )
        return val


class InvestigationUpdate(BaseModel):
    plant_id: Optional[int] = None
    timestamp_recorded: Optional[str] = None
    irradiation: Optional[float] = Field(None, ge=0.0, le=1.5)
    module_temp: Optional[float] = Field(None, ge=-40.0, le=110.0)
    ambient_temp: Optional[float] = Field(None, ge=-50.0, le=70.0)
    actual_kw: Optional[float] = Field(None, ge=0.0, le=100000.0)
    predicted_kw: Optional[float] = Field(None, ge=0.0, le=100000.0)
    abs_error_kw: Optional[float] = Field(None, ge=0.0, le=100000.0)
    threshold_kw: Optional[float] = Field(None, gt=0.0, le=100000.0)
    deviation: Optional[float] = None
    deviation_type: Optional[str] = None
    is_anomaly: Optional[bool] = None
    weather_association: Optional[str] = Field(None, min_length=1, max_length=255)
    zero_inverters: Optional[int] = Field(None, ge=0, le=500)
    investigator_role: Optional[str] = Field(None, min_length=1, max_length=100)
    supporting_evidence: Optional[str] = Field(None, min_length=1)
    verification_status: Optional[str] = None
    operator_notes: Optional[str] = None

    @field_validator("plant_id")
    @classmethod
    def validate_plant_id(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and v not in SUPPORTED_PLANT_IDS:
            raise ValueError(
                f"Unsupported plant_id '{v}'. Supported plants are 4135001 and 4136001."
            )
        return v

    @field_validator("timestamp_recorded")
    @classmethod
    def validate_timestamp_recorded(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        dt = parse_strict_timestamp(v)
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    @field_validator("deviation_type")
    @classmethod
    def validate_deviation_type(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        val = v.strip().upper()
        if val not in ALLOWED_DEVIATION_TYPES:
            raise ValueError(f"Invalid deviation_type '{v}'. Allowed: {sorted(ALLOWED_DEVIATION_TYPES)}")
        return val

    @field_validator("verification_status")
    @classmethod
    def validate_verification_status(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        val = v.strip().upper()
        if val not in ALLOWED_VERIFICATION_STATUSES:
            raise ValueError(
                f"Invalid verification_status '{v}'. Allowed: {sorted(ALLOWED_VERIFICATION_STATUSES)}"
            )
        return val
