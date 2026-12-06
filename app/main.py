import hashlib
import os
import secrets
import socket
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import database as db
from .ai_helper import (
    check_ollama_status,
    complete_intent,
    quick_estimate_importance,
)
from .exchange import get_exchange_rates
from .reminder import (
    build_daily_digest,
    reschedule_reminder,
    run_scheduled_tick,
    send_daily_reminder,
    start_scheduler,
    stop_scheduler,
)
from .scoring import enrich_task

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    start_scheduler()
    yield
    stop_scheduler()


app = FastAPI(title="智序 SmartSchedule V1.1", lifespan=lifespan)

APP_PASSWORD = os.getenv("APP_PASSWORD", "").strip()
CRON_SECRET = os.getenv("CRON_SECRET", "").strip()
AUTH_COOKIE_NAME = "smart_schedule_auth"


def _auth_token(password: str) -> str:
    return hashlib.sha256(f"smart-schedule::{password}".encode("utf-8")).hexdigest()


@app.middleware("http")
async def optional_password_middleware(request: Request, call_next):
    if not APP_PASSWORD:
        return await call_next(request)

    path = request.url.path
    public_paths = {"/", "/manifest.json", "/sw.js", "/api/health", "/api/auth/status", "/api/auth/login", "/api/cron/remind", "/api/cron/tick"}
    if path in public_paths or path.startswith("/static/"):
        return await call_next(request)

    cookie_val = request.cookies.get(AUTH_COOKIE_NAME, "")
    header_val = request.headers.get("X-App-Password", "")
    expected = _auth_token(APP_PASSWORD)
    if secrets.compare_digest(cookie_val, expected) or (
        header_val and secrets.compare_digest(header_val, APP_PASSWORD)
    ):
        return await call_next(request)

    return JSONResponse(status_code=401, content={"detail": "需要输入访问口令"})


class LoginRequest(BaseModel):
    password: str


@app.get("/api/health")
def api_health() -> Dict[str, Any]:
    return {"status": "ok", "db": "postgres" if db.IS_POSTGRES else "sqlite"}


@app.get("/api/auth/status")
def api_auth_status(request: Request) -> Dict[str, Any]:
    if not APP_PASSWORD:
        return {"required": False, "authenticated": True}
    cookie_val = request.cookies.get(AUTH_COOKIE_NAME, "")
    ok = secrets.compare_digest(cookie_val, _auth_token(APP_PASSWORD))
    return {"required": True, "authenticated": ok}


@app.post("/api/auth/login")
def api_auth_login(payload: LoginRequest):
    if not APP_PASSWORD:
        return {"authenticated": True}
    if not secrets.compare_digest(payload.password.strip(), APP_PASSWORD):
        raise HTTPException(status_code=401, detail="访问口令错误")
    resp = JSONResponse({"authenticated": True})
    resp.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=_auth_token(APP_PASSWORD),
        max_age=60 * 60 * 24 * 30,
        httponly=True,
        samesite="lax",
    )
    return resp


@app.post("/api/cron/remind")
async def api_cron_remind(request: Request, secret: str = "") -> Dict[str, Any]:
    token = secret or request.headers.get("X-Cron-Secret", "")
    if CRON_SECRET and not secrets.compare_digest(token, CRON_SECRET):
        raise HTTPException(status_code=403, detail="Invalid cron secret")
    return await send_daily_reminder(is_test=False)


@app.post("/api/cron/tick")
async def api_cron_tick(request: Request, secret: str = "") -> Dict[str, Any]:
    token = secret or request.headers.get("X-Cron-Secret", "")
    if CRON_SECRET and not secrets.compare_digest(token, CRON_SECRET):
        raise HTTPException(status_code=403, detail="Invalid cron secret")
    return await run_scheduled_tick()


@app.get("/api/exchange/rates")
async def api_exchange_rates(refresh: bool = False) -> Dict[str, Any]:
    try:
        return await get_exchange_rates(force_refresh=refresh)
    except Exception as e:
        raise HTTPException(status_code=503, detail=str(e))


class SubtaskItem(BaseModel):
    text: str
    done: bool = False


class TaskCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    deadline: str = Field(..., min_length=10)
    raw_input: str = ""
    description: str = ""
    subtasks: List[SubtaskItem] = []
    category: Optional[str] = None
    base_importance: Optional[float] = None


class TaskUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    subtasks: Optional[List[SubtaskItem]] = None
    category: Optional[str] = None
    deadline: Optional[str] = None
    base_importance: Optional[float] = None
    status: Optional[str] = None


class AICompleteRequest(BaseModel):
    raw_input: str = Field(..., min_length=1)
    deadline: str = ""


class SettingsUpdate(BaseModel):
    ai_provider: Optional[str] = None
    api_base_url: Optional[str] = None
    api_key: Optional[str] = None
    api_model: Optional[str] = None
    ollama_url: Optional[str] = None
    ollama_model: Optional[str] = None
    reminder_time: Optional[str] = None
    reminder_enabled: Optional[str] = None
    ntfy_server: Optional[str] = None
    ntfy_topic: Optional[str] = None
    webhook_url: Optional[str] = None
    wecom_webhook_url: Optional[str] = None
    email_resend_key: Optional[str] = None
    email_smtp_host: Optional[str] = None
    email_smtp_port: Optional[str] = None
    email_user: Optional[str] = None
    email_pass: Optional[str] = None
    email_to: Optional[str] = None
    click_cooldown_minutes: Optional[str] = None


def get_lan_ips() -> List[str]:
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                ips.add(ip)
    except Exception:
        pass
    return sorted(ips)


@app.get("/api/tasks")
def api_list_tasks(status: Optional[str] = None) -> Dict[str, Any]:
    now = datetime.now()
    tasks = db.list_tasks(status=status)
    enriched = [enrich_task(t, now=now) for t in tasks]

    pending = [t for t in enriched if t["status"] == "pending"]
    completed = [t for t in enriched if t["status"] == "completed"]

    pending.sort(key=lambda x: x["score"]["total_score"], reverse=True)
    completed.sort(key=lambda x: x.get("completed_at") or "", reverse=True)

    return {
        "pending": pending,
        "completed": completed,
        "summary": {
            "pending_count": len(pending),
            "completed_count": len(completed),
            "critical_count": sum(1 for t in pending if t["score"]["level"] == "critical"),
            "overdue_count": sum(1 for t in pending if t["score"]["is_overdue"]),
        },
    }


@app.post("/api/tasks")
def api_create_task(payload: TaskCreate) -> Dict[str, Any]:
    est_imp, est_cat = quick_estimate_importance(payload.raw_input or payload.title)
    base_imp = payload.base_importance if payload.base_importance is not None else est_imp
    category = payload.category or est_cat

    task = db.create_task(
        title=payload.title,
        deadline=payload.deadline,
        raw_input=payload.raw_input or payload.title,
        description=payload.description,
        subtasks=[s.model_dump() for s in payload.subtasks],
        category=category,
        base_importance=base_imp,
    )
    return enrich_task(task)


@app.get("/api/tasks/{task_id}")
def api_get_task(task_id: int) -> Dict[str, Any]:
    task = db.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return enrich_task(task)


@app.post("/api/tasks/{task_id}/view")
def api_view_task(task_id: int) -> Dict[str, Any]:
    before = db.get_task(task_id)
    if not before:
        raise HTTPException(status_code=404, detail="任务不存在")

    before_score = enrich_task(before)["score"]["total_score"]
    settings = db.get_settings()
    try:
        cooldown = float(settings.get("click_cooldown_minutes", "5"))
    except ValueError:
        cooldown = 5.0

    result = db.record_task_view(task_id, cooldown_minutes=cooldown)
    after_enriched = enrich_task(result["task"])
    after_score = after_enriched["score"]["total_score"]

    return {
        "boosted": result["boosted"],
        "cooldown_remaining_sec": result["cooldown_remaining_sec"],
        "score_delta": round(after_score - before_score, 1),
        "task": after_enriched,
    }


@app.patch("/api/tasks/{task_id}")
def api_update_task(task_id: int, payload: TaskUpdate) -> Dict[str, Any]:
    data = payload.model_dump(exclude_none=True)
    if "subtasks" in data:
        data["subtasks"] = [
            s.model_dump() if hasattr(s, "model_dump") else s for s in payload.subtasks or []
        ]
    updated = db.update_task(task_id, data)
    if not updated:
        raise HTTPException(status_code=404, detail="任务不存在")
    return enrich_task(updated)


@app.delete("/api/tasks/{task_id}")
def api_delete_task(task_id: int) -> Dict[str, Any]:
    ok = db.delete_task(task_id)
    if not ok:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"deleted": True, "id": task_id}


@app.post("/api/ai/complete")
async def api_ai_complete(payload: AICompleteRequest) -> Dict[str, Any]:
    settings = db.get_settings()
    return await complete_intent(
        raw_input=payload.raw_input,
        deadline=payload.deadline,
        settings=settings,
    )


@app.get("/api/ai/status")
async def api_ai_status() -> Dict[str, Any]:
    settings = db.get_settings()
    provider = settings.get("ai_provider", "api").strip().lower()
    if provider == "api":
        has_key = bool(settings.get("api_key", "").strip())
        return {
            "provider": "api",
            "online": has_key,
            "configured_model": settings.get("api_model", "deepseek-chat"),
            "models": [],
            "has_configured_model": has_key,
        }
    res = await check_ollama_status(
        ollama_url=settings.get("ollama_url", "http://localhost:11434"),
        model=settings.get("ollama_model", "qwen2.5:3b"),
    )
    res["provider"] = "ollama"
    return res


@app.get("/api/settings")
def api_get_settings() -> Dict[str, Any]:
    return {
        "settings": db.get_settings(),
        "lan_ips": get_lan_ips(),
    }


@app.put("/api/settings")
def api_update_settings(payload: SettingsUpdate) -> Dict[str, Any]:
    updated = db.update_settings(payload.model_dump(exclude_none=True))
    reschedule_reminder()
    return {"settings": updated}


@app.get("/api/reminder/digest")
def api_reminder_digest() -> Dict[str, Any]:
    return build_daily_digest(top_n=3)


@app.post("/api/reminder/test")
async def api_reminder_test() -> Dict[str, Any]:
    return await send_daily_reminder(is_test=True)


@app.get("/api/reminder/logs")
def api_reminder_logs() -> Dict[str, Any]:
    return {"logs": db.get_recent_reminder_logs(limit=10)}


# Static PWA files
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/manifest.json")
def serve_manifest():
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/sw.js")
def serve_sw():
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")


@app.get("/")
def serve_index():
    return FileResponse(STATIC_DIR / "index.html")
