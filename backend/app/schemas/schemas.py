"""
Pydantic schemas for request/response validation.
Includes both legacy field names and canonical deviation classification fields.
"""

from typing import Optional, Dict
from pydantic import BaseModel, Field


class PredictRequest(BaseModel):
    plant_id: int = Field(..., description="Plant ID: 4135001 (Plant 1) or 4136001 (Plant 2)")
    timestamp_str: Optional[str] = Field(None, description="Timestamp in YYYY-MM-DD HH:MM:SS format")
    hour: Optional[float] = Field(None, description="Hour of day (0.0 to 23.75)")
    irradiation: float = Field(..., description="Solar irradiance (kW/m²)")
    module_temperature: float = Field(..., description="PV module back-surface temperature (°C)")
    ambient_temperature: float = Field(..., description="Ambient air temperature (°C)")
    irr_change: Optional[float] = Field(0.0, description="15-minute irradiance gradient (kW/m²)")
    actual_ac_power: Optional[float] = Field(None, description="Observed fleet AC generation (kW)")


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
    threshold_kw: float
    deviation_type: Optional[str]
    diagnosis: str


class InvestigationCreate(BaseModel):
    plant_id: int
    timestamp_recorded: str
    irradiation: float
    module_temp: float
    ambient_temp: float
    actual_kw: float
    predicted_kw: float
    abs_error_kw: Optional[float] = None
    threshold_kw: Optional[float] = None
    deviation: Optional[float] = None
    deviation_type: Optional[str] = None
    is_anomaly: Optional[bool] = None
    weather_association: str
    zero_inverters: int = 0
    investigator_role: str
    supporting_evidence: str
    verification_status: str


class InvestigationUpdate(BaseModel):
    plant_id: Optional[int] = None
    timestamp_recorded: Optional[str] = None
    irradiation: Optional[float] = None
    module_temp: Optional[float] = None
    ambient_temp: Optional[float] = None
    actual_kw: Optional[float] = None
    predicted_kw: Optional[float] = None
    abs_error_kw: Optional[float] = None
    threshold_kw: Optional[float] = None
    deviation: Optional[float] = None
    deviation_type: Optional[str] = None
    is_anomaly: Optional[bool] = None
    weather_association: Optional[str] = None
    zero_inverters: Optional[int] = None
    investigator_role: Optional[str] = None
    supporting_evidence: Optional[str] = None
    verification_status: Optional[str] = None
