"""Консервативная адаптация нормативов по фактической истории испытаний."""

def adjusted_target(base_target: int, history: list[dict]) -> int:
    """Адаптирует базовую цель в пределах ±15% по последним пяти попыткам."""
    ratios = []
    for row in history:
        target = int(row.get("target") or 0)
        if target <= 0:
            continue
        amount = int(row.get("amount") or 0)
        ratios.append(min(amount / target, 1.5))
    if len(ratios) < 2:
        return base_target
    average = sum(ratios) / len(ratios)
    factor = min(1.15, max(0.85, average))
    return max(1, round(base_target * factor))
