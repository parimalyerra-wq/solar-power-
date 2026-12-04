"""
Database service: MySQL connection with explicit JSON fallback reporting.

Security & reliability guarantees:
- Credentials are read strictly from environment variables (and optional .env).
- No hardcoded passwords and no password-guessing loops.
- MySQL (persistent) and JSON fallback (temporary on ephemeral hosts) are
  clearly distinguished in status and diagnostics.
"""

import os
import json
from datetime import datetime
from typing import Optional, List, Dict, Any, Tuple

import mysql.connector
from dotenv import load_dotenv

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
            connection_timeout=3,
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
    return r_dict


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
    return [_attach_storage_meta(r, "json_fallback", False) for r in read_seed_json()]


def db_create_investigation(data: Dict[str, Any]) -> Dict[str, Any]:
    conn = get_db_connection()
    new_record = dict(data)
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
                actual_kw, predicted_kw, abs_error_kw, threshold_kw, deviation_type,
                weather_association, zero_inverters, investigator_role, supporting_evidence,
                verification_status, operator_notes
            ) VALUES (
                %(plant_id)s, %(timestamp_recorded)s, %(irradiation)s, %(module_temp)s, %(ambient_temp)s,
                %(actual_kw)s, %(predicted_kw)s, %(abs_error_kw)s, %(threshold_kw)s, %(deviation_type)s,
                %(weather_association)s, %(zero_inverters)s, %(investigator_role)s, %(supporting_evidence)s,
                %(verification_status)s, %(operator_notes)s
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

            fields, values = [], {}
            for k, v in data.items():
                if k != "id" and v is not None:
                    fields.append(f"{k} = %({k})s")
                    values[k] = v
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
