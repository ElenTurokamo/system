"""Адаптивные цели: правила, первые три дня, проверка ответа модели и сбои Ollama."""
import json
from datetime import date, timedelta

import pytest
from aiohttp import web

from bot import adaptive, ai_client
from bot.config import FOCUS_OPTIONS, target_for_level
from tests import sim as S

TODAY = date(2026, 10, 22)


def _history(*amounts, target=20, gap=1, missed=False):
    """amounts - от новых к старым."""
    return [adaptive.Attempt(i, TODAY - timedelta(days=gap + i), target, a, missed)
            for i, a in enumerate(amounts)]


def test_growth_needs_three_successes_and_is_small():
    two = adaptive.plan("pushups", _history(20, 20), TODAY)
    assert (two.low, two.high) == (20, 20)
    three = adaptive.plan("pushups", _history(22, 20, 21), TODAY)
    assert (three.low, three.high, three.fallback) == (20, 22, 21)
    # сразу после повышения новые три успеха ещё не набраны
    raised = _history(22, target=22) + _history(20, 20)
    assert adaptive.plan("pushups", raised, TODAY).high == 22


def test_decline_break_and_sparse_history():
    declining = adaptive.plan("pushups", _history(14, 12, 20), TODAY)
    assert declining.high == 19 and declining.fallback == 17
    assert adaptive.plan("pushups", _history(20, 20, 20, gap=10), TODAY).high == 20
    assert adaptive.plan("pushups", _history(8), TODAY).high == 20
    assert adaptive.plan("pushups", [], TODAY).fallback == target_for_level("pushups", 1)


def test_bounds_and_anomalies():
    huge = adaptive.plan("pushups", _history(100000, 100000, 100000), TODAY)
    assert huge.high == 24
    top = adaptive.plan("pushups", _history(200, 200, 200, target=100), TODAY)
    assert top.high == FOCUS_OPTIONS["pushups"]["target_max"]
    low = adaptive.plan("pushups", _history(0, 0, 0, target=3), TODAY)
    assert low.low == low.high == adaptive.MIN_TARGETS["pushups"]


@pytest.mark.parametrize("content", [
    "not json", "{}", "[1]",
    '{"discipline":"squats","target_repetitions":21,"reason":"x","confidence":0.9}',
    '{"discipline":"pushups","target_repetitions":21.5,"reason":"x","confidence":0.9}',
    '{"discipline":"pushups","target_repetitions":true,"reason":"x","confidence":0.9}',
    '{"discipline":"pushups","target_repetitions":21,"reason":"x","confidence":5}',
])
def test_invalid_model_answers_are_rejected(content):
    assert ai_client.parse_answer(content, "pushups") is None


def test_only_small_local_models_are_allowed(monkeypatch):
    assert ai_client.config_error() is None
    for field, value in (("ollama_url", "https://ollama.com"), ("ai_model", "qwen3:4b"),
                         ("ai_model", "qwen3:1.7b-cloud")):
        with monkeypatch.context() as m:
            m.setattr(ai_client.settings, field, value)
            assert ai_client.config_error()


async def _day(sim, uid, done: dict):
    """Выдаёт квест, вписывает результат по дисциплинам, закрывает день. Возвращает цели."""
    db = sim.db
    cid = await db.create_challenge(uid, "q", list(done))
    rows = {r["focus"]: r for r in await db.get_progress_rows(cid)}
    for focus, share in done.items():
        await db.add_progress_amount(cid, focus, round(rows[focus]["target"] * share))
    if not await db.complete_challenge_if_ready(cid):
        await db.expire_challenge(cid)
    S.Clock.now += timedelta(days=1)
    return {f: r["target"] for f, r in rows.items()}, {f: json.loads(r["target_meta"]) for f, r in rows.items()}


async def _fake_ollama(answer):
    """Настоящий HTTP-сервер с ответами вместо модели. answer(context) -> строка."""
    seen = []

    async def ps(request):
        return web.json_response({"models": [{"name": ai_client.settings.ai_model}]})

    async def chat(request):
        body = await request.json()
        context = json.loads(body["messages"][1]["content"])
        seen.append(context)
        return web.json_response({"message": {"content": answer(context)}})

    app = web.Application()
    app.router.add_get("/api/ps", ps)
    app.router.add_post("/api/chat", chat)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, f"http://127.0.0.1:{runner.addresses[0][1]}", seen


def _say(target_of):
    return lambda c: json.dumps({"discipline": c["discipline"], "target_repetitions": target_of(c),
                                 "reason": "test", "confidence": 0.9})


@pytest.mark.parametrize("answer, source", [
    (_say(lambda c: c["allowed_max"]), "ai"),
    (_say(lambda c: 90), "ai"),          # выше коридора - обрезается
    (_say(lambda c: 100000), "rules"),   # вне абсолютных границ - отвергается
    (lambda c: "garbage", "rules"),
])
def test_fixed_three_days_then_model_inside_corridor(answer, source):
    async def scenario(sim):
        db = sim.db
        await sim.make_user(1, focuses=("pushups", "squats"))
        await db.set_physical_profile(1, gender="female", height_cm=165, weight_kg=60)
        runner, url, seen = await _fake_ollama(answer)
        sim.settings.ai_enabled, sim.settings.ollama_url = True, url
        try:
            for _ in range(3):
                targets, meta = await _day(sim, 1, {"pushups": 2, "squats": 0.4})
                assert targets == {"pushups": 10, "squats": 15}
                assert meta["pushups"]["source"] == "fixed"
            assert not seen  # модель первые три дня не вызывается
            targets, meta = await _day(sim, 1, {"pushups": 1, "squats": 1})
        finally:
            await runner.cleanup()
        # отжимания растут (вдвое перевыполняла: +20%), приседания снижаются - независимо
        assert meta["pushups"]["source"] == source
        assert targets["pushups"] == 12
        assert targets["squats"] < 15
        push = next(c for c in seen if c["discipline"] == "pushups")
        assert push["sex"] == "female" and push["weight_kg"] == 60 and push["level"] >= 1
        assert len(meta["pushups"]["history"]) == 3

    S.run(scenario, ai_enabled=False)


def test_ollama_down_falls_back_and_eased_day_keeps_assigned_target():
    async def scenario(sim):
        db = sim.db
        await sim.make_user(1)
        sim.settings.ai_enabled, sim.settings.ollama_url = True, "http://127.0.0.1:1"
        for _ in range(3):
            await _day(sim, 1, {"pushups": 1})
        cid = await db.create_challenge(1, "q", ["pushups"])
        row = (await db.get_progress_rows(cid))[0]
        assert json.loads(row["target_meta"])["source"] == "rules"
        await db.ease_challenge(cid)
        eased = (await db.get_progress_rows(cid))[0]
        assert eased["target"] < eased["assigned_target"] == row["target"]

    S.run(scenario, ai_enabled=False)


def test_new_discipline_starts_conservatively_for_high_level():
    async def scenario(sim):
        db = sim.db
        await sim.make_user(1)
        await db.add_xp(1, 10**6)
        for _ in range(3):
            await _day(sim, 1, {"pushups": 1})
        targets, meta = await _day(sim, 1, {"pushups": 1, "abs": 1})
        assert targets["abs"] == target_for_level("abs", 1)
        assert meta["abs"]["reason"] == "no_history"

    S.run(scenario)
