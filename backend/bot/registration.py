"""
Ход регистрации: переходы между шагами и её завершение.

Правило: регистрация завершается только когда собраны все данные игрока (время, направления,
пол, рост, вес). Группа необязательна, и её привязка раньше времени регистрацию не завершает.
"""
from aiogram import Bot

from bot import guide
from bot import onboarding
from bot import profile
from bot.database import db


async def advance_step(bot: Bot, user_id: int, text: str, reply_markup=None) -> None:
    """Удаляет предыдущее служебное сообщение (шаг регистрации/настроек) и отправляет следующее."""
    user = await db.get_user(user_id)
    if user and user.get("last_reg_message_id"):
        try:
            await bot.delete_message(user_id, user["last_reg_message_id"])
        except Exception:
            pass

    msg = await bot.send_message(user_id, text, reply_markup=reply_markup)
    await db.set_last_reg_message(user_id, msg.message_id)


async def show_step(bot: Bot, user_id: int, step: str, notice: str | None = None,
                    instructions: bool = False) -> None:
    """
    Показывает шаг регистрации, редактируя то же сообщение (без мигания чата).

    Дойти до шага группы можно только с полным набором данных: иначе игрок возвращается к
    первому незаполненному шагу. Если группа уже привязана, спрашивать о ней нечего -
    регистрация завершается.
    """
    user = await db.get_user(user_id)
    focuses = await db.get_focuses(user_id)
    if step == "group":
        missing = onboarding.first_missing_step(user, focuses)
        if missing:
            step = missing
        elif user.get("group_id"):
            await finish_registration(bot, user_id)
            return

    await db.set_reg_state(user_id, step)
    user = await db.get_user(user_id)
    text, markup = onboarding.render(user, step, focuses, notice, instructions)
    message_id = user.get("last_reg_message_id")
    if message_id:
        try:
            await bot.edit_message_text(text, chat_id=user_id, message_id=message_id, reply_markup=markup)
            return
        except Exception as e:  # noqa: BLE001
            if "message is not modified" in str(e).lower():
                return
    await advance_step(bot, user_id, text, markup)


async def finish_registration(bot: Bot, user_id: int):
    """
    Завершает регистрацию: убирает последний экран-шаг регистрации (если есть)
    и создаёт закреплённую сводку профиля.
    """
    await db.finish_registration(user_id)
    await guide.schedule_registration_guide_delete(bot, user_id)

    user = await db.get_user(user_id)
    if user and user.get("last_reg_message_id"):
        try:
            await bot.delete_message(user_id, user["last_reg_message_id"])
        except Exception:
            pass
        await db.set_last_reg_message(user_id, None)

    await profile.sync_profile_message(bot, user_id)
