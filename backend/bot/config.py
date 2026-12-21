import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _env(name: str, default: str) -> str:
    return os.getenv(name, default)


@dataclass
class Settings:
    bot_token: str = field(default_factory=lambda: os.environ["BOT_TOKEN"])
    # ---------- Локальная ИИ-модель (см. bot/ai_client.py) ----------
    # Выключена по умолчанию: включать после проверки `python -m bot.ai_check`.
    ai_enabled: bool = field(default_factory=lambda: _env("AI_ENABLED", "false").lower() == "true")
    ollama_url: str = field(default_factory=lambda: _env("OLLAMA_URL", "http://127.0.0.1:11434"))
    ai_model: str = field(default_factory=lambda: _env("AI_MODEL", "qwen3:0.6b"))
    ai_request_timeout: float = field(default_factory=lambda: float(_env("AI_REQUEST_TIMEOUT", "40")))
    # Сколько всего ждать модель на одного игрока (все дисциплины), секунды.
    ai_user_budget: float = field(default_factory=lambda: float(_env("AI_USER_BUDGET", "60")))
    # 0 - порог выбирается по размеру модели.
    ai_min_available_mb: int = field(default_factory=lambda: int(_env("AI_MIN_AVAILABLE_MB", "0")))

    tz: str = field(default_factory=lambda: _env("TZ", "Asia/Almaty"))
    db_path: str = field(default_factory=lambda: _env("DB_PATH", "./data/db.sql"))
    # Дополнительная локальная БД (см. bot/state_store.py): ключи важных сообщений бота
    # (профиль, отчёт о провале), кэш file_id гайда и очередь автоудаления. Это ОТДЕЛЬНЫЙ
    # файл: бэкапится в git отдельно от db.sql (bot/backup.py), но при откате db.sql из
    # бэкапа живой файл состояния не перезаписывается.
    # По умолчанию лежит рядом с основной БД; в Docker вынесен на отдельный том (см.
    # docker-compose.yml: STATE_DB_PATH=/app/state/bot_state.db).
    state_db_path: str = field(
        default_factory=lambda: os.getenv("STATE_DB_PATH")
        or os.path.join(
            os.path.dirname(os.path.abspath(_env("DB_PATH", "./data/db.sql"))), "bot_state.db"
        )
    )

    time_morning: str = field(default_factory=lambda: _env("TIME_MORNING", "05:00"))
    time_day: str = field(default_factory=lambda: _env("TIME_DAY", "13:00"))
    time_evening: str = field(default_factory=lambda: _env("TIME_EVENING", "19:00"))
    time_night: str = field(default_factory=lambda: _env("TIME_NIGHT", "23:00"))

    challenge_timeout_hours: int = field(
        default_factory=lambda: int(_env("CHALLENGE_TIMEOUT_HOURS", "18"))
    )
    penalty_hours: int = field(default_factory=lambda: int(_env("PENALTY_HOURS", "48")))
    # Сколько XP снимается с игрока за каждый пропущенный (просроченный) день.
    missed_day_xp_penalty: int = field(
        default_factory=lambda: int(_env("MISSED_DAY_XP_PENALTY", "300"))
    )

    # Сколько проваленных ежедневных испытаний ПОДРЯД приводят к автоматической
    # заморозке (остановке) Системы (см. bot/failure_policy.py). Провал, на котором Система
    # замораживается, штрафа НЕ влечёт. Выполненное испытание обнуляет счётчик. Минимум 1.
    # По умолчанию 3: 1-й провал - заморозка серии, 2-й - штраф, 3-й - заморозка Системы.
    auto_stop_after_failures: int = field(
        default_factory=lambda: max(1, int(_env("AUTO_STOP_AFTER_FAILURES", "3")))
    )

    # ---------- Отказоустойчивость ежедневной выдачи (bot/dispatch.py) ----------
    # Сколько ПОВТОРНЫХ попыток доставить карточку квеста делается после
    # неудачной первой (в момент слота). По умолчанию 3: слот, +1ч, +2ч, +3ч.
    # После последней неудачной попытки игрок пропускается до следующего дня.
    dispatch_retry_attempts: int = field(
        default_factory=lambda: max(0, int(_env("DISPATCH_RETRY_ATTEMPTS", "3")))
    )
    # Шаг между попытками (минуты). По умолчанию - час.
    dispatch_retry_interval_minutes: int = field(
        default_factory=lambda: max(1, int(_env("DISPATCH_RETRY_INTERVAL_MINUTES", "60")))
    )
    # Если бот был выключен/перезапущен в момент слота (cron-задача не
    # сработала вообще), выдача досылается при старте, но только пока с момента
    # слота прошло не больше стольких минут. Позже - день пропускается.
    dispatch_catchup_window_minutes: int = field(
        default_factory=lambda: max(0, int(_env("DISPATCH_CATCHUP_WINDOW_MINUTES", "180")))
    )
    # Сколько дней хранится журнал выдач (таблица dispatch_log).
    dispatch_log_retention_days: int = field(
        default_factory=lambda: max(7, int(_env("DISPATCH_LOG_RETENTION_DAYS", "90")))
    )

    # Telegram Bot API перестаёт разрешать editMessageText для сообщения по
    # достижении этого возраста (де-факто ограничение платформы, ~48 часов).
    # Профиль - единственное сообщение бота, которое живёт неограниченно долго
    # и постоянно редактируется на месте, поэтому именно ему грозит эта
    # проблема (см. scheduler.refresh_stale_profiles / profile.py).
    profile_edit_window_hours: int = field(
        default_factory=lambda: int(_env("PROFILE_EDIT_WINDOW_HOURS", "48"))
    )
    # Насколько раньше окончания окна редактирования профиль пересоздаётся
    # превентивно (удаление + новое сообщение + закрепление), чтобы игрок
    # никогда не увидел ошибку редактирования или "залипший" старый профиль.
    # ВАЖНО: Telegram не даёт удалить сообщение старше 48 часов, поэтому если
    # пересоздать профиль слишком поздно, старый останется в чате дублем. Проверка
    # идёт отдельной джобой каждые 10 минут (scheduler.refresh_stale_profiles), а
    # этот запас - защита на случай простоя бота: профиль пересоздаётся при
    # возрасте (окно - запас) = 42 ч, и бот может быть недоступен до 6 часов.
    profile_refresh_buffer_hours: int = field(
        default_factory=lambda: int(_env("PROFILE_REFRESH_BUFFER_HOURS", "6"))
    )
    # Основной момент пересоздания профиля - выдача ежедневного квеста (профиль
    # появляется прямо над новой карточкой, а не в случайное время суток). Диспетчер
    # смотрит на сутки вперёд: если до СЛЕДУЮЩЕЙ выдачи профиль перейдёт границу
    # (окно - запас), он пересоздаётся сейчас. Это интервал между выдачами.
    profile_dispatch_lookahead_hours: int = field(
        default_factory=lambda: int(_env("PROFILE_DISPATCH_LOOKAHEAD_HOURS", "24"))
    )
    # Через сколько минут после отправки автоматически удаляется уведомление о провале
    # испытания (см. scheduler.cleanup_failure_messages), чтобы оно не копилось в чате
    # даже если игрок не откроет бота до следующего дня. По умолчанию - 5 минут.
    failure_message_ttl_minutes: int = field(
        default_factory=lambda: max(1, int(_env("FAILURE_MESSAGE_TTL_MINUTES", "5")))
    )

    # Как часто (в секундах) перерисовывается карточка испытания в последние
    # CHALLENGE_COUNTDOWN_WINDOW_SECONDS (15 минут) до провала, когда таймер
    # показывается в формате ММ:СС. Каждая перерисовка - это editMessageText,
    # а Telegram не любит чаще ~1 сообщения/сек в одном чате и ограничивает
    # общую нагрузку на бота, поэтому при большом числе игроков одну секунду
    # стоит увеличить (3-5), если появятся ошибки flood-control. По умолчанию - 1 секунда.
    countdown_refresh_seconds: int = field(
        default_factory=lambda: max(1, int(_env("CHALLENGE_COUNTDOWN_REFRESH_SECONDS", "1")))
    )

    # Сколько раз пробуем обновить/отправить/закрепить/удалить сообщение профиля,
    # прежде чем признать операцию неудавшейся (и, если сообщение действительно
    # пропало, переотправить профиль целиком). Не меньше 3 - даже если в .env
    # указано меньше (см. profile.py).
    profile_retry_attempts: int = field(
        default_factory=lambda: max(3, int(_env("PROFILE_RETRY_ATTEMPTS", "3")))
    )
    # Интервал между попытками ОТРЕДАКТИРОВАТЬ профиль на месте (секунды). Только
    # после всех попыток с таким шагом (по умолчанию 3 попытки через 30 с) и
    # только если сообщение действительно пропало/устарело, профиль
    # переотправляется - плохая сеть не должна приводить к лишним дублям.
    profile_edit_retry_interval_seconds: float = field(
        default_factory=lambda: max(0.0, float(_env("PROFILE_EDIT_RETRY_INTERVAL_SECONDS", "30")))
    )
    # Пауза перед 2-й попыткой остальных операций с профилем (отправка, закрепление,
    # открепление, удаление), секунды; перед 3-й - вдвое больше и т.д.
    profile_retry_delay_seconds: float = field(
        default_factory=lambda: max(0.0, float(_env("PROFILE_RETRY_DELAY_SECONDS", "1.0")))
    )

    # ---------- Автобэкап БД в приватный GitHub-репозиторий ----------
    # Если BACKUP_REPO_URL пустой - автобэкап просто не регистрируется в
    # планировщике (см. scheduler.setup_scheduler), никакой ошибки не будет.
    backup_repo_url: str = field(default_factory=lambda: _env("BACKUP_REPO_URL", ""))
    # Personal Access Token с правом push в этот репозиторий (repo scope).
    # Вшивается в HTTPS-урл на лету, в открытом виде нигде не логируется.
    backup_github_token: str = field(default_factory=lambda: _env("BACKUP_GITHUB_TOKEN", ""))
    backup_git_user_name: str = field(
        default_factory=lambda: _env("BACKUP_GIT_USER_NAME", "solo-leveling-bot")
    )
    backup_git_user_email: str = field(
        default_factory=lambda: _env("BACKUP_GIT_USER_EMAIL", "backup@bot.local")
    )
    # Два дня в неделю (cron day_of_week: mon/tue/wed/thu/fri/sat/sun), максимально
    # равноудалённых друг от друга на 7-дневной неделе (3 и 4 дня между ними).
    backup_day_1: str = field(default_factory=lambda: _env("BACKUP_DAY_1", "mon"))
    backup_day_2: str = field(default_factory=lambda: _env("BACKUP_DAY_2", "thu"))
    backup_time: str = field(default_factory=lambda: _env("BACKUP_TIME", "04:00"))
    # Если задан - в этот чат бот пришлёт сообщение, когда пуш бэкапа не удался
    # (например, просрочен токен). Необязательно.
    backup_notify_chat_id: str = field(default_factory=lambda: _env("BACKUP_NOTIFY_CHAT_ID", ""))

    @property
    def time_slots(self) -> dict:
        return {
            "morning": self.time_morning,
            "day": self.time_day,
            "evening": self.time_evening,
            "night": self.time_night,
        }


settings = Settings()

# ---------- Лестница последствий за провалы подряд ----------
#
#   1-й провал подряд  - заморозка серии (🧊): XP не снимается, ограничений нет;
#   2-й и далее        - штраф: -XP, обнуление серии, приостановка новых испытаний на PENALTY_HOURS;
#   N-й (N = AUTO_STOP_AFTER_FAILURES, по умолчанию 3) - заморозка Системы БЕЗ штрафа: новые
#                        испытания не приходят, пока игрок не наберёт /start.
#
# Подробности - в bot/failure_policy.py.

# Сколько проваленных испытаний ПОДРЯД прощается без штрафа: серия замораживается (🧊 в
# профиле), XP не снимается, ограничений нет.
FREEZE_GRACE_FAILURES = 1


def failure_stops_system(consecutive_failures: int) -> bool:
    """
    Замораживает ли Систему провал, который делает счётчик проваленных подряд равным
    `consecutive_failures` (ВКЛЮЧАЯ этот провал). Такой провал штрафа не влечёт: Система
    просто замораживается до /start.
    """
    return consecutive_failures >= settings.auto_stop_after_failures


def failure_is_forgiven(consecutive_failures: int) -> bool:
    """
    Прощается ли провал (заморозка серии без штрафа), который делает счётчик проваленных
    подряд равным `consecutive_failures` (ВКЛЮЧАЯ этот провал: первый подряд -> 1).

    Прощается, пока счётчик в пределах FREEZE_GRACE_FAILURES И ещё не достиг порога
    заморозки Системы: при AUTO_STOP_AFTER_FAILURES=1 первый же провал замораживает Систему,
    и заморозка серии не нужна.
    """
    return (
        1 <= consecutive_failures <= FREEZE_GRACE_FAILURES
        and not failure_stops_system(consecutive_failures)
    )


# ---------- Таймер и предупреждения о провале испытания ----------

# За сколько минут до провала (дедлайна) игроку приходит push-предупреждение.
# Порядок значения не важен, срабатывают по убыванию остатка времени.
FAILURE_WARNING_MINUTES = (60, 30, 15)

# Когда до провала остаётся не больше стольких секунд (15 минут), таймер на
# карточке испытания переключается с формата "X часов и Y минут" на ММ:СС и
# начинает обновляться чаще (см. settings.countdown_refresh_seconds).
CHALLENGE_COUNTDOWN_WINDOW_SECONDS = 15 * 60


# ---------- Прогрессия опыта ----------
#
# Раньше стоимость уровня и награда за испытание были фиксированными (1000 XP на
# уровень, 100 XP за испытание всегда). Теперь и то, и другое растёт вместе с
# уровнем игрока: на старте прокачка быстрая и легко ощутимая, на высоких уровнях
# требует больше, но и награда за прохождение испытания выше.

# Стоимость перехода с уровня 1 на уровень 2.
XP_PER_LEVEL_BASE = 1000
# На сколько процентов дорожает КАЖДЫЙ следующий уровень относительно предыдущего.
XP_LEVEL_GROWTH = 0.12

# Базовая награда XP за одно завершённое испытание (на 1 уровне).
XP_PER_CHALLENGE_BASE = 100
# На сколько процентов растёт награда за испытание с каждым уровнем игрока.
XP_REWARD_GROWTH = 0.08

# Секретный бонус: если ВСЕ выбранные дисциплины довести до target * BONUS_MULTIPLIER,
# начисляется XP, равный BONUS_XP_MULTIPLIER наградам за обычное завершённое испытание
# (то есть x3 от xp_reward_for_challenge на текущем уровне игрока) - весомо, но
# без резких скачков уровня, которые сбивали прогрессию.
BONUS_MULTIPLIER = 2
BONUS_XP_MULTIPLIER = 3


def xp_required_for_level(level: int) -> int:
    """Сколько XP нужно набрать, чтобы перейти С этого уровня на следующий."""
    raw = XP_PER_LEVEL_BASE * (1 + XP_LEVEL_GROWTH) ** (level - 1)
    return max(10, int(round(raw / 10) * 10))  # округляем до десятков


def level_from_total_xp(total_xp: int) -> tuple[int, int, int]:
    """
    Переводит суммарный (пожизненный) XP игрока в (уровень, XP внутри уровня,
    XP нужно для следующего уровня). Уровень 1 стартует с 0 XP.
    """
    level = 1
    remaining = max(0, total_xp)
    while True:
        needed = xp_required_for_level(level)
        if remaining < needed:
            return level, remaining, needed
        remaining -= needed
        level += 1


def xp_for_n_levels(start_level: int, n: int) -> int:
    """Сколько всего XP нужно, чтобы подняться на n уровней начиная со start_level."""
    return sum(xp_required_for_level(start_level + i) for i in range(n))


def xp_reward_for_challenge(level: int) -> int:
    """Награда XP за завершённое дневное испытание - растёт вместе с уровнем игрока."""
    raw = XP_PER_CHALLENGE_BASE * (1 + XP_REWARD_GROWTH) ** (level - 1)
    return max(10, int(round(raw / 5) * 5))


# ---------- Прогрессия сложности испытаний ----------
#
# Дневная цель по каждой дисциплине растёт вместе с уровнем игрока: от разумного
# для новичка минимума (target_min) до потолка (target_max), который достигается
# к TARGET_GROWTH_CAP_LEVEL и дальше не растёт. target_step — во что округляется
# цель, чтобы цифры выглядели аккуратно (кратно 5, а не "63 отжимания").

TARGET_GROWTH_CAP_LEVEL = 50  # с этого уровня цель уже максимальная


def target_for_level(focus_key: str, level: int) -> int:
    opt = FOCUS_OPTIONS[focus_key]
    lo, hi, step = opt["target_min"], opt["target_max"], opt["target_step"]

    progress = min(max(level - 1, 0), TARGET_GROWTH_CAP_LEVEL - 1) / (TARGET_GROWTH_CAP_LEVEL - 1)
    raw = lo + (hi - lo) * progress
    value = int(round(raw / step) * step)
    return max(lo, min(hi, value))


# Доступные "фокусы" испытаний. Можно расширять сколько угодно.
# target_min — цель на 1 уровне (разумный старт для новичка)
# target_max — цель на TARGET_GROWTH_CAP_LEVEL и выше (потолок сложности)
FOCUS_OPTIONS = {
    "pushups": {
        "label": "💪 Отжимания",
        "unit": "раз",
        "counter_field": "daily_pushups",
        "kind": "physical",
        "target_min": 10,
        "target_max": 100,
        "target_step": 5,
    },
    "squats": {
        "label": "🍑 Приседания",
        "unit": "раз",
        "counter_field": "daily_squats",
        "kind": "physical",
        "target_min": 15,
        "target_max": 100,
        "target_step": 5,
    },
    "abs": {
        "label": "🍫 Пресс",
        "unit": "раз",
        "counter_field": "daily_abs",
        "kind": "physical",
        "target_min": 15,
        "target_max": 100,
        "target_step": 5,
    },
    "pullups": {
        "label": "🧗 Подтягивания",
        "unit": "раз",
        "counter_field": "daily_pullups",
        "kind": "physical",
        # Тяжелее отжиманий/приседаний только на старте, пока тело не привыкло
        # к нагрузке на хват и спину. С ростом уровня это выравнивается: можно
        # чередовать хваты (широкий/узкий/обратный) и тем самым разные группы
        # мышц, распределяя нагрузку и наращивая суммарный объём почти так же
        # свободно, как в других дисциплинах - поэтому потолок сложности не
        # должен оставаться сильно ниже остальных. 5 на старте - разумный
        # минимум для новичка, 90 у потолка сложности - серьёзный объём, но
        # уже сопоставимый с потолком отжиманий/приседаний/пресса (100), а не
        # искусственно урезанный вдвое-втрое.
        "target_min": 5,
        "target_max": 90,
        "target_step": 5,
    },
    "running": {
        "label": "🏃 Бег",
        "unit": "мин",
        "counter_field": "daily_running",
        "kind": "physical",
        # Измеряется в минутах, а не в километрах/раундах - так честнее для
        # разного уровня подготовки и не требует от игрока считать дистанцию.
        # 10 минут - лёгкая пробежка для новичка, 45 у потолка сложности -
        # уже полноценная кардио-тренировка, сопоставимая по нагрузке с
        # потолком остальных физических дисциплин.
        "target_min": 10,
        "target_max": 45,
        "target_step": 5,
    },
    "chess": {
        "label": "♟ Шахматы",
        "unit": "партий",
        "counter_field": "daily_chess",
        "kind": "mental",
        "target_min": 1,
        "target_max": 6,
        "target_step": 1,
    },
    "reading": {
        "label": "📖 Чтение",
        "unit": "страниц",
        "counter_field": "daily_reading",
        "kind": "mental",
        "target_min": 10,
        "target_max": 60,
        "target_step": 5,
    },
}

# ---------- Снижение сложности ("📉 Снизить сложность") ----------
#
# С ~50 отжиманий в день выполнить ежедневное испытание становится по-настоящему
# трудно, а пропуск дня - это штраф и потерянная серия. Поэтому с определённого
# уровня под карточкой появляется кнопка: после подтверждения цели ВСЕХ сегодняшних
# дисциплин уменьшаются вдвое, награда за испытание - тоже вдвое, секретное испытание
# в этот день недоступно, но серия продолжается (в профиле и в отчёте группы - пометка).
#
# Опорная дисциплина - отжимания: кнопка открывается на том уровне, где цель по
# отжиманиям впервые достигает EASE_UNLOCK_PUSHUPS_TARGET. Уровень один для всех
# дисциплин (цели всех дисциплин растут по одной кривой от уровня), поэтому
# "эквивалент 50 отжиманий" для остальных - это их собственная цель на этом уровне
# (см. ease_equivalent_targets): приседания/пресс 50, подтягивания 40, бег 25 мин,
# шахматы 3 партии, чтение 30 страниц.

EASE_UNLOCK_PUSHUPS_TARGET = 50
EASE_TARGET_DIVISOR = 2   # цели дня делятся на это число (с округлением вверх)
EASE_REWARD_DIVISOR = 2   # награда XP делится на это число (с округлением вниз)


def _compute_ease_unlock_level() -> int:
    for level in range(1, TARGET_GROWTH_CAP_LEVEL + 1):
        if target_for_level("pushups", level) >= EASE_UNLOCK_PUSHUPS_TARGET:
            return level
    return TARGET_GROWTH_CAP_LEVEL


# Уровень, с которого доступно снижение сложности (при текущей кривой - 22).
EASE_UNLOCK_LEVEL = _compute_ease_unlock_level()


def ease_available(level: int) -> bool:
    """Доступно ли игроку этого уровня снижение сложности."""
    return level >= EASE_UNLOCK_LEVEL


def eased_target(target: int) -> int:
    """Цель после снижения сложности: вдвое меньше, округление ВВЕРХ (3 партии -> 2), не меньше 1."""
    return max(1, -(-target // EASE_TARGET_DIVISOR))


def eased_reward(reward: int) -> int:
    """Награда XP за испытание со сниженной сложностью: половина (округление вниз), не меньше 1."""
    return max(1, reward // EASE_REWARD_DIVISOR)


def ease_equivalent_targets() -> dict[str, int]:
    """Цели по всем дисциплинам на уровне открытия кнопки - 'эквивалент 50 отжиманий' (для документации)."""
    return {key: target_for_level(key, EASE_UNLOCK_LEVEL) for key in FOCUS_OPTIONS}


TIME_OF_DAY_LABELS = {
    "morning": "🌅 Утром",
    "day": "🌞 Днём",
    "evening": "🌇 Вечером",
    "night": "🌙 Ночью",
}


def time_of_day_label(key: str) -> str:
    """Метка времени суток вместе с точным временем отправки, например '🌅 Утром (05:00)'."""
    return f"{TIME_OF_DAY_LABELS[key]} ({settings.time_slots[key]})"


# Только эмодзи слота - для краткой строки профиля (см. time_of_day_short).
TIME_OF_DAY_EMOJI = {
    "morning": "🌅",
    "day": "🌞",
    "evening": "🌇",
    "night": "🌙",
}


def time_of_day_short(key: str) -> str:
    """
    Краткая метка слота для профиля: эмодзи + время без слов «утром/днём/вечером/ночью»,
    например '🌇 19:00'. Неизвестный ключ (испорченное значение в БД) не должен ронять
    отрисовку профиля - для него возвращается прочерк.
    """
    emoji = TIME_OF_DAY_EMOJI.get(key)
    slot_time = settings.time_slots.get(key)
    if not emoji or not slot_time:
        return "—"
    return f"{emoji} {slot_time}"
