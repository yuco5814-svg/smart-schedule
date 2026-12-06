import asyncio
import re
import smtplib
import threading
from datetime import datetime
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import Any, Dict, List, Optional

import httpx

from . import database as db
from .exchange import get_exchange_rates
from .scoring import enrich_task, format_remaining_time, parse_deadline

_stop_event = threading.Event()
_worker_thread: Optional[threading.Thread] = None


def parse_reminder_times(raw: str) -> List[str]:
    """Parse comma/space separated HH:MM strings into a sorted unique list."""
    tokens = re.split(r"[,，;\s]+", (raw or "").strip())
    valid: List[str] = []
    for t in tokens:
        m = re.match(r"^(\d{1,2}):(\d{2})$", t.strip())
        if m:
            h, mi = int(m.group(1)), int(m.group(2))
            if 0 <= h <= 23 and 0 <= mi <= 59:
                fmt = f"{h:02d}:{mi:02d}"
                if fmt not in valid:
                    valid.append(fmt)
    return sorted(valid) or ["09:00", "12:00", "18:00"]


def _time_slot_prefix(now: datetime) -> str:
    h = now.hour
    if h < 11:
        return "【早间提醒】"
    if h < 15:
        return "【午间提醒】"
    return "【晚间提醒】"


def build_daily_digest(top_n: int = 3) -> Dict[str, Any]:
    pending = db.list_tasks(status="pending")
    now = datetime.now()
    enriched = [enrich_task(t, now=now) for t in pending]
    enriched.sort(key=lambda x: x["score"]["total_score"], reverse=True)

    overdue_count = sum(1 for t in enriched if t["score"]["is_overdue"])
    top_tasks = enriched[:top_n]

    if not top_tasks:
        title = "今日行程清空"
        body = "目前没有待办任务，享受轻松的一天吧！"
    else:
        header = f"今日重点 Top {len(top_tasks)}"
        if overdue_count > 0:
            header += f"（含 {overdue_count} 项已逾期）"
        title = header
        lines: List[str] = []
        for idx, t in enumerate(top_tasks, 1):
            sc = t["score"]
            lines.append(
                f"{idx}. [{sc['level_label']}·{sc['total_score']}分] {t['title']}（{sc['time_remaining_text']}）"
            )
        body = "\n".join(lines)

    return {
        "title": title,
        "body": body,
        "pending_count": len(enriched),
        "overdue_count": overdue_count,
        "top_tasks": top_tasks,
    }


def _send_email_sync(
    host: str,
    port: int,
    user: str,
    password: str,
    to_addr: str,
    subject: str,
    body: str,
) -> None:
    msg = MIMEText(body, "plain", "utf-8")
    msg["From"] = formataddr((str(Header("智序智能提醒", "utf-8")), user))
    msg["To"] = to_addr
    msg["Subject"] = Header(subject, "utf-8")

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=12) as server:
            server.login(user, password)
            server.sendmail(user, [to_addr], msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=12) as server:
            server.ehlo()
            server.starttls()
            server.login(user, password)
            server.sendmail(user, [to_addr], msg.as_string())


async def _dispatch_to_channels(
    full_title: str,
    full_body: str,
    urgent: bool = False,
) -> List[Dict[str, Any]]:
    settings = db.get_settings()
    results: List[Dict[str, Any]] = []

    # 1. Push via ntfy
    ntfy_topic = settings.get("ntfy_topic", "").strip()
    ntfy_server = settings.get("ntfy_server", "https://ntfy.sh").strip().rstrip("/")
    if ntfy_topic:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    f"{ntfy_server}/{ntfy_topic}",
                    content=f"{full_title}\n{full_body}".encode("utf-8"),
                    headers={
                        "Title": "Smart Schedule Reminder",
                        "Priority": "high" if urgent else "default",
                        "Tags": "rotating_light" if urgent else "alarm_clock",
                    },
                )
                ok = 200 <= resp.status_code < 300
                results.append(
                    {"channel": "ntfy", "success": ok}
                    if ok
                    else {"channel": "ntfy", "success": False, "detail": f"HTTP {resp.status_code}"}
                )
                db.add_reminder_log(f"{full_title}\n{full_body}", "ntfy", ok)
        except Exception as e:
            results.append({"channel": "ntfy", "success": False, "detail": str(e)})
            db.add_reminder_log(f"{full_title}\n{full_body}", "ntfy", False)

    # 2. Push via WeChat ServerChan / generic Webhook (Feishu / DingTalk)
    webhook_url = settings.get("webhook_url", "").strip()
    if webhook_url:
        if not webhook_url.startswith(("http://", "https://")) and webhook_url.upper().startswith("SCT"):
            webhook_url = f"https://sctapi.ftqq.com/{webhook_url}.send"
        try:
            if "sctapi.ftqq.com" in webhook_url or "ftqq.com" in webhook_url:
                payload = {
                    "title": full_title,
                    "desp": full_body.replace("\n", "\n\n"),
                }
            else:
                payload = {
                    "msg_type": "text",
                    "msgtype": "text",
                    "title": full_title,
                    "desp": full_body,
                    "content": {"text": f"{full_title}\n{full_body}"},
                    "text": {"content": f"{full_title}\n{full_body}"},
                }
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(webhook_url, json=payload)
                ok = 200 <= resp.status_code < 300
                results.append(
                    {"channel": "微信/Webhook", "success": ok}
                    if ok
                    else {"channel": "微信/Webhook", "success": False, "detail": f"HTTP {resp.status_code}"}
                )
                db.add_reminder_log(f"{full_title}\n{full_body}", "webhook", ok)
        except Exception as e:
            results.append({"channel": "微信/Webhook", "success": False, "detail": str(e)})
            db.add_reminder_log(f"{full_title}\n{full_body}", "webhook", False)

    # 3. Push via WeCom (企业微信群机器人)
    wecom_url = settings.get("wecom_webhook_url", "").strip()
    if wecom_url:
        try:
            md_content = f"### {full_title}\n{full_body}"
            payload = {
                "msgtype": "markdown",
                "markdown": {"content": md_content},
            }
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(wecom_url, json=payload)
                ok = 200 <= resp.status_code < 300
                detail = ""
                if ok:
                    try:
                        body_json = resp.json()
                        if body_json.get("errcode", 0) != 0:
                            ok = False
                            detail = body_json.get("errmsg", "errcode!=0")
                    except Exception:
                        pass
                else:
                    detail = f"HTTP {resp.status_code}"
                results.append(
                    {"channel": "企业微信", "success": ok}
                    if ok
                    else {"channel": "企业微信", "success": False, "detail": detail}
                )
                db.add_reminder_log(f"{full_title}\n{full_body}", "wecom", ok)
        except Exception as e:
            results.append({"channel": "企业微信", "success": False, "detail": str(e)})
            db.add_reminder_log(f"{full_title}\n{full_body}", "wecom", False)

    # 4. Push via Email (Resend HTTPS API preferred on cloud, fallback to SMTP locally)
    resend_key = settings.get("email_resend_key", "").strip()
    email_user = settings.get("email_user", "").strip()
    email_pass = settings.get("email_pass", "").strip()
    email_to = (settings.get("email_to", "").strip() or email_user)
    email_host = settings.get("email_smtp_host", "smtp.qq.com").strip()
    try:
        email_port = int(settings.get("email_smtp_port", "465").strip() or "465")
    except ValueError:
        email_port = 465

    if resend_key and email_to:
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(
                    "https://api.resend.com/emails",
                    headers={
                        "Authorization": f"Bearer {resend_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "from": "SmartSchedule <onboarding@resend.dev>",
                        "to": [email_to],
                        "subject": full_title,
                        "text": f"{full_title}\n\n{full_body}\n\n—— 智序 SmartSchedule 自动提醒",
                    },
                )
                ok = 200 <= resp.status_code < 300
                detail = ""
                if not ok:
                    try:
                        detail = resp.json().get("message", f"HTTP {resp.status_code}")
                    except Exception:
                        detail = f"HTTP {resp.status_code}"
                results.append(
                    {"channel": "邮箱(Resend)", "success": ok}
                    if ok
                    else {"channel": "邮箱(Resend)", "success": False, "detail": detail}
                )
                db.add_reminder_log(f"{full_title}\n{full_body}", "email", ok)
        except Exception as e:
            results.append({"channel": "邮箱(Resend)", "success": False, "detail": str(e)})
            db.add_reminder_log(f"{full_title}\n{full_body}", "email", False)
    elif email_user and email_pass and email_host and email_to:
        try:
            await asyncio.to_thread(
                _send_email_sync,
                email_host,
                email_port,
                email_user,
                email_pass,
                email_to,
                full_title,
                f"{full_title}\n\n{full_body}\n\n—— 智序 SmartSchedule 自动提醒",
            )
            results.append({"channel": "邮箱", "success": True})
            db.add_reminder_log(f"{full_title}\n{full_body}", "email", True)
        except Exception as e:
            results.append({"channel": "邮箱", "success": False, "detail": str(e)})
            db.add_reminder_log(f"{full_title}\n{full_body}", "email", False)

    if not results:
        db.add_reminder_log(f"{full_title}\n{full_body}", "local", True)
        results.append({"channel": "local", "success": True, "detail": "已记录到本地提醒日志"})

    return results


async def send_daily_reminder(is_test: bool = False) -> Dict[str, Any]:
    digest = build_daily_digest(top_n=3)
    prefix = "【测试提醒】" if is_test else _time_slot_prefix(datetime.now())
    full_title = f"{prefix}{digest['title']}"
    full_body = digest["body"]

    results = await _dispatch_to_channels(
        full_title, full_body, urgent=(digest["overdue_count"] > 0)
    )
    return {
        "title": full_title,
        "body": full_body,
        "channels": results,
        "digest": digest,
    }


async def check_and_send_deadline_alerts(now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """
    Send urgent alerts when a pending task enters <= 6 hours or <= 3 hours before deadline.
    Each threshold fires at most once per task (tracked via reminded_6h / reminded_3h in DB).
    """
    now = now or datetime.now()
    pending = db.list_tasks(status="pending")
    triggered: List[Dict[str, Any]] = []

    for task in pending:
        try:
            deadline_dt = parse_deadline(task["deadline"])
        except Exception:
            continue

        hours_left = (deadline_dt - now).total_seconds() / 3600.0
        if hours_left <= 0 or hours_left > 6.0:
            continue

        r6 = int(task.get("reminded_6h") or 0)
        r3 = int(task.get("reminded_3h") or 0)
        rem_text = format_remaining_time(hours_left)
        ddl_text = task["deadline"].replace("T", " ")[:16]

        subs = task.get("subtasks") or []
        undone_subs = [s["text"] for s in subs if not s.get("done")]
        sub_block = ""
        if undone_subs:
            sub_block = "\n待完成步骤：\n" + "\n".join(f"- {s}" for s in undone_subs[:4])

        if hours_left <= 3.0 and r3 == 0:
            title = f"🚨【最后 3 小时冲刺提醒】{task['title']}"
            body = f"距离截止{rem_text}（截止：{ddl_text}），请立即收尾！{sub_block}"
            channels = await _dispatch_to_channels(title, body, urgent=True)
            db.mark_task_reminded(task["id"], reminded_6h=1, reminded_3h=1)
            triggered.append({"task_id": task["id"], "stage": "3h", "title": task["title"], "channels": channels})
        elif 3.0 < hours_left <= 6.0 and r6 == 0:
            title = f"⏰【最后 6 小时临期提醒】{task['title']}"
            body = f"距离截止{rem_text}（截止：{ddl_text}），请抓紧安排推进。{sub_block}"
            channels = await _dispatch_to_channels(title, body, urgent=True)
            db.mark_task_reminded(task["id"], reminded_6h=1)
            triggered.append({"task_id": task["id"], "stage": "6h", "title": task["title"], "channels": channels})

    return triggered


async def run_scheduled_tick(now: Optional[datetime] = None) -> Dict[str, Any]:
    """
    Unified periodic tick (called every ~30 minutes by GitHub Actions or local background loop):
    1. Check 6h / 3h deadline urgent alerts.
    2. Check daily scheduled reminder slots (e.g. 09:00, 12:00, 18:00) with DB deduplication.
    3. Refresh exchange rate cache if older than 12 hours.
    """
    now = now or datetime.now()
    settings = db.get_settings()
    enabled = settings.get("reminder_enabled", "true").lower() == "true"

    deadline_alerts: List[Dict[str, Any]] = []
    daily_sent: Optional[Dict[str, Any]] = None

    if enabled:
        deadline_alerts = await check_and_send_deadline_alerts(now=now)

        # Check daily scheduled slots (within 35-minute window after slot time)
        today_str = now.strftime("%Y-%m-%d")
        now_mins = now.hour * 60 + now.minute
        target_times = parse_reminder_times(settings.get("reminder_time", "09:00,12:00,18:00"))

        raw_sent = settings.get("last_daily_slots", "")
        sent_slots = {s.strip() for s in raw_sent.split(",") if s.strip().startswith(today_str)}

        for hm in target_times:
            sh, sm = map(int, hm.split(":"))
            slot_mins = sh * 60 + sm
            slot_key = f"{today_str} {hm}"
            if 0 <= (now_mins - slot_mins) < 35 and slot_key not in sent_slots:
                daily_sent = await send_daily_reminder(is_test=False)
                sent_slots.add(slot_key)
                db.update_settings({"last_daily_slots": ",".join(sorted(sent_slots))})
                break

    # Keep daily exchange rates fresh in background
    exchange_status = "cached"
    try:
        ex = await get_exchange_rates(force_refresh=False)
        exchange_status = "refreshed" if not ex.get("from_cache") else "cached"
    except Exception:
        exchange_status = "error"

    return {
        "checked_at": now.isoformat(timespec="seconds"),
        "reminder_enabled": enabled,
        "deadline_alerts": deadline_alerts,
        "daily_sent": bool(daily_sent),
        "exchange_status": exchange_status,
    }


def _reminder_loop() -> None:
    while not _stop_event.wait(60.0):
        try:
            asyncio.run(run_scheduled_tick())
        except Exception:
            pass


def reschedule_reminder() -> None:
    pass


def start_scheduler() -> None:
    global _worker_thread
    if _worker_thread and _worker_thread.is_alive():
        return
    _stop_event.clear()
    _worker_thread = threading.Thread(target=_reminder_loop, daemon=True, name="daily-reminder")
    _worker_thread.start()


def stop_scheduler() -> None:
    _stop_event.set()
