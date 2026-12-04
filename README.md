# Solar Power Output Prediction & Deviation Monitoring Platform

A full-stack solar power plant monitoring, AC power prediction, provisional deviation detection, and operator investigation platform for **Plant 1 (`4135001`)** and **Plant 2 (`4136001`)**.

---

## 1. Project Overview

Solar power plants continuously record environmental telemetry (irradiance, module temperature, ambient temperature) alongside fleet AC/DC generation. Operators need more than a raw power forecast: they need to compare actual output against expected generation, flag statistically meaningful deviations using plant-specific thresholds, cross-reference inverter-level telemetry where available, and track investigations through to resolution.

This platform integrates a calibrated **Support Vector Regression (SVR)** model with a **FastAPI** backend, a **MySQL** investigation database (with explicit non-persistent JSON fallback reporting), live **Open-Meteo** weather proxying, and a 5-page **HTML/CSS/JavaScript** operational dashboard.

---

## 2. Problem Statement

Utility-scale photovoltaic plants experience generation drops caused by weather transients, thermal derating, grid export curtailment, or inverter/string disconnects. Without an empirical baseline and structured investigation workflow, operators cannot easily separate normal irradiance-driven variability from anomalous underperformance—or trace fleet deviations down to individual inverter evidence before dispatching maintenance.

---

## 3. Objectives

1. **Predict expected fleet AC power (`AC_POWER_PLANT`)** from environmental and temporal features using a calibrated SVR model.
2. **Detect performance deviations** on chronologically unseen test intervals using plant-specific 95th-percentile calibration residual thresholds.
3. **Avoid premature fault diagnosis** by flagging anomalies provisionally (`PENDING_OPERATOR_REVIEW`) and presenting supporting evidence (actual vs predicted kW, absolute error, percentage deviation, weather context, and Plant 2's 22-inverter breakdown).
4. **Provide full investigation lifecycle management** (create, inspect, update status, add operator notes, resolve, and delete) backed by MySQL.
5. **Maintain operational transparency** via component-level health monitoring (backend, ML model, datasets, MySQL connectivity, and JSON fallback persistence).

---

## 4. System Architecture

```text
┌───────────────────────────────────────────────────────────────────────────┐
│                    Frontend (Vercel / FastAPI Static)                     │
│  index.html │ prediction.html │ deviations.html │ investigations.html │   │
│  research.html                   services/api.js (timeout + retry aware)  │
└────────────────────────────────────┬──────────────────────────────────────┘
                                     │ HTTPS REST / JSON
                                     ▼
┌───────────────────────────────────────────────────────────────────────────┐
│                         Backend (FastAPI on Render)                       │
│  main.py (/api/health, /api/status)                                       │
│  ├── api/predict.py         (/api/predict, /api/kaggle-sample, /api/metrics)
│  ├── api/deviations.py      (/api/unseen-anomalies, /api/test-series,     │
│  │                           /api/inverter-evidence)                      │
│  ├── api/investigations.py  (/api/investigations CRUD)                    │
│  └── api/weather.py         (/api/weather Open-Meteo proxy)               │
├──────────────────────────────┬────────────────────────────────────────────┤
│   services/ml_service.py     │         database/database.py               │
│   - solar_model_bundle.pkl   │         - MySQL (mysql-connector-python)   │
│   - Daytime CSV & Plant 2 CSV│         - Explicit JSON fallback           │
└──────────────────────────────┴────────────────────────────────────────────┘
```

---

## 5. Technology Stack

| Layer | Technology |
|---|---|
| **Frontend** | HTML5, CSS3, Vanilla JavaScript, Chart.js 4.4 |
| **Backend** | Python, FastAPI, Uvicorn, Pydantic v2, HTTPX, python-dotenv |
| **Machine Learning** | scikit-learn (`TransformedTargetRegressor` + `StandardScaler` + `SVR`), pandas, numpy |
| **Database** | MySQL (`solar_monitoring_db.deviation_investigations`), JSON fallback (`backend/investigations_seed.json`) |
| **Weather Proxy** | Open-Meteo Geocoding & Forecast API (server-side proxy, keyless) |
| **Hosting** | Backend on Render · Frontend on Vercel |

---

## 6. Dataset Description

1. **`datasets/training/solar_daytime_training_dataset.csv`** (2,877 daytime 15-minute intervals, `2020-05-15 06:00:00` to `2020-06-17 18:30:00`):
   - **Plant 1 (`4135001`)**: 1,659 rows (`PLANT_ENC = 0`)
   - **Plant 2 (`4136001`)**: 1,218 rows (`PLANT_ENC = 1`)
   - **Chronological split cutoff**: `2020-06-11 10:00:00`
     - Training + calibration (`<= 2020-06-11 10:00:00`): 2,208 rows (80% model fit, 20% residual calibration)
     - Unseen chronological test (`> 2020-06-11 10:00:00`): 669 rows (`334` Plant 1, `335` Plant 2)
2. **`datasets/raw/Plant_2_Generation_Data.csv`** (67,698 rows, `2020-05-15 00:00:00` to `2020-06-17 23:45:00`):
   - Per-inverter `DC_POWER`, `AC_POWER`, `DAILY_YIELD`, and `TOTAL_YIELD` across **22 inverters** for Plant 2 (`4136001`).

---

## 7. Feature Engineering

The SVR pipeline expects 9 features in exact order:

1. `IRRADIATION` — Solar irradiance (kW/m²)
2. `MODULE_TEMPERATURE` — PV module surface temperature (°C)
3. `AMBIENT_TEMPERATURE` — Ambient air temperature (°C)
4. `TEMP_GAP` — `MODULE_TEMPERATURE - AMBIENT_TEMPERATURE` (°C)
5. `IRRAD_X_MODTEMP` — Interaction term `IRRADIATION * MODULE_TEMPERATURE`
6. `HOUR_SIN` — Cyclical hour encoding $\sin(2\pi \cdot \text{hour} / 24)$
7. `HOUR_COS` — Cyclical hour encoding $\cos(2\pi \cdot \text{hour} / 24)$
8. `PLANT_ENC` — Plant encoding (`4135001 -> 0`, `4136001 -> 1`)
9. `IRR_CHANGE` — 15-minute irradiance delta within the same plant & date (`0.0` at day boundaries/gaps)

---

## 8. SVR Model Explanation & Threshold Calibration

- **Estimator**: `TransformedTargetRegressor(regressor=Pipeline(StandardScaler(), SVR(C=10)), transformer=StandardScaler())` using an RBF kernel.
- **Target**: `AC_POWER_PLANT` (aggregate plant AC output in kW).
- **Anomaly Thresholds (95th-percentile absolute residual from calibration split, prior to test cutoff)**:
  - Plant 1 (`4135001`, `PLANT_ENC = 0`): **2,168.70 kW**
  - Plant 2 (`4136001`, `PLANT_ENC = 1`): **4,673.13 kW**
- Any interval where `|actual - predicted| > threshold` is flagged as a **provisional performance deviation** for operator review, never automatically labeled as a confirmed equipment fault.

---

## 9. Model Evaluation Metrics

All unseen chronological test metrics below are verified live by running `backend/ml_models/solar_model_bundle.pkl` against the 669 post-cutoff rows (`2020-06-11 10:15:00` to `2020-06-17 18:30:00`):

| Evaluation Set | Rows | MAE (kW) | RMSE (kW) | R² |
|---|---:|---:|---:|---:|
| **Unseen Chronological Test (Combined)** | 669 | 872.39 | 1,625.85 | 0.937 |
| **Unseen Chronological Test — Plant 1 (`4135001`)** | 334 | 472.22 | 625.25 | 0.993 |
| **Unseen Chronological Test — Plant 2 (`4136001`)** | 335 | 1,271.36 | 2,211.14 | 0.800 |
| **Held-Out Day Validation (Reference)** | — | 932.44 | 1,892.96 | 0.926 |

---

## 10. Database Schema

Table: `solar_monitoring_db.deviation_investigations` (see [`database/database.sql`](database/database.sql)):

| Column | Type | Notes |
|---|---|---|
| `id` | `INT AUTO_INCREMENT PRIMARY KEY` | Investigation identifier |
| `plant_id` | `BIGINT NOT NULL` | `4135001` or `4136001` |
| `timestamp_recorded` | `DATETIME NOT NULL` | Event timestamp |
| `irradiation`, `module_temp`, `ambient_temp` | `DECIMAL(8,4) NOT NULL` | Environmental telemetry |
| `actual_kw`, `predicted_kw`, `abs_error_kw`, `threshold_kw` | `DECIMAL(10,2) NOT NULL` | Model & deviation metrics |
| `deviation_type` | `VARCHAR(50) NOT NULL` | `UNDERPERFORMANCE` / `ABOVE_EXPECTED` / `NOMINAL` |
| `weather_association` | `VARCHAR(255) NOT NULL` | Weather context |
| `zero_inverters` | `INT NOT NULL` | Zero-output inverter count |
| `investigator_role` | `VARCHAR(100) NOT NULL` | Assigned operator/engineer |
| `supporting_evidence` | `TEXT NOT NULL` | Quantitative & inverter evidence |
| `verification_status` | `VARCHAR(50) NOT NULL` | `PENDING_OPERATOR_REVIEW`, `IN_PROGRESS`, `RESOLVED`, etc. |
| `operator_notes` | `TEXT NULL` | Operator inspection & resolution notes |
| `created_at` | `TIMESTAMP DEFAULT CURRENT_TIMESTAMP` | Creation timestamp |

> **Note on Persistence**: MySQL provides persistent storage (`persistent: true`). If `MYSQL_PASSWORD` is unset or MySQL is unreachable, the backend uses `backend/investigations_seed.json` (`persistent: false`), which is ephemeral on cloud hosts like Render.

---

## 11. API Endpoint Documentation

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/health` | Reports backend, ML model, datasets, MySQL connectivity, and JSON fallback status separately |
| `GET` | `/api/status` | Quick system status and frontend UI paths |
| `POST` | `/api/predict` | Validates telemetry (`plant_id`, ranges, timestamp/hour) and returns SVR forecast + deviation flags |
| `GET` | `/api/kaggle-sample` | Returns a real unseen test row (`mode=normal|anomaly`, optional `plant_id`) |
| `GET` | `/api/metrics` | Returns live-computed unseen test metrics + reference metrics & thresholds |
| `GET` | `/api/unseen-anomalies` | Returns all threshold-exceeding intervals from the 669-row unseen test period |
| `GET` | `/api/test-series` | Returns chronological actual vs predicted readings (both normal and anomalous) for charting |
| `GET` | `/api/inverter-evidence` | Returns Plant 2's 22-inverter breakdown and ±30 min timeline for a timestamp |
| `GET` | `/api/weather` | Server-side Open-Meteo proxy (`?city=...`) returning irradiance, temperature, wind, humidity |
| `GET` | `/api/investigations` | Lists all investigation logs |
| `POST` | `/api/investigations` | Creates a new investigation log |
| `PUT` | `/api/investigations/{id}` | Updates status, investigator role, supporting evidence, or operator notes |
| `DELETE` | `/api/investigations/{id}` | Deletes an investigation log |

---

## 12. Local Installation & Running

```bash
# 1. Install backend dependencies
cd backend
pip install -r requirements.txt

# 2. Configure environment variables (optional for JSON fallback, required for MySQL)
copy ..\.env.example ..\.env
# Edit .env with your MYSQL_HOST, MYSQL_PORT, MYSQL_USER, MYSQL_PASSWORD, MYSQL_DATABASE

# 3. Initialize MySQL schema & seed data (optional if MySQL is running)
cd ..
python database/init_db.py

# 4. Start FastAPI server (serves both API and frontend)
cd backend
uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

Open `http://127.0.0.1:8000/` (or `/docs` for Swagger UI).

---

## 13. Environment Variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `MYSQL_HOST` | For MySQL | `localhost` | MySQL server hostname |
| `MYSQL_PORT` | For MySQL | `3306` | MySQL port |
| `MYSQL_USER` | For MySQL | `root` | MySQL username |
| `MYSQL_PASSWORD` | For MySQL | *(none)* | MySQL password (no default/fallback password) |
| `MYSQL_DATABASE` | For MySQL | `solar_monitoring_db` | MySQL database name |
| `ALLOWED_ORIGINS` | Optional | `*` | Comma-separated CORS origins |
| `PORT` | Optional | `8000` | Server listen port |

---

## 14. Deployment Instructions (Render + Vercel)

1. **Backend (Render)**:
   - Ensure both `backend/` and `datasets/` are deployed in the repository root.
   - Start command: `cd backend && uvicorn main:app --host 0.0.0.0 --port $PORT`
   - Configure MySQL environment variables (`MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE`) in Render's Environment tab if using a hosted MySQL instance.
2. **Frontend (Vercel)**:
   - `vercel.json` serves `frontend/` and rewrites `/api/*` to the Render backend URL.
   - `frontend/services/api.js` detects `localhost`/`127.0.0.1` for local dev and uses the Render URL in production, with cold-start detection and manual retry.

---

## 15. Limitations

- **Unmodeled curtailment/outages**: Environmental sensors alone cannot predict grid operator curtailment or sudden inverter trips, which lowers Plant 2 unseen $R^2$ to `0.800` during test-week disruptions.
- **Plant 1 telemetry scope**: Per-inverter CSV data exists only for Plant 2 (`4136001`); Plant 1 (`4135001`) is monitored at the aggregate plant level.
- **Daytime training domain**: Model was trained exclusively on daytime intervals (`> 0` irradiance); night-time operation is outside the modeled regime.
- **Ephemeral JSON fallback**: Without a live MySQL instance, JSON fallback writes are lost whenever a cloud container restarts.

---

## 16. Future Enhancements

- Add inverter-level telemetry ingestion for Plant 1 (`4135001`).
- Incorporate sky-camera cloud motion, soiling sensors, and wind speed into the feature set.
- Add user authentication and role-based access control for operator investigation sign-off.
- Schedule periodic model recalibration monitoring for seasonal drift.
