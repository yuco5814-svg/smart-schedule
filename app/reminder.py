import asyncio
import re
import smtplib
import threading
from datetime import datetime
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import Any, Dict, List, Optional, Set

import httpx

from . import database as db
from .scoring import enrich_task

_stop_event = threading.Event()
_worker_thread: Optional[threading.Thread] = None
_triggered_slots: Set[str] = set()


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


async def send_daily_reminder(is_test: bool = False) -> Dict[str, Any]:
    settings = db.get_settings()
    digest = build_daily_digest(top_n=3)
    prefix = "【测试提醒】" if is_test else _time_slot_prefix(datetime.now())
    full_title = f"{prefix}{digest['title']}"
    full_body = digest["body"]

    results: List[Dict[str, Any]] = []

    # 1. Push via ntfy (Android instant notification)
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
                        "Priority": "high" if digest["overdue_count"] > 0 else "default",
                        "Tags": "alarm_clock",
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

    # 3. Push via WeCom (企业微信群机器人) - independent channel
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
                if ok:
                    try:
                        body_json = resp.json()
                        if body_json.get("errcode", 0) != 0:
                            ok = False
                            detail = body_json.get("errmsg", "errcode!=0")
                        else:
                            detail = ""
                    except Exception:
                        detail = ""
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

    return {
        "title": full_title,
        "body": full_body,
        "channels": results,
        "digest": digest,
    }


def _reminder_loop() -> None:
    global _triggered_slots
    while not _stop_event.wait(20.0):
        try:
            settings = db.get_settings()
            if settings.get("reminder_enabled", "true").lower() != "true":
                continue
            target_times = parse_reminder_times(settings.get("reminder_time", "09:00,12:00,18:00"))
            now = datetime.now()
            today_str = now.strftime("%Y-%m-%d")
            now_hm = now.strftime("%H:%M")

            # Prune previous days' records
            _triggered_slots = {s for s in _triggered_slots if s.startswith(today_str)}

            slot_key = f"{today_str} {now_hm}"
            if now_hm in target_times and slot_key not in _triggered_slots:
                _triggered_slots.add(slot_key)
                asyncio.run(send_daily_reminder(is_test=False))
        except Exception:
            pass


def reschedule_reminder() -> None:
    # Keep existing today's slots so editing unrelated settings doesn't re-fire past slots;
    # newly added future slots will automatically fire when reached.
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
