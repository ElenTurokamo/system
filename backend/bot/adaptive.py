"""
Расчёт безопасного диапазона цели по одной дисциплине (чистые функции, без БД и сети).

Python по фактической истории определяет коридор [low, high] и запасное значение fallback.
ИИ-модель (bot/ai_client.py) может выбрать число только внутри коридора, поэтому никакая
её ошибка не назначит чрезмерную нагрузку.

Правила (цель current - последняя назначенная):
  * рост (не более +10%, при стабильных 150% выполнения - не более +20%) только после трёх
    успехов подряд на этой цели, то есть не после каждого успешного дня;
  * два провала из трёх последних - снижение обязательно (не более -15% за раз);
  * перерыв от 7 дней или два пропуска из трёх - без роста, можно снизить;
  * один свежий провал - без роста; мало данных - удержание.
Внутренний уровень в коридор не входит: он передаётся модели только как контекст.
"""
from dataclasses import dataclass
from datetime import date
from statistics import median

from bot.config import FOCUS_OPTIONS, target_for_level

# Нижние границы. Ниже стартовых целей: не каждый способен выполнить стартовый норматив.
MIN_TARGETS = {"pushups": 3, "squats": 5, "abs": 5, "pullups": 1, "running": 5, "chess": 1, "reading": 3}

SUCCESS_RATIO = 1.0
FAIL_RATIO = 0.9
OVERPERFORM_RATIO = 1.5
MAX_RATIO = 2.0  # защита от аномалий: всё сверх двойной нормы не учитывается
UP_STEP, FAST_UP_STEP, DOWN_STEP = 0.10, 0.20, 0.15
BREAK_DAYS = 7


@dataclass(frozen=True)
class Attempt:
    """Одна прошлая попытка по дисциплине."""
    challenge_id: int
    day: date
    target: int        # назначенная цель (до возможного «Снизить сложность»)
    amount: int        # фактически выполнено
    missed: bool = False  # день пропущен целиком: ничего не сделано ни по одной дисциплине

    @property
    def ratio(self) -> float:
        return min(self.amount / self.target, MAX_RATIO) if self.target > 0 else 0.0


@dataclass(frozen=True)
class Plan:
    current: int
    low: int
    high: int
    fallback: int
    reason: str


def bounds(focus: str) -> tuple[int, int]:
    return MIN_TARGETS[focus], FOCUS_OPTIONS[focus]["target_max"]


def _step(value: int, share: float) -> int:
    return max(1, round(value * share))


def plan(focus: str, history: list[Attempt], today: date) -> Plan:
    """history - от новых попыток к старым."""
    floor, ceil = bounds(focus)

    def make(current, low, high, fallback, reason):
        low = max(floor, min(low, ceil))
        high = max(low, min(high, ceil))
        return Plan(current, low, high, max(low, min(fallback, high)), reason)

    history = [a for a in history if a.target > 0]
    if not history:
        # Новая для игрока дисциплина: начинаем с самого лёгкого норматива.
        base = target_for_level(focus, 1)
        return make(base, base, base, base, "no_history")

    current = history[0].target
    down = current - _step(current, DOWN_STEP)
    done = [a for a in history if not a.missed]
    recent = done[:3]
    skipped = sum(a.missed for a in history[:3])
    on_break = bool(done) and (today - done[0].day).days >= BREAK_DAYS

    if not done:
        return make(current, down, current, down if skipped >= 2 else current, "after_break")
    fails = sum(a.ratio < FAIL_RATIO for a in recent)
    if len(done) >= 2 and fails >= 2:
        return make(current, down, current - 1, round(median(a.amount for a in recent)), "declining")
    if on_break or skipped >= 2:
        return make(current, down, current, down, "after_break")
    if len(done) < 2:
        if recent[0].ratio < FAIL_RATIO:
            return make(current, down, current, max(down, recent[0].amount), "insufficient_history")
        return make(current, current, current, current, "insufficient_history")
    if recent[0].ratio < FAIL_RATIO:
        return make(current, current - _step(current, 0.05), current, current, "unstable")

    ready = (
        len(recent) == 3 and skipped == 0
        and all(a.ratio >= SUCCESS_RATIO and a.target >= current for a in recent)
    )
    if not ready:
        return make(current, current, current, current, "hold")
    if all(a.ratio >= OVERPERFORM_RATIO for a in recent):
        up = _step(current, FAST_UP_STEP)
        return make(current, current, current + up, current + up, "fast_progress")
    return make(current, current, current + _step(current, UP_STEP),
                current + _step(current, UP_STEP / 2), "stable_progress")
