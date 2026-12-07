"""
Database service: MySQL connection with explicit JSON fallback reporting
and unified deviation classification.

Security & reliability guarantees:
- Credentials are read strictly from environment variables (and optional .env).
- No hardcoded passwords and no password-guessing loops.
- MySQL (persistent) and JSON fallback (temporary on ephemeral hosts) are
  clearly distinguished in status and diagnostics.
- Uses classify_deviation() so stored records compute deviation, abs_error_kw,
  deviation_type (status), and is_anomaly consistently.
"""

import os
import json
from datetime import datetime
from typing import Optional, List, Dict, Any, Tuple

import mysql.connector
from dotenv import load_dotenv

from app.services.deviation_classifier import (
    classify_deviation,
    STATUS_UNAVAILABLE,
)

# Load .env from backend/ or project root without overriding existing env vars
_SERVICE_DIR = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.dirname(os.path.dirname(_SERVICE_DIR))
_ROOT_DIR = os.path.dirname(_BACKEND_DIR)
load_dotenv(os.path.join(_BACKEND_DIR, ".env"), override=False)
load_dotenv(os.path.join(_ROOT_DIR, ".env"), override=False)

SEED_JSON_PATH = os.path.join(_BACKEND_DIR, "investigations_seed.json")
_SCHEMA_VERIFIED = False


def _get_mysql_config() -> Dict[str, Any]:
    """Read MySQL settings dynamically from environment variables."""
    port_raw = os.getenv("MYSQL_PORT", "3306").strip()
    try:
        port = int(port_raw) if port_raw else 3306
    except ValueError:
        port = 3306

    return {
        "host": os.getenv("MYSQL_HOST", "localhost").strip() or "localhost",
        "port": port,
        "user": os.getenv("MYSQL_USER", "root").strip() or "root",
        "password": os.getenv("MYSQL_PASSWORD"),
        "database": os.getenv("MYSQL_DATABASE", "solar_monitoring_db").strip() or "solar_monitoring_db",
    }


def _connect_mysql_with_status() -> Tuple[Optional[Any], Dict[str, Any]]:
    """
    Attempt a single MySQL connection using configured environment variables.
    Returns (connection_or_none, status_dict).
    """
    cfg = _get_mysql_config()
    if cfg["password"] is None or cfg["password"] == "your_mysql_password_here":
        return None, {
            "mysql_configured": False,
            "mysql_connected": False,
            "storage_mode": "json_fallback",
            "persistent": False,
            "persistence_note": (
                "MYSQL_PASSWORD is not configured. Using local JSON fallback "
                "(changes are NOT persisted across ephemeral cloud restarts)."
            ),
            "error": "MYSQL_PASSWORD environment variable is not set.",
            "host": cfg["host"],
            "database": cfg["database"],
        }

    try:
        conn = mysql.connector.connect(
            host=cfg["host"],
            port=cfg["port"],
            user=cfg["user"],
            password=cfg["password"],
            database=cfg["database"],
            connection_timeout=5,
        )
        _ensure_schema(conn)
        return conn, {
            "mysql_configured": True,
            "mysql_connected": True,
            "storage_mode": "mysql",
            "persistent": True,
            "persistence_note": f"Connected to MySQL database '{cfg['database']}' (persistent storage).",
            "error": None,
            "host": cfg["host"],
            "database": cfg["database"],
        }
    except mysql.connector.Error as err:
        return None, {
            "mysql_configured": True,
            "mysql_connected": False,
            "storage_mode": "json_fallback",
            "persistent": False,
            "persistence_note": (
                "MySQL is configured but unreachable. Using local JSON fallback "
                "(changes are NOT synced to MySQL and are NOT persistent on ephemeral hosts)."
            ),
            "error": str(err.msg) if hasattr(err, "msg") and err.msg else str(err),
            "host": cfg["host"],
            "database": cfg["database"],
        }
    except Exception as err:
        return None, {
            "mysql_configured": True,
            "mysql_connected": False,
            "storage_mode": "json_fallback",
            "persistent": False,
            "persistence_note": (
                "MySQL connection error. Using local JSON fallback "
                "(not persistent on ephemeral hosts)."
            ),
            "error": str(err),
            "host": cfg["host"],
            "database": cfg["database"],
        }


def _ensure_schema(conn: Any) -> None:
    """Ensure the operator_notes column exists on existing MySQL installations."""
    global _SCHEMA_VERIFIED
    if _SCHEMA_VERIFIED:
        return
    try:
        cursor = conn.cursor()
        cursor.execute("SHOW COLUMNS FROM deviation_investigations LIKE 'operator_notes';")
        if cursor.fetchone() is None:
            cursor.execute("ALTER TABLE deviation_investigations ADD COLUMN operator_notes TEXT NULL;")
            conn.commit()
        cursor.close()
        _SCHEMA_VERIFIED = True
    except Exception:
        # Leave uncached so subsequent attempts can retry if table wasn't ready
        pass

# Plant-specific calibrated thresholds (fallback if not provided on row)
DEFAULT_PLANT_THRESHOLDS = {
    4135001: 2168.70,
    4136001: 4673.13,
}


def get_db_connection():
    """Attempt MySQL connection using configured environment variables. Returns connection or None."""
    conn, _ = _connect_mysql_with_status()
    return conn


def get_db_status() -> Dict[str, Any]:
    """Check MySQL connectivity and return structured storage diagnostics."""
    conn, status_info = _connect_mysql_with_status()
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    return status_info


def read_seed_json() -> List[Dict[str, Any]]:
    if os.path.exists(SEED_JSON_PATH):
        try:
            with open(SEED_JSON_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    for rec in data:
                        if "operator_notes" not in rec or rec["operator_notes"] is None:
                            rec["operator_notes"] = ""
                    return data
        except Exception as e:
            print(f"[DB] WARNING: Failed to read JSON fallback '{SEED_JSON_PATH}': {e}")
    return []


def write_seed_json(records: List[Dict[str, Any]]) -> bool:
    try:
        with open(SEED_JSON_PATH, "w", encoding="utf-8") as f:
            json.dump(records, f, indent=4)
        return True
    except Exception as e:
        print(f"[DB] WARNING: Failed to write JSON fallback backup: {e}")
        return False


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
    """Normalise datetime, Decimal, and nullable fields from MySQL cursor."""
    r_dict = dict(r)
    if isinstance(r_dict.get("timestamp_recorded"), datetime):
        r_dict["timestamp_recorded"] = r_dict["timestamp_recorded"].strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(r_dict.get("created_at"), datetime):
        r_dict["created_at"] = r_dict["created_at"].strftime("%Y-%m-%d %H:%M:%S")
    if r_dict.get("operator_notes") is None:
        r_dict["operator_notes"] = ""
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


def _attach_storage_meta(record: Dict[str, Any], storage_mode: str, persistent: bool) -> Dict[str, Any]:
    out = dict(record)
    out["storage_mode"] = storage_mode
    out["persistent"] = persistent
    return out


# ── CRUD Functions ─────────────────────────────────────────────────────────────

def db_read_investigations() -> List[Dict[str, Any]]:
    conn = get_db_connection()
    if conn:
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT * FROM deviation_investigations ORDER BY timestamp_recorded DESC, id DESC;")
            rows = [_attach_storage_meta(_format_row(r), "mysql", True) for r in cursor.fetchall()]
            cursor.close()
            conn.close()
            write_seed_json(rows)
            return rows
        except Exception as e:
            print(f"[DB] MySQL read error, using JSON fallback: {e}")
            try:
                if conn.is_connected():
                    conn.close()
            except Exception:
                pass
    return [_attach_storage_meta(enrich_with_classification(r), "json_fallback", False) for r in read_seed_json()]


def db_create_investigation(data: Dict[str, Any]) -> Dict[str, Any]:
    conn = get_db_connection()
    new_record = enrich_with_classification(dict(data))
    if "operator_notes" not in new_record or new_record["operator_notes"] is None:
        new_record["operator_notes"] = ""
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
                investigator_role, supporting_evidence, verification_status, operator_notes
            ) VALUES (
                %(plant_id)s, %(timestamp_recorded)s, %(irradiation)s, %(module_temp)s, %(ambient_temp)s,
                %(actual_kw)s, %(predicted_kw)s, %(deviation)s, %(abs_error_kw)s, %(threshold_kw)s,
                %(deviation_type)s, %(is_anomaly)s, %(weather_association)s, %(zero_inverters)s,
                %(investigator_role)s, %(supporting_evidence)s, %(verification_status)s, %(operator_notes)s
            );
            """
            cursor.execute(query, new_record)
            conn.commit()
            new_record["id"] = cursor.lastrowid
            cursor.close()
            conn.close()

            stored = _attach_storage_meta(new_record, "mysql", True)
            seeds = read_seed_json()
            seeds.insert(0, stored)
            write_seed_json(seeds)
            return stored
        except Exception as e:
            print(f"[DB] MySQL insert error, saving to JSON fallback: {e}")
            try:
                if conn.is_connected():
                    conn.close()
            except Exception:
                pass

    seeds = read_seed_json()
    new_id = max([int(r.get("id", 0)) for r in seeds], default=0) + 1
    new_record["id"] = new_id
    stored = _attach_storage_meta(new_record, "json_fallback", False)
    seeds.insert(0, stored)
    write_seed_json(seeds)
    return stored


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
                "investigator_role", "supporting_evidence", "verification_status", "operator_notes",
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
            updated_row = _attach_storage_meta(_format_row(cursor.fetchone()), "mysql", True)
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
            print(f"[DB] MySQL update error, using JSON fallback: {e}")
            try:
                if conn.is_connected():
                    conn.close()
            except Exception:
                pass

    seeds = read_seed_json()
    for i, r in enumerate(seeds):
        if r.get("id") == item_id:
            for k, v in data.items():
                if k != "id" and v is not None:
                    r[k] = v
            r = enrich_with_classification(r)
            seeds[i] = r
            write_seed_json(seeds)
            return _attach_storage_meta(r, "json_fallback", False)
    return None


def db_delete_investigation(item_id: int) -> Tuple[bool, str]:
    """
    Delete an investigation record.
    Returns (deleted: bool, storage_mode: 'mysql' | 'json_fallback').
    """
    conn = get_db_connection()
    if conn:
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM deviation_investigations WHERE id = %s;", (item_id,))
            conn.commit()
            deleted_in_mysql = cursor.rowcount > 0
            cursor.close()
            conn.close()
            if deleted_in_mysql:
                seeds = [r for r in read_seed_json() if r.get("id") != item_id]
                write_seed_json(seeds)
            return deleted_in_mysql, "mysql"
        except Exception as e:
            print(f"[DB] MySQL delete error, falling back to JSON: {e}")
            try:
                if conn.is_connected():
                    conn.close()
            except Exception:
                pass

    seeds = read_seed_json()
    initial_len = len(seeds)
    seeds = [r for r in seeds if r.get("id") != item_id]
    if len(seeds) < initial_len:
        write_seed_json(seeds)
        return True, "json_fallback"
    return False, "json_fallback"
