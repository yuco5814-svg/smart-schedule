import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "tasks.db"

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
IS_POSTGRES = DATABASE_URL.startswith(("postgres://", "postgresql://"))

if IS_POSTGRES:
    import psycopg2
    import psycopg2.extras

DEFAULT_SETTINGS = {
    "ai_provider": "api",
    "api_base_url": "https://api.deepseek.com/v1",
    "api_key": "",
    "api_model": "deepseek-chat",
    "ollama_url": "http://localhost:11434",
    "ollama_model": "qwen2.5:3b",
    "reminder_time": "09:00,12:00,18:00",
    "reminder_enabled": "true",
    "ntfy_server": "https://ntfy.sh",
    "ntfy_topic": "",
    "webhook_url": "",
    "wecom_webhook_url": "",
    "email_resend_key": "",
    "email_smtp_host": "smtp.qq.com",
    "email_smtp_port": "465",
    "email_user": "",
    "email_pass": "",
    "email_to": "",
    "click_cooldown_minutes": "5",
    "last_daily_slots": "",
}


def _adapt_sql(sql: str) -> str:
    return sql.replace("?", "%s") if IS_POSTGRES else sql


@contextmanager
def get_conn():
    if IS_POSTGRES:
        url = DATABASE_URL.replace("postgres://", "postgresql://", 1)
        conn = psycopg2.connect(url)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    else:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def _fetchall(conn, sql: str, params: Tuple = ()) -> List[Dict[str, Any]]:
    q = _adapt_sql(sql)
    if IS_POSTGRES:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(q, params)
            return [dict(r) for r in cur.fetchall()]
    rows = conn.execute(q, params).fetchall()
    return [dict(r) for r in rows]


def _fetchone(conn, sql: str, params: Tuple = ()) -> Optional[Dict[str, Any]]:
    q = _adapt_sql(sql)
    if IS_POSTGRES:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(q, params)
            row = cur.fetchone()
            return dict(row) if row else None
    row = conn.execute(q, params).fetchone()
    return dict(row) if row else None


def _execute(conn, sql: str, params: Tuple = ()) -> int:
    q = _adapt_sql(sql)
    if IS_POSTGRES:
        with conn.cursor() as cur:
            cur.execute(q, params)
            return cur.rowcount
    cur = conn.execute(q, params)
    return cur.rowcount


def init_db() -> None:
    pk = "SERIAL PRIMARY KEY" if IS_POSTGRES else "INTEGER PRIMARY KEY AUTOINCREMENT"
    statements = [
        f"""
        CREATE TABLE IF NOT EXISTS tasks (
            id {pk},
            title TEXT NOT NULL,
            raw_input TEXT DEFAULT '',
            description TEXT DEFAULT '',
            subtasks TEXT DEFAULT '[]',
            category TEXT DEFAULT '日常',
            deadline TEXT NOT NULL,
            base_importance REAL DEFAULT 5.0,
            view_count INTEGER DEFAULT 0,
            last_viewed_at TEXT,
            status TEXT DEFAULT 'pending',
            created_at TEXT NOT NULL,
            completed_at TEXT,
            reminded_6h INTEGER DEFAULT 0,
            reminded_3h INTEGER DEFAULT 0
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS view_logs (
            id {pk},
            task_id INTEGER NOT NULL,
            viewed_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS reminder_logs (
            id {pk},
            sent_at TEXT NOT NULL,
            summary TEXT NOT NULL,
            channel TEXT NOT NULL,
            success INTEGER DEFAULT 1
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS exchange_rates_cache (
            base_currency TEXT PRIMARY KEY,
            rates_json TEXT NOT NULL,
            provider TEXT NOT NULL,
            provider_updated TEXT DEFAULT '',
            updated_at TEXT NOT NULL
        )
        """,
    ]

    with get_conn() as conn:
        for stmt in statements:
            _execute(conn, stmt)
        # Safe column migration for existing databases
        if IS_POSTGRES:
            _execute(conn, "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS reminded_6h INTEGER DEFAULT 0")
            _execute(conn, "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS reminded_3h INTEGER DEFAULT 0")
        else:
            cols = {r["name"] for r in _fetchall(conn, "PRAGMA table_info(tasks)")}
            if "reminded_6h" not in cols:
                _execute(conn, "ALTER TABLE tasks ADD COLUMN reminded_6h INTEGER DEFAULT 0")
            if "reminded_3h" not in cols:
                _execute(conn, "ALTER TABLE tasks ADD COLUMN reminded_3h INTEGER DEFAULT 0")

        for k, v in DEFAULT_SETTINGS.items():
            _execute(
                conn,
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO NOTHING",
                (k, v),
            )


def _normalize_task(d: Dict[str, Any]) -> Dict[str, Any]:
    try:
        d["subtasks"] = json.loads(d.get("subtasks") or "[]")
    except Exception:
        d["subtasks"] = []
    return d


def list_tasks(status: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        if status in ("pending", "completed"):
            rows = _fetchall(
                conn, "SELECT * FROM tasks WHERE status = ? ORDER BY id DESC", (status,)
            )
        else:
            rows = _fetchall(conn, "SELECT * FROM tasks ORDER BY id DESC")
    return [_normalize_task(r) for r in rows]


def get_task(task_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = _fetchone(conn, "SELECT * FROM tasks WHERE id = ?", (task_id,))
    return _normalize_task(row) if row else None


def create_task(
    title: str,
    deadline: str,
    raw_input: str = "",
    description: str = "",
    subtasks: Optional[List[Dict[str, Any]]] = None,
    category: str = "日常",
    base_importance: float = 5.0,
) -> Dict[str, Any]:
    now = datetime.now().isoformat(timespec="seconds")
    subtasks_json = json.dumps(subtasks or [], ensure_ascii=False)
    with get_conn() as conn:
        row = _fetchone(
            conn,
            """
            INSERT INTO tasks (
                title, raw_input, description, subtasks, category,
                deadline, base_importance, view_count, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'pending', ?)
            RETURNING id
            """,
            (
                title.strip(),
                raw_input.strip(),
                description.strip(),
                subtasks_json,
                category.strip() or "日常",
                deadline.strip(),
                max(1.0, min(10.0, float(base_importance))),
                now,
            ),
        )
        task_id = row["id"]
    return get_task(task_id)


def update_task(task_id: int, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    allowed = {
        "title",
        "description",
        "subtasks",
        "category",
        "deadline",
        "base_importance",
        "status",
    }
    updates = {}
    for k, v in fields.items():
        if k not in allowed or v is None:
            continue
        if k == "subtasks":
            updates[k] = json.dumps(v, ensure_ascii=False)
        elif k == "base_importance":
            updates[k] = max(1.0, min(10.0, float(v)))
        else:
            updates[k] = v

    if "status" in updates:
        if updates["status"] == "completed":
            updates["completed_at"] = datetime.now().isoformat(timespec="seconds")
        elif updates["status"] == "pending":
            updates["completed_at"] = None

    # If user edits deadline, reset 6h/3h reminder flags so the new deadline alerts fresh
    if "deadline" in updates:
        updates["reminded_6h"] = 0
        updates["reminded_3h"] = 0

    if not updates:
        return get_task(task_id)

    set_clause = ", ".join(f"{k} = ?" for k in updates)
    values = tuple(updates.values()) + (task_id,)
    with get_conn() as conn:
        _execute(conn, f"UPDATE tasks SET {set_clause} WHERE id = ?", values)
    return get_task(task_id)


def delete_task(task_id: int) -> bool:
    with get_conn() as conn:
        count = _execute(conn, "DELETE FROM tasks WHERE id = ?", (task_id,))
        _execute(conn, "DELETE FROM view_logs WHERE task_id = ?", (task_id,))
        return count > 0


def record_task_view(task_id: int, cooldown_minutes: float = 5.0) -> Dict[str, Any]:
    task = get_task(task_id)
    if not task:
        return {"found": False}

    now = datetime.now()
    boosted = True
    cooldown_remaining = 0

    if task.get("last_viewed_at") and cooldown_minutes > 0:
        try:
            last_dt = datetime.fromisoformat(task["last_viewed_at"])
            elapsed_sec = (now - last_dt).total_seconds()
            cooldown_sec = cooldown_minutes * 60.0
            if elapsed_sec < cooldown_sec:
                boosted = False
                cooldown_remaining = int(cooldown_sec - elapsed_sec)
        except ValueError:
            pass

    if boosted:
        now_iso = now.isoformat(timespec="seconds")
        with get_conn() as conn:
            _execute(
                conn,
                "UPDATE tasks SET view_count = view_count + 1, last_viewed_at = ? WHERE id = ?",
                (now_iso, task_id),
            )
            _execute(
                conn,
                "INSERT INTO view_logs (task_id, viewed_at) VALUES (?, ?)",
                (task_id, now_iso),
            )

    return {
        "found": True,
        "boosted": boosted,
        "cooldown_remaining_sec": cooldown_remaining,
        "task": get_task(task_id),
    }


def get_settings() -> Dict[str, str]:
    with get_conn() as conn:
        rows = _fetchall(conn, "SELECT key, value FROM settings")
    result = dict(DEFAULT_SETTINGS)
    for r in rows:
        result[r["key"]] = r["value"]
    return result


def update_settings(new_settings: Dict[str, Any]) -> Dict[str, str]:
    with get_conn() as conn:
        for k, v in new_settings.items():
            if k in DEFAULT_SETTINGS and v is not None:
                _execute(
                    conn,
                    """
                    INSERT INTO settings (key, value) VALUES (?, ?)
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                    """,
                    (k, str(v).strip()),
                )
    return get_settings()


def add_reminder_log(summary: str, channel: str, success: bool = True) -> None:
    now_iso = datetime.now().isoformat(timespec="seconds")
    with get_conn() as conn:
        _execute(
            conn,
            "INSERT INTO reminder_logs (sent_at, summary, channel, success) VALUES (?, ?, ?, ?)",
            (now_iso, summary, channel, 1 if success else 0),
        )


def get_recent_reminder_logs(limit: int = 10) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        return _fetchall(
            conn, "SELECT * FROM reminder_logs ORDER BY id DESC LIMIT ?", (limit,)
        )


def mark_task_reminded(task_id: int, reminded_6h: Optional[int] = None, reminded_3h: Optional[int] = None) -> None:
    updates = {}
    if reminded_6h is not None:
        updates["reminded_6h"] = int(reminded_6h)
    if reminded_3h is not None:
        updates["reminded_3h"] = int(reminded_3h)
    if not updates:
        return
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    values = tuple(updates.values()) + (task_id,)
    with get_conn() as conn:
        _execute(conn, f"UPDATE tasks SET {set_clause} WHERE id = ?", values)


def get_exchange_cache(base_currency: str = "USD") -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = _fetchone(
            conn,
            "SELECT * FROM exchange_rates_cache WHERE base_currency = ?",
            (base_currency.upper(),),
        )
    if not row:
        return None
    try:
        rates = json.loads(row["rates_json"])
    except Exception:
        return None
    return {
        "base_currency": row["base_currency"],
        "rates": rates,
        "provider": row["provider"],
        "provider_updated": row.get("provider_updated", ""),
        "updated_at": row["updated_at"],
    }


def save_exchange_cache(
    base_currency: str,
    rates: Dict[str, float],
    provider: str,
    provider_updated: str = "",
) -> Dict[str, Any]:
    now_iso = datetime.now().isoformat(timespec="seconds")
    rates_json = json.dumps(rates, ensure_ascii=False)
    with get_conn() as conn:
        _execute(
            conn,
            """
            INSERT INTO exchange_rates_cache (base_currency, rates_json, provider, provider_updated, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (base_currency) DO UPDATE SET
                rates_json = EXCLUDED.rates_json,
                provider = EXCLUDED.provider,
                provider_updated = EXCLUDED.provider_updated,
                updated_at = EXCLUDED.updated_at
            """,
            (base_currency.upper(), rates_json, provider, provider_updated, now_iso),
        )
    return get_exchange_cache(base_currency)
