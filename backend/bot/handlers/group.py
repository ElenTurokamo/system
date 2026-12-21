import logging

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import ChatMemberUpdated, Message

from bot import profile
from bot.database import db
from bot.registration import show_step

logger = logging.getLogger(__name__)

router = Router(name="group")


async def _bind(bot: Bot, user_id: int, group_id: int) -> str | None:
    """
    Привязывает группу к игроку. None - игрока нет (не нажимал /start); "done" - регистрация
    завершена (раньше или сейчас); "pending" - группа сохранена, но данные ещё не все.
    """
    user = await db.get_user(user_id)
    if not user:
        return None

    # Ссылка на группу нужна строке «Группа» профиля. Старая ссылка (прежней группы) при
    # смене группы сбрасывается внутри set_group, новая подтягивается сразу после привязки.
    await db.set_group(user_id, group_id)
    try:
        await profile.refresh_group_link(bot, user_id, group_id)
    except Exception as e:  # noqa: BLE001 - ссылка не должна ломать привязку группы
        logger.warning("Не удалось получить ссылку на группу %s (игрок %s): %s", group_id, user_id, e)

    if user["reg_state"] == "done":
        await profile.sync_profile_message(bot, user_id)
        return "done"

    # На шаге группы это завершит регистрацию; на более ранних - игрок продолжит с того же
    # места. Сбой лички (бот заблокирован) не должен лишать группу ответа.
    try:
        await show_step(bot, user_id, user["reg_state"], notice="✅ Группа привязана. Осталось заполнить данные.")
    except Exception as e:  # noqa: BLE001
        logger.warning("Не удалось обновить шаг регистрации игрока %s: %s", user_id, e)
    fresh = await db.get_user(user_id)
    return "done" if fresh["reg_state"] == "done" else "pending"


PENDING_TEXT = (
    "『Система』 Группа сохранена. Регистрация ещё не завершена: "
    "заполни оставшиеся данные в личном чате с ботом."
)


@router.my_chat_member(F.chat.type.in_({"group", "supergroup"}))
async def on_bot_added_to_group(event: ChatMemberUpdated, bot: Bot):
    """
    Срабатывает, когда меняется статус бота в группе.
    Если бота только что добавили (был left/kicked -> стал member/administrator),
    привязываем группу к пользователю, который это сделал.
    """
    old_status = event.old_chat_member.status
    new_status = event.new_chat_member.status
    just_added = old_status in ("left", "kicked") and new_status in ("member", "administrator")
    if not just_added:
        return

    adder_id = event.from_user.id
    result = await _bind(bot, adder_id, event.chat.id)

    if result == "pending":
        await bot.send_message(event.chat.id, PENDING_TEXT)
    elif result:
        await bot.send_message(
            event.chat.id,
            "『Система』 Группа привязана к профилю Игрока. Здесь будет публиковаться прогресс.",
        )
    else:
        await bot.send_message(
            event.chat.id,
            "Не удалось привязать группу автоматически: сначала пройдите регистрацию "
            "у бота в личных сообщениях (/start), затем повторите добавление в группу "
            "или используйте команду /bind_group здесь.",
        )


@router.message(Command("bind_group"), F.chat.type.in_({"group", "supergroup"}))
async def cmd_bind_group(message: Message, bot: Bot):
    result = await _bind(bot, message.from_user.id, message.chat.id)
    if result == "pending":
        await message.answer(PENDING_TEXT)
    elif result:
        await message.answer(
            "『Система』 Группа привязана к твоему профилю. Прогресс будет публиковаться здесь."
        )
    else:
        await message.answer(
            "Сначала пройди регистрацию в личных сообщениях с ботом (/start), "
            "затем повтори команду здесь."
        )


@router.message(Command("group_id"), F.chat.type.in_({"group", "supergroup"}))
async def cmd_group_id(message: Message):
    await message.answer(f"ID этой группы: <code>{message.chat.id}</code>")
