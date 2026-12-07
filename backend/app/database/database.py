"""
Database service: MySQL connection with automatic JSON fallback.
Uses the unified classify_deviation() function so all stored records
accurately compute deviation, abs_error_kw, deviation_type (status),
and is_anomaly.
"""

import os
import json
from datetime import datetime
from typing import Optional, List, Dict, Any

import mysql.connector

from app.services.deviation_classifier import (
    classify_deviation,
    STATUS_UNAVAILABLE,
)

# ── Configuration (from environment with local fallbacks) ──────────────────────
MYSQL_HOST     = os.getenv("MYSQL_HOST",     "localhost")
MYSQL_PORT     = int(os.getenv("MYSQL_PORT", 3306))
MYSQL_USER     = os.getenv("MYSQL_USER",     "root")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "Abbu@123")
MYSQL_DATABASE = os.getenv("MYSQL_DATABASE", "solar_monitoring_db")

BASE_DIR        = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SEED_JSON_PATH  = os.path.join(BASE_DIR, "investigations_seed.json")

# Plant-specific calibrated thresholds (fallback if not provided on row)
DEFAULT_PLANT_THRESHOLDS = {
    4135001: 2168.70,
    4136001: 4673.13,
}


def get_db_connection():
    """Attempt MySQL connection. Returns connection or None."""
    candidate_passwords = [MYSQL_PASSWORD, "Abbu@123", "", "root", "password"]
    for pwd in candidate_passwords:
        if pwd is None:
            continue
        try:
            conn = mysql.connector.connect(
                host=MYSQL_HOST,
                port=MYSQL_PORT,
                user=MYSQL_USER,
                password=pwd,
                database=MYSQL_DATABASE,
                connection_timeout=2,
            )
            return conn
        except mysql.connector.Error:
            continue
    return None


def read_seed_json() -> List[Dict[str, Any]]:
    if os.path.exists(SEED_JSON_PATH):
        try:
            with open(SEED_JSON_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return []


def write_seed_json(records: List[Dict[str, Any]]):
    try:
        with open(SEED_JSON_PATH, "w", encoding="utf-8") as f:
            json.dump(records, f, indent=4)
    except Exception as e:
        print(f"WARNING: Failed to update seed JSON backup: {e}")


def enrich_with_classification(record: Dict[str, Any]) -> Dict[str, Any]:
    """
    Recalculate deviation, abs_error_kw, threshold_kw, deviation_type, and
    is_anomaly from actual_kw, predicted_kw, and plant-specific threshold.
    If required values are missing, marks deviation_type = 'UNAVAILABLE'.
    """
    rec = dict(record)
    actual = rec.get("actual_kw")
    predicted = rec.get("predicted_kw")
    plant_id = rec.get("plant_id")
    threshold = rec.get("threshold_kw") or DEFAULT_PLANT_THRESHOLDS.get(plant_id)

    if actual is None or predicted is None or threshold is None:
        rec["deviation_type"] = STATUS_UNAVAILABLE
        rec["is_anomaly"] = None
        return rec

    classified = classify_deviation(float(actual), float(predicted), float(threshold))
    rec["deviation"] = classified["deviation"]
    rec["abs_error_kw"] = classified["absolute_deviation"]
    rec["threshold_kw"] = classified["threshold"]
    rec["deviation_type"] = classified["status"]
    rec["is_anomaly"] = classified["is_anomaly"]
    return rec


def _format_row(r: Dict[str, Any]) -> Dict[str, Any]:
    """Normalise datetime, Decimal, and boolean types from MySQL cursor."""
    r_dict = dict(r)
    if isinstance(r_dict.get("timestamp_recorded"), datetime):
        r_dict["timestamp_recorded"] = r_dict["timestamp_recorded"].strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(r_dict.get("created_at"), datetime):
        r_dict["created_at"] = r_dict["created_at"].strftime("%Y-%m-%d %H:%M:%S")
    for k, v in r_dict.items():
        if hasattr(v, "__float__") and not isinstance(v, (int, bool)):
            r_dict[k] = float(v)
    if "is_anomaly" in r_dict and r_dict["is_anomaly"] is not None:
        r_dict["is_anomaly"] = bool(r_dict["is_anomaly"])
    return enrich_with_classification(r_dict)


def ensure_schema_and_recalculate():
    """
    Safe migration: ensures 'deviation' and 'is_anomaly' columns exist in MySQL
    and recalculates existing rows in both MySQL and JSON fallback.
    """
    # 1. Recalculate JSON fallback
    seeds = read_seed_json()
    if seeds:
        updated_seeds = [enrich_with_classification(r) for r in seeds]
        write_seed_json(updated_seeds)

    # 2. Migrate & recalculate MySQL if connected
    conn = get_db_connection()
    if not conn:
        return
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SHOW COLUMNS FROM deviation_investigations;")
        cols = {row["Field"] for row in cursor.fetchall()}

        if "deviation" not in cols:
            cursor.execute("ALTER TABLE deviation_investigations ADD COLUMN deviation DECIMAL(10, 2) NULL AFTER predicted_kw;")
        if "is_anomaly" not in cols:
            cursor.execute("ALTER TABLE deviation_investigations ADD COLUMN is_anomaly BOOLEAN NULL AFTER deviation_type;")
        conn.commit()

        cursor.execute("SELECT * FROM deviation_investigations;")
        rows = cursor.fetchall()
        for r in rows:
            recalc = enrich_with_classification(dict(r))
            cursor.execute(
                """
                UPDATE deviation_investigations
                SET deviation = %s, abs_error_kw = %s, threshold_kw = %s,
                    deviation_type = %s, is_anomaly = %s
                WHERE id = %s;
                """,
                (
                    recalc.get("deviation"),
                    recalc.get("abs_error_kw"),
                    recalc.get("threshold_kw"),
                    recalc.get("deviation_type"),
                    recalc.get("is_anomaly"),
                    r["id"],
                ),
            )
        conn.commit()
        cursor.close()
        conn.close()
    except Exception as e:
        print(f"MySQL migration/recalculation warning: {e}")
        if conn.is_connected():
            conn.close()


# Run safe recalculation on module load
ensure_schema_and_recalculate()


# ── CRUD Functions ─────────────────────────────────────────────────────────────

def db_read_investigations() -> List[Dict[str, Any]]:
    conn = get_db_connection()
    if conn:
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT * FROM deviation_investigations ORDER BY timestamp_recorded DESC;")
            rows = [_format_row(r) for r in cursor.fetchall()]
            cursor.close()
            conn.close()
            write_seed_json(rows)
            return rows
        except Exception as e:
            print(f"MySQL read error, using JSON fallback: {e}")
            if conn.is_connected():
                conn.close()
    return [enrich_with_classification(r) for r in read_seed_json()]


def db_create_investigation(data: Dict[str, Any]) -> Dict[str, Any]:
    conn = get_db_connection()
    new_record = enrich_with_classification(dict(data))
    if "created_at" not in new_record:
        new_record["created_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if conn:
        try:
            cursor = conn.cursor()
            query = """
            INSERT INTO deviation_investigations (
                plant_id, timestamp_recorded, irradiation, module_temp, ambient_temp,
                actual_kw, predicted_kw, deviation, abs_error_kw, threshold_kw,
                deviation_type, is_anomaly, weather_association, zero_inverters,
                investigator_role, supporting_evidence, verification_status
            ) VALUES (
                %(plant_id)s, %(timestamp_recorded)s, %(irradiation)s, %(module_temp)s, %(ambient_temp)s,
                %(actual_kw)s, %(predicted_kw)s, %(deviation)s, %(abs_error_kw)s, %(threshold_kw)s,
                %(deviation_type)s, %(is_anomaly)s, %(weather_association)s, %(zero_inverters)s,
                %(investigator_role)s, %(supporting_evidence)s, %(verification_status)s
            );
            """
            cursor.execute(query, new_record)
            conn.commit()
            new_record["id"] = cursor.lastrowid
            cursor.close()
            conn.close()
            seeds = read_seed_json()
            seeds.insert(0, new_record)
            write_seed_json(seeds)
            return new_record
        except Exception as e:
            print(f"MySQL insert error, saving to JSON fallback: {e}")
            if conn.is_connected():
                conn.close()

    seeds = read_seed_json()
    new_id = max([r.get("id", 0) for r in seeds], default=0) + 1
    new_record["id"] = new_id
    seeds.insert(0, new_record)
    write_seed_json(seeds)
    return new_record


def db_update_investigation(item_id: int, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    conn = get_db_connection()
    if conn:
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT * FROM deviation_investigations WHERE id = %s;", (item_id,))
            existing = cursor.fetchone()
            if not existing:
                cursor.close()
                conn.close()
                return None

            merged = dict(existing)
            for k, v in data.items():
                if k != "id" and v is not None:
                    merged[k] = v
            merged = enrich_with_classification(merged)

            fields, values = [], {}
            allowed = {
                "plant_id", "timestamp_recorded", "irradiation", "module_temp", "ambient_temp",
                "actual_kw", "predicted_kw", "deviation", "abs_error_kw", "threshold_kw",
                "deviation_type", "is_anomaly", "weather_association", "zero_inverters",
                "investigator_role", "supporting_evidence", "verification_status",
            }
            for k in allowed:
                if k in merged:
                    fields.append(f"{k} = %({k})s")
                    values[k] = merged[k]
            values["id"] = item_id

            if fields:
                update_sql = f"UPDATE deviation_investigations SET {', '.join(fields)} WHERE id = %(id)s;"
                cursor.execute(update_sql, values)
                conn.commit()

            cursor.execute("SELECT * FROM deviation_investigations WHERE id = %s;", (item_id,))
            updated_row = _format_row(cursor.fetchone())
            cursor.close()
            conn.close()

            seeds = read_seed_json()
            for i, r in enumerate(seeds):
                if r.get("id") == item_id:
                    seeds[i] = updated_row
                    break
            write_seed_json(seeds)
            return updated_row
        except Exception as e:
            print(f"MySQL update error, using JSON fallback: {e}")
            if conn.is_connected():
                conn.close()

    seeds = read_seed_json()
    for i, r in enumerate(seeds):
        if r.get("id") == item_id:
            for k, v in data.items():
                if v is not None:
                    r[k] = v
            r = enrich_with_classification(r)
            seeds[i] = r
            write_seed_json(seeds)
            return r
    return None


def db_delete_investigation(item_id: int) -> bool:
    deleted = False
    conn = get_db_connection()
    if conn:
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM deviation_investigations WHERE id = %s;", (item_id,))
            conn.commit()
            if cursor.rowcount > 0:
                deleted = True
            cursor.close()
            conn.close()
        except Exception as e:
            print(f"MySQL delete error, falling back to JSON: {e}")
            if conn.is_connected():
                conn.close()

    seeds = read_seed_json()
    initial_len = len(seeds)
    seeds = [r for r in seeds if r.get("id") != item_id]
    if len(seeds) < initial_len:
        deleted = True
        write_seed_json(seeds)
    return deleted
