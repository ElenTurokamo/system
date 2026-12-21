"""
Закреплённая сводка профиля игрока.

Идея: одно сообщение в личке с ботом, которое создаётся один раз (в конце
регистрации) и затем просто редактируется — при завершении испытания,
при просрочке, при повторной привязке группы и т.п. Никакого мусора в чате.

Как обновляется сообщение (см. sync_profile_message):
  1. Обычное обновление - edit на месте. Прежде чем признать, что edit не
     удался, делается МИНИМУМ 3 попытки (settings.profile_retry_attempts, не
     меньше 3; flood-control учитывается по RetryAfter).
  2. Переотправка (удалить старое + прислать и закрепить новое) происходит
     автоматически, только если ВСЕ попытки edit провалились именно потому,
     что сообщения больше нет / оно не редактируется (удалено игроком, старше
     лимита Telegram и т.п.). Попытки идут с шагом
     settings.profile_edit_retry_interval_seconds (30 с). На временные сбои (сеть, 5xx, flood-control) и
     на блокировку бота переотправка НЕ срабатывает - иначе в чате копились бы
     дубликаты (это и была причина прежнего запрета на пересоздание из sync).
  3. Помимо этого профиль пересоздаётся: явной командой /profile (и /start),
     а также диспетчером квестов, когда сообщение "стареет" (см.
     ensure_fresh_profile_message).

Любая отправка нового сообщения профиля (_replace_profile) выглядит одинаково:
  открепить ВСЕ закреплённые сообщения чата -> отправить новое -> закрепить ->
  удалить старое. Служебные записи "бот закрепил сообщение" удаляет хендлер
  handlers/misc.py::on_pin_service_message (Telegram при ОТкреплении служебного
  сообщения в чате не создаёт - убирать там нечего). Все шаги - с повторными
  попытками (utils.call_with_retries), а операции над профилем одного игрока
  сериализуются блокировкой, чтобы параллельные обновления (джоба таймера
  штрафа + ввод подхода игроком) не создали два профиля одновременно.
"""
import asyncio
import html
import json
import logging
from datetime import datetime, timedelta

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)

from bot import messages as tx
from bot import keyboards as kb
from bot import params
from bot.config import FOCUS_OPTIONS, level_from_total_xp, settings, time_of_day_short
from bot.database import db
from bot.utils import RETRY_AFTER_CAP_SECONDS, call_with_retries

logger = logging.getLogger(__name__)


def ru_days(n: int) -> str:
    """Правильное склонение слова 'день' для русского языка: 1 день, 2 дня, 5 дней и т.п."""
    n_abs = abs(n)
    if n_abs % 10 == 1 and n_abs % 100 != 11:
        return "день"
    if n_abs % 10 in (2, 3, 4) and n_abs % 100 not in (12, 13, 14):
        return "дня"
    return "дней"


def _ru_plural(n: int, one: str, few: str, many: str) -> str:
    n_abs = abs(n)
    if n_abs % 10 == 1 and n_abs % 100 != 11:
        return one
    if n_abs % 10 in (2, 3, 4) and n_abs % 100 not in (12, 13, 14):
        return few
    return many


def penalty_block(user: dict) -> str:
    """
    Подпись о штрафе: показывается, пока у игрока активно ограничение (penalty_until в
    будущем). Встаёт в «хвост» профиля (под блоком времени испытаний и группы - см.
    render_profile_text). Две короткие строки: что происходит и сколько осталось.
    Обратный отсчёт пересчитывается при каждом вызове, а сам профиль перерисовывается раз в
    минуту планировщиком (см. scheduler.refresh_penalty_profiles).
    """
    penalty_until = user.get("penalty_until")
    if not penalty_until:
        return ""

    try:
        until = datetime.fromisoformat(penalty_until)
    except (TypeError, ValueError):
        return ""  # испорченное значение в БД не должно ронять отрисовку всего профиля
    remaining = until - datetime.utcnow()
    if remaining.total_seconds() <= 0:
        return ""

    total_minutes = int(remaining.total_seconds() // 60)
    hours, minutes = divmod(total_minutes, 60)

    return (
        "🚫 Штраф: новые испытания приостановлены.\n"
        f"⏱ До снятия: {hours} ч {minutes} мин"
    )


# Строка о замороженной Системе - в самом конце профиля (см. render_profile_text). Одна и та же
# для автозаморозки после трёх провалов подряд и для ручного /stop: выход один - /start.
SYSTEM_FROZEN_LINE = f"{tx.SYSTEM_FROZEN_EMOJI} Система заморожена. Для активации отправьте /start."


def player_code(user: dict) -> str:
    """
    Уникальный короткий код игрока: дата регистрации (ГГММДД) + полный user_id.
    Например, зарегистрировался 28.07.2026, ID 987654321 -> 260728-987654321.

    ВАЖНО: раньше вторая часть обрезалась до первых 5 цифр user_id - это было
    нормально, пока код был чисто декоративным. Теперь он служит ключом поиска
    для /add_friend (см. Database.find_user_by_player_code), а первые 5 цифр
    telegram user_id совсем не гарантируют уникальность (у двух разных ID может
    начинаться одинаково) - обрезка могла привести к тому, что заявка в друзья
    случайно уйдёт не тому человеку. Полный user_id уникален по определению
    (это PRIMARY KEY таблицы users), поэтому здесь он не обрезается.
    """
    try:
        registered = datetime.fromisoformat(user["registered_at"])
        date_part = registered.strftime("%y%m%d")
    except (TypeError, ValueError):
        date_part = "000000"
    return f"{date_part}-{user['user_id']}"


def streak_emoji(user: dict) -> str:
    """
    Эмодзи серии: 🔥 - обычная, 🧊 (кубик льда) - серия заморожена первым провалом подряд
    (users.streak_frozen, см. bot/failure_policy.py). Один источник для личного профиля и
    брифа друга (bot/friends.py).
    """
    return tx.FREEZE_EMOJI if user.get("streak_frozen") else "🔥"


def display_name(user: dict) -> str:
    return user.get("first_name") or user.get("username") or f"Игрок {user['user_id']}"


def get_tracked_focus_keys(user: dict) -> set[str]:
    """Дисциплины, которые игрок сейчас отслеживает (поле users.focuses)."""
    raw = user.get("focuses")
    if not raw:
        return set()
    try:
        return set(json.loads(raw))
    except (TypeError, ValueError):
        return set()


def focus_stat_line(focus_key: str, user: dict, bold: bool = False) -> str:
    """
    Одна строка статистики по дисциплине - вынесено отдельно, чтобы бриф
    друга (bot/friends.py) форматировал числа ТОЧНО так же, как личный
    профиль, вместо дублирования f-строк в двух местах.

    bold=True оборачивает строку в <b>...</b> (сообщения бота отправляются с
    ParseMode.HTML) - так в личном профиле выделяются дисциплины, которые
    игрок отслеживает ПРЯМО СЕЙЧАС.
    """
    opt = FOCUS_OPTIONS[focus_key]
    unit_suffix = f" ({opt['unit']})" if opt["unit"] != "раз" else ""
    line = html.escape(f"{opt['label']}{unit_suffix}: {user[opt['counter_field']]}", quote=False)
    return f"<b>{line}</b>" if bold else line


def group_line(user: dict) -> str:
    """
    Строка «Группа» профиля:
      * ссылка сохранена  -> «👥 Группа: <ссылка>» (кликабельное слово «ссылка»);
      * группа привязана, а ссылки нет (Telegram её не отдал) -> «👥 Группа: привязана»;
      * группы нет -> подсказка, как её привязать.
    Ссылка берётся из users.group_link (заполняется при привязке - см. resolve_group_link),
    поэтому отрисовка остаётся чистой функцией без обращений к Telegram.
    """
    if not user.get("group_id"):
        return "👥 Группа: нет (напиши /bind_group в группе)"
    link = (user.get("group_link") or "").strip()
    if link.startswith(("https://", "http://")):
        return f'👥 Группа: <a href="{html.escape(link, quote=True)}">ссылка</a>'
    return "👥 Группа: привязана"


def settings_block(user: dict) -> str:
    """Нижний блок профиля: время испытаний (эмодзи + время) и группа."""
    time_label = time_of_day_short(user["time_of_day"]) if user.get("time_of_day") else "—"
    return f"⏰ Время испытаний: {time_label}\n{group_line(user)}"


async def resolve_group_link(bot: Bot, chat_id: int) -> str | None:
    """
    Ссылка на группу для профиля (None - получить не удалось). По убыванию надёжности:
      1. публичная группа - https://t.me/<username>;
      2. уже существующая пригласительная ссылка чата (get_chat отдаёт её админам);
      3. новая пригласительная ссылка (нужно право админа «Приглашать пользователей»);
         create_chat_invite_link, а не export: export ОТОЗВАЛ бы прежнюю основную ссылку группы;
      4. приватная супергруппа без доступной ссылки - https://t.me/c/<id>/1: работает для
         участников (а игрок - участник), посторонним не откроется.
    Любой сбой только логируется - привязка группы из-за ссылки ломаться не должна.
    """
    chat = None
    try:
        chat = await bot.get_chat(chat_id)
    except Exception as e:  # noqa: BLE001
        logger.info("Ссылка на группу %s: get_chat не удался: %s", chat_id, e)

    if chat is not None:
        username = getattr(chat, "username", None)
        if isinstance(username, str) and username:
            return f"https://t.me/{username}"
        invite = getattr(chat, "invite_link", None)
        if isinstance(invite, str) and invite:
            return invite

    try:
        created = await bot.create_chat_invite_link(chat_id, name="Solo Leveling")
        url = getattr(created, "invite_link", None)
        if isinstance(url, str) and url:
            return url
    except Exception as e:  # noqa: BLE001
        logger.info("Ссылка на группу %s: создать пригласительную ссылку не удалось: %s", chat_id, e)

    raw = str(chat_id)
    if raw.startswith("-100") and raw[4:].isdigit():
        return f"https://t.me/c/{raw[4:]}/1"
    return None


async def refresh_group_link(bot: Bot, user_id: int, group_id: int) -> str | None:
    """Запрашивает ссылку на группу и сохраняет её, если группа игрока за это время не сменилась."""
    link = await resolve_group_link(bot, group_id)
    if link:
        await db.set_group_link(user_id, group_id, link)
    return link


def render_profile_text(
    user: dict,
    quest_done_today: bool = False,
    bonus_claimed_today: bool = False,
    history_focus_keys: set[str] | None = None,
    eased_today: bool = False,
) -> str:
    level, xp_into_level, xp_needed = level_from_total_xp(user["xp"])
    streak = user["streak"]

    header = (
        "『Профиль Игрока』\n\n"
        f"🆔 {html.escape(display_name(user))} · #<code>{player_code(user)}</code>\n"
        f"🏆 Уровень: {level} ({xp_into_level}/{xp_needed} XP)\n"
        f"{streak_emoji(user)} Серия: {streak} {ru_days(streak)}"
    )

    # Блок настроек (время испытаний + группа) - сразу под статистикой; ниже него остановка
    # Системы и штраф, а самыми нижними идут отметки о выполненном квесте.
    footer = settings_block(user)

    # Дисциплины в профиле показываются в два приоритета (см. описание задачи):
    # Показываем только "нужные" дисциплины: 1) отслеживаемые сейчас (всегда,
    # даже с 0) и 2) не отслеживаемые сейчас, но с историей прогресса (см.
    # Database.get_focus_keys_with_history). Порядок при этом НЕ группируется
    # по приоритету - используется естественный порядок FOCUS_OPTIONS
    # (сначала физические дисциплины, потом интеллектуальные), как и было
    # раньше в профиле. Дисциплины без отслеживания и без единой активности
    # не показываются вовсе.
    tracked_keys = get_tracked_focus_keys(user)
    history_keys = set(history_focus_keys or ())
    visible_keys = [k for k in FOCUS_OPTIONS if k in tracked_keys or k in history_keys]

    # Отслеживаемые сейчас дисциплины выделяются жирным - так сразу видно, какие
    # из показанных строк "живые", а какие остались только как история прогресса
    # по дисциплинам, которые игрок уже убрал через /change_focus.
    stat_lines: list[str] = [focus_stat_line(k, user, bold=(k in tracked_keys)) for k in visible_keys]

    stats = (
        "\n".join(stat_lines)
        if stat_lines
        else "Пока нет отслеживаемых дисциплин - выбери их через /change_focus."
    )

    text = f"{header}\n\n{stats}"

    # Порядок блоков под статистикой: 1) блок настроек (время испытаний и группа),
    # 2) подпись о штрафе, 3) отметки о выполнении сегодняшнего квеста (пропадают сами, как
    # только диспетчер создаст новое испытание на следующий день), 4) САМЫЙ КОНЕЦ - строка о
    # заморозке Системы (/stop или автозаморозка): она держится, пока игрок не наберёт /start
    # (см. handlers/start.py::cmd_start, там же снимается is_stopped) - до этого момента
    # ежедневные испытания ему не создаются (см. Database.get_users_by_time).
    tail: list[str] = []
    penalty_text = penalty_block(user)
    if penalty_text:
        tail.append(penalty_text)

    done: list[str] = []
    if quest_done_today:
        done.append("✅ Вы выполнили сегодняшний квест.")
        if eased_today:
            # Сложность понижена: секретного испытания в этот день нет (bonus_claimed всегда 0).
            done.append(tx.EASED_NOTE)
        if bonus_claimed_today:
            done.append("✅ Вы завершили секретное испытание.")

    text += f"\n\n{footer}"
    if tail:
        text += "\n\n" + "\n".join(tail)
    if done:
        text += "\n\n" + "\n".join(done)
    if user.get("is_stopped"):
        text += f"\n\n{SYSTEM_FROZEN_LINE}"
    return text


async def clear_failure_message(bot: Bot, user: dict):
    """
    Удаляет уведомление о провале испытания (если оно ещё в чате). Вызывается:
      * планировщиком через settings.failure_message_ttl_minutes (5 минут) после отправки -
        см. scheduler.cleanup_failure_messages;
      * диспетчером при выдаче нового ежедневного квеста (раньше срока), чтобы уведомления
        не копились в чате.
    Подпись о штрафе в самом профиле (penalty_block) при этом НЕ трогается - она держится по
    penalty_until независимо от уведомления.

    Запись о сообщении снимается, когда его больше нет (удалено, уже удалено игроком, слишком
    старое, бот заблокирован). При ВРЕМЕННОМ сбое (сеть, flood-control, 5xx) запись остаётся -
    следующий тик планировщика попробует снова, иначе уведомление застряло бы в чате навсегда.
    """
    if not user.get("failure_message_id"):
        return
    chat_id = user.get("failure_chat_id") or user["user_id"]
    try:
        await bot.delete_message(chat_id, user["failure_message_id"])
    except (TelegramRetryAfter, TelegramNetworkError, TelegramServerError) as e:
        logger.info("Не удалось удалить уведомление о провале %s (повторю позже): %s", user["user_id"], e)
        return
    except Exception as e:
        logger.info("Не удалось удалить уведомление о провале %s: %s", user["user_id"], e)
    await db.clear_failure_message(user["user_id"])


def _is_profile_stale(user: dict, lookahead_hours: float = 0) -> bool:
    """
    True, если сообщению профиля пора обновиться: ему уже >= (profile_edit_window_hours -
    profile_refresh_buffer_hours - lookahead_hours) часов. Telegram не даёт ни
    редактировать, ни удалять сообщение старше окна (48 ч), поэтому профиль нужно
    пересоздать ДО границы, пока старое ещё можно удалить.

    lookahead_hours - "взгляд вперёд": диспетчер квестов вызывает проверку раз в сутки,
    и если не пересоздать профиль сейчас, то к следующей проверке он может уже
    перейти границу. С lookahead = 24 профиль гарантированно доживает до следующей
    выдачи моложе (окно - запас).
    """
    # Возраст неизвестен (профиль создан до появления колонки profile_created_at или
    # значение испорчено) - считаем профиль устаревшим: один раз пересоздаём и
    # дальше возраст известен. Раньше здесь был False, и такой профиль не
    # обновлялся НИКОГДА - после 48 ч он переставал редактироваться и дублировался.
    created_at = user.get("profile_created_at")
    if not created_at:
        return True
    try:
        created = datetime.fromisoformat(created_at)
    except (TypeError, ValueError):
        return True
    threshold_hours = (
        settings.profile_edit_window_hours - settings.profile_refresh_buffer_hours - lookahead_hours
    )
    return datetime.utcnow() - created >= timedelta(hours=max(threshold_hours, 0))


# Блокировки на игрока: все операции, меняющие/пересоздающие сообщение профиля,
# выполняются строго по очереди. Без этого, например, минутная джоба таймера
# штрафа и ввод подхода игроком (оба зовут sync_profile_message) могли бы
# одновременно прийти к выводу "профиля нет/он пропал" и создать два профиля.
_profile_locks: dict[int, asyncio.Lock] = {}


def _profile_lock(user_id: int) -> asyncio.Lock:
    lock = _profile_locks.get(user_id)
    if lock is None:
        lock = _profile_locks[user_id] = asyncio.Lock()
    return lock


async def _build_profile_text(user: dict) -> str:
    user_id = user["user_id"]
    latest_challenge = await db.get_latest_challenge(user_id)
    quest_done_today = bool(
        latest_challenge and latest_challenge["status"] in ("completed", "completed_with_photo")
    )
    bonus_claimed_today = bool(quest_done_today and latest_challenge.get("bonus_claimed"))
    eased_today = bool(quest_done_today and latest_challenge.get("eased"))
    history_focus_keys = await db.get_focus_keys_with_history(user_id)
    return render_profile_text(
        user, quest_done_today, bonus_claimed_today, history_focus_keys, eased_today=eased_today
    )


async def _build_view(user: dict, notice: str | None = None):
    """Что сейчас должно быть в сообщении профиля: открытый экран параметров или сводка."""
    screen = params.active_screen(user)
    if screen:
        return params.render(user, screen, notice)
    return await _build_profile_text(user), kb.profile_settings_kb()


def _is_message_gone(error_text: str) -> bool:
    """
    True, если текст ошибки Telegram означает, что сообщение профиля больше не
    существует или не может быть отредактировано (удалено игроком, слишком
    старое и т.п.) - то есть единственный выход - прислать профиль заново.
    """
    t = error_text.lower()
    return (
        "message to edit not found" in t
        or "message can't be edited" in t
        or "message_id_invalid" in t
        or "message identifier is not specified" in t
    )


# Исход попыток отредактировать профиль на месте.
_EDIT_OK = "ok"  # отредактировано (или текст не изменился)
_EDIT_GONE = "gone"  # все попытки провалились, сообщения больше нет/не редактируется
_EDIT_FAILED = "failed"  # временный сбой/прочее - переотправлять НЕ нужно
_EDIT_FORBIDDEN = "forbidden"  # бот заблокирован игроком - ни edit, ни resend не помогут


async def _edit_in_place(bot: Bot, user: dict, text: str, markup) -> str:
    """
    Редактирует сообщение профиля на месте, делая не меньше
    settings.profile_retry_attempts (минимум 3) попыток, и возвращает один из
    _EDIT_*. Исход определяется ПОСЛЕДНЕЙ попыткой: если сообщение пропало
    только на третьей попытке, а на первых двух был сетевой сбой - всё равно
    "gone", потому что именно это состояние актуально сейчас.
    """
    attempts = max(3, settings.profile_retry_attempts)
    outcome = _EDIT_FAILED
    for attempt in range(1, attempts + 1):
        try:
            await bot.edit_message_text(
                text,
                chat_id=user["profile_chat_id"],
                message_id=user["profile_message_id"],
                reply_markup=markup,
            )
            return _EDIT_OK
        except TelegramForbiddenError:
            return _EDIT_FORBIDDEN
        except TelegramRetryAfter as e:
            outcome = _EDIT_FAILED
            logger.info("Профиль %s: flood-control, попытка %s/%s", user["user_id"], attempt, attempts)
            if attempt < attempts:
                await asyncio.sleep(
                    max(settings.profile_edit_retry_interval_seconds,
                        min(float(e.retry_after) + 0.5, RETRY_AFTER_CAP_SECONDS))
                )
            continue
        except TelegramBadRequest as e:
            if "message is not modified" in str(e).lower():
                return _EDIT_OK  # текст не изменился с прошлого раза - это нормально
            outcome = _EDIT_GONE if _is_message_gone(str(e)) else _EDIT_FAILED
            logger.info("Профиль %s: edit, попытка %s/%s не удалась: %s", user["user_id"], attempt, attempts, e)
        except Exception as e:
            outcome = _EDIT_FAILED
            logger.info("Профиль %s: edit, попытка %s/%s не удалась: %s", user["user_id"], attempt, attempts, e)

        if attempt < attempts:
            await asyncio.sleep(settings.profile_edit_retry_interval_seconds)
    return outcome


async def _unpin_all(bot: Bot, chat_id: int, fallback_message_id: int | None = None) -> None:
    """
    Открепляет ВСЕ закреплённые сообщения в чате (а не только прошлый профиль):
    перед отправкой нового профиля в закрепе не должно оставаться ничего
    лишнего. Если массовое открепление не удалось даже с повторами - пробуем
    хотя бы открепить прошлый профиль по id. Ошибки только логируются: на
    отправку нового профиля это не должно влиять.
    """
    attempts = max(3, settings.profile_retry_attempts)
    try:
        await call_with_retries(
            lambda: bot.unpin_all_chat_messages(chat_id),
            attempts=attempts,
            delay=settings.profile_retry_delay_seconds,
            what=f"открепление всех сообщений {chat_id}",
        )
        return
    except Exception as e:
        logger.warning("Не удалось открепить все сообщения в чате %s: %s", chat_id, e)

    if fallback_message_id:
        try:
            await call_with_retries(
                lambda: bot.unpin_chat_message(chat_id, message_id=fallback_message_id),
                attempts=attempts,
                delay=settings.profile_retry_delay_seconds,
                what=f"открепление профиля {chat_id}",
            )
        except Exception as e:
            logger.warning("Не удалось открепить прежний профиль %s: %s", chat_id, e)


async def _delete_message_with_retries(bot: Bot, chat_id: int, message_id: int) -> bool:
    """Удаляет сообщение с повторами. 'Уже удалено' считается успехом. True - сообщения больше нет."""

    async def _delete():
        try:
            await bot.delete_message(chat_id, message_id)
        except TelegramBadRequest as e:
            if "message to delete not found" in str(e).lower():
                return
            raise

    try:
        await call_with_retries(
            _delete,
            attempts=max(3, settings.profile_retry_attempts),
            delay=settings.profile_retry_delay_seconds,
            what=f"удаление сообщения {message_id}",
        )
        return True
    except Exception as e:
        logger.warning("Не удалось удалить сообщение %s в чате %s: %s", message_id, chat_id, e)
        return False


async def _replace_profile(bot: Bot, user: dict, text: str, markup) -> bool:
    """
    Единственная точка, где отправляется НОВОЕ сообщение профиля. Вызывать
    только под _profile_lock(user_id). Порядок:

      1. открепить все закреплённые сообщения чата;
      2. отправить новый профиль (с повторами; без звука - пересоздание
         профиля само по себе не повод для пуша);
      3. записать его id в БД и закрепить (служебное "бот закрепил сообщение"
         удаляет хендлер on_pin_service_message);
      4. удалить прежнее сообщение профиля.

    Если отправка нового сообщения не удалась даже с повторами - прежнее
    сообщение НЕ удаляется (у игрока остаётся хоть какой-то профиль), его
    закреп восстанавливается по возможности, возвращается False.
    """
    user_id = user["user_id"]
    chat_id = user_id  # профиль всегда живёт в личке с игроком
    old_chat_id = user.get("profile_chat_id") or chat_id
    old_message_id = user.get("profile_message_id")
    attempts = max(3, settings.profile_retry_attempts)

    await _unpin_all(bot, chat_id, fallback_message_id=old_message_id)

    try:
        msg = await call_with_retries(
            lambda: bot.send_message(chat_id, text, reply_markup=markup, disable_notification=True),
            attempts=attempts,
            delay=settings.profile_retry_delay_seconds,
            what=f"отправка профиля {user_id}",
        )
    except Exception as e:
        logger.warning("Не удалось отправить сводку профиля %s: %s", user_id, e)
        if old_message_id:
            try:
                await bot.pin_chat_message(old_chat_id, old_message_id, disable_notification=True)
            except Exception:
                pass
        return False

    await db.set_profile_message(user_id, chat_id, msg.message_id)

    try:
        await call_with_retries(
            lambda: bot.pin_chat_message(chat_id, msg.message_id, disable_notification=True),
            attempts=attempts,
            delay=settings.profile_retry_delay_seconds,
            what=f"закрепление профиля {user_id}",
        )
    except Exception as e:
        logger.info("Не удалось закрепить сводку профиля %s: %s", user_id, e)

    if old_message_id and (old_chat_id, old_message_id) != (chat_id, msg.message_id):
        await _delete_message_with_retries(bot, old_chat_id, old_message_id)
    return True


async def sync_profile_message(bot: Bot, user_id: int, notice: str | None = None):
    """
    Обновляет закреплённую сводку профиля лёгким edit'ом НА МЕСТЕ. Используется
    для всех автоматических обновлений (испытание завершено/просрочено/группа
    привязана, таймер штрафа и т.п.).

    Не меньше 3 попыток edit (см. _edit_in_place). Если ВСЕ они провалились
    потому, что сообщения профиля больше нет или оно не редактируется - профиль
    переотправляется (см. _replace_profile). При временных сбоях и блокировке
    бота ничего не пересоздаётся: актуальный текст подтянется при следующем
    вызове.

    Если сообщения профиля ещё нет вообще (первая регистрация) - создаёт его.
    """
    async with _profile_lock(user_id):
        user = await db.get_user(user_id)
        if not user:
            return
        text, markup = await _build_view(user, notice)

        if not user.get("profile_message_id"):
            await _replace_profile(bot, user, text, markup)
            return

        result = await _edit_in_place(bot, user, text, markup)
        if result == _EDIT_GONE:
            logger.warning(
                "Профиль %s: сообщения больше нет или оно не редактируется "
                "(после всех попыток) - переотправляю.", user_id
            )
            await _replace_profile(bot, user, text, markup)
        elif result == _EDIT_FAILED:
            logger.info("Профиль %s: не удалось обновить (НЕ пересоздаю, попробую в следующий раз)", user_id)
        elif result == _EDIT_FORBIDDEN:
            logger.info("Профиль %s: бот заблокирован игроком, обновление пропущено", user_id)


async def ensure_fresh_profile_message(bot: Bot, user_id: int):
    """
    Вызывается в момент выдачи ежедневного испытания (а также в слот, пропущенный из-за
    штрафа) и фоновой страховкой (scheduler.refresh_stale_profiles).

    Если профиль не доживёт до следующей выдачи моложе границы редактирования (см.
    _is_profile_stale с взглядом вперёд на сутки) - пересоздаёт его: новое сообщение
    появляется прямо перед карточкой квеста, старое удаляется. Иначе - лёгкий edit.
    При ежедневной выдаче это означает "новый профиль каждый день", а если игрок сам
    недавно вызвал /profile - профиль не трогается. Раз в двое суток нельзя:
    через 48 ч сообщение уже не удалить.
    """
    async with _profile_lock(user_id):
        await db.set_params_screen(user_id, None)
        user = await db.get_user(user_id)
        if not user:
            return
        if user.get("profile_message_id") and _is_profile_stale(
            user, lookahead_hours=settings.profile_dispatch_lookahead_hours
        ):
            text, markup = await _build_view(user)
            await _replace_profile(bot, user, text, markup)
            return

    await sync_profile_message(bot, user_id)


async def retire_profile_message(bot: Bot, user_id: int) -> bool:
    """
    Убирает профиль остановленного игрока (/stop или автостоп), не присылая ничего
    нового. Остановленному игроку квесты не приходят, значит и "естественного" момента
    для нового сообщения нет, а слать ему профиль в случайное время - спам. Но и оставить
    сообщение нельзя: через 48 ч его не удалить, и после возвращения (/start) в чате
    остались бы два профиля. Поэтому пока можно - профиль тихо удаляется (вместе с
    закрепом); при возвращении игрока /start создаст свежий.
    True - профиля в чате больше нет.
    """
    async with _profile_lock(user_id):
        user = await db.get_user(user_id)
        if not user or not user.get("is_stopped") or not user.get("profile_message_id"):
            return False
        chat_id = user.get("profile_chat_id") or user_id
        message_id = user["profile_message_id"]
        await _unpin_all(bot, chat_id, fallback_message_id=message_id)
        if not await _delete_message_with_retries(bot, chat_id, message_id):
            return False
        await db.clear_profile_message(user_id)
        return True


async def resend_profile_message(bot: Bot, user_id: int):
    """
    Принудительно пересоздаёт сводку профиля: открепляет всё закреплённое,
    присылает и закрепляет новое сообщение, удаляет старое.

    Используется командами /profile и /start - Telegram не даёт боту способа
    узнать, очистил ли пользователь историю чата локально (edit_message_text в
    этом случае "успешно" редактирует невидимое сообщение), поэтому единственный
    надёжный способ гарантировать видимость профиля по явному запросу -
    переслать его заново.
    """
    async with _profile_lock(user_id):
        await db.set_params_screen(user_id, None)
        user = await db.get_user(user_id)
        if not user:
            return
        text, markup = await _build_view(user)
        await _replace_profile(bot, user, text, markup)


async def open_params(bot: Bot, user_id: int, screen: str, notice: str | None = None):
    """Показывает экран параметров в сообщении профиля (и продлевает его срок жизни)."""
    await db.set_params_screen(user_id, screen, params.expires_at())
    await sync_profile_message(bot, user_id, notice)


async def close_params(bot: Bot, user_id: int):
    """Возвращает сводку профиля, если был открыт экран параметров."""
    user = await db.get_user(user_id)
    if not user or not user.get("params_screen"):
        return
    await db.set_params_screen(user_id, None)
    await sync_profile_message(bot, user_id)
