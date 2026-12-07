"""
Comprehensive automated tests for the Solar Power Prediction & Monitoring Platform.
Covers validation, ML metrics, anomaly detection, inverter telemetry, health reporting,
MySQL CRUD (mocked), JSON fallback CRUD, and missing-model/dataset degradation.
"""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import pandas as pd

# Ensure backend/ is importable regardless of working directory
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(TESTS_DIR)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import main as app_main
from app.database import database as db_mod
from app.services import ml_service


def call_asgi(app, method: str, path: str, json_body=None):
    """Lightweight dependency-free ASGI request helper for FastAPI."""
    body_bytes = b""
    headers = [(b"accept", b"application/json")]
    if json_body is not None:
        body_bytes = json.dumps(json_body).encode("utf-8")
        headers.append((b"content-type", b"application/json"))
        headers.append((b"content-length", str(len(body_bytes)).encode("ascii")))

    if "?" in path:
        raw_path, query_str = path.split("?", 1)
    else:
        raw_path, query_str = path, ""

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": raw_path,
        "raw_path": raw_path.encode("ascii"),
        "query_string": query_str.encode("ascii"),
        "headers": headers,
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8000),
    }

    sent = []
    received_once = False

    async def receive():
        nonlocal received_once
        if not received_once:
            received_once = True
            return {"type": "http.request", "body": body_bytes, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))

    status_code = 500
    resp_headers = {}
    chunks = []
    for msg in sent:
        if msg["type"] == "http.response.start":
            status_code = msg["status"]
            resp_headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in msg.get("headers", [])}
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))

    raw = b"".join(chunks).decode("utf-8", errors="replace")
    parsed = None
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = raw
    return status_code, resp_headers, parsed


class TestSolarPlatform(unittest.TestCase):
    def test_01_health_reports_components(self):
        status, _, data = call_asgi(app_main.app, "GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertIn(data["status"], ("healthy", "degraded"))
        self.assertEqual(data["backend"]["status"], "online")
        self.assertTrue(data["ml_model"]["available"])
        self.assertTrue(data["datasets"]["daytime_available"])
        self.assertEqual(data["datasets"]["unseen_test_records"], 669)
        self.assertTrue(data["datasets"]["plant2_inverter_available"])
        self.assertEqual(data["datasets"]["plant2_inverter_records"], 67698)
        self.assertIn("database", data)
        self.assertIn("json_fallback", data)
        self.assertFalse(data["json_fallback"]["persistent"])

    def test_02_valid_predictions_including_zero_values(self):
        # Standard daytime Plant 2 anomaly row
        payload = {
            "plant_id": 4136001,
            "timestamp_str": "2020-06-17 13:45:00",
            "hour": 13.75,
            "irradiation": 0.5789,
            "module_temperature": 40.46,
            "ambient_temperature": 28.73,
            "irr_change": 0.1513,
            "actual_ac_power": 1743.61,
        }
        status, _, data = call_asgi(app_main.app, "POST", "/api/predict", payload)
        self.assertEqual(status, 200)
        self.assertEqual(data["plant_id"], 4136001)
        self.assertTrue(data["is_anomaly"])
        self.assertEqual(data["deviation_type"], "UNDERPERFORMANCE")
        self.assertIsNotNone(data["pct_deviation"])
        self.assertIn("exceeds Plant 4136001 threshold", data["flag_reason"])

        # Valid zero values (hour=0.0, irradiation=0.0, irr_change=0.0, actual_ac_power=0.0)
        zero_payload = {
            "plant_id": 4135001,
            "hour": 0.0,
            "irradiation": 0.0,
            "module_temperature": 22.0,
            "ambient_temperature": 22.0,
            "irr_change": 0.0,
            "actual_ac_power": 0.0,
        }
        status, _, zdata = call_asgi(app_main.app, "POST", "/api/predict", zero_payload)
        self.assertEqual(status, 200)
        self.assertEqual(zdata["actual_ac_power_kw"], 0.0)
        self.assertEqual(zdata["features"]["IRRADIATION"], 0.0)
        self.assertEqual(zdata["features"]["IRR_CHANGE"], 0.0)
        self.assertAlmostEqual(zdata["features"]["HOUR_SIN"], 0.0, places=5)
        self.assertAlmostEqual(zdata["features"]["HOUR_COS"], 1.0, places=5)

    def test_03_invalid_prediction_inputs_rejected(self):
        base = {
            "plant_id": 4135001,
            "timestamp_str": "2020-06-17 12:00:00",
            "irradiation": 0.6,
            "module_temperature": 40.0,
            "ambient_temperature": 28.0,
        }

        # Unsupported plant ID must NOT silently fallback
        bad_plant = dict(base, plant_id=9999999)
        s, _, _ = call_asgi(app_main.app, "POST", "/api/predict", bad_plant)
        self.assertEqual(s, 422)

        # Negative irradiation
        bad_irr = dict(base, irradiation=-0.2)
        s, _, _ = call_asgi(app_main.app, "POST", "/api/predict", bad_irr)
        self.assertEqual(s, 422)

        # Excessive irradiation (>1.5 kW/m2)
        high_irr = dict(base, irradiation=3.2)
        s, _, _ = call_asgi(app_main.app, "POST", "/api/predict", high_irr)
        self.assertEqual(s, 422)

        # Invalid hour >= 24
        bad_hour = dict(base, hour=25.0)
        s, _, _ = call_asgi(app_main.app, "POST", "/api/predict", bad_hour)
        self.assertEqual(s, 422)

        # Invalid timestamp must NOT silently fallback to noon
        bad_ts = dict(base, timestamp_str="not-a-timestamp")
        s, _, _ = call_asgi(app_main.app, "POST", "/api/predict", bad_ts)
        self.assertEqual(s, 422)

        # Extreme temperature
        bad_temp = dict(base, module_temperature=250.0)
        s, _, _ = call_asgi(app_main.app, "POST", "/api/predict", bad_temp)
        self.assertEqual(s, 422)

    def test_04_live_metrics_and_test_series(self):
        s, _, metrics = call_asgi(app_main.app, "GET", "/api/metrics")
        self.assertEqual(s, 200)
        self.assertTrue(metrics["live_evaluation_available"])
        unseen = metrics["metrics"]["unseen_chronological_test"]
        self.assertTrue(unseen["computed_live_from_dataset"])
        self.assertEqual(unseen["records"], 669)
        self.assertAlmostEqual(unseen["mae"], 872.387, places=2)
        self.assertAlmostEqual(unseen["r2"], 0.9374, places=3)
        self.assertIn("4135001", unseen["per_plant"])
        self.assertIn("4136001", unseen["per_plant"])

        # Complete chronological unseen series for Plant 2 (includes normal AND anomalous points)
        s2, _, series = call_asgi(app_main.app, "GET", "/api/test-series?plant_id=4136001")
        self.assertEqual(s2, 200)
        self.assertEqual(series["total_unseen_points"], 335)
        self.assertGreater(series["normal_points"], 250)
        self.assertGreater(series["anomaly_points"], 0)
        timestamps = [pt["timestamp"] for pt in series["series"]]
        self.assertEqual(timestamps, sorted(timestamps))

    def test_05_anomaly_detection_and_inverter_evidence(self):
        s, _, anom_data = call_asgi(app_main.app, "GET", "/api/unseen-anomalies")
        self.assertEqual(s, 200)
        self.assertEqual(anom_data["total_test_records"], 669)
        self.assertGreater(anom_data["total_anomalies_detected"], 0)
        first = anom_data["anomalies"][0]
        self.assertEqual(first["provisional_status"], "PENDING_OPERATOR_REVIEW")
        self.assertIn("pct_deviation", first)
        self.assertIn("flag_reason", first)

        # Plant 2 inverter evidence
        s_inv, _, inv = call_asgi(
            app_main.app,
            "GET",
            "/api/inverter-evidence?timestamp=2020-06-13%2010:30:00&plant_id=4136001",
        )
        self.assertEqual(s_inv, 200)
        self.assertTrue(inv["has_inverter_telemetry"])
        self.assertEqual(inv["total_inverters"], 22)
        self.assertEqual(inv["zero_ac_inverters"], 8)
        self.assertEqual(inv["provisional_status"], "PENDING_OPERATOR_REVIEW")
        self.assertNotIn("CONFIRMED", inv["fleet_status"])

        # Plant 1 should explicitly state no inverter CSV rather than showing Plant 2 data
        s_p1, _, p1_inv = call_asgi(
            app_main.app,
            "GET",
            "/api/inverter-evidence?timestamp=2020-06-13%2010:30:00&plant_id=4135001",
        )
        self.assertEqual(s_p1, 200)
        self.assertFalse(p1_inv["has_inverter_telemetry"])

        # Invalid timestamp -> 400
        s_bad, _, _ = call_asgi(app_main.app, "GET", "/api/inverter-evidence?timestamp=invalid-ts")
        self.assertEqual(s_bad, 400)

    def test_06_json_fallback_crud_and_no_password_guessing(self):
        # Ensure unset MYSQL_PASSWORD does not attempt any connection / password guessing
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MYSQL_PASSWORD", None)
            with patch("app.database.database.mysql.connector.connect") as mock_connect:
                status_info = db_mod.get_db_status()
                mock_connect.assert_not_called()
                self.assertFalse(status_info["mysql_configured"])
                self.assertFalse(status_info["mysql_connected"])
                self.assertEqual(status_info["storage_mode"], "json_fallback")
                self.assertFalse(status_info["persistent"])

        # Test CRUD against isolated temporary JSON fallback file
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_seed = os.path.join(tmpdir, "test_seed.json")
            with open(temp_seed, "w", encoding="utf-8") as f:
                json.dump([], f)

            with patch.object(db_mod, "SEED_JSON_PATH", temp_seed), \
                 patch.object(db_mod, "get_db_connection", return_value=None):
                create_payload = {
                    "plant_id": 4136001,
                    "timestamp_recorded": "2020-06-13 10:30:00",
                    "irradiation": 0.7941,
                    "module_temp": 47.46,
                    "ambient_temp": 28.80,
                    "actual_kw": 3506.09,
                    "predicted_kw": 12506.37,
                    "abs_error_kw": 9000.28,
                    "threshold_kw": 4673.13,
                    "deviation_type": "UNDERPERFORMANCE",
                    "weather_association": "High irradiance with high module temperature",
                    "zero_inverters": 8,
                    "investigator_role": "Solar Plant Operator",
                    "supporting_evidence": "8 of 22 inverters reported 0.0 kW AC output.",
                    "verification_status": "PENDING_OPERATOR_REVIEW",
                    "operator_notes": "Initial provisional alert created.",
                }
                s_c, _, created = call_asgi(app_main.app, "POST", "/api/investigations", create_payload)
                self.assertEqual(s_c, 201)
                self.assertEqual(created["storage_mode"], "json_fallback")
                self.assertFalse(created["persistent"])
                item_id = created["id"]

                # Read
                s_r, _, rows = call_asgi(app_main.app, "GET", "/api/investigations")
                self.assertEqual(s_r, 200)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["verification_status"], "PENDING_OPERATOR_REVIEW")

                # Update to IN_PROGRESS, then RESOLVED with notes
                s_u, _, updated = call_asgi(
                    app_main.app,
                    "PUT",
                    f"/api/investigations/{item_id}",
                    {
                        "verification_status": "RESOLVED",
                        "operator_notes": "Verified combiner breaker reset; fleet restored.",
                    },
                )
                self.assertEqual(s_u, 200)
                self.assertEqual(updated["verification_status"], "RESOLVED")
                self.assertIn("combiner breaker reset", updated["operator_notes"])

                # Delete
                s_d, _, deleted = call_asgi(app_main.app, "DELETE", f"/api/investigations/{item_id}")
                self.assertEqual(s_d, 200)
                self.assertTrue(deleted["deleted"])

                s_r2, _, rows_after = call_asgi(app_main.app, "GET", "/api/investigations")
                self.assertEqual(s_r2, 200)
                self.assertEqual(len(rows_after), 0)

    def test_07_mysql_crud_with_mock_connection(self):
        fake_row = {
            "id": 10,
            "plant_id": 4136001,
            "timestamp_recorded": "2020-06-17 13:45:00",
            "irradiation": 0.5789,
            "module_temp": 40.46,
            "ambient_temp": 28.73,
            "actual_kw": 1743.61,
            "predicted_kw": 13966.11,
            "abs_error_kw": 12222.50,
            "threshold_kw": 4673.13,
            "deviation_type": "UNDERPERFORMANCE",
            "weather_association": "Moderate-high irradiance",
            "zero_inverters": 0,
            "investigator_role": "Solar Plant Operator",
            "supporting_evidence": "All 22 inverters suppressed",
            "verification_status": "PENDING_OPERATOR_REVIEW",
            "operator_notes": "Checking grid export limit",
            "created_at": "2026-12-01 12:00:00",
        }
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [fake_row]
        mock_cursor.fetchone.return_value = fake_row
        mock_cursor.lastrowid = 10
        mock_cursor.rowcount = 1

        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_conn.is_connected.return_value = True

        with tempfile.TemporaryDirectory() as tmpdir:
            temp_seed = os.path.join(tmpdir, "backup.json")
            with patch.object(db_mod, "SEED_JSON_PATH", temp_seed), \
                 patch.object(db_mod, "get_db_connection", return_value=mock_conn):
                rows = db_mod.db_read_investigations()
                self.assertEqual(len(rows), 1)
                self.assertTrue(rows[0]["persistent"])
                self.assertEqual(rows[0]["storage_mode"], "mysql")

                deleted, mode = db_mod.db_delete_investigation(10)
                self.assertTrue(deleted)
                self.assertEqual(mode, "mysql")

    def test_08_missing_model_and_missing_dataset_degradation(self):
        # Missing model -> /api/health must NOT report healthy; /api/predict -> 503
        with patch.object(ml_service, "calibration_model", None), \
             patch.object(ml_service, "model_error", "Mock missing pickle"):
            s_h, _, h = call_asgi(app_main.app, "GET", "/api/health")
            self.assertEqual(s_h, 200)
            self.assertEqual(h["status"], "unhealthy")
            self.assertFalse(h["ml_model"]["available"])

            s_p, _, _ = call_asgi(app_main.app, "POST", "/api/predict", {
                "plant_id": 4135001,
                "irradiation": 0.5,
                "module_temperature": 35.0,
                "ambient_temperature": 25.0,
            })
            self.assertEqual(s_p, 503)

        # Missing dataset -> /api/health reports unhealthy; /api/unseen-anomalies -> 503
        with patch.object(ml_service, "df_daytime", pd.DataFrame()), \
             patch.object(ml_service, "unseen_test_df", pd.DataFrame()):
            s_h2, _, h2 = call_asgi(app_main.app, "GET", "/api/health")
            self.assertEqual(s_h2, 200)
            self.assertEqual(h2["status"], "unhealthy")
            self.assertFalse(h2["datasets"]["daytime_available"])

            s_a, _, _ = call_asgi(app_main.app, "GET", "/api/unseen-anomalies")
            self.assertEqual(s_a, 503)


if __name__ == "__main__":
    unittest.main(verbosity=2)
