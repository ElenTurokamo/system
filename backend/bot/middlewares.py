"""
Общие middleware бота.
"""
import logging
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import Message

from bot import profile
from bot.database import db

logger = logging.getLogger(__name__)


class DeleteCommandsMiddleware(BaseMiddleware):
    """
    Автоматически удаляет сообщение пользователя, если это команда (/start, /profile и т.п.),
    сразу после того как её обработал соответствующий хендлер. Работает для ВСЕХ команд
    сразу, включая будущие - не нужно дублировать удаление в каждом хендлере отдельно.

    В группах может не сработать, если у бота нет прав на удаление чужих сообщений -
    это ожидаемо и просто тихо игнорируется.
    """

    async def __call__(
        self,
        handler: Callable[[Message, Dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: Dict[str, Any],
    ) -> Any:
        result = await handler(event, data)

        if event.text and event.text.startswith("/"):
            try:
                await event.delete()
            except Exception:
                pass

        return result


class CloseParamsOnCommandMiddleware(BaseMiddleware):
    """
    Любая команда в личке закрывает открытое меню параметров: игрок занялся другим, и
    следующее число не должно приняться за рост или вес.
    """

    async def __call__(
        self,
        handler: Callable[[Message, Dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: Dict[str, Any],
    ) -> Any:
        if event.chat.type == "private" and event.text and event.text.startswith("/"):
            await profile.close_params(data["bot"], event.from_user.id)
        return await handler(event, data)


class RefreshNameMiddleware(BaseMiddleware):
    """
    Держит ник игрока в БД актуальным: при любом сообщении или нажатии кнопки. Без этого
    в отчётах группы оставалось бы имя, записанное при первом /start.
    """

    async def __call__(
        self,
        handler: Callable[[Any, Dict[str, Any]], Awaitable[Any]],
        event: Any,
        data: Dict[str, Any],
    ) -> Any:
        user = event.from_user
        if user and not user.is_bot:
            try:
                await db.update_names(user.id, user.username or "", user.first_name or "")
            except Exception as e:  # noqa: BLE001 - ник не должен ломать обработку апдейта
                logger.warning("Не удалось обновить ник игрока %s: %s", user.id, e)
        return await handler(event, data)
