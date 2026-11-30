# Solar Power Output Estimator

Industrial solar power generation monitoring, AC power prediction, and performance deviation analysis platform for Plant 1 (`4135001`) and Plant 2 (`4136001`).

## Project Structure

```text
solar_output_estimator/
├── backend/
│   ├── app/
│   │   ├── api/            # FastAPI routers (predict, weather, deviations, investigations)
│   │   ├── database/       # MySQL connection & JSON fallback CRUD
│   │   ├── schemas/        # Pydantic request/response schemas
│   │   └── services/       # ML inference (SVR) & Open-Meteo weather proxy
│   ├── ml_models/          # solar_model_bundle.pkl & model_metrics.json
│   ├── investigations_seed.json
│   ├── main.py             # FastAPI app entrypoint
│   ├── requirements.txt
│   └── run_server.bat
├── frontend/
│   ├── services/api.js     # Shared API client
│   ├── styles/main.css     # Light industrial theme stylesheet
│   ├── index.html          # Dashboard (overview, metrics, live weather, chart)
│   ├── prediction.html     # 9-feature AC power prediction & diagnosis
│   ├── deviations.html     # Unseen test deviations & 22-inverter drilldown
│   ├── investigations.html # Investigation logs (MySQL CRUD)
│   └── research.html       # Model methodology, features & evaluation metrics
├── datasets/
│   ├── raw/                # Plant_2_Generation_Data.csv, solar_master_dataset_reviewed.xlsx
│   └── training/           # solar_daytime_training_dataset.csv
├── ml_training/
│   ├── notebooks/          # solar_model_training.ipynb
│   └── generate_bundle_and_metrics.py
├── database/
│   ├── database.sql        # MySQL schema & seed data
│   └── init_db.py          # Database initializer script
├── documentation/
│   ├── README.md
│   └── VIVA_EVALUATION_GUIDE.md
├── .env.example
├── .gitignore
└── vercel.json
```

## Local Development Setup

### 1. Install Backend Dependencies
```bash
cd backend
pip install -r requirements.txt
```

### 2. Configure Environment Variables (Optional)
Copy `.env.example` to `.env` and set your MySQL credentials if using MySQL. If MySQL is not running, the backend automatically uses `backend/investigations_seed.json` as a fallback.

### 3. Run the Backend & Frontend
```bash
cd backend
uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```
Or double-click `backend/run_server.bat` on Windows.

Open `http://127.0.0.1:8000/` in your browser:
- `/` — Operator Dashboard (`frontend/index.html`)
- `/static/prediction.html` — Power Prediction
- `/static/deviations.html` — Deviation Analysis & Inverter Drilldown
- `/static/investigations.html` — Investigation Logs
- `/static/research.html` — Model Methodology & Metrics
- `/docs` — Interactive FastAPI Swagger UI

## Production Deployment (Vercel + Backend Hosting)

1. **Frontend (Vercel)**: `vercel.json` rewrites `/` and `/static/*` to `frontend/`.
2. **Backend (Render / Railway / Fly.io)**: Deploy `backend/` using `uvicorn main:app --host 0.0.0.0 --port $PORT`. Ensure `datasets/` is included alongside `backend/` so `ml_service.py` can load the CSV files.
3. **Connecting Frontend to Production Backend**: Set `window.SOLAR_API_BASE = "https://your-backend-url"` before `api.js` loads (or proxy `/api/*` in `vercel.json` to your backend URL).
