"""
Solar Power Plant Monitoring & Prediction Platform
FastAPI main application entry point.
"""

import os
from datetime import datetime
from fastapi import FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse
from dotenv import load_dotenv

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(_BASE_DIR, ".env"), override=False)
load_dotenv(os.path.join(os.path.dirname(_BASE_DIR), ".env"), override=False)

from app.api import predict, weather, deviations, investigations
from app.database.database import get_db_status, db_read_investigations, read_seed_json
from app.services.ml_service import get_ml_health_status

# ── Application factory ────────────────────────────────────────────────────────
app = FastAPI(
    title="Solar Power Plant Monitoring & Prediction API",
    description=(
        "Backend API connecting the SVR calibration model, solar weather telemetry, "
        "inverter generation data, and investigation database records."
    ),
    version="3.1.0",
)

_origins_env = os.getenv("ALLOWED_ORIGINS", "*").strip()
_allowed_origins = (
    ["*"] if _origins_env == "*"
    else [o.strip() for o in _origins_env.split(",") if o.strip()]
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=False if _allowed_origins == ["*"] else True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Register route modules ─────────────────────────────────────────────────────
app.include_router(predict.router)
app.include_router(weather.router)
app.include_router(deviations.router)
app.include_router(investigations.router)

# ── Serve frontend static files ────────────────────────────────────────────────
FRONTEND_DIR = os.path.join(_BASE_DIR, "..", "frontend")
os.makedirs(FRONTEND_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=FRONTEND_DIR, html=True), name="static")


# ── System endpoints ───────────────────────────────────────────────────────────
@app.get("/", tags=["System"])
def root():
    """Redirect browser visits to the main dashboard."""
    return RedirectResponse(url="/static/index.html", status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@app.get("/api/status", tags=["System"])
def api_status():
    ml = get_ml_health_status()
    return {
        "status":         "ONLINE" if ml["model_loaded"] and ml["datasets"]["all_available"] else "DEGRADED",
        "service":        "Solar Power Plant Monitoring & Prediction API",
        "model_loaded":   ml["model_loaded"],
        "datasets_ready": ml["datasets"]["all_available"],
        "version":        "3.1.0",
        "ui_urls": {
            "dashboard":      "/static/index.html",
            "prediction":     "/static/prediction.html",
            "deviations":     "/static/deviations.html",
            "investigations": "/static/investigations.html",
            "research":       "/static/research.html",
        },
    }


@app.get("/api/health", tags=["System"])
def health():
    """
    Comprehensive system health endpoint reporting backend, ML model,
    dataset availability, MySQL connectivity, and JSON fallback status separately.
    A running FastAPI server is never reported as 'healthy' if the model or
    required datasets are unavailable.
    """
    ml_status = get_ml_health_status()
    db_status = get_db_status()
    seed_records = read_seed_json()

    if db_status["mysql_connected"]:
        active_records = db_read_investigations()
    else:
        active_records = seed_records

    model_ok   = ml_status["model_loaded"]
    daytime_ok = ml_status["datasets"]["daytime_available"]
    plant2_ok  = ml_status["datasets"]["plant2_inverter_available"]
    mysql_ok   = db_status["mysql_connected"]

    if not model_ok or not daytime_ok:
        overall_status = "unhealthy"
    elif not plant2_ok or not mysql_ok:
        overall_status = "degraded"
    else:
        overall_status = "healthy"

    return {
        "status":    overall_status,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "backend": {
            "status":  "online",
            "version": "3.1.0",
        },
        "ml_model": {
            "available":  model_ok,
            "model_name": "Support Vector Regression (TransformedTargetRegressor)",
            "error":      ml_status["model_error"],
        },
        "datasets": ml_status["datasets"],
        "database": db_status,
        "json_fallback": {
            "available":     len(seed_records) >= 0,
            "active":        not mysql_ok,
            "records_count": len(seed_records),
            "persistent":    False,
            "note":          "Local JSON file fallback; non-persistent across ephemeral cloud deployments.",
        },
        # Backward-compatible summary fields
        "model_loaded":       model_ok,
        "datasets_available": ml_status["datasets"]["all_available"],
        "database_connected": mysql_ok,
        "using_fallback":     not mysql_ok,
        "storage_mode":       db_status["storage_mode"],
        "persistent_storage": db_status["persistent"],
        "records_count":      len(active_records),
    }


# ── Entry point ────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8000"))
    print(f"Starting Solar Power Platform FastAPI server on http://127.0.0.1:{port} …")
    uvicorn.run("main:app", host="127.0.0.1", port=port, reload=True)
