"""
Weather service: proxies Open-Meteo API calls through the backend.

ROOT CAUSE OF ORIGINAL BUG:
The frontend was requesting `surface_solar_radiation` and
`direct_normal_irradiance` as CURRENT fields, but Open-Meteo only
exposes those in the hourly array — they are NOT available in the
`current=` parameter set. The API silently drops unrecognised current
parameters, so the response contained no radiation values and the
frontend fell back to hardcoded numbers.

FIX:
- Request `shortwave_radiation` via the hourly array for the current
  hour index (this is the correct field name for GHI in Open-Meteo).
- Request `temperature_2m,weathercode,windspeed_10m` as current params
  (all are valid current fields).
- Return structured weather data from the backend so the frontend never
  calls Open-Meteo directly — keeping API communication server-side.
"""

import os
import json
import time
import asyncio
import urllib.request
import urllib.parse
import urllib.error
from typing import Optional, Dict, Any, Tuple

try:
    import httpx
except ImportError:
    httpx = None


class WeatherRateLimitError(Exception):
    """Raised when the upstream weather provider rate-limits requests (HTTP 429)."""


_GEOCODE_CACHE: Dict[str, Dict[str, Any]] = {}
_WEATHER_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_WEATHER_CACHE_TTL_SECONDS = 600  # 10 minutes of real API response caching


GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
WEATHER_URL   = "https://api.open-meteo.com/v1/forecast"

# WMO weather code descriptions (subset)
WMO_DESCRIPTIONS = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Foggy", 48: "Icy fog",
    51: "Light drizzle", 53: "Moderate drizzle", 55: "Dense drizzle",
    61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain",
    71: "Slight snow", 73: "Moderate snow", 75: "Heavy snow",
    80: "Slight showers", 81: "Moderate showers", 82: "Violent showers",
    95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Thunderstorm with heavy hail",
}


async def _get_json(url: str, params: Dict[str, Any], timeout: float) -> Dict[str, Any]:
    """Fetch JSON via httpx when installed, or stdlib urllib in a worker thread."""
    if httpx is not None:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url, params=params)
            if resp.status_code == 429:
                raise WeatherRateLimitError(
                    "Open-Meteo rate limit (HTTP 429) reached from this server IP. Please retry shortly."
                )
            resp.raise_for_status()
            return resp.json()

    query = urllib.parse.urlencode(params)
    full_url = f"{url}?{query}"

    def _sync_fetch() -> Dict[str, Any]:
        req = urllib.request.Request(full_url, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                raise WeatherRateLimitError(
                    "Open-Meteo rate limit (HTTP 429) reached from this server IP. Please retry shortly."
                ) from exc
            raise

    return await asyncio.to_thread(_sync_fetch)


async def geocode_city(city: str) -> Dict[str, Any]:
    """Resolve a city name to lat/lon using Open-Meteo geocoding (cached)."""
    key = city.strip().lower()
    if key in _GEOCODE_CACHE:
        return _GEOCODE_CACHE[key]

    data = await _get_json(
        GEOCODING_URL,
        {"name": city, "count": 1, "language": "en", "format": "json"},
        timeout=8.0,
    )

    results = data.get("results", [])
    if not results:
        raise ValueError(f"City '{city}' not found in geocoding service.")

    r = results[0]
    geo = {
        "city":    r.get("name", city),
        "country": r.get("country", ""),
        "lat":     r["latitude"],
        "lon":     r["longitude"],
    }
    _GEOCODE_CACHE[key] = geo
    return geo


async def fetch_weather(lat: float, lon: float) -> Dict[str, Any]:
    """
    Fetch current weather + current-hour solar irradiance from Open-Meteo.
    Uses hourly[0] for shortwave_radiation (GHI) — the CORRECT approach
    since radiation fields are not available in Open-Meteo's current block.
    """
    return await _get_json(
        WEATHER_URL,
        {
            "latitude":  lat,
            "longitude": lon,
            "current":   "temperature_2m,weathercode,windspeed_10m,relative_humidity_2m",
            "hourly":    "shortwave_radiation,direct_normal_irradiance",
            "forecast_days": 1,
            "timezone":  "auto",
        },
        timeout=10.0,
    )


async def get_solar_weather(city: str) -> Dict[str, Any]:
    """
    Full pipeline: geocode -> fetch weather -> extract and structure result.
    Caches real Open-Meteo responses for 10 minutes to reduce 429 rate limits
    on shared cloud IPs (never uses fabricated data).
    """
    cache_key = city.strip().lower()
    now = time.time()
    cached = _WEATHER_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _WEATHER_CACHE_TTL_SECONDS:
        return cached[1]

    try:
        geo  = await geocode_city(city)
        data = await fetch_weather(geo["lat"], geo["lon"])
    except WeatherRateLimitError:
        if cached:
            return cached[1]
        raise

    current = data.get("current", {})
    hourly  = data.get("hourly", {})

    # Current weather values (always present)
    ambient_temp  = current.get("temperature_2m")
    weather_code  = current.get("weathercode", 0)
    wind_speed    = current.get("windspeed_10m")
    humidity      = current.get("relative_humidity_2m")
    description   = WMO_DESCRIPTIONS.get(weather_code, f"Code {weather_code}")

    # Solar irradiance: match current hour in hourly["time"] (YYYY-MM-DDTHH:00)
    # shortwave_radiation is in W/m² → convert to kW/m²
    hourly_times = hourly.get("time", [])
    current_hour_prefix = str(current.get("time", ""))[:13]
    hour_idx = 0
    if current_hour_prefix and hourly_times:
        for i, t in enumerate(hourly_times):
            if str(t).startswith(current_hour_prefix):
                hour_idx = i
                break

    ghi_w_list  = hourly.get("shortwave_radiation", [])
    dni_w_list  = hourly.get("direct_normal_irradiance", [])
    ghi_w       = ghi_w_list[hour_idx] if hour_idx < len(ghi_w_list) else None
    dni_w       = dni_w_list[hour_idx] if hour_idx < len(dni_w_list) else None

    irradiance_kw = round(ghi_w / 1000.0, 4) if ghi_w is not None else None
    dni_kw        = round(dni_w / 1000.0, 4) if dni_w is not None else None

    # Estimate module temperature: ambient + ~26°C per kW/m² (NOCT-based)
    module_temp = None
    if ambient_temp is not None and irradiance_kw is not None:
        module_temp = round(ambient_temp + (26.0 * irradiance_kw), 2)

    is_daytime = (irradiance_kw is not None and irradiance_kw > 0.01)

    result = {
        "city":           f"{geo['city']}, {geo['country']}".strip(", "),
        "latitude":       geo["lat"],
        "longitude":      geo["lon"],
        "ambient_temp_c": ambient_temp,
        "module_temp_c":  module_temp,
        "irradiance_kw_m2": irradiance_kw,
        "dni_kw_m2":      dni_kw,
        "wind_speed_kmh": wind_speed,
        "humidity_pct":   humidity,
        "weather_code":   weather_code,
        "description":    description,
        "is_daytime":     is_daytime,
        "note":           None if is_daytime else (
            "Solar irradiance is currently zero or near-zero at this location "
            "(night-time or heavily overcast). The irradiance value cannot be used "
            "for a meaningful power prediction."
        ),
    }
    _WEATHER_CACHE[cache_key] = (now, result)
    return result
