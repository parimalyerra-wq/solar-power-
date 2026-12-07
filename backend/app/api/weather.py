"""
Weather API route — backend proxy for Open-Meteo.
GET /api/weather?city=<city_name>

By proxying through the backend:
- API calls never expose secrets in frontend JS (even though Open-Meteo
  is free and keyless, this pattern is correct for production).
- CORS issues that block browser-to-third-party requests are avoided.
- Error handling is centralised and consistent.
"""

from fastapi import APIRouter, HTTPException, Query
from app.services.weather_service import get_solar_weather, WeatherRateLimitError

router = APIRouter(prefix="/api", tags=["Weather"])


@router.get("/weather")
async def weather(city: str = Query("Gandhinagar, Gujarat", description="City name for solar site location")):
    """
    Returns real current weather and solar irradiance data from Open-Meteo
    for the specified city. All values come directly from the API — no
    hardcoded or fabricated data is used.
    """
    city = city.strip()
    if not city:
        raise HTTPException(status_code=400, detail="City name must not be empty.")
    try:
        result = await get_solar_weather(city)
        return result
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except WeatherRateLimitError as e:
        raise HTTPException(status_code=429, detail=str(e))
    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Weather service error: {str(e)}. "
                   "Open-Meteo may be temporarily unavailable."
        )
