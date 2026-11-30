@echo off
title Solar Power Plant Platform - FastAPI Server
color 0A

echo.
echo  ========================================================
echo   Solar Power Output Estimator - FastAPI Backend
echo   SVR Calibration Model + MySQL solar_monitoring_db
echo  ========================================================
echo.
echo  Starting server on http://127.0.0.1:8000
echo.
echo  Available pages after startup:
echo    http://127.0.0.1:8000/                     (Dashboard)
echo    http://127.0.0.1:8000/static/index.html    (Dashboard)
echo    http://127.0.0.1:8000/static/prediction.html (Power Prediction)
echo    http://127.0.0.1:8000/static/deviations.html (Deviation Analysis)
echo    http://127.0.0.1:8000/static/investigations.html (Investigation Logs)
echo    http://127.0.0.1:8000/static/research.html (Research & Model Metrics)
echo    http://127.0.0.1:8000/docs                 (API Documentation)
echo.
echo  Press Ctrl+C to stop.
echo  ========================================================
echo.

cd /d "%~dp0"
uvicorn main:app --host 127.0.0.1 --port 8000 --reload

pause
