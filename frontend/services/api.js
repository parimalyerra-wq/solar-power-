/**
 * Solar Power Plant Monitoring Platform
 * Shared frontend API client & UI helpers — services/api.js
 *
 * Features:
 * - Preserves Render production URL & local development auto-detection
 * - Request timeouts via AbortController
 * - Safe JSON parsing (handles non-JSON / 502 / cold-start HTML gracefully)
 * - Overlapping health-check prevention
 * - Distinguishes Render cold start from permanent backend failure
 * - Manual retry support
 * - Never auto-retries POST requests (prevents duplicate investigations)
 */

const IS_LOCAL_HOST = (
    window.location.hostname === "127.0.0.1" ||
    window.location.hostname === "localhost"
);

const API_BASE = (
    window.SOLAR_API_BASE ||
    (IS_LOCAL_HOST
        ? window.location.origin
        : "https://solar-power-zkpg.onrender.com")
).replace(/\/+$/, "");

let healthCheckInFlight = false;
let lastHealthData = null;
let consecutiveHealthFailures = 0;

// ── Safe HTML & Numeric Utilities ──────────────────────────────────────────────
function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}

function isFiniteNum(v) {
    return typeof v === "number" && Number.isFinite(v);
}

function formatNum(v, decimals = 2, suffix = "") {
    if (v === null || v === undefined || v === "") return "—";
    const num = Number(v);
    if (!Number.isFinite(num)) return "—";
    return `${num.toFixed(decimals)}${suffix}`;
}

// ── Toast notification ─────────────────────────────────────────────────────────
function showToast(message, type = "info") {
    let container = document.getElementById("toast-container");
    if (!container) {
        container = document.createElement("div");
        container.id = "toast-container";
        container.style.cssText =
            "position:fixed;bottom:1.5rem;right:1.5rem;z-index:9999;display:flex;flex-direction:column;gap:0.5rem;max-width:400px;";
        document.body.appendChild(container);
    }

    const colours = {
        success: { bg: "#f0fdf4", border: "#16a34a", text: "#15803d", icon: "✓" },
        warning: { bg: "#fffbeb", border: "#d97706", text: "#b45309", icon: "⚠" },
        error: { bg: "#fef2f2", border: "#dc2626", text: "#b91c1c", icon: "✗" },
        info: { bg: "#f0f9ff", border: "#0284c7", text: "#0369a1", icon: "i" },
    };
    const c = colours[type] || colours.info;

    const toast = document.createElement("div");
    toast.style.cssText = `
        display:flex;align-items:flex-start;gap:0.75rem;padding:0.875rem 1rem;
        background:${c.bg};border:1px solid ${c.border};border-radius:6px;
        box-shadow:0 2px 8px rgba(0,0,0,0.08);font-size:0.8125rem;color:${c.text};
        line-height:1.4;opacity:0;transform:translateY(8px);
        transition:opacity 0.2s ease,transform 0.2s ease;
    `;
    toast.innerHTML = `
        <span style="font-weight:700;flex-shrink:0;margin-top:1px;">${c.icon}</span>
        <span>${escapeHtml(message)}</span>
    `;
    container.appendChild(toast);
    requestAnimationFrame(() => {
        toast.style.opacity = "1";
        toast.style.transform = "translateY(0)";
    });
    setTimeout(() => {
        toast.style.opacity = "0";
        toast.style.transform = "translateY(8px)";
        setTimeout(() => toast.remove(), 220);
    }, 5000);
}

// ── Error Formatting & Safe Fetch Wrapper ──────────────────────────────────────
function extractErrorDetail(payload, fallbackText) {
    if (!payload) return fallbackText;
    if (typeof payload.detail === "string") return payload.detail;
    if (Array.isArray(payload.detail)) {
        return payload.detail
            .map(item => {
                const loc = Array.isArray(item.loc) ? item.loc.slice(1).join(".") : "";
                return loc ? `${loc}: ${item.msg}` : (item.msg || JSON.stringify(item));
            })
            .join("; ");
    }
    if (payload.detail && typeof payload.detail === "object") {
        return payload.detail.message || JSON.stringify(payload.detail);
    }
    if (typeof payload.message === "string") return payload.message;
    return fallbackText;
}

class ApiError extends Error {
    constructor(message, { status = 0, isTimeout = false, isNetworkError = false, isColdStartLikely = false, data = null } = {}) {
        super(message);
        this.name = "ApiError";
        this.status = status;
        this.isTimeout = isTimeout;
        this.isNetworkError = isNetworkError;
        this.isColdStartLikely = isColdStartLikely;
        this.data = data;
    }
}

/**
 * Shared fetch wrapper with timeout, safe JSON parsing, and zero automatic
 * retries on non-idempotent methods (POST/PUT/DELETE).
 */
async function apiFetch(path, options = {}) {
    const {
        method = "GET",
        headers = {},
        body = undefined,
        timeoutMs = 15000,
    } = options;

    const url = path.startsWith("http") ? path : `${API_BASE}${path}`;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);

    try {
        const res = await fetch(url, {
            method,
            headers: { Accept: "application/json", ...headers },
            body,
            signal: controller.signal,
        });

        const rawText = await res.text();
        let parsed = null;
        if (rawText) {
            try {
                parsed = JSON.parse(rawText);
            } catch {
                parsed = null;
            }
        }

        if (!res.ok) {
            const isGatewayColdStart = !IS_LOCAL_HOST && (res.status === 502 || res.status === 503 || res.status === 504);
            const fallback = isGatewayColdStart
                ? `Backend temporarily unavailable (HTTP ${res.status} — Render service may be waking up).`
                : `HTTP ${res.status} ${res.statusText || ""}`.trim();
            const message = parsed ? extractErrorDetail(parsed, fallback) : fallback;

            throw new ApiError(message, {
                status: res.status,
                isColdStartLikely: isGatewayColdStart,
                data: parsed,
            });
        }

        if (parsed === null && rawText) {
            throw new ApiError("Server returned a non-JSON response.", {
                status: res.status,
                isColdStartLikely: !IS_LOCAL_HOST,
            });
        }

        return parsed;
    } catch (err) {
        if (err instanceof ApiError) throw err;
        if (err && err.name === "AbortError") {
            throw new ApiError(
                IS_LOCAL_HOST
                    ? `Request timed out after ${Math.round(timeoutMs / 1000)}s.`
                    : `Request timed out after ${Math.round(timeoutMs / 1000)}s — Render backend may be waking from cold start.`,
                { isTimeout: true, isColdStartLikely: !IS_LOCAL_HOST }
            );
        }
        throw new ApiError(
            IS_LOCAL_HOST
                ? "Network error: unable to reach local FastAPI server."
                : "Network error: unable to reach backend (may be cold-starting or offline).",
            { isNetworkError: true, isColdStartLikely: !IS_LOCAL_HOST }
        );
    } finally {
        clearTimeout(timer);
    }
}

// ── System Connection Banner & Health Badge ────────────────────────────────────
function ensureConnectionBanner() {
    let banner = document.getElementById("system-connection-banner");
    if (banner) return banner;
    const header = document.querySelector("header.site-header");
    if (!header || !header.parentNode) return null;
    banner = document.createElement("div");
    banner.id = "system-connection-banner";
    banner.className = "connection-banner";
    banner.style.display = "none";
    header.insertAdjacentElement("afterend", banner);
    return banner;
}

function renderConnectionBanner(state, message, showRetry = false) {
    const banner = ensureConnectionBanner();
    if (!banner) return;

    if (state === "hidden") {
        banner.style.display = "none";
        banner.innerHTML = "";
        return;
    }

    const typeClass = state === "error" ? "banner-error" : state === "warn" ? "banner-warn" : "banner-info";
    banner.className = `connection-banner ${typeClass}`;
    banner.style.display = "block";
    banner.innerHTML = `
        <div class="page-wrapper connection-banner-inner">
            <span>${escapeHtml(message)}</span>
            ${showRetry ? `<button type="button" class="btn btn-secondary btn-sm" onclick="retrySystemConnection()">Retry connection</button>` : ""}
        </div>
    `;
}

async function updateSystemStatusBadge(options = {}) {
    const { manual = false } = options;
    const badge = document.getElementById("system-status-badge");
    if (healthCheckInFlight) return lastHealthData;

    healthCheckInFlight = true;
    if (badge && (manual || !lastHealthData)) {
        badge.textContent = IS_LOCAL_HOST ? "Connecting…" : "Connecting / waking…";
        badge.className = "status-badge status-warn";
    }

    try {
        const data = await apiFetch("/api/health", { timeoutMs: IS_LOCAL_HOST ? 8000 : 35000 });
        lastHealthData = data;
        consecutiveHealthFailures = 0;

        const modelOk = Boolean(data.ml_model ? data.ml_model.available : data.model_loaded);
        const datasets = data.datasets || {};
        const dataOk = datasets.daytime_available !== undefined ? Boolean(datasets.daytime_available) : Boolean(data.datasets_available);
        const plant2Ok = datasets.plant2_inverter_available !== undefined ? Boolean(datasets.plant2_inverter_available) : true;
        const mysqlOk = Boolean(data.database ? data.database.mysql_connected : data.database_connected);
        const count = data.records_count ?? 0;

        if (!modelOk || !dataOk) {
            if (badge) {
                badge.textContent = "Degraded · ML/data missing";
                badge.className = "status-badge status-error";
            }
            renderConnectionBanner(
                "error",
                "Backend server is online, but the ML model or required solar dataset is unavailable. Predictions and anomaly detection are disabled.",
                true
            );
        } else if (!plant2Ok) {
            if (badge) {
                badge.textContent = mysqlOk ? `MySQL · ${count} logs (no P2 CSV)` : `JSON fallback · ${count} logs`;
                badge.className = "status-badge status-warn";
            }
            renderConnectionBanner(
                "warn",
                "Plant 2 inverter dataset is unavailable; inverter-level drilldown is limited.",
                false
            );
        } else if (mysqlOk) {
            if (badge) {
                badge.textContent = `MySQL (persistent) · ${count} logs`;
                badge.className = "status-badge status-ok";
            }
            renderConnectionBanner("hidden", "", false);
        } else {
            if (badge) {
                badge.textContent = `JSON fallback (temp) · ${count} logs`;
                badge.className = "status-badge status-warn";
            }
            renderConnectionBanner("hidden", "", false);
        }

        if (manual) showToast("Backend connection verified.", "success");
        return data;
    } catch (err) {
        consecutiveHealthFailures += 1;
        const coldStart = err.isColdStartLikely && consecutiveHealthFailures <= 2;

        if (badge) {
            badge.textContent = coldStart ? "Backend waking · Retry" : "Backend offline · Retry";
            badge.className = coldStart ? "status-badge status-warn" : "status-badge status-error";
        }

        const bannerMsg = coldStart
            ? "Hosted backend did not respond yet (Render free-tier instances sleep after inactivity and take ~30–60s to wake). Wait a moment and click Retry connection."
            : `Backend connection failed: ${err.message}`;

        renderConnectionBanner(coldStart ? "warn" : "error", bannerMsg, true);
        if (manual) showToast(bannerMsg, "error");
        return null;
    } finally {
        healthCheckInFlight = false;
    }
}

async function retrySystemConnection() {
    const data = await updateSystemStatusBadge({ manual: true });
    if (data && typeof window.onBackendReconnected === "function") {
        window.onBackendReconnected();
    }
}

// ── Domain API Methods ─────────────────────────────────────────────────────────
async function apiPredict(payload) {
    return apiFetch("/api/predict", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        timeoutMs: 25000,
    });
}

async function apiGetMetrics() {
    return apiFetch("/api/metrics", { timeoutMs: 25000 });
}

async function apiGetUnseenAnomalies() {
    return apiFetch("/api/unseen-anomalies", { timeoutMs: 30000 });
}

async function apiGetTestSeries(plantId = 4136001, maxPoints = null) {
    const params = new URLSearchParams();
    if (plantId !== null && plantId !== undefined) params.set("plant_id", String(plantId));
    if (maxPoints !== null && maxPoints !== undefined) params.set("max_points", String(maxPoints));
    return apiFetch(`/api/test-series?${params.toString()}`, { timeoutMs: 30000 });
}

async function apiGetInverterEvidence(timestamp, plantId = 4136001) {
    const params = new URLSearchParams({
        timestamp: String(timestamp),
        plant_id: String(plantId),
    });
    return apiFetch(`/api/inverter-evidence?${params.toString()}`, { timeoutMs: 25000 });
}

// ── Kaggle auto-fill ───────────────────────────────────────────────────────────
async function fetchKaggleSample(mode = "normal") {
    const btnId = mode === "anomaly" ? "btn-fetch-anomaly"
                : mode === "above_expected" ? "btn-fetch-above"
                : "btn-fetch-normal";
    const btn = document.getElementById(btnId);
    if (btn) { btn.disabled = true; btn.textContent = "Loading…"; }

    try {
        const plantEl = document.getElementById("input-plant-id");
        const plantQ = plantEl && mode === "normal" ? `&plant_id=${encodeURIComponent(plantEl.value)}` : "";
        const data = await apiFetch(`/api/kaggle-sample?mode=${encodeURIComponent(mode)}${plantQ}`, { timeoutMs: 25000 });

        setFieldValue("input-plant-id", data.plant_id);
        setFieldValue("input-timestamp", data.timestamp_str);
        setFieldValue("input-hour", data.hour);
        setFieldValue("input-irradiation", data.irradiation);
        setFieldValue("input-irr-change", data.irr_change);
        setFieldValue("input-module-temp", data.module_temperature);
        setFieldValue("input-ambient-temp", data.ambient_temperature);
        setFieldValue("input-actual-kw", data.actual_ac_power);

        showToast(`Loaded ${data.status || mode} row from unseen test set (${data.timestamp_str})`, "success");
        if (typeof runPredictForm === "function") runPredictForm();
    } catch (e) {
        showToast(`Failed to load sample: ${e.message}`, "error");
    } finally {
        if (btn) {
            btn.disabled    = false;
            btn.textContent = mode === "anomaly" ? "Load underperformance row"
                            : mode === "above_expected" ? "Load above-expected row"
                            : "Load normal row";
        }
    }
}

function setFieldValue(id, val) {
    const el = document.getElementById(id);
    if (!el) return;
    el.value = val;
    el.classList.add("field-flash");
    setTimeout(() => el.classList.remove("field-flash"), 900);
}

// ── Weather auto-fill (backend proxy with browser-IP fallback on 429) ─────────
const WMO_WEATHER_DESCRIPTIONS = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Foggy", 48: "Icy fog",
    51: "Light drizzle", 53: "Moderate drizzle", 55: "Dense drizzle",
    61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain",
    71: "Slight snow", 73: "Moderate snow", 75: "Heavy snow",
    80: "Slight showers", 81: "Moderate showers", 82: "Violent showers",
    95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Thunderstorm with heavy hail",
};

async function fetchLiveWeatherDirectFromOpenMeteo(city) {
    const geoRes = await apiFetch(
        `https://geocoding-api.open-meteo.com/v1/search?name=${encodeURIComponent(city)}&count=1&language=en&format=json`,
        { timeoutMs: 12000 }
    );
    const results = geoRes?.results || [];
    if (!results.length) {
        throw new Error(`City '${city}' not found in geocoding service.`);
    }
    const r = results[0];
    const wx = await apiFetch(
        `https://api.open-meteo.com/v1/forecast?latitude=${encodeURIComponent(r.latitude)}&longitude=${encodeURIComponent(r.longitude)}` +
        `&current=temperature_2m,weathercode,windspeed_10m,relative_humidity_2m` +
        `&hourly=shortwave_radiation,direct_normal_irradiance&forecast_days=1&timezone=auto`,
        { timeoutMs: 12000 }
    );

    const current = wx?.current || {};
    const hourly  = wx?.hourly || {};
    const ambientTemp = current.temperature_2m ?? null;
    const weatherCode = current.weathercode ?? 0;
    const windSpeed   = current.windspeed_10m ?? null;
    const humidity    = current.relative_humidity_2m ?? null;
    const description = WMO_WEATHER_DESCRIPTIONS[weatherCode] || `Code ${weatherCode}`;

    const hourlyTimes = hourly.time || [];
    const prefix = String(current.time || "").slice(0, 13);
    let hourIdx = 0;
    if (prefix && hourlyTimes.length) {
        const found = hourlyTimes.findIndex(t => String(t).startsWith(prefix));
        if (found >= 0) hourIdx = found;
    }

    const ghiW = hourly.shortwave_radiation?.[hourIdx] ?? null;
    const dniW = hourly.direct_normal_irradiance?.[hourIdx] ?? null;
    const irradianceKw = ghiW !== null ? Number((ghiW / 1000).toFixed(4)) : null;
    const dniKw        = dniW !== null ? Number((dniW / 1000).toFixed(4)) : null;
    const moduleTemp   = (ambientTemp !== null && irradianceKw !== null)
        ? Number((ambientTemp + 26.0 * irradianceKw).toFixed(2))
        : null;
    const isDaytime = irradianceKw !== null && irradianceKw > 0.01;

    return {
        city:             [r.name || city, r.country || ""].filter(Boolean).join(", "),
        latitude:         r.latitude,
        longitude:        r.longitude,
        ambient_temp_c:   ambientTemp,
        module_temp_c:    moduleTemp,
        irradiance_kw_m2: irradianceKw,
        dni_kw_m2:        dniKw,
        wind_speed_kmh:   windSpeed,
        humidity_pct:     humidity,
        weather_code:     weatherCode,
        description,
        is_daytime:       isDaytime,
        note: isDaytime ? null : (
            "Solar irradiance is currently zero or near-zero at this location " +
            "(night-time or heavily overcast). The irradiance value cannot be used " +
            "for a meaningful power prediction."
        ),
    };
}

async function fetchLiveSolarWeather() {
    const cityEl = document.getElementById("input-weather-city");
    const city = (cityEl ? cityEl.value.trim() : "") || "Gandhinagar, Gujarat";
    const btn = document.getElementById("btn-fetch-weather");

    if (btn) { btn.disabled = true; btn.textContent = "Fetching weather…"; }

    try {
        let data;
        try {
            data = await apiFetch(`/api/weather?city=${encodeURIComponent(city)}`, { timeoutMs: 20000 });
        } catch (backendErr) {
            const rateLimited = backendErr && (
                backendErr.status === 429 ||
                (backendErr.status === 502 && /429|Too Many Requests/i.test(backendErr.message || ""))
            );
            if (!rateLimited) throw backendErr;
            data = await fetchLiveWeatherDirectFromOpenMeteo(city);
        }

        if (isFiniteNum(data.irradiance_kw_m2)) {
            setFieldValue("input-irradiation", data.irradiance_kw_m2);
        }
        if (isFiniteNum(data.ambient_temp_c)) {
            setFieldValue("input-ambient-temp", data.ambient_temp_c);
        }
        if (isFiniteNum(data.module_temp_c)) {
            setFieldValue("input-module-temp", data.module_temp_c);
        }

        const now = new Date();
        const pad = n => String(n).padStart(2, "0");
        setFieldValue(
            "input-timestamp",
            `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ` +
            `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`
        );
        setFieldValue("input-hour", parseFloat((now.getHours() + now.getMinutes() / 60).toFixed(2)));
        setFieldValue("input-irr-change", 0.0);

        renderWeatherPanel(data);

        const msg = data.note
            ? `${data.city}: ${data.description}. ${data.note}`
            : `Weather loaded for ${data.city}: ${data.description}, ${data.ambient_temp_c}°C, irradiance ${data.irradiance_kw_m2} kW/m²`;
        showToast(msg, data.note ? "warning" : "success");

        if (typeof runPredictForm === "function" && data.is_daytime) runPredictForm();
    } catch (e) {
        showToast(`Weather fetch failed: ${e.message}`, "error");
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = "Fetch live weather"; }
    }
}

function renderWeatherPanel(data) {
    const panel = document.getElementById("weather-panel");
    if (!panel) return;

    const na = v => (v !== null && v !== undefined) ? escapeHtml(v) : "—";

    panel.innerHTML = `
        <div class="weather-grid">
            <div class="weather-item">
                <span class="weather-label">Location</span>
                <span class="weather-value">${na(data.city)}</span>
            </div>
            <div class="weather-item">
                <span class="weather-label">Conditions</span>
                <span class="weather-value">${na(data.description)}</span>
            </div>
            <div class="weather-item">
                <span class="weather-label">Ambient Temperature</span>
                <span class="weather-value">${na(data.ambient_temp_c)} °C</span>
            </div>
            <div class="weather-item">
                <span class="weather-label">Solar Irradiance (GHI)</span>
                <span class="weather-value">${na(data.irradiance_kw_m2)} kW/m²</span>
            </div>
            <div class="weather-item">
                <span class="weather-label">Wind Speed</span>
                <span class="weather-value">${na(data.wind_speed_kmh)} km/h</span>
            </div>
            <div class="weather-item">
                <span class="weather-label">Humidity</span>
                <span class="weather-value">${na(data.humidity_pct)} %</span>
            </div>
        </div>
        ${data.note ? `<p class="weather-note">${escapeHtml(data.note)}</p>` : ""}
    `;
    panel.style.display = "block";
}

// ── Investigation CRUD helpers (never auto-retry POST/PUT/DELETE) ──────────────
async function apiGetInvestigations() {
    return apiFetch("/api/investigations", { timeoutMs: 25000 });
}

async function apiCreateInvestigation(payload) {
    return apiFetch("/api/investigations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        timeoutMs: 25000,
    });
}

async function apiUpdateInvestigation(id, payload) {
    return apiFetch(`/api/investigations/${encodeURIComponent(id)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        timeoutMs: 25000,
    });
}

async function apiDeleteInvestigation(id) {
    return apiFetch(`/api/investigations/${encodeURIComponent(id)}`, {
        method: "DELETE",
        timeoutMs: 25000,
    });
}

async function saveDeviationToDatabase(payload) {
    try {
        const data = await apiCreateInvestigation(payload);
        const modeLabel = data.persistent ? "MySQL (persistent)" : "JSON fallback (temporary)";
        showToast(`Saved Log #${data.id} to ${modeLabel}`, data.persistent ? "success" : "warning");
        updateSystemStatusBadge();
        return data;
    } catch (e) {
        showToast(`Error saving log: ${e.message}`, "error");
        return null;
    }
}

// ── Shared initialisation ──────────────────────────────────────────────────────
document.addEventListener("DOMContentLoaded", () => {
    const badge = document.getElementById("system-status-badge");
    if (badge) {
        badge.style.cursor = "pointer";
        badge.title = "Click to refresh backend & database health";
        badge.addEventListener("click", () => retrySystemConnection());
    }

    updateSystemStatusBadge();
    setInterval(() => updateSystemStatusBadge(), 30000);

    const btnWeather = document.getElementById("btn-fetch-weather");
    if (btnWeather) btnWeather.addEventListener("click", e => { e.preventDefault(); fetchLiveSolarWeather(); });

    const btnNormal = document.getElementById("btn-fetch-normal");
    if (btnNormal) btnNormal.addEventListener("click", e => { e.preventDefault(); fetchKaggleSample("normal"); });

    const btnAnomaly = document.getElementById("btn-fetch-anomaly");
    if (btnAnomaly) btnAnomaly.addEventListener("click", e => { e.preventDefault(); fetchKaggleSample("anomaly"); });

    const btnSave = document.getElementById("btn-save-log");
    if (btnSave) btnSave.addEventListener("click", e => {
        e.preventDefault();
        if (typeof triggerSaveInvestigation === "function") triggerSaveInvestigation();
    });
});
