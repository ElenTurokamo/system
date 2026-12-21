"""
Цели испытания дня: первые три тренировочных дня - прежние фиксированные значения,
с четвёртого - расчёт по истории (bot/adaptive.py) с выбором модели (bot/ai_client.py).

Тренировочный день - это день с выданным и закрытым испытанием (выполнено, сдано,
просрочено). Дни без квеста (штраф, /stop) не считаются.
"""
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

from bot import adaptive, ai_client
from bot.config import FOCUS_OPTIONS, level_from_total_xp, settings, target_for_level

FIXED_DAYS = 3
HISTORY_LIMIT = 10


def local_day(iso_utc: str | None) -> date:
    try:
        moment = datetime.fromisoformat(iso_utc)
    except (TypeError, ValueError):
        moment = datetime.utcnow()
    return moment.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(settings.tz)).date()


def _attempt(row: dict) -> adaptive.Attempt:
    missed = row["status"] in ("expired", "gave_up") and not row["total"]
    return adaptive.Attempt(row["id"], local_day(row["started_at"]), row["target"], row["amount"], missed)


def _context(focus: str, plan: adaptive.Plan, history: list, user: dict, level: int,
             regularity: int | None, today: date) -> dict:
    context = {
        "discipline": focus,
        "current_target": plan.current,
        "allowed_min": plan.low,
        "allowed_max": plan.high,
        "situation": plan.reason,
        "history_old_to_new": [
            {"days_ago": (today - a.day).days, "target": a.target, "done": min(a.amount, a.target * 2),
             "percent": round(a.ratio * 100), "skipped_day": a.missed}
            for a in reversed(history[:6])
        ],
        "regularity_percent": regularity,
        "level": level,
    }
    if FOCUS_OPTIONS[focus]["kind"] == "physical":
        context.update(sex=user.get("gender"), height_cm=user.get("height_cm"), weight_kg=user.get("weight_kg"))
    return {k: v for k, v in context.items() if v is not None}


async def plan_targets(db, user_id: int, focuses: list[str]) -> list[tuple[str, int, dict]]:
    """[(дисциплина, цель, на чём основана)]. Ничего не пишет в БД."""
    user = await db.get_user(user_id)
    level = level_from_total_xp(user["xp"])[0] if user else 1
    statuses = await db.get_finished_challenges(user_id)
    days = {local_day(row["started_at"]) for row in statuses}

    if len(days) < FIXED_DAYS:
        return [(f, target_for_level(f, level), {"source": "fixed", "day": len(days) + 1}) for f in focuses]

    today = local_day(datetime.utcnow().isoformat())
    last = statuses[:HISTORY_LIMIT]
    completed = sum(row["status"].startswith("completed") for row in last)
    regularity = round(100 * completed / len(last)) if last else None
    deadline = time.monotonic() + settings.ai_user_budget

    result = []
    for focus in focuses:  # каждая дисциплина считается независимо
        rows = await db.get_recent_focus_performance(user_id, focus, limit=HISTORY_LIMIT)
        history = [_attempt(r) for r in rows]
        plan = adaptive.plan(focus, history, today)
        target, meta = plan.fallback, {"source": "rules", "reason": plan.reason}

        if plan.low < plan.high:  # есть что выбирать - спрашиваем модель
            answer = await ai_client.suggest(
                _context(focus, plan, history, user, level, regularity, today), deadline
            )
            floor, ceil = adaptive.bounds(focus)
            if answer and floor <= answer["target"] <= ceil:
                target = max(plan.low, min(answer["target"], plan.high))
                meta = {
                    "source": "ai", "reason": plan.reason, "model": settings.ai_model,
                    "model_reason": answer["reason"], "confidence": answer["confidence"],
                    "proposed": answer["target"],
                }

        meta.update(
            current=plan.current, corridor=[plan.low, plan.high], level=level,
            history=[[a.challenge_id, a.target, a.amount] for a in history],
        )
        result.append((focus, target, meta))
    return result
