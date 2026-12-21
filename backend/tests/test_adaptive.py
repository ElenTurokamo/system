from bot.adaptive import adjusted_target


def test_adaptive_target_uses_history_and_stays_bounded():
    assert adjusted_target(100, [{"target": 100, "amount": 120}] * 5) == 115
    assert adjusted_target(100, [{"target": 100, "amount": 40}] * 5) == 85


def test_adaptive_target_keeps_base_without_enough_history():
    assert adjusted_target(40, [{"target": 40, "amount": 100}]) == 40
    assert adjusted_target(40, []) == 40
