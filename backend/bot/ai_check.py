"""Проверка перед включением ИИ: python -m bot.ai_check (память, диск, Ollama, пробный запрос)."""
import asyncio
import shutil
import time

import aiohttp

from bot import ai_client
from bot.config import settings


async def main() -> int:
    free = ai_client.available_memory_mb()
    print(f"Модель: {settings.ai_model}, Ollama: {settings.ollama_url}")
    print(f"Свободная память: {free} МБ (нужно {ai_client.required_memory_mb()} МБ)")
    print(f"Свободный диск: {shutil.disk_usage('.').free // 2**30} ГБ")
    error = ai_client.config_error()
    if error:
        print(f"ОШИБКА: {error}")
        return 1
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.get(f"{settings.ollama_url.rstrip('/')}/api/tags") as response:
                models = [m["name"] for m in (await response.json())["models"]]
    except Exception as e:  # noqa: BLE001
        print(f"ОШИБКА: Ollama недоступна: {e}")
        return 1
    if settings.ai_model not in models:
        print(f"ОШИБКА: модель не скачана (есть: {models or 'ничего'}). Выполните ollama pull {settings.ai_model}")
        return 1
    if free is not None and free < ai_client.required_memory_mb():
        print("ОШИБКА: мало свободной памяти, модель не загружаю")
        return 1

    context = {
        "discipline": "pushups", "current_target": 20, "allowed_min": 20, "allowed_max": 22,
        "situation": "stable_progress",
        "history_old_to_new": [{"days_ago": d, "target": 20, "done": 22, "percent": 110} for d in (3, 2, 1)],
    }
    started = time.monotonic()
    try:
        content = await ai_client._request(context, 180)
    except Exception as e:  # noqa: BLE001
        print(f"ОШИБКА запроса: {type(e).__name__}: {e}")
        return 1
    seconds = time.monotonic() - started
    answer = ai_client.parse_answer(content or "", "pushups")
    print(f"Ответ за {seconds:.1f} с: {content}")
    if not answer:
        print("ОШИБКА: ответ не прошёл проверку")
        return 1
    if seconds > settings.ai_request_timeout:
        print(f"ВНИМАНИЕ: дольше таймаута AI_REQUEST_TIMEOUT={settings.ai_request_timeout} с "
              "(первый запуск включает загрузку модели - повторите)")
    print("OK: можно ставить AI_ENABLED=true")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
