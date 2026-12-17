import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import sqlite3

import aiosqlite
import pytest

from bme_bot.handlers.shop import show
from bme_web.shop_migrate import migrate
from studentsbme.infrastructure.shop import MIGRATIONS
from studentsbme.infrastructure.shop_trials import TrialError, order, quote
from studentsbme.infrastructure.sqlite_migrations import SQLiteMigrationRunner
from studentsbme.shop import initial
from studentsbme.shop.pricing import TrialRate

RATE = TrialRate(296855, 1000)
KEY = "shop:2:GP01"


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "users.db"
    settings = SimpleNamespace(users_db_path=path, equipment_db_path=tmp_path / "devices.db")
    runner = SQLiteMigrationRunner(
        lambda: aiosqlite.connect(path), MIGRATIONS[:1], history_table="shop_schema_migrations"
    )
    assert asyncio.run(runner.apply_pending()) == (1,)
    assert asyncio.run(migrate(settings))[0] == (2, 3, 4, 5)
    assert asyncio.run(migrate(settings))[0] == ()
    data = initial()
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE users(user_id INTEGER PRIMARY KEY,is_banned INTEGER)")
        db.execute("INSERT INTO users VALUES (42,0),(43,0),(44,1)")
        for b in data.buttons:
            b.enabled = True
            b.capacity = 1
        db.execute("INSERT INTO shop_versions(actor,body) VALUES(42,?)", (data.model_dump_json(),))
    return path


def press(view, fragment):
    for (button,) in view["reply_markup"].inline_keyboard:
        if fragment in button.text:
            assert len(button.callback_data.encode()) <= 64
            return button.callback_data.removeprefix("shop:")
    raise AssertionError(fragment)


def test_customer_path(store):
    def page(data, actor=42):
        return show(store, actor, data, RATE, 1001, "Support_demo")

    root = page("root")
    plans = page(press(root, "GPT Plus"))
    assert len(plans["reply_markup"].inline_keyboard) == 6
    card = page(press(plans, "ورود"))
    assert "1,246,791" in card["text"]
    full = page(press(card, "توضیحات کامل"))
    assert page(press(full, "نمایش خلاصه"))["text"] == card["text"]
    assert page(press(full, "بازگشت به محصولات"))["text"] == plans["text"]
    invoice = page(press(full, "خرید آزمایشی"))
    assert page(press(invoice, "بازگشت به محصول"))["text"] == full["text"]
    confirm = press(invoice, "موافقم")
    view = page(confirm)
    assert page(confirm)["text"] == view["text"]
    code = confirm.split(":")[1]
    assert code in view["text"]
    assert page(press(view, "شرایط ثبت‌شده"))["text"] == full["text"]
    assert press(page("list:0"), code) == "view:" + code
    assert "هنوز" in page("list:0", 43)["text"]
    support = page(press(view, "پشتیبانی"))
    assert code in support["reply_markup"].inline_keyboard[0][0].url
    ticket = press(support, "ثبت درخواست")
    assert "ثبت شد" in page(ticket)["text"]
    assert page(ticket)["text"] == page(ticket)["text"]
    with pytest.raises(TrialError):
        page(ticket, 43)
    for action in ("view", "accept", "cancel", "support"):
        with pytest.raises(TrialError):
            page(action + ":" + code, 43)
    with pytest.raises(TrialError):
        page("root", 44)
    assert "لغوشده" in page(press(view, "لغو سفارش"))["text"]
    assert "لغوشده" in page(confirm)["text"]


def test_reprice_expiry_and_snapshot(store):
    assert RATE.amount("0.50") == 148428
    for bad in (None, TrialRate(0, 1000), TrialRate(1, 1002), TrialRate(1, 1)):
        with pytest.raises(TrialError):
            quote(store, 42, KEY, bad, 1001)
    code, data, expiry = quote(store, 42, KEY, RATE, 1001)
    assert data["rial"] == 12467910
    for now, rate in [(expiry, RATE), (1001, None), (1001, TrialRate(2, 1000))]:
        with pytest.raises(TrialError):
            order(store, 42, code, now, "accept", rate)
    other = quote(store, 43, KEY, RATE, 1001)[0]
    order(store, 42, code, 1002, "accept", RATE)
    with sqlite3.connect(store) as db:
        db.execute(
            "INSERT INTO shop_versions(actor,body) VALUES(42,?)", (initial().model_dump_json(),)
        )
    with pytest.raises(TrialError):
        order(store, 43, other, 1003, "accept", RATE)
    with pytest.raises(TrialError):
        show(store, 42, "open:2:GP01", RATE, 1003)
    saved = order(store, 42, code, expiry)
    assert saved["status"] == "ثبت آزمایشی" and saved["terms"] == data["terms"]
    assert order(store, 42, code, expiry + 1)["status"] == "ثبت آزمایشی"
    assert saved["plan"]["enabled"] and saved["rate"] == 296855


def test_last_slot(store):
    codes = {actor: quote(store, actor, KEY, RATE, 1001)[0] for actor in (42, 43)}

    def buy(actor):
        try:
            order(store, actor, codes[actor], 1002, "accept", RATE)
            return True
        except TrialError as e:
            assert "ظرفیت" in str(e)
            return False

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(buy, codes))
    assert sum(results) == 1
    winner = 42 if results[0] else 43
    order(store, winner, codes[winner], 1002, "cancel")
    assert buy(85 - winner)


@pytest.mark.asyncio
async def test_private_shop_dispatch(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock
    from bme_bot.handlers import shop
    from bme_bot import config
    from bme_bot.keyboards import reply_keyboards as kb

    monkeypatch.setattr(config, "SHOP_TESTERS", {"42"})
    monkeypatch.setattr(config, "USERS_DB_PATH", str(tmp_path / "missing.db"))
    monkeypatch.setattr(
        kb, "MAIN_MENU_BUTTONS", [[kb.KeyboardButton("public")], [kb.KeyboardButton(kb.SHOP_TEXT)]]
    )
    assert len(kb.main_menu_keyboard(actor=42).keyboard) == 2
    assert len(kb.main_menu_keyboard(actor=43).keyboard) == 1
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=43),
        effective_chat=SimpleNamespace(type="private"),
        callback_query=SimpleNamespace(data="shop:root", answer=AsyncMock()),
        effective_message=SimpleNamespace(reply_text=AsyncMock()),
    )
    await shop.handle(update, None)
    update.callback_query.answer.assert_awaited_once()
    update.effective_message.reply_text.assert_not_called()
    update.effective_user.id = 42
    await shop.handle(update, None)
    assert "آماده نیست" in update.effective_message.reply_text.await_args.kwargs["text"]
    assert not (tmp_path / "missing.db").exists()
