/**
 * Solar Power Plant Monitoring Platform
 * Shared frontend utilities — services/api.js
 *
 * All API calls go to the FastAPI backend.
 * The API base URL is derived from the current page origin so it
 * works identically in local development and production deployment.
 */

const API_BASE = (
    window.SOLAR_API_BASE ||
    (window.location.hostname === "127.0.0.1" || window.location.hostname === "localhost"
        ? window.location.origin
        : "https://solar-power-zkpg.onrender.com")
).replace(/\/+$/, "");

// ── Toast notification ─────────────────────────────────────────────────────────
function showToast(message, type = "info") {
    let container = document.getElementById("toast-container");
    if (!container) {
        container = document.createElement("div");
        container.id = "toast-container";
        container.style.cssText =
            "position:fixed;bottom:1.5rem;right:1.5rem;z-index:9999;display:flex;flex-direction:column;gap:0.5rem;max-width:380px;";
        document.body.appendChild(container);
    }

    const colours = {
        success: { bg: "#f0fdf4", border: "#16a34a", text: "#15803d", icon: "✓" },
        warning: { bg: "#fffbeb", border: "#d97706", text: "#b45309", icon: "⚠" },
        error:   { bg: "#fef2f2", border: "#dc2626", text: "#b91c1c", icon: "✗" },
        info:    { bg: "#f0f9ff", border: "#0284c7", text: "#0369a1", icon: "i" },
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
        <span>${message}</span>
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

// ── System health badge ────────────────────────────────────────────────────────
async function updateSystemStatusBadge() {
    const badge = document.getElementById("system-status-badge");
    if (!badge) return;
    try {
        const res  = await fetch(`${API_BASE}/api/health`);
        if (!res.ok) throw new Error("Health check failed");
        const data = await res.json();

        if (data.database_connected) {
            badge.textContent = `MySQL connected · ${data.records_count} logs`;
            badge.className   = "status-badge status-ok";
        } else {
            badge.textContent = `JSON fallback · ${data.records_count} logs`;
            badge.className   = "status-badge status-warn";
        }
    } catch {
        badge.textContent = "Backend offline";
        badge.className   = "status-badge status-error";
    }
}

// ── Kaggle auto-fill ───────────────────────────────────────────────────────────
async function fetchKaggleSample(mode = "normal") {
    const btnId = mode === "anomaly" ? "btn-fetch-anomaly"
                : mode === "above_expected" ? "btn-fetch-above"
                : "btn-fetch-normal";
    const btn = document.getElementById(btnId);
    if (btn) { btn.disabled = true; btn.textContent = "Loading…"; }

    try {
        const res  = await fetch(`${API_BASE}/api/kaggle-sample?mode=${mode}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();

        setFieldValue("input-plant-id",    data.plant_id);
        setFieldValue("input-timestamp",   data.timestamp_str);
        setFieldValue("input-hour",        data.hour);
        setFieldValue("input-irradiation", data.irradiation);
        setFieldValue("input-irr-change",  data.irr_change);
        setFieldValue("input-module-temp", data.module_temperature);
        setFieldValue("input-ambient-temp",data.ambient_temperature);
        setFieldValue("input-actual-kw",   data.actual_ac_power);

        showToast(`Loaded ${data.status || mode} row (${data.timestamp_str})`, "success");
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

// ── Weather auto-fill (calls backend proxy — no direct Open-Meteo in browser) ──
async function fetchLiveSolarWeather() {
    const cityEl = document.getElementById("input-weather-city");
    const city   = (cityEl ? cityEl.value.trim() : "") || "Gandhinagar, Gujarat";
    const btn    = document.getElementById("btn-fetch-weather");

    if (btn) { btn.disabled = true; btn.textContent = "Fetching weather…"; }

    try {
        const res  = await fetch(`${API_BASE}/api/weather?city=${encodeURIComponent(city)}`);
        if (!res.ok) {
            const err = await res.json().catch(() => ({ detail: "Weather API error" }));
            throw new Error(err.detail || `HTTP ${res.status}`);
        }
        const data = await res.json();

        // Populate the prediction form with real weather values
        if (data.irradiance_kw_m2 !== null && data.irradiance_kw_m2 !== undefined) {
            setFieldValue("input-irradiation", data.irradiance_kw_m2);
        }
        if (data.ambient_temp_c !== null) {
            setFieldValue("input-ambient-temp", data.ambient_temp_c);
        }
        if (data.module_temp_c !== null) {
            setFieldValue("input-module-temp", data.module_temp_c);
        }

        // Fill current time
        const now = new Date();
        const pad = n => String(n).padStart(2, "0");
        setFieldValue("input-timestamp",
            `${now.getFullYear()}-${pad(now.getMonth()+1)}-${pad(now.getDate())} ` +
            `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`
        );
        setFieldValue("input-hour", parseFloat((now.getHours() + now.getMinutes()/60).toFixed(2)));
        setFieldValue("input-irr-change", 0.0);

        // Show weather panel if it exists on this page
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

    const na = v => (v !== null && v !== undefined) ? v : "—";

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
        ${data.note ? `<p class="weather-note">${data.note}</p>` : ""}
    `;
    panel.style.display = "block";
}

// ── Investigation CRUD helpers ─────────────────────────────────────────────────
async function apiGetInvestigations() {
    const res = await fetch(`${API_BASE}/api/investigations`, { headers: { Accept: "application/json" } });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
}

async function apiCreateInvestigation(payload) {
    const res = await fetch(`${API_BASE}/api/investigations`, {
        method:  "POST",
        headers: { "Content-Type": "application/json" },
        body:    JSON.stringify(payload),
    });
    if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: "Save failed" }));
        throw new Error(err.detail || `HTTP ${res.status}`);
    }
    return res.json();
}

async function apiUpdateInvestigation(id, payload) {
    const res = await fetch(`${API_BASE}/api/investigations/${id}`, {
        method:  "PUT",
        headers: { "Content-Type": "application/json" },
        body:    JSON.stringify(payload),
    });
    if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: "Update failed" }));
        throw new Error(err.detail || `HTTP ${res.status}`);
    }
    return res.json();
}

async function apiDeleteInvestigation(id) {
    const res = await fetch(`${API_BASE}/api/investigations/${id}`, {
        method:  "DELETE",
        headers: { Accept: "application/json" },
    });
    if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: "Delete failed" }));
        throw new Error(err.detail || `HTTP ${res.status}`);
    }
    return res.json();
}

async function saveDeviationToDatabase(payload) {
    try {
        const data = await apiCreateInvestigation(payload);
        showToast(`Saved to database (Log #${data.id})`, "success");
        return data;
    } catch (e) {
        showToast(`Error saving log: ${e.message}`, "error");
        return null;
    }
}

// ── Shared initialisation ──────────────────────────────────────────────────────
document.addEventListener("DOMContentLoaded", () => {
    updateSystemStatusBadge();
    setInterval(updateSystemStatusBadge, 30000);

    // Attach weather button
    const btnWeather = document.getElementById("btn-fetch-weather");
    if (btnWeather) btnWeather.addEventListener("click", e => { e.preventDefault(); fetchLiveSolarWeather(); });

    // Attach kaggle buttons
    const btnNormal = document.getElementById("btn-fetch-normal");
    if (btnNormal)  btnNormal.addEventListener("click",  e => { e.preventDefault(); fetchKaggleSample("normal"); });
    const btnAnomaly = document.getElementById("btn-fetch-anomaly");
    if (btnAnomaly) btnAnomaly.addEventListener("click", e => { e.preventDefault(); fetchKaggleSample("anomaly"); });

    // Attach save-log button
    const btnSave = document.getElementById("btn-save-log");
    if (btnSave) btnSave.addEventListener("click", e => {
        e.preventDefault();
        if (typeof triggerSaveInvestigation === "function") triggerSaveInvestigation();
    });
});
