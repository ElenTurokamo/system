"""
Экраны физических параметров (пол, рост, вес): тексты, разбор ввода и состояние меню.

Меню живёт в самом закреплённом сообщении профиля. Какой экран открыт, хранится в БД
(users.params_screen), поэтому фоновые обновления профиля перерисовывают именно его,
а не затирают сводкой, и перезапуск бота не теряет ожидание ввода.

Забытый открытым экран закрывается сам через SCREEN_TTL_SECONDS: иначе число повторений,
присланное позже для испытания, было бы принято за рост или вес.
"""
from datetime import datetime, timedelta

from bot import keyboards as kb

SCREEN_TTL_SECONDS = 180
SCREENS = ("menu", "gender", "height", "weight")

HEIGHT_RANGE = (100, 250)
WEIGHT_RANGE = (25, 350)

_GENDERS = {"male": "Мужской", "female": "Женский"}


def gender_text(user: dict) -> str:
    return _GENDERS.get(user.get("gender"), "—")


def height_text(user: dict) -> str:
    return f"{user['height_cm']} см" if user.get("height_cm") else "—"


def weight_text(user: dict) -> str:
    return f"{user['weight_kg']:g} кг" if user.get("weight_kg") is not None else "—"


def parse_value(field: str, raw: str) -> tuple[float | None, str | None]:
    """(значение, None) или (None, текст ошибки). Принимает «180», «180 см», «72,5 кг»."""
    text = raw.strip().lower().replace(",", ".").removesuffix("см" if field == "height" else "кг").strip()
    try:
        value = float(text)
    except ValueError:
        example = "180" if field == "height" else "72.5"
        return None, f"⚠️ Нужно число, например {example}."
    if field == "height":
        low, high = HEIGHT_RANGE
        if not (low <= value <= high and value.is_integer()):
            return None, f"⚠️ Рост — целое число от {low} до {high} см."
        return int(value), None
    low, high = WEIGHT_RANGE
    if not low <= value <= high:
        return None, f"⚠️ Вес — от {low} до {high} кг."
    return round(value, 1), None


def expires_at() -> str:
    return (datetime.utcnow() + timedelta(seconds=SCREEN_TTL_SECONDS)).isoformat()


def active_screen(user: dict) -> str | None:
    """Открытый и ещё не просроченный экран параметров (None - показывать профиль)."""
    screen = user.get("params_screen")
    if screen not in SCREENS or user.get("reg_state") != "done":
        return None
    if (user.get("params_expires_at") or "") <= datetime.utcnow().isoformat():
        return None
    return screen


def render(user: dict, screen: str, notice: str | None = None):
    """(текст, клавиатура) экрана параметров."""
    if screen == "menu":
        text = (
            "『Физические параметры』\n\n"
            f"🧬 Пол: <b>{gender_text(user)}</b>\n"
            f"📏 Рост: <b>{height_text(user)}</b>\n"
            f"⚖️ Вес: <b>{weight_text(user)}</b>\n\n"
            "Выбери параметр, который хочешь изменить."
        )
        markup = kb.physical_params_kb()
    elif screen == "gender":
        text = f"『Изменение пола』\n\nСейчас: <b>{gender_text(user)}</b>\n\nВыбери свой пол."
        markup = kb.gender_select_kb(user.get("gender"), back="params:menu")
    else:
        if screen == "height":
            title, current, ask = "Изменение роста", height_text(user), "Отправь свой рост в сантиметрах, например 180."
        else:
            title, current, ask = "Изменение веса", weight_text(user), "Отправь свой вес в килограммах, например 72.5."
        text = f"『{title}』\n\nСейчас: <b>{current}</b>\n\n✍️ {ask}"
        markup = kb.back_kb("params:menu")
    if notice:
        text += f"\n\n{notice}"
    return text, markup
