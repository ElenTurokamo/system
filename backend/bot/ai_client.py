"""
Локальная ИИ-модель через Ollama: по одной дисциплине выбирает цель внутри коридора.

Любой сбой возвращает None - тогда используется детерминированный fallback из bot/adaptive.py.
Один запрос одновременно, ограниченный контекст, таймауты, пауза после сбоя.
"""
import asyncio
import json
import logging
import re
import time
from urllib.parse import urlsplit

import aiohttp

from bot.config import settings

logger = logging.getLogger(__name__)

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "ollama", "host.docker.internal"}
COOLDOWN_SECONDS = 300
MIN_CONFIDENCE = 0.4

SYSTEM_PROMPT = (
    "You pick today's repetition target for ONE exercise or habit. "
    "Use the past results. target_repetitions must be an integer from allowed_min to allowed_max. "
    "Prefer a lower value if results are unstable. Body data and level are minor context. "
    "Answer with JSON only."
)

_lock = asyncio.Semaphore(1)
_down_until = 0.0


def reset() -> None:
    """Сбрасывает паузу и очередь (для тестов и нового event loop)."""
    global _lock, _down_until
    _lock, _down_until = asyncio.Semaphore(1), 0.0


def config_error() -> str | None:
    """Почему модель нельзя использовать (None - настройки допустимы)."""
    if urlsplit(settings.ollama_url).hostname not in LOCAL_HOSTS:
        return f"OLLAMA_URL должен указывать на локальный Ollama, а не {settings.ollama_url}"
    name = settings.ai_model.lower()
    if "cloud" in name:
        return "облачные модели запрещены"
    size = re.search(r"(\d+(?:\.\d+)?)b\b", name)
    if not size or float(size.group(1)) >= 4:
        return f"разрешены только компактные модели меньше 4B с размером в имени, а не {settings.ai_model}"
    return None


def required_memory_mb() -> int:
    if settings.ai_min_available_mb:
        return settings.ai_min_available_mb
    return 1200 if "0.6b" in settings.ai_model else 2500


def available_memory_mb() -> int | None:
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    return None


def parse_answer(content: str, discipline: str) -> dict | None:
    """Проверяет структуру ответа. Диапазон проверяет вызывающий (bot/training.py)."""
    try:
        data = json.loads(content)
        target, confidence = data["target_repetitions"], data["confidence"]
        reason = data["reason"]
        valid = (
            data["discipline"] == discipline
            and type(target) is int
            and type(confidence) in (int, float) and 0 <= confidence <= 1
            and isinstance(reason, str)
        )
    except (ValueError, TypeError, KeyError):
        return None
    if not valid:
        return None
    return {"target": target, "confidence": float(confidence), "reason": reason[:120]}


def _payload(context: dict) -> dict:
    schema = {
        "type": "object",
        "properties": {
            "discipline": {"type": "string", "enum": [context["discipline"]]},
            "target_repetitions": {
                "type": "integer", "minimum": context["allowed_min"], "maximum": context["allowed_max"],
            },
            "reason": {"type": "string", "maxLength": 80},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        },
        "required": ["discipline", "target_repetitions", "reason", "confidence"],
    }
    return {
        "model": settings.ai_model,
        "stream": False,
        "think": False,
        "format": schema,
        "keep_alive": "2m",
        "options": {"temperature": 0, "num_ctx": 1024, "num_predict": 100},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False, separators=(",", ":"))},
        ],
    }


async def _is_loaded(session: aiohttp.ClientSession, base: str) -> bool:
    async with session.get(f"{base}/api/ps") as response:
        response.raise_for_status()
        data = await response.json()
    return any(m.get("name") == settings.ai_model for m in data.get("models", []))


async def _request(context: dict, timeout: float) -> str | None:
    base = settings.ollama_url.rstrip("/")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
        # Не загружаем модель, если на неё не хватает свободной памяти.
        if not await _is_loaded(session, base):
            free = available_memory_mb()
            if free is not None and free < required_memory_mb():
                logger.warning("ИИ пропущен: свободно %s МБ, нужно %s МБ", free, required_memory_mb())
                return None
        async with session.post(f"{base}/api/chat", json=_payload(context), allow_redirects=False) as response:
            response.raise_for_status()
            data = await response.json()
    return data["message"]["content"]


async def suggest(context: dict, deadline: float) -> dict | None:
    """deadline - time.monotonic(), после которого ждать модель больше нельзя."""
    global _down_until
    if not settings.ai_enabled or time.monotonic() < _down_until:
        return None
    error = config_error()
    if error:
        logger.error("ИИ отключён: %s", error)
        return None

    try:
        await asyncio.wait_for(_lock.acquire(), max(0.0, deadline - time.monotonic()))
    except asyncio.TimeoutError:
        return None  # очередь занята: это не сбой Ollama
    try:
        timeout = min(settings.ai_request_timeout, deadline - time.monotonic())
        if timeout <= 0 or time.monotonic() < _down_until:
            return None
        content = await _request(context, timeout)
    except Exception as e:  # noqa: BLE001 - модель не должна ломать выдачу квеста
        _down_until = time.monotonic() + COOLDOWN_SECONDS
        logger.warning("Ollama недоступна (%s: %s), пауза %s с", type(e).__name__, e, COOLDOWN_SECONDS)
        return None
    finally:
        _lock.release()

    answer = parse_answer(content, context["discipline"]) if content is not None else None
    if answer is None or answer["confidence"] < MIN_CONFIDENCE:
        return None
    return answer
