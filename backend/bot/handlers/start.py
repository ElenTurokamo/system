import logging

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, Message

from bot import challenge_render
from bot import guide
from bot import keyboards as kb
from bot import messages as tx
from bot import onboarding
from bot import params
from bot import profile
from bot.config import settings, time_of_day_label
from bot.database import db
from bot.registration import finish_registration
from bot.registration import advance_step as _advance_step
from bot.registration import show_step as _show_step
from bot.utils import cancel_scheduled_delete, send_command_message

logger = logging.getLogger(__name__)

router = Router(name="start")


def _input_field(user: dict | None) -> str | None:
    """Какое число сейчас ждём от игрока: "height", "weight" или None."""
    if not user:
        return None
    step = user.get("reg_state")
    if step == "done":
        step = params.active_screen(user)
    return step if step in ("height", "weight") else None


class PhysicalInputFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        # Команды (/stop, /help...) должны доходить до своих хендлеров.
        if message.text.startswith("/"):
            return False
        return _input_field(await db.get_user(message.from_user.id)) is not None


async def _close_step(bot: Bot, user_id: int) -> None:
    """Закрывает текущее служебное сообщение без открытия следующего шага."""
    user = await db.get_user(user_id)
    if user and user.get("last_reg_message_id"):
        try:
            await bot.delete_message(user_id, user["last_reg_message_id"])
        except Exception:
            pass
        await db.set_last_reg_message(user_id, None)


@router.message(CommandStart())
async def cmd_start(message: Message, bot: Bot):
    user = await db.create_user_if_missing(
        message.from_user.id, message.from_user.username or "", message.from_user.first_name or ""
    )

    if user["reg_state"] == "done":
        # Явный повторный /start - помимо обычного показа профиля/испытания,
        # это ещё и штатный способ снять остановку Системы, поставленную
        # командой /stop (см. cmd_stop ниже) - другого способа возобновить
        # рассылку ежедневных испытаний у игрока нет.
        resumed = bool(user.get("is_stopped"))
        if resumed:
            await db.set_stopped(message.from_user.id, False)
            # Если Система была остановлена автоматически (провалов подряд >=
            # порога), игрок начинает с чистого листа. Ручной /stop после
            # одного провала счётчик не обнуляет - иначе это лазейка.
            if (user.get("consecutive_failures") or 0) >= settings.auto_stop_after_failures:
                await db.reset_failures(message.from_user.id)

        # Никаких информационных сообщений - только сама суть: закреплённый профиль
        # и (если сегодняшнее испытание ещё не завершено) трекер испытания дня.
        # Оба пересылаются новым сообщением, а не редактируются на месте, т.к. /start -
        # явный запрос пользователя и старые сообщения могут быть скрыты у него в чате
        # (например, после очистки истории).
        await profile.resend_profile_message(bot, message.from_user.id)

        active_challenge = await db.get_active_challenge(message.from_user.id)
        if active_challenge:
            await challenge_render.resend_challenge_message(bot, active_challenge["id"])

        if resumed:
            # Штраф за провал при этом не снимается: пока он действует, новые
            # испытания не выдаются (см. bot/dispatch.py).
            fresh = await db.get_user(message.from_user.id)
            if db.is_penalty_active(fresh):
                resume_text = (
                    "Система возобновлена ✅ Новые испытания начнут приходить "
                    "после снятия ограничений."
                )
            else:
                resume_text = "Система возобновлена ✅ Ежедневные испытания снова будут приходить."
            await send_command_message(bot, message.chat.id, "stop", resume_text)
        return

    # Первый запуск: PDF-гайд приходит один раз и ВЫШЕ первого шага регистрации
    # (шаг с кнопками остаётся последним сообщением в чате). Сбой гайда регистрацию не ломает.
    await guide.send_registration_guide(bot, message.from_user.id)

    await db.set_reg_state(message.from_user.id, "time_of_day")
    user = await db.get_user(message.from_user.id)
    text, markup = onboarding.render(user, "time_of_day", [], intro=tx.registration_welcome())
    await _advance_step(bot, message.from_user.id, text, markup)


@router.message(Command("change_time"))
async def cmd_change_time(message: Message, bot: Bot):
    user = await db.get_user(message.from_user.id)
    if not user or user["reg_state"] != "done":
        await send_command_message(bot, message.chat.id, "change_time", "Сначала пройди регистрацию: /start")
        return

    text = "Во сколько присылать ежедневное испытание?"
    await _advance_step(bot, message.from_user.id, text, kb.time_of_day_kb())


@router.message(Command("change_focus"))
async def cmd_change_focus(message: Message, bot: Bot):
    user = await db.get_user(message.from_user.id)
    if not user or user["reg_state"] != "done":
        await send_command_message(bot, message.chat.id, "change_focus", "Сначала пройди регистрацию: /start")
        return

    selected = await db.get_focuses(message.from_user.id)
    text = (
        "Выбери дисциплины, которые Система будет тебе предлагать. "
        "Когда закончишь — нажми «Готово»."
    )
    await _advance_step(bot, message.from_user.id, text, kb.focus_select_kb(selected))


@router.callback_query(F.data.startswith("time:"))
async def on_time_chosen(call: CallbackQuery, bot: Bot):
    time_key = call.data.split(":", 1)[1]
    user = await db.get_user(call.from_user.id)
    await db.set_time_of_day(call.from_user.id, time_key)

    if user and user["reg_state"] == "done":
        # Это смена настроек командой /change_time, а не первичная регистрация.
        # Профиль пересобирается сразу же (editing на месте), т.к. строка
        # "Время испытаний" в нём должна отражать актуальное значение, не
        # дожидаясь следующего автоматического обновления профиля.
        await _close_step(bot, call.from_user.id)
        await profile.sync_profile_message(bot, call.from_user.id)
        await call.answer(f"Время обновлено: {time_of_day_label(time_key)} ✅")
        return

    await _show_step(bot, call.from_user.id, "focus")
    await call.answer()


@router.callback_query(F.data.startswith("focus_toggle:"))
async def on_focus_toggle(call: CallbackQuery):
    # Тоггл чекбоксов не переводит на следующий шаг — просто обновляем клавиатуру на месте
    focus_key = call.data.split(":", 1)[1]
    selected = await db.toggle_focus(call.from_user.id, focus_key)
    user = await db.get_user(call.from_user.id)
    back = "reg_back:focus" if user and user.get("reg_state") == "focus" else None
    await call.message.edit_reply_markup(reply_markup=kb.focus_select_kb(selected, back=back))
    await call.answer()


@router.callback_query(F.data == "focus_done")
async def on_focus_done(call: CallbackQuery, bot: Bot):
    selected = await db.get_focuses(call.from_user.id)
    if not selected:
        await call.answer("Выбери хотя бы одно направление!", show_alert=True)
        return

    user = await db.get_user(call.from_user.id)
    if user and user["reg_state"] == "done":
        # Это смена настроек командой /change_focus, а не первичная регистрация.
        # Профиль перерисовывается сразу же: новая/снятая дисциплина должна
        # появиться или уйти из списка "первого приоритета" в тот же момент,
        # а не после следующего автоматического обновления.
        await _close_step(bot, call.from_user.id)
        await profile.sync_profile_message(bot, call.from_user.id)
        await call.answer("Дисциплины обновлены ✅")
        return

    await _show_step(bot, call.from_user.id, "gender")
    await call.answer()


@router.callback_query(F.data.startswith("reg_back:"))
async def on_registration_back(call: CallbackQuery, bot: Bot):
    current = call.data.split(":", 1)[1]
    user = await db.get_user(call.from_user.id)
    previous = onboarding.previous_step(current)
    # Сверка с текущим шагом: двойное нажатие не должно откатывать на два шага.
    if user and user.get("reg_state") == current and previous:
        await _show_step(bot, call.from_user.id, previous)
    await call.answer()


@router.callback_query(F.data.startswith("reg_keep:"))
async def on_registration_keep(call: CallbackQuery, bot: Bot):
    step = call.data.split(":", 1)[1]
    user = await db.get_user(call.from_user.id)
    saved = {"height": "height_cm", "weight": "weight_kg"}.get(step)
    if user and saved and user.get("reg_state") == step and user.get(saved) is not None:
        await _show_step(bot, call.from_user.id, onboarding.STEPS[onboarding.STEPS.index(step) + 1])
    await call.answer()


@router.callback_query(F.data == "group_instructions")
async def group_instructions(call: CallbackQuery, bot: Bot):
    user = await db.get_user(call.from_user.id)
    if user and user.get("reg_state") == "group":
        await _show_step(bot, call.from_user.id, "group", instructions=True)
    await call.answer()


@router.callback_query(F.data == "group_skip")
async def group_skip(call: CallbackQuery, bot: Bot):
    user = await db.get_user(call.from_user.id)
    if not user or user.get("reg_state") == "done":
        await call.answer()
        return
    missing = onboarding.first_missing_step(user, await db.get_focuses(call.from_user.id))
    if missing:
        await call.answer("Сначала заполни все данные.", show_alert=True)
        await _show_step(bot, call.from_user.id, missing)
        return
    await finish_registration(bot, call.from_user.id)
    await call.answer()


@router.callback_query(F.data.startswith("gender:"))
async def on_gender_chosen(call: CallbackQuery, bot: Bot):
    gender = call.data.split(":", 1)[1]
    user = await db.get_user(call.from_user.id)
    if gender not in ("male", "female") or not user or user.get("reg_state") not in ("gender", "done"):
        await call.answer()
        return
    await db.set_physical_profile(call.from_user.id, gender=gender)
    if user["reg_state"] == "done":
        await call.answer("Пол сохранён ✅")
        await profile.open_params(bot, call.from_user.id, "menu", "✅ Пол обновлён.")
        return
    await _show_step(bot, call.from_user.id, "height")
    await call.answer()


@router.message(F.chat.type == "private", F.text, PhysicalInputFilter())
async def on_physical_input(message: Message, bot: Bot):
    user_id = message.from_user.id
    user = await db.get_user(user_id)
    field = _input_field(user)
    # Ввод удаляется всегда - и верный, и ошибочный: ответ виден в самом экране.
    try:
        await message.delete()
    except Exception:
        pass
    if field is None:
        return

    value, error = params.parse_value(field, message.text)
    registering = user["reg_state"] != "done"
    if error:
        if registering:
            await _show_step(bot, user_id, field, notice=error)
        else:
            await profile.open_params(bot, user_id, field, error)
        return

    column = "height_cm" if field == "height" else "weight_kg"
    await db.set_physical_profile(user_id, **{column: value})
    if registering:
        await _show_step(bot, user_id, "weight" if field == "height" else "group")
    else:
        saved = "Рост обновлён" if field == "height" else "Вес обновлён"
        await profile.open_params(bot, user_id, "menu", f"✅ {saved}.")


@router.callback_query(F.data == "profile_params")
async def profile_params(call: CallbackQuery, bot: Bot):
    await db.set_params_offset(call.from_user.id, 0)  # из профиля меню открывается с начала
    await _open_screen(call, bot, "menu")


@router.callback_query(F.data.startswith("params:"))
async def on_params_navigation(call: CallbackQuery, bot: Bot):
    screen = call.data.split(":", 1)[1]
    if screen in ("prev", "next"):
        await _scroll_params(call, bot, -1 if screen == "prev" else 1)
        return
    if screen == "close":
        await call.answer()
        await db.set_params_screen(call.from_user.id, None)
        await profile.sync_profile_message(bot, call.from_user.id)
        return
    await _open_screen(call, bot, screen)


async def _scroll_params(call: CallbackQuery, bot: Bot, step: int) -> None:
    user = await db.get_user(call.from_user.id)
    if user:
        offset = ((user.get("params_offset") or 0) + step) % len(kb.PARAMS_ITEMS)
        await db.set_params_offset(call.from_user.id, offset)
    await _open_screen(call, bot, "menu")


@router.callback_query(F.data.startswith("params_time:"))
async def on_params_time_chosen(call: CallbackQuery, bot: Bot):
    """Быстрая смена времени из меню параметров - то же действие, что и /change_time."""
    time_key = call.data.split(":", 1)[1]
    user = await db.get_user(call.from_user.id)
    if time_key not in settings.time_slots or not user or user.get("reg_state") != "done":
        await call.answer()
        return
    await db.set_time_of_day(call.from_user.id, time_key)
    await call.answer(f"Время обновлено: {time_of_day_label(time_key)} ✅")
    await profile.open_params(bot, call.from_user.id, "menu", "✅ Время обновлено.")


async def _open_screen(call: CallbackQuery, bot: Bot, screen: str) -> None:
    user = await db.get_user(call.from_user.id)
    await call.answer()
    if user and user.get("reg_state") == "done" and screen in params.SCREENS:
        await profile.open_params(bot, call.from_user.id, screen)


@router.message(Command("stop"))
async def cmd_stop(message: Message, bot: Bot):
    """
    /stop - полностью останавливает Систему для игрока: ежедневные испытания
    больше не создаются и не рассылаются (см. db.get_users_by_time, которая
    пропускает пользователей с is_stopped=1 в bot/dispatch.py),
    пока игрок не введёт /start заново (см. cmd_start выше - там же снимается
    остановка).

    Подтверждение показывается ОТДЕЛЬНЫМ эфемерным сообщением ("Остановить
    Систему?" + Да/Нет), живущим по той же логике "одно сообщение на команду"
    + автоудаление, что и остальные ephemeral-ответы бота (см.
    utils.send_command_message). Сама команда /stop удаляется автоматически
    через DeleteCommandsMiddleware - отдельно чистить её тут не нужно.
    """
    user = await db.get_user(message.from_user.id)
    if not user or user["reg_state"] != "done":
        await send_command_message(bot, message.chat.id, "stop", "Сначала пройди регистрацию: /start")
        return

    if user.get("is_stopped"):
        await send_command_message(
            bot, message.chat.id, "stop", "Система уже остановлена. Набери /start, чтобы возобновить."
        )
        return

    await send_command_message(
        bot,
        message.chat.id,
        "stop",
        "Остановить Систему? Ежедневные испытания перестанут приходить, пока ты не наберёшь /start.",
        reply_markup=kb.confirm_stop_system_kb(message.from_user.id),
    )


@router.callback_query(F.data.startswith("stopsys_yes:"))
async def on_stop_system_confirmed(call: CallbackQuery):
    user_id = int(call.data.split(":")[1])
    if call.from_user.id != user_id:
        await call.answer()
        return

    await db.set_stopped(user_id, True)

    # Сегодняшнее испытание (если есть) закрывается статусом 'stopped' (не
    # штрафным - см. Database.stop_challenge) и убирается из чата: раз Система
    # остановлена, дальше отслеживать его нет смысла, а висящая карточка с
    # неактуальными кнопками только путала бы.
    active_challenge = await db.get_active_challenge(user_id)
    if active_challenge:
        await db.stop_challenge(active_challenge["id"])
        # Карточка, которая так и не дошла до игрока (сбой отправки, ждёт повторной
        # попытки - см. bot/dispatch.py), в статистику нулевым днём не попадает.
        if active_challenge.get("message_id"):
            await db.record_daily_stats(active_challenge["id"])
        # Предупреждение "до провала осталось..." после остановки Системы неактуально.
        await challenge_render.clear_warning_message(call.bot, active_challenge["id"])
        if active_challenge.get("message_id"):
            try:
                await call.bot.delete_message(user_id, active_challenge["message_id"])
            except Exception as e:
                logger.info("Не удалось удалить карточку испытания при /stop %s: %s", user_id, e)

    # Профиль редактируется на месте - is_stopped уже выставлен выше, поэтому
    # render_profile_text сама добавит строку об остановке после всех статов.
    await profile.sync_profile_message(call.bot, user_id)

    # Подтверждение получено - эфемерное сообщение больше не нужно, не ждём
    # истечения таймера автоудаления.
    cancel_scheduled_delete(call.message.chat.id, call.message.message_id)
    try:
        await call.message.delete()
    except Exception:
        pass

    await call.answer("Система остановлена.")


@router.callback_query(F.data.startswith("stopsys_no:"))
async def on_stop_system_declined(call: CallbackQuery):
    user_id = int(call.data.split(":")[1])
    if call.from_user.id != user_id:
        await call.answer()
        return

    cancel_scheduled_delete(call.message.chat.id, call.message.message_id)
    try:
        await call.message.delete()
    except Exception:
        pass

    await call.answer()
