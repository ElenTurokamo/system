import logging

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, Message
from aiogram.fsm.context import FSMContext

from bot import challenge_render
from bot import guide
from bot import keyboards as kb
from bot import messages as tx
from bot import profile
from bot.config import FOCUS_OPTIONS, settings, time_of_day_label
from bot.database import db
from bot.registration import finish_registration
from bot.utils import cancel_scheduled_delete, send_command_message
from bot.states import ProfileSettings

logger = logging.getLogger(__name__)

router = Router(name="start")


class PhysicalInputFilter(BaseFilter):
    async def __call__(self, message: Message, state: FSMContext) -> bool:
        current_state = await state.get_state()
        if current_state in (ProfileSettings.entering_height.state, ProfileSettings.entering_weight.state):
            return True
        user = await db.get_user(message.from_user.id)
        return bool(user and user.get("reg_state") in ("height", "weight"))

GROUP_INSTRUCTIONS = (
    "\n\n— Как привязать группу —\n"
    "1. Создай группу в Telegram (или используй существующую).\n"
    "2. Добавь этого бота в группу как участника.\n"
    "3. Бот попытается определить группу автоматически. Если этого не произошло — "
    "напиши в группе команду /bind_group.\n"
    "4. Убедись, что у бота есть право отправлять сообщения (и фото) в группе."
)


async def _advance_step(bot: Bot, user_id: int, text: str, reply_markup=None) -> None:
    """Удаляет предыдущее служебное сообщение (шаг регистрации/настроек) и отправляет следующее."""
    user = await db.get_user(user_id)
    if user and user.get("last_reg_message_id"):
        try:
            await bot.delete_message(user_id, user["last_reg_message_id"])
        except Exception:
            pass

    msg = await bot.send_message(user_id, text, reply_markup=reply_markup)
    await db.set_last_reg_message(user_id, msg.message_id)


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

    text = (
        f"{tx.registration_welcome()}\n\n"
        "Во сколько ты хочешь, чтобы Система активировала ежедневное испытание?"
    )
    await _advance_step(bot, message.from_user.id, text, kb.time_of_day_kb())
    await db.set_reg_state(message.from_user.id, "time_of_day")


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

    await db.set_reg_state(call.from_user.id, "focus")
    text = (
        f"Время испытаний: {time_of_day_label(time_key)} ✅\n\n"
        "Выбери направления, которые Система будет тебе предлагать "
        "(можно выбрать несколько). Когда закончишь — нажми «Готово»."
    )
    await _advance_step(bot, call.from_user.id, text, kb.focus_select_kb([]))
    await call.answer()


@router.callback_query(F.data.startswith("focus_toggle:"))
async def on_focus_toggle(call: CallbackQuery):
    # Тоггл чекбоксов не переводит на следующий шаг — просто обновляем клавиатуру на месте
    focus_key = call.data.split(":", 1)[1]
    selected = await db.toggle_focus(call.from_user.id, focus_key)
    await call.message.edit_reply_markup(reply_markup=kb.focus_select_kb(selected))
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

    labels = ", ".join(FOCUS_OPTIONS[f]["label"] for f in selected)
    await db.set_reg_state(call.from_user.id, "gender")
    await _advance_step(bot, call.from_user.id,
        f"Направления сохранены: {labels} ✅\n\nВыберите свой пол:",
        kb.gender_select_kb(None))
    await call.answer()


@router.callback_query(F.data == "group_instructions")
async def group_instructions(call: CallbackQuery):
    # Инструкции дописываются в то же самое сообщение, а не создают новое
    current_text = call.message.text or ""
    if GROUP_INSTRUCTIONS.strip() in current_text:
        await call.answer()
        return
    await call.message.edit_text(current_text + GROUP_INSTRUCTIONS, reply_markup=kb.group_binding_kb())
    await call.answer()


@router.callback_query(F.data == "group_skip")
async def group_skip(call: CallbackQuery, bot: Bot):
    user = await db.get_user(call.from_user.id)
    if not user or not all((user.get("gender"), user.get("height_cm"), user.get("weight_kg") is not None)):
        await call.answer("Сначала заполни пол, рост и вес.", show_alert=True)
        return
    await finish_registration(bot, call.from_user.id)
    await call.answer()


@router.callback_query(F.data.startswith("gender:"))
async def on_registration_gender(call: CallbackQuery, bot: Bot):
    gender = call.data.split(":", 1)[1]
    if gender not in ("male", "female"):
        await call.answer()
        return
    user = await db.get_user(call.from_user.id)
    if user and user.get("reg_state") == "done":
        await db.set_physical_profile(call.from_user.id, gender=gender)
        fresh = await db.get_user(call.from_user.id)
        await call.message.edit_text("Это ваши физические показатели\nВыберите параметр для редактирования",
                                     reply_markup=kb.physical_params_kb(fresh))
        await call.answer("Пол обновлён ✅")
        return
    await db.set_physical_profile(call.from_user.id, gender=gender)
    await db.set_reg_state(call.from_user.id, "height")
    await _advance_step(bot, call.from_user.id, "Введите свой рост в сантиметрах (например, 180).", None)
    await call.answer()


@router.message(F.chat.type == "private", F.text, PhysicalInputFilter())
async def on_registration_physical_input(message: Message, bot: Bot, state: FSMContext):
    current_state = await state.get_state()
    if current_state in (ProfileSettings.entering_height.state, ProfileSettings.entering_weight.state):
        try:
            value = float(message.text.strip().replace(",", "."))
        except ValueError:
            await message.answer("Введи корректное число.")
            return
        if current_state == ProfileSettings.entering_height.state:
            if not value.is_integer() or not 100 <= value <= 250:
                await message.answer("Рост должен быть целым числом от 100 до 250 см.")
                return
            await db.set_physical_profile(message.from_user.id, height_cm=int(value))
        else:
            if not 25 <= value <= 350:
                await message.answer("Вес должен быть от 25 до 350 кг.")
                return
            await db.set_physical_profile(message.from_user.id, weight_kg=round(value, 1))
        await state.clear()
        await profile.sync_profile_message(bot, message.from_user.id)
        return
    user = await db.get_user(message.from_user.id)
    if not user or user.get("reg_state") not in ("height", "weight"):

        return
    raw = message.text.strip().replace(",", ".")
    try:
        value = float(raw)
    except ValueError:
        await message.answer("Введи число. Например: 180.")
        return
    if user["reg_state"] == "height":
        if not 100 <= value <= 250 or not value.is_integer():
            await message.answer("Рост должен быть целым числом от 100 до 250 см.")
            return
        await db.set_physical_profile(message.from_user.id, height_cm=int(value))
        await db.set_reg_state(message.from_user.id, "weight")
        await _advance_step(bot, message.from_user.id, "Введите свой вес в килограммах (например, 70).", None)
        return
    if not 25 <= value <= 350:
        await message.answer("Вес должен быть от 25 до 350 кг.")
        return
    await db.set_physical_profile(message.from_user.id, weight_kg=round(value, 1))
    await db.set_reg_state(message.from_user.id, "group")
    text = ("Физические показатели сохранены ✅\n\nПоследний шаг: привяжи бота к группе, "
            "чтобы прогресс публиковался там. Это можно сделать сейчас или позже командой /bind_group.")
    await _advance_step(bot, message.from_user.id, text, kb.group_binding_kb())


@router.callback_query(F.data == "profile_params")
async def profile_params(call: CallbackQuery):
    user = await db.get_user(call.from_user.id)
    if not user:
        await call.answer()
        return
    await call.message.edit_text("Это ваши физические показатели\nВыберите параметр для редактирования",
                                 reply_markup=kb.physical_params_kb(user))
    await call.answer()


@router.callback_query(F.data == "param_back")
async def profile_params_back(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await profile.sync_profile_message(call.bot, call.from_user.id)
    await call.answer()


@router.callback_query(F.data == "param_gender")
async def profile_gender_menu(call: CallbackQuery):
    user = await db.get_user(call.from_user.id)
    await call.message.edit_text("Выберите свой пол", reply_markup=kb.gender_select_kb(user.get("gender") if user else None))
    await call.answer()


@router.callback_query(F.data.in_({"param_height", "param_weight"}))
async def profile_numeric_prompt(call: CallbackQuery, state: FSMContext):
    field = "height" if call.data == "param_height" else "weight"
    await state.set_state(ProfileSettings.entering_height if field == "height" else ProfileSettings.entering_weight)
    user = await db.get_user(call.from_user.id)
    await call.message.edit_text(
        f"Введите свой {'рост в сантиметрах' if field == 'height' else 'вес в килограммах'}",
        reply_markup=kb.physical_params_kb(user, active=field),
    )
    await call.answer()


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
