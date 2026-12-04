import math
from datetime import datetime
from typing import Any, Dict, Optional


def parse_deadline(deadline_str: str) -> datetime:
    """Parse ISO-like deadline string (YYYY-MM-DDTHH:MM or YYYY-MM-DD HH:MM)."""
    cleaned = deadline_str.strip().replace(" ", "T")
    if len(cleaned) == 10:
        cleaned += "T23:59"
    return datetime.fromisoformat(cleaned)


def format_remaining_time(hours_left: float) -> str:
    if hours_left < 0:
        overdue_h = abs(hours_left)
        if overdue_h < 1:
            return f"已逾期 {max(1, int(overdue_h * 60))} 分钟"
        if overdue_h < 24:
            return f"已逾期 {int(overdue_h)} 小时"
        days = int(overdue_h // 24)
        rem_h = int(overdue_h % 24)
        return f"已逾期 {days} 天 {rem_h} 小时" if rem_h else f"已逾期 {days} 天"

    if hours_left < 1:
        return f"仅剩 {max(1, int(hours_left * 60))} 分钟"
    if hours_left < 24:
        return f"还剩 {int(hours_left)} 小时"
    days = int(hours_left // 24)
    rem_h = int(hours_left % 24)
    if days < 7 and rem_h > 0:
        return f"还剩 {days} 天 {rem_h} 小时"
    return f"还剩 {days} 天"


def compute_task_score(task: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    """
    Dynamic Importance Engine:
    Total Score = Base Score + Deadline Urgency Score + Implicit Attention Score (Frecency)
    """
    now = now or datetime.now()
    base_importance = float(task.get("base_importance", 5.0))
    view_count = int(task.get("view_count", 0))
    last_viewed_at = task.get("last_viewed_at")

    try:
        deadline_dt = parse_deadline(task["deadline"])
        hours_left = (deadline_dt - now).total_seconds() / 3600.0
    except Exception:
        hours_left = 72.0

    # 1. Base importance score (3.0 ~ 30.0)
    base_score = base_importance * 3.0

    # 2. Deadline nonlinear urgency curve
    is_overdue = hours_left <= 0
    if hours_left <= 0:
        urgency_score = 50.0 + min(20.0, abs(hours_left) * 0.5)
    elif hours_left <= 24:
        urgency_score = 35.0 + 15.0 * (1.0 - hours_left / 24.0)
    elif hours_left <= 72:
        urgency_score = 20.0 + 15.0 * (1.0 - (hours_left - 24.0) / 48.0)
    elif hours_left <= 168:
        urgency_score = 8.0 + 12.0 * (1.0 - (hours_left - 72.0) / 96.0)
    else:
        urgency_score = max(1.0, 8.0 * math.exp(-(hours_left - 168.0) / 336.0))

    # 3. Implicit attention score (clicking to view increases importance, with recency decay)
    if view_count > 0:
        raw_attention = 20.0 * (1.0 - math.exp(-0.28 * view_count))
        decay = 1.0
        if last_viewed_at:
            try:
                last_dt = datetime.fromisoformat(last_viewed_at)
                days_since_view = max(0.0, (now - last_dt).total_seconds() / 86400.0)
                if days_since_view > 3.0:
                    decay = max(0.35, math.exp(-0.12 * (days_since_view - 3.0)))
            except ValueError:
                pass
        attention_score = raw_attention * decay
    else:
        attention_score = 0.0

    total_score = round(base_score + urgency_score + attention_score, 1)

    if is_overdue or total_score >= 65.0:
        level, level_label = "critical", "极高"
    elif total_score >= 45.0:
        level, level_label = "high", "高"
    elif total_score >= 28.0:
        level, level_label = "medium", "中"
    else:
        level, level_label = "low", "低"

    return {
        "total_score": total_score,
        "base_score": round(base_score, 1),
        "urgency_score": round(urgency_score, 1),
        "attention_score": round(attention_score, 1),
        "level": level,
        "level_label": level_label,
        "is_overdue": is_overdue,
        "hours_left": round(hours_left, 1),
        "time_remaining_text": format_remaining_time(hours_left),
    }


def enrich_task(task: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    enriched = dict(task)
    enriched["score"] = compute_task_score(task, now=now)
    return enriched
