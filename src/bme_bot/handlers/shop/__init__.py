"""Private, explicitly allowlisted checkout simulation."""

import asyncio
import os
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import quote as encode

from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup, MessageEntity

from bme_bot import config
from studentsbme.infrastructure.shop_trials import (
    connection,
    latest,
    quote,
    order,
    history,
    TrialError,
)
from studentsbme.infrastructure.shop_support import open_ticket
from studentsbme.shop.pricing import TrialRate
from studentsbme.shop.formatting import rich


def key(label, data):
    return Button(label, callback_data="shop:" + data)


def screen(text, buttons, entities=()):
    if len(text.encode("utf-16-le")) > 8192:
        raise TrialError("متن بیش از حد بلند است.")
    return dict(
        text=text,
        entities=[MessageEntity(**e) for e in entities],
        reply_markup=InlineKeyboardMarkup([[b] for b in buttons]),
        disable_web_page_preview=True,
    )


def formatted(data, buttons):
    return screen(data["text"], buttons, data["entities"])


def menu(db, actor, action, arg, rate, now):
    if action == "list":
        page = int(arg)
        if not 0 <= page <= 100000:
            raise TrialError("صفحه نامعتبر")
        rows = history(db, actor, page)
        buttons = [key(r["code"], "view:" + r["code"]) for r in rows[:6]]
        if page:
            buttons.append(key("قبلی", f"list:{page - 1}"))
        if len(rows) > 6:
            buttons.append(key("بعدی", f"list:{page + 1}"))
        return screen(
            "خریدهای من · آزمایشی\nبرای جست‌وجو، کد سفارش را بفرستید."
            if rows
            else "هنوز سفارشی ندارید.",
            [*buttons, key("فروشگاه", "root")],
        )
    version, catalog = latest(db)

    def children(parent):
        return [b for b in catalog.buttons if b.parent == parent and b.enabled]

    def target(b):
        return key(b.title, f"open:{version}:{b.id}")

    if action == "root":
        return formatted(
            rich(catalog.intro),
            [*(target(b) for b in children(None)), key("خریدهای من · آزمایشی", "list:0")],
        )
    if action not in ("open", "full"):
        raise TrialError("گزینه نامعتبر")
    try:
        item = catalog.resolve("shop:" + arg, version)
    except ValueError:
        raise TrialError("دکمه قدیمی یا غیرفعال است.") from None
    if item.kind in ("home", "back"):
        return menu(db, actor, "root", "", rate, now)
    if item.kind in ("summary", "details") and item.parent:
        return menu(
            db,
            actor,
            "full" if item.kind == "details" else "open",
            f"{version}:{item.parent}",
            rate,
            now,
        )
    nested = children(item.id)
    if item.kind == "category" and len(nested) == 1 and nested[0].kind == "product":
        item = nested[0]
        nested = children(item.id)
    buttons = [target(b) for b in nested]
    if item.kind == "plan":
        full = action == "full"
        valid = rate and rate.valid(now)
        card = catalog.preview(rate.fields if valid else None)[item.id][
            "full_rich" if full else "summary_rich"
        ]
        if valid and item.capacity:
            buttons.insert(
                0,
                key(
                    f"خرید آزمایشی · {rate.amount(item.price):,} تومان",
                    ("quote_full:" if full else "quote:") + arg,
                ),
            )
        buttons.extend(
            [
                key(
                    "نمایش خلاصه" if full else "توضیحات کامل", ("open:" if full else "full:") + arg
                ),
                key("بازگشت به محصولات", f"open:{version}:{item.parent}"),
                key("منوی فروشگاه", "root"),
            ]
        )
        if not valid or not item.capacity:
            buttons.insert(
                0,
                key("نرخ نامعتبر · تازه‌سازی" if not valid else "ناموجود · تازه‌سازی", "open:" + arg),
            )
        return formatted(card, buttons)
    if not any(b.kind in ("home", "back") for b in nested):
        buttons.append(key("بازگشت", "root"))
    return formatted(rich(item.message or item.title), buttons)


def show(path, actor, data, rate, now, support=""):
    action, _, arg = data.partition(":")
    if action == "ticket":
        ticket = open_ticket(path, actor, arg, now)
        return screen(f"درخواست پشتیبانی آزمایشی شماره {ticket} ثبت شد.",
                      [key("بازگشت به سفارش", "view:" + arg)])
    if action in ("quote", "quote_full"):
        code, snap, expiry = quote(path, actor, "shop:" + arg, rate, now)
        terms = snap["terms"]
        footer = f"\nپیش‌فاکتور آزمایشی · {snap['toman']:,} تومان\nاعتبار {expiry - now} ثانیه · پرداخت واقعی ندارد."
        return screen(
            terms["text"] + footer,
            [
                key("خواندم و موافقم · ثبت آزمایشی", "accept:" + code),
                key("بازگشت به محصول", ("full:" if action == "quote_full" else "open:") + arg),
                key("انصراف", "cancel:" + code),
            ],
            terms["entities"],
        )
    if action in ("accept", "view", "cancel", "support", "terms"):
        snap = order(path, actor, arg, now, action, rate)
        title = snap["title"]
        amount = f"{snap['toman']:,} تومان"
        text = f"{title}\n{arg}\n{amount} · {snap['price']} تتر\nنرخ آزمایشی {snap['rate']:,} تومان\n{snap['status']} · بدون پرداخت واقعی"
        buttons = []
        if action == "terms":
            return formatted(snap["terms"], [key("بازگشت به سفارش", "view:" + arg)])
        if action == "support":
            draft = (
                f"سلام! برای {title}، سفارش آزمایشی {arg} به مبلغ {amount} نیاز به راهنمایی دارم."
            )
            if re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{4,31}", support):
                buttons.append(
                    Button(
                        "گفتگو با پشتیبانی",
                        url=f"https://t.me/{support}?text={encode(draft, safe='')}",
                    )
                )
            return screen(draft, [*buttons, key("ثبت درخواست پشتیبانی آزمایشی", "ticket:" + arg), key("بازگشت به سفارش", "view:" + arg)])
        if snap["status"] == "ثبت آزمایشی":
            buttons.append(key("لغو سفارش", "cancel:" + arg))
        if snap["accepted"]:
            buttons.append(key("شرایط ثبت‌شده", "terms:" + arg))
            buttons.append(key("پشتیبانی", "support:" + arg))
        return screen(text, [*buttons, key("خریدهای من", "list:0"), key("فروشگاه", "root")])
    with connection(path, actor) as db:
        return menu(db, actor, action, arg, rate, now)


async def handle(update, context):
    actor = update.effective_user.id
    query = update.callback_query
    if (
        str(actor) not in config.SHOP_TESTERS
        or not update.effective_chat
        or update.effective_chat.type != "private"
    ):
        if query:
            await query.answer("دسترسی ندارید", show_alert=True)
        return
    if query:
        await query.answer()
        data = query.data[5:]
    else:
        text = update.message.text
        data = "view:" + text if text.startswith("TEST-") else "root"
    try:
        rate = TrialRate(
            int(os.getenv("SHOP_TEST_TOMAN", "0")), int(os.getenv("SHOP_TEST_AT", "0"))
        )
        result = await asyncio.to_thread(
            show,
            Path(config.USERS_DB_PATH),
            actor,
            data,
            rate,
            int(time.time()),
            config.SHOP_SUPPORT,
        )
    except TrialError as error:
        result = screen(str(error), [key("بازگشت به فروشگاه", "root")])
    except (sqlite3.Error, ValueError):
        result = screen("فروشگاه آزمایشی آماده نیست.", [key("تلاش مجدد", "root")])
    await update.effective_message.reply_text(**result)
