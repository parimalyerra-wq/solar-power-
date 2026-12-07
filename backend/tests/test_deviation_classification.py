"""
Automated tests for Solar Power Deviation Classification, FastAPI endpoints,
and Database storage/recalculation.
"""

import os
import sys
import unittest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)

from fastapi.testclient import TestClient
from main import app
from app.services.deviation_classifier import (
    classify_deviation,
    get_threshold_for_plant,
    STATUS_UNDERPERFORMANCE,
    STATUS_ABOVE_EXPECTED,
    STATUS_NORMAL,
)
from app.services.ml_service import PLANT_MAPPING, ANOMALY_THRESHOLDS
from app.database.database import (
    db_create_investigation,
    db_read_investigations,
    db_delete_investigation,
    enrich_with_classification,
)


PLANT_1_THRESHOLD = 2168.70
PLANT_2_THRESHOLD = 4673.13


class TestDeviationClassifier(unittest.TestCase):
    def test_plant1_underperformance(self):
        # Test A: Actual=5000, Predicted=8000, Deviation=-3000 -> UNDERPERFORMANCE, anomaly=True
        res = classify_deviation(5000, 8000, PLANT_1_THRESHOLD)
        self.assertEqual(res["deviation"], -3000.0)
        self.assertEqual(res["absolute_deviation"], 3000.0)
        self.assertEqual(res["status"], STATUS_UNDERPERFORMANCE)
        self.assertTrue(res["is_anomaly"])

    def test_plant1_above_expected(self):
        # Test B: Actual=10000, Predicted=5000, Deviation=+5000 -> ABOVE EXPECTED, anomaly=True
        res = classify_deviation(10000, 5000, PLANT_1_THRESHOLD)
        self.assertEqual(res["deviation"], 5000.0)
        self.assertEqual(res["absolute_deviation"], 5000.0)
        self.assertEqual(res["status"], STATUS_ABOVE_EXPECTED)
        self.assertTrue(res["is_anomaly"])

    def test_plant1_normal(self):
        # Test C: Actual=7500, Predicted=8000, Deviation=-500 -> NORMAL, anomaly=False
        res = classify_deviation(7500, 8000, PLANT_1_THRESHOLD)
        self.assertEqual(res["deviation"], -500.0)
        self.assertEqual(res["absolute_deviation"], 500.0)
        self.assertEqual(res["status"], STATUS_NORMAL)
        self.assertFalse(res["is_anomaly"])

    def test_plant2_underperformance(self):
        # Test D: Actual=5000, Predicted=11000, Deviation=-6000 -> UNDERPERFORMANCE
        res = classify_deviation(5000, 11000, PLANT_2_THRESHOLD)
        self.assertEqual(res["deviation"], -6000.0)
        self.assertEqual(res["status"], STATUS_UNDERPERFORMANCE)
        self.assertTrue(res["is_anomaly"])

    def test_plant2_above_expected(self):
        # Test E: Actual=12000, Predicted=5000, Deviation=+7000 -> ABOVE EXPECTED
        res = classify_deviation(12000, 5000, PLANT_2_THRESHOLD)
        self.assertEqual(res["deviation"], 7000.0)
        self.assertEqual(res["status"], STATUS_ABOVE_EXPECTED)
        self.assertTrue(res["is_anomaly"])

    def test_plant2_normal(self):
        # Test F: Actual=9000, Predicted=10000, Deviation=-1000 -> NORMAL
        res = classify_deviation(9000, 10000, PLANT_2_THRESHOLD)
        self.assertEqual(res["deviation"], -1000.0)
        self.assertEqual(res["status"], STATUS_NORMAL)
        self.assertFalse(res["is_anomaly"])

    def test_exact_threshold_boundaries(self):
        # Deviation == +threshold -> NORMAL
        pos_eq = classify_deviation(10000 + PLANT_1_THRESHOLD, 10000, PLANT_1_THRESHOLD)
        self.assertEqual(pos_eq["status"], STATUS_NORMAL)
        self.assertFalse(pos_eq["is_anomaly"])

        # Deviation == -threshold -> NORMAL
        neg_eq = classify_deviation(10000 - PLANT_1_THRESHOLD, 10000, PLANT_1_THRESHOLD)
        self.assertEqual(neg_eq["status"], STATUS_NORMAL)
        self.assertFalse(neg_eq["is_anomaly"])

        # Deviation just above +threshold -> ABOVE EXPECTED
        above = classify_deviation(10000 + PLANT_1_THRESHOLD + 0.01, 10000, PLANT_1_THRESHOLD)
        self.assertEqual(above["status"], STATUS_ABOVE_EXPECTED)
        self.assertTrue(above["is_anomaly"])

        # Deviation just below -threshold -> UNDERPERFORMANCE
        below = classify_deviation(10000 - PLANT_1_THRESHOLD - 0.01, 10000, PLANT_1_THRESHOLD)
        self.assertEqual(below["status"], STATUS_UNDERPERFORMANCE)
        self.assertTrue(below["is_anomaly"])

    def test_missing_actual_power_returns_none(self):
        res = classify_deviation(None, 8000, PLANT_1_THRESHOLD)
        self.assertIsNone(res["status"])
        self.assertIsNone(res["is_anomaly"])
        self.assertIsNone(res["deviation"])

    def test_invalid_plant_id_raises(self):
        with self.assertRaises(ValueError):
            get_threshold_for_plant(9999999, PLANT_MAPPING, ANOMALY_THRESHOLDS)


class TestAPIEndpointsAndDB(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def test_predict_all_three_categories(self):
        base_payload = {
            "plant_id": 4135001,
            "irradiation": 0.55,
            "module_temperature": 38.0,
            "ambient_temperature": 27.0,
            "irr_change": 0.02,
            "hour": 12.0,
        }
        # First get pure forecast (missing actual_ac_power)
        r_forecast = self.client.post("/api/predict", json=base_payload)
        self.assertEqual(r_forecast.status_code, 200)
        f_data = r_forecast.json()
        self.assertIsNone(f_data["status"])
        self.assertIsNone(f_data["is_anomaly"])
        pred = f_data["predicted_ac_power"]
        thresh = f_data["threshold"]

        # NORMAL
        r_norm = self.client.post("/api/predict", json={**base_payload, "actual_ac_power": pred - 100})
        self.assertEqual(r_norm.status_code, 200)
        self.assertEqual(r_norm.json()["status"], STATUS_NORMAL)
        self.assertFalse(r_norm.json()["is_anomaly"])

        # UNDERPERFORMANCE
        r_under = self.client.post("/api/predict", json={**base_payload, "actual_ac_power": max(0.0, pred - thresh - 500)})
        if pred - thresh - 500 >= 0:
            self.assertEqual(r_under.json()["status"], STATUS_UNDERPERFORMANCE)
            self.assertTrue(r_under.json()["is_anomaly"])

        # ABOVE EXPECTED
        r_above = self.client.post("/api/predict", json={**base_payload, "actual_ac_power": pred + thresh + 500})
        self.assertEqual(r_above.status_code, 200)
        self.assertEqual(r_above.json()["status"], STATUS_ABOVE_EXPECTED)
        self.assertTrue(r_above.json()["is_anomaly"])

    def test_invalid_plant_id_returns_4xx(self):
        r = self.client.post("/api/predict", json={
            "plant_id": 123456,
            "irradiation": 0.5,
            "module_temperature": 35.0,
            "ambient_temperature": 25.0,
        })
        self.assertIn(r.status_code, (400, 422))

    def test_unseen_anomalies_returns_all_three_counts(self):
        r = self.client.get("/api/unseen-anomalies?include_all=true")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d["total_test_records"], 669)
        self.assertGreater(d["normal_count"], 0)
        self.assertGreater(d["underperformance_count"], 0)
        self.assertGreater(d["above_expected_count"], 0)
        self.assertEqual(
            d["normal_count"] + d["underperformance_count"] + d["above_expected_count"],
            d["total_test_records"],
        )

    def test_database_classification_and_cleanup(self):
        # Verify even if caller passes wrong deviation_type, DB layer recalculates accurately
        created = db_create_investigation({
            "plant_id": 4135001,
            "timestamp_recorded": "2020-06-15 12:00:00",
            "irradiation": 0.6,
            "module_temp": 40.0,
            "ambient_temp": 28.0,
            "actual_kw": 12000.0,
            "predicted_kw": 7000.0,
            "threshold_kw": 2168.70,
            "deviation_type": "UNDERPERFORMANCE",  # deliberately wrong
            "weather_association": "Automated test record",
            "zero_inverters": 0,
            "investigator_role": "Test Suite",
            "supporting_evidence": "Should be recalculated as ABOVE EXPECTED",
            "verification_status": "UNDER_REVIEW",
        })
        self.assertEqual(created["deviation"], 5000.0)
        self.assertEqual(created["deviation_type"], STATUS_ABOVE_EXPECTED)
        self.assertTrue(created["is_anomaly"])

        # Clean up test record
        deleted, _ = db_delete_investigation(created["id"])
        self.assertTrue(deleted)

        # Verify missing values -> UNAVAILABLE
        unavail = enrich_with_classification({"plant_id": 4135001, "actual_kw": None, "predicted_kw": 5000.0})
        self.assertEqual(unavail["deviation_type"], "UNAVAILABLE")


if __name__ == "__main__":
    unittest.main(verbosity=2)
