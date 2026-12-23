from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.config import FOCUS_OPTIONS, TIME_OF_DAY_LABELS, time_of_day_label, time_of_day_short

# Иконки параметров: одно место для меню и регистрации.
GENDER_ICON = "👤"
HEIGHT_ICON = "🧍"
WEIGHT_ICON = "🏋️"

# Кнопки меню «Параметры» в порядке прокрутки: (подпись, callback_data).
PARAMS_ITEMS = (
    ("⏰ Время испытаний", "params:time"),
    (f"{GENDER_ICON} Пол", "params:gender"),
    (f"{HEIGHT_ICON} Рост", "params:height"),
    (f"{WEIGHT_ICON} Вес", "params:weight"),
)
PARAMS_VISIBLE = 2  # сколько кнопок параметров видно одновременно


def time_of_day_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=time_of_day_label(key), callback_data=f"time:{key}")]
        for key in TIME_OF_DAY_LABELS
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def back_button(callback_data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text="⬅️ Назад", callback_data=callback_data)


def back_kb(callback_data: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[back_button(callback_data)]])


def number_step_kb(step: str, keep: str | None) -> InlineKeyboardMarkup:
    """Шаг регистрации с ручным вводом: «оставить прежнее» (если уже вводили) и «назад"."""
    rows = []
    if keep:
        rows.append([InlineKeyboardButton(text=f"Оставить {keep} ➜", callback_data=f"reg_keep:{step}")])
    rows.append([back_button(f"reg_back:{step}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def focus_select_kb(selected: list[str], back: str | None = None) -> InlineKeyboardMarkup:
    rows = []
    for key, opt in FOCUS_OPTIONS.items():
        mark = "✅ " if key in selected else "▫️ "
        rows.append(
            [InlineKeyboardButton(text=f"{mark}{opt['label']}", callback_data=f"focus_toggle:{key}")]
        )
    rows.append([InlineKeyboardButton(text="Готово ➜", callback_data="focus_done")])
    if back:
        rows.append([back_button(back)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def group_binding_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="📖 Как привязать группу", callback_data="group_instructions")],
        [InlineKeyboardButton(text="Пропустить ➜", callback_data="group_skip")],
        [back_button("reg_back:group")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def challenge_kb(
    challenge_id: int,
    progress_rows: list[dict],
    active_focus: str | None,
    show_finish: bool = False,
    show_skip_physical_photo: bool = False,
    show_ease: bool = False,
    show_giveup: bool = True,
) -> InlineKeyboardMarkup:
    rows = []
    for p in progress_rows:
        opt = FOCUS_OPTIONS[p["focus"]]

        # Статусный смайлик (максимум один): показывает, в каком состоянии
        # прогресс по дисциплине. 🔥 огонёк (личный x2) считается "сильнее"
        # ✅ выполнено и подменяет его - огонёк математически всегда означает,
        # что цель тоже выполнена (x2 target >= target), поэтому дублировать
        # оба смысла не нужно.
        if p["bonus_claimed"]:
            marker = "🔥"
        elif p["completed"]:
            marker = "✅"
        else:
            marker = ""

        prefix = f"{marker} " if marker else ""
        label = f"{prefix}{opt['label']} {p['amount']}/{p['target']}"

        # То, что дисциплина сейчас ВЫБРАНА (активный фокус для ввода подходов) -
        # это отдельная, независимая от статуса вещь: игрок может сфокусироваться
        # и на уже выполненной, и на дисциплине с огоньком, чтобы продолжить
        # копить подходы сверху. Поэтому вместо ещё одного конкурирующего
        # смайлика (который перебивал бы 🔥/✅ и терялся бы под ними) фокус
        # обозначается обрамлением всей подписи кнопки - не эмодзи, а простыми
        # символами, так что итоговый смайлик на кнопке всегда ровно один,
        # а какая дисциплина выбрана - видно независимо от него.
        text = f"» {label} «" if p["focus"] == active_focus else label
        rows.append(
            [InlineKeyboardButton(text=text, callback_data=f"focus:{challenge_id}:{p['focus']}")]
        )

    if show_skip_physical_photo:
        rows.append(
            [InlineKeyboardButton(text="Пропустить фото", callback_data=f"skipphysicalphoto:{challenge_id}")]
        )

    if show_finish:
        rows.append(
            [InlineKeyboardButton(text="🏁 Завершить испытание", callback_data=f"finish:{challenge_id}")]
        )

    # Снижение сложности (см. config.EASE_*): кнопка стоит прямо над "Сдаться" и исчезает,
    # когда все цели дня закрыты или сложность уже понижена.
    if show_ease:
        rows.append(
            [InlineKeyboardButton(text="📉 Снизить сложность", callback_data=f"ease:{challenge_id}")]
        )

    # Когда все ежедневные активности выполнены, сдаваться уже незачем: кнопка убирается
    # (см. challenge_render._build_keyboard). Если игрок откатит прогресс ниже цели - вернётся.
    if show_giveup:
        rows.append([InlineKeyboardButton(text="🏳 Сдаться", callback_data=f"giveup:{challenge_id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm_giveup_kb(challenge_id: int) -> InlineKeyboardMarkup:
    """Клавиатура подтверждения сдачи испытания на карточке: "Да" / "Нет"."""
    rows = [
        [
            InlineKeyboardButton(text="Да", callback_data=f"giveup_yes:{challenge_id}"),
            InlineKeyboardButton(text="Нет", callback_data=f"giveup_no:{challenge_id}"),
        ]
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm_ease_kb(challenge_id: int) -> InlineKeyboardMarkup:
    """Клавиатура подтверждения снижения сложности на карточке: "Да" / "Нет"."""
    rows = [
        [
            InlineKeyboardButton(text="Да", callback_data=f"ease_yes:{challenge_id}"),
            InlineKeyboardButton(text="Нет", callback_data=f"ease_no:{challenge_id}"),
        ]
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm_stop_system_kb(user_id: int) -> InlineKeyboardMarkup:
    """Клавиатура подтверждения остановки Системы командой /stop: "Да" / "Нет"."""
    rows = [
        [
            InlineKeyboardButton(text="Да", callback_data=f"stopsys_yes:{user_id}"),
            InlineKeyboardButton(text="Нет", callback_data=f"stopsys_no:{user_id}"),
        ]
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def friend_request_kb(friendship_id: int) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="✅", callback_data=f"freq:{friendship_id}:accept"),
            InlineKeyboardButton(text="❌", callback_data=f"freq:{friendship_id}:decline"),
        ]
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def friend_list_kb(friend_rows: list[dict], page: int, total_pages: int) -> InlineKeyboardMarkup:
    rows = []
    for f in friend_rows:
        text = f"{f['name']} {f['icon']}"
        rows.append(
            [InlineKeyboardButton(text=text, callback_data=f"flist:open:{f['user_id']}:{page}")]
        )

    # Стрелочки листания - только если друзей больше, чем помещается на одну
    # страницу (см. friends.PAGE_SIZE), иначе строка навигации просто не нужна.
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"flist:page:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="flist:noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="➡️", callback_data=f"flist:page:{page + 1}"))
        rows.append(nav)

    return InlineKeyboardMarkup(inline_keyboard=rows)


def friend_brief_kb(
    friend_user_id: int, page: int, show_cheer: bool, cheering: bool
) -> InlineKeyboardMarkup:
    rows = []
    if show_cheer:
        label = "💛 Поддержка отправлена" if cheering else "🤝 Поддержать"
        rows.append(
            [InlineKeyboardButton(text=label, callback_data=f"flist:cheer:{friend_user_id}:{page}")]
        )
    rows.append(
        [InlineKeyboardButton(text="🗑 Удалить из отряда", callback_data=f"flist:remove:{friend_user_id}:{page}")]
    )
    rows.append([InlineKeyboardButton(text="⬅ Назад", callback_data=f"flist:page:{page}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def profile_settings_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⚙️ Параметры", callback_data="profile_params")]])


def params_menu_kb(offset: int) -> InlineKeyboardMarkup:
    """
    Листаемое меню: две кнопки параметров (по одной в ряду), стрелки и «Назад» - всегда 4 ряда.
    Стрелки сдвигают список на одну кнопку по кругу.
    """
    rows = []
    for i in range(PARAMS_VISIBLE):
        label, data = PARAMS_ITEMS[(offset + i) % len(PARAMS_ITEMS)]
        rows.append([InlineKeyboardButton(text=label, callback_data=data)])
    rows.append([
        InlineKeyboardButton(text="<", callback_data="params:prev"),
        InlineKeyboardButton(text=">", callback_data="params:next"),
    ])
    rows.append([back_button("params:close")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def params_time_kb(selected: str | None, back: str) -> InlineKeyboardMarkup:
    """Выбор времени из меню параметров: сетка 2x2 и «Назад»."""
    buttons = [
        InlineKeyboardButton(
            text=f"{'✅ ' if selected == key else ''}{time_of_day_short(key)}",
            callback_data=f"params_time:{key}",
        )
        for key in TIME_OF_DAY_LABELS
    ]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([back_button(back)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def gender_select_kb(selected: str | None, back: str) -> InlineKeyboardMarkup:
    options = (("male", "👨 Мужской"), ("female", "👩 Женский"))
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"{'✅ ' if selected == key else ''}{label}", callback_data=f"gender:{key}")
            for key, label in options
        ],
        [back_button(back)],
    ])
