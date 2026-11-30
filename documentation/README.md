# Technical Documentation

See the root [README.md](../README.md) for setup, folder structure, and deployment instructions.

## Weather API Fix Summary
- **Root Cause**: The original frontend called Open-Meteo directly with `current=temperature_2m,surface_solar_radiation,direct_normal_irradiance`. Open-Meteo does not support `surface_solar_radiation` in `current=`, so radiation fields were omitted and the UI fell back to hardcoded values.
- **Fix**: Moved Open-Meteo calls to the backend proxy (`GET /api/weather?city=...` in `backend/app/api/weather.py` and `backend/app/services/weather_service.py`). The service requests `shortwave_radiation` and `direct_normal_irradiance` from Open-Meteo's `hourly` array, matches the current local hour from `current.time`, and returns real values or explicit HTTP errors with zero hardcoded fallback weather data.

## Preserved ML Pipeline
- Model: `TransformedTargetRegressor` (SVR) in `backend/ml_models/solar_model_bundle.pkl`
- Target: `AC_POWER_PLANT`
- 9 Features (in exact order): `IRRADIATION`, `MODULE_TEMPERATURE`, `AMBIENT_TEMPERATURE`, `TEMP_GAP`, `IRRAD_X_MODTEMP`, `HOUR_SIN`, `HOUR_COS`, `PLANT_ENC`, `IRR_CHANGE`
- 95th-percentile thresholds: Plant 1 (`4135001`) = `2168.70 kW`, Plant 2 (`4136001`) = `4673.13 kW`
