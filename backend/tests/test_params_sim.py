"""Физические параметры: шаги регистрации, меню в профиле, удаление ввода и «Назад»."""
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

from tests import sim as S

UID = 501


def _call(bot, data):
    call = MagicMock()
    call.data = data
    call.from_user.id = UID
    call.bot = bot
    call.answer = AsyncMock()
    call.message.edit_reply_markup = AsyncMock()
    return call


def _message(text):
    message = MagicMock()
    message.text = text
    message.from_user.id = UID
    message.delete = AsyncMock()
    return message


def _data(bot, message_id):
    return [data for row in bot.buttons(UID, message_id) for _, data in row]


def test_registration_back_and_input_cleanup():
    async def scenario(sim):
        from bot.handlers import start
        db, bot = sim.db, sim.bot
        await db.create_user_if_missing(UID, "u", "U")
        await db.set_reg_state(UID, "time_of_day")
        await start.on_time_chosen(_call(bot, "time:day"), bot)
        await db.toggle_focus(UID, "pushups")
        await start.on_focus_done(_call(bot, "focus_done"), bot)
        step_id = (await db.get_user(UID))["last_reg_message_id"]
        await start.on_gender_chosen(_call(bot, "gender:male"), bot)

        bad = _message("abc")
        await start.on_physical_input(bad, bot)
        bad.delete.assert_awaited_once()
        assert "Нужно число" in bot.alive[(UID, step_id)]

        good = _message("180 см")
        await start.on_physical_input(good, bot)
        good.delete.assert_awaited_once()
        assert (await db.get_user(UID))["reg_state"] == "weight"

        await start.on_registration_back(_call(bot, "reg_back:weight"), bot)
        await start.on_registration_back(_call(bot, "reg_back:weight"), bot)  # двойное нажатие
        assert (await db.get_user(UID))["reg_state"] == "height"
        assert "reg_keep:height" in _data(bot, step_id)
        await start.on_registration_keep(_call(bot, "reg_keep:height"), bot)
        await start.on_physical_input(_message("72,5"), bot)
        user = await db.get_user(UID)
        assert (user["reg_state"], user["height_cm"], user["weight_kg"]) == ("group", 180, 72.5)
        # всё время одно и то же сообщение, профиль посреди регистрации не появился
        assert [k for k in bot.alive if k[0] == UID] == [(UID, step_id)]

    S.run(scenario)


def test_profile_menu_navigation_sync_and_timeout():
    async def scenario(sim):
        from bot import profile, scheduler
        from bot.handlers import start
        bot = sim.bot
        await sim.make_user(UID)
        await profile.sync_profile_message(bot, UID)
        key = bot.profiles_alive(UID)[0]

        await start.profile_params(_call(bot, "profile_params"), bot)
        await start.on_params_navigation(_call(bot, "params:height"), bot)
        await profile.sync_profile_message(bot, UID)  # фоновое обновление не сбивает экран
        assert "Изменение роста" in bot.alive[key]
        assert _data(bot, key[1]) == ["params:menu"]

        await start.on_physical_input(_message("999"), bot)
        assert "от 100 до 250" in bot.alive[key]
        await start.on_physical_input(_message("181"), bot)
        assert "『Параметры』" in bot.alive[key] and "181 см" in bot.alive[key]

        await start.on_params_navigation(_call(bot, "params:close"), bot)
        assert bot.alive[key].startswith("『Профиль Игрока』")

        await start.on_params_navigation(_call(bot, "params:weight"), bot)
        assert await start.PhysicalInputFilter()(_message("70"))
        assert not await start.PhysicalInputFilter()(_message("/stop"))
        S.Clock.now += timedelta(minutes=4)
        assert not await start.PhysicalInputFilter()(_message("20"))  # это уже повторения
        await scheduler.close_expired_params(bot)
        assert bot.alive[key].startswith("『Профиль Игрока』")
        assert list(bot.alive) == [key]

    S.run(scenario)


def test_params_menu_scroll_and_quick_time_change():
    async def scenario(sim):
        from bot import profile
        from bot.handlers import start
        bot, db = sim.bot, sim.db
        await sim.make_user(UID)
        await profile.sync_profile_message(bot, UID)
        key = bot.profiles_alive(UID)[0]
        arrows = ["params:prev", "params:next", "params:close"]

        await start.profile_params(_call(bot, "profile_params"), bot)
        assert _data(bot, key[1]) == ["params:time", "params:gender"] + arrows
        await start.on_params_navigation(_call(bot, "params:next"), bot)
        assert _data(bot, key[1]) == ["params:gender", "params:height"] + arrows
        await profile.sync_profile_message(bot, UID)  # фоновое обновление не сбивает прокрутку
        assert _data(bot, key[1]) == ["params:gender", "params:height"] + arrows
        await start.on_params_navigation(_call(bot, "params:prev"), bot)
        await start.on_params_navigation(_call(bot, "params:prev"), bot)  # по кругу
        assert _data(bot, key[1]) == ["params:weight", "params:time"] + arrows

        await start.on_params_navigation(_call(bot, "params:time"), bot)
        assert "Время испытаний" in bot.alive[key]
        assert _data(bot, key[1]) == [f"params_time:{k}" for k in ("morning", "day", "evening", "night")] + ["params:menu"]
        await start.on_params_time_chosen(_call(bot, "params_time:night"), bot)
        assert (await db.get_user(UID))["time_of_day"] == "night"
        assert "『Параметры』" in bot.alive[key] and "23:00" in bot.alive[key]
        await start.on_params_time_chosen(_call(bot, "params_time:bogus"), bot)
        assert (await db.get_user(UID))["time_of_day"] == "night"

        await start.profile_params(_call(bot, "profile_params"), bot)  # из профиля - с начала
        assert _data(bot, key[1])[0] == "params:time"

    S.run(scenario)


def test_name_is_refreshed():
    async def scenario(sim):
        from bot.middlewares import RefreshNameMiddleware
        await sim.make_user(UID)
        event = MagicMock()
        event.from_user.id, event.from_user.is_bot = UID, False
        event.from_user.username, event.from_user.first_name = "new", "Новый"
        await RefreshNameMiddleware()(AsyncMock(), event, {})
        user = await sim.db.get_user(UID)
        assert (user["username"], user["first_name"]) == ("new", "Новый")

    S.run(scenario)


def test_early_group_bind_does_not_finish_registration():
    async def scenario(sim):
        from bot.handlers import group, start
        db, bot = sim.db, sim.bot
        bot.get_chat = AsyncMock(return_value=MagicMock(username="squad"))
        await db.create_user_if_missing(UID, "u", "U")
        await db.set_reg_state(UID, "time_of_day")
        await start.on_time_chosen(_call(bot, "time:day"), bot)

        assert await group._bind(bot, UID, -100500) == "pending"
        assert (await db.get_user(UID))["reg_state"] == "focus"
        assert not bot.profiles_alive(UID)

        await db.toggle_focus(UID, "pushups")
        await start.on_focus_done(_call(bot, "focus_done"), bot)
        await start.on_gender_chosen(_call(bot, "gender:female"), bot)
        await start.on_physical_input(_message("165"), bot)
        await start.on_physical_input(_message("60"), bot)

        # группа уже есть - шаг группы не нужен, регистрация завершена с полными данными
        assert (await db.get_user(UID))["reg_state"] == "done"
        assert list(bot.alive) == bot.profiles_alive(UID)

    S.run(scenario)


def test_incomplete_group_step_returns_to_missing_data():
    async def scenario(sim):
        from bot.handlers import start
        db, bot = sim.db, sim.bot
        await db.create_user_if_missing(UID, "u", "U")
        await db.set_time_of_day(UID, "day")
        await db.toggle_focus(UID, "pushups")
        await db.set_reg_state(UID, "group")
        await start.group_skip(_call(bot, "group_skip"), bot)
        assert (await db.get_user(UID))["reg_state"] == "gender"

    S.run(scenario)
