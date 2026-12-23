"""Экраны шагов регистрации: (текст, клавиатура) для каждого значения users.reg_state."""
from bot import keyboards as kb
from bot import params
from bot.config import FOCUS_OPTIONS, time_of_day_label

STEPS = ("time_of_day", "focus", "gender", "height", "weight", "group")

GROUP_INSTRUCTIONS = (
    "<b>Как привязать группу</b>\n"
    "1. Создай группу в Telegram (или используй существующую).\n"
    "2. Добавь этого бота в группу как участника.\n"
    "3. Бот попытается определить группу автоматически. Если этого не произошло — "
    "напиши в группе команду /bind_group.\n"
    "4. Убедись, что у бота есть право отправлять сообщения (и фото) в группе."
)


def previous_step(step: str) -> str | None:
    index = STEPS.index(step) if step in STEPS else 0
    return STEPS[index - 1] if index else None


def first_missing_step(user: dict, focuses: list[str]) -> str | None:
    """Первый шаг, данные которого ещё не заполнены (None - всё обязательное собрано)."""
    filled = {
        "time_of_day": bool(user.get("time_of_day")),
        "focus": bool(focuses),
        "gender": bool(user.get("gender")),
        "height": user.get("height_cm") is not None,
        "weight": user.get("weight_kg") is not None,
    }
    return next((step for step, done in filled.items() if not done), None)


def render(user: dict, step: str, focuses: list[str], notice: str | None = None,
           instructions: bool = False, intro: str | None = None):
    header = f"『Регистрация · Шаг {STEPS.index(step) + 1} из {len(STEPS)}』"
    if step == "time_of_day":
        body = "⏰ Во сколько Система должна присылать ежедневное испытание?"
        markup = kb.time_of_day_kb()
    elif step == "focus":
        body = (
            f"⏰ Время испытаний: {time_of_day_label(user['time_of_day'])}\n\n"
            "🎯 Выбери направления (можно несколько) и нажми «Готово»."
        )
        markup = kb.focus_select_kb(focuses, back="reg_back:focus")
    elif step == "gender":
        labels = ", ".join(FOCUS_OPTIONS[f]["label"] for f in focuses)
        body = f"🎯 Направления: {labels}\n\n{kb.GENDER_ICON} Выбери свой пол."
        markup = kb.gender_select_kb(user.get("gender"), back="reg_back:gender")
    elif step == "height":
        body = f"{kb.GENDER_ICON} Пол: {params.gender_text(user)}\n\n{kb.HEIGHT_ICON} Отправь свой рост в сантиметрах, например 180."
        keep = params.height_text(user) if user.get("height_cm") else None
        markup = kb.number_step_kb(step, keep)
    elif step == "weight":
        body = f"{kb.HEIGHT_ICON} Рост: {params.height_text(user)}\n\n{kb.WEIGHT_ICON} Отправь свой вес в килограммах, например 72.5."
        keep = params.weight_text(user) if user.get("weight_kg") is not None else None
        markup = kb.number_step_kb(step, keep)
    else:
        body = (
            f"{kb.GENDER_ICON} Пол: {params.gender_text(user)}\n"
            f"{kb.HEIGHT_ICON} Рост: {params.height_text(user)}\n"
            f"{kb.WEIGHT_ICON} Вес: {params.weight_text(user)}\n\n"
            "👥 Последний шаг: привяжи бота к группе, чтобы прогресс публиковался там. "
            "Это можно сделать сейчас или позже командой /bind_group."
        )
        if instructions:
            body += f"\n\n{GROUP_INSTRUCTIONS}"
        markup = kb.group_binding_kb()
    parts = [header, intro, body, notice]
    return "\n\n".join(p for p in parts if p), markup
