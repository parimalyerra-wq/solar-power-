"""
Solar Power Plant Monitoring & Prediction Platform
FastAPI main application entry point.

Architecture:
  backend/
    app/
      api/            ← Route modules (predict, weather, deviations, investigations)
      services/       ← Business logic (ml_service, weather_service)
      database/       ← MySQL + JSON fallback CRUD
      schemas/        ← Pydantic request/response models
    ml_models/        ← Trained SVR model bundle + metrics JSON
    main.py           ← This file (app factory + router registration)
"""

import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse, JSONResponse
from fastapi import status

from app.api import predict, weather, deviations, investigations
from app.database.database import get_db_connection, db_read_investigations
from app.services.ml_service import calibration_model, df_daytime, df_p2g
from datetime import datetime

# ── Application factory ────────────────────────────────────────────────────────
app = FastAPI(
    title="Solar Power Plant Monitoring & Prediction API",
    description=(
        "Backend API connecting the SVR calibration model, solar weather telemetry, "
        "inverter generation data, and investigation database records."
    ),
    version="3.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Register route modules ─────────────────────────────────────────────────────
app.include_router(predict.router)
app.include_router(weather.router)
app.include_router(deviations.router)
app.include_router(investigations.router)

# ── Serve frontend static files ────────────────────────────────────────────────
BASE_DIR    = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.join(BASE_DIR, "..", "frontend")
os.makedirs(FRONTEND_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=FRONTEND_DIR, html=True), name="static")


# ── System endpoints ───────────────────────────────────────────────────────────
@app.get("/", tags=["System"])
def root():
    """Redirect browser visits to the main dashboard."""
    return RedirectResponse(url="/static/index.html", status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@app.get("/api/status", tags=["System"])
def api_status():
    return {
        "status":          "ONLINE",
        "service":         "Solar Power Plant Monitoring & Prediction API",
        "model_loaded":    calibration_model is not None,
        "datasets_ready":  not df_daytime.empty and not df_p2g.empty,
        "version":         "3.0.0",
        "ui_urls": {
            "dashboard":       "/static/index.html",
            "prediction":      "/static/prediction.html",
            "deviations":      "/static/deviations.html",
            "investigations":  "/static/investigations.html",
            "research":        "/static/research.html",
        },
    }


@app.get("/api/health", tags=["System"])
def health():
    db_conn       = get_db_connection()
    db_connected  = db_conn is not None
    if db_conn:
        db_conn.close()
    return {
        "status":             "healthy",
        "timestamp":          datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "model_loaded":       calibration_model is not None,
        "database_connected": db_connected,
        "using_fallback":     not db_connected,
        "records_count":      len(db_read_investigations()),
    }


# ── Entry point ────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import uvicorn
    print("Starting Solar Power Platform FastAPI server on http://127.0.0.1:8000 …")
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
