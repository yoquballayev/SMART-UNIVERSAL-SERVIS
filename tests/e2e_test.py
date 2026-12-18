"""End-to-end test: haqiqiy PostgreSQL + soxta Telegram API session.

DIQQAT: test jadvallarni TRUNCATE qiladi - faqat alohida test bazasida ishlating.
Avval: psql -d <test_db> -f schema.sql

Sozlamalar: TEST_DB_HOST, TEST_DB_PORT, TEST_DB_NAME, TEST_DB_USER, TEST_DB_PASSWORD.
Har bir so'rovni ko'rish uchun: E2E_VERBOSE=1
"""
import asyncio
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

# .env dagi haqiqiy sozlamalar test bazasini bosib ketmasligi uchun env orqali beramiz.
os.environ.update(
    BOT_TOKEN="123456:TEST_TOKEN_abcdefghijklmnopqrstuvwxyz",
    ADMIN_IDS="1000, ",
    DB_HOST=os.environ.get("TEST_DB_HOST", "localhost"),
    DB_PORT=os.environ.get("TEST_DB_PORT", "5432"),
    DB_NAME=os.environ.get("TEST_DB_NAME", "home_services_bot_test"),
    DB_USER=os.environ.get("TEST_DB_USER", "postgres"),
    DB_PASSWORD=os.environ.get("TEST_DB_PASSWORD", ""),
)
os.environ.pop("REDIS_URL", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
VERBOSE = os.environ.get("E2E_VERBOSE") == "1"

from aiogram import Bot  # noqa: E402
from aiogram.client.session.base import BaseSession  # noqa: E402
from aiogram.types import (  # noqa: E402
    CallbackQuery, Chat, Contact, Location, Message, Update, User as TgUser,
)

import main as M  # noqa: E402


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.mid = 1000

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        name = type(method).__name__
        if name in ("SendMessage", "SendLocation", "EditMessageText", "EditMessageReplyMarkup"):
            self.mid += 1
            chat_id = getattr(method, "chat_id", None) or 1
            return Message(
                message_id=self.mid, date=datetime.now(),
                chat=Chat(id=chat_id, type="private"), text=getattr(method, "text", None),
            )
        return True

    async def close(self):
        pass

    async def stream_content(self, *a, **kw):
        raise NotImplementedError


session = FakeSession()
bot = Bot(token=os.environ["BOT_TOKEN"], session=session)
dp = M.build_dispatcher()
uid = 0


def tg_user(i, username=None):
    return TgUser(id=i, is_bot=False, first_name=f"U{i}", username=username)


def msg(i, username=None, **kw):
    global uid
    uid += 1
    return Update(update_id=uid, message=Message(
        message_id=uid, date=datetime.now(), chat=Chat(id=i, type="private"),
        from_user=tg_user(i, username), **kw))


def cb(i, data, username=None):
    global uid
    uid += 1
    m = Message(message_id=uid, date=datetime.now(), chat=Chat(id=i, type="private"), text="old")
    return Update(update_id=uid, callback_query=CallbackQuery(
        id=str(uid), from_user=tg_user(i, username), chat_instance="c", data=data, message=m))


async def send(update):
    start = len(session.calls)
    await dp.feed_update(bot, update)
    return session.calls[start:]


def texts(calls):
    out = []
    for c in calls:
        t = getattr(c, "text", None)
        if t:
            out.append(t)
    return out


def summarize(label, calls):
    if not VERBOSE:
        return
    print(f"--- {label}")
    for c in calls:
        name = type(c).__name__
        text = getattr(c, "text", None)
        chat = getattr(c, "chat_id", None)
        alert = getattr(c, "show_alert", None)
        markup = getattr(c, "reply_markup", None)
        btns = ""
        if markup is not None and hasattr(markup, "inline_keyboard"):
            btns = " | btns=" + ",".join(b.callback_data for row in markup.inline_keyboard for b in row)
        elif markup is not None and hasattr(markup, "keyboard"):
            btns = " | kb=" + ",".join(b.text for row in markup.keyboard for b in row)
        short = (text or "").replace("\n", " / ")[:160]
        print(f"   {name} chat={chat} alert={alert} {short!r}{btns}")


FAILS = []


def check(cond, label):
    print(("   OK   " if cond else "   FAIL ") + label)
    if not cond:
        FAILS.append(label)


async def q(sql, *a):
    return await M.db.fetch(sql, *a)


async def run():
    await dp.emit_startup(bot=bot)
    await M.db.execute("TRUNCATE order_rejections, orders, master_services, masters, users RESTART IDENTITY CASCADE")
    ADMIN, MASTER1, MASTER2, CLIENT, OTHER = 1000, 2000, 3000, 5000, 6000
    check(M.ADMIN_IDS == frozenset({1000}), "ADMIN_IDS trailing comma parsed")

    # ---- non-admin /admin
    r = await send(msg(CLIENT, text="/admin")); summarize("non-admin /admin", r)
    check(any("admin huquqi" in t for t in texts(r)), "non-admin denied")

    # ---- admin adds master 1 (username) for service 1
    await send(msg(ADMIN, text="/start"))
    r = await send(msg(ADMIN, text="/admin")); summarize("admin panel", r)
    await send(cb(ADMIN, "admin_add_master"))
    r = await send(msg(ADMIN, contact=Contact(phone_number="1", first_name="x")))
    summarize("non-text as first name", r)
    check(texts(r) == [M.messages.TEXT_EXPECTED], "non-text rejected in admin flow (no crash)")
    await send(msg(ADMIN, text="Ali"))
    await send(msg(ADMIN, text="Valiyev"))
    r = await send(msg(ADMIN, text="@bad")); check(texts(r) == [M.messages.INVALID_USERNAME], "bad username rejected")
    await send(msg(ADMIN, text="@ali_usta"))
    r = await send(msg(ADMIN, text="12345")); check(texts(r) == [M.messages.ERROR_INVALID_PHONE], "bad phone rejected")
    r = await send(msg(ADMIN, text="90 111-22-33")); summarize("phone ok -> services kb", r)
    r = await send(cb(ADMIN, "ms_done")); summarize("done with none", r)
    check(any(getattr(c, "show_alert", False) for c in r), "no service selected -> alert")
    await send(cb(ADMIN, "ms_toggle_1")); await send(cb(ADMIN, "ms_toggle_2")); await send(cb(ADMIN, "ms_toggle_2"))
    await send(cb(ADMIN, "ms_toggle_1")); await send(cb(ADMIN, "ms_toggle_1"))
    r = await send(cb(ADMIN, "ms_done")); summarize("master created", r)
    rows = await q("SELECT m.phone_number, m.telegram_username, array_agg(ms.service_id) s FROM masters m JOIN master_services ms ON ms.master_id=m.id GROUP BY m.id")
    check(len(rows) == 1 and rows[0]["phone_number"] == "+998901112233" and list(rows[0]["s"]) == [1], f"master1 stored normalized with service [1]: {[dict(x) for x in rows]}")

    # duplicate phone rejected
    await send(cb(ADMIN, "admin_add_master"))
    await send(msg(ADMIN, text="Dup")); await send(msg(ADMIN, text="Dup")); await send(msg(ADMIN, text=M.messages.BTN_SKIP))
    r = await send(msg(ADMIN, text="+998901112233")); check(texts(r) == [M.messages.MASTER_PHONE_EXISTS], "duplicate master phone rejected")
    await send(msg(ADMIN, text=M.messages.BTN_CANCEL))

    # master 2 without username
    await send(cb(ADMIN, "admin_add_master"))
    await send(msg(ADMIN, text="Vali")); await send(msg(ADMIN, text="Aliyev")); await send(msg(ADMIN, text="/skip"))
    await send(msg(ADMIN, text="+998 93 444 55 66")); await send(cb(ADMIN, "ms_toggle_1")); await send(cb(ADMIN, "ms_done"))
    check(await M.master_repo.count() == 2, "two masters created")

    # ---- linking
    r = await send(msg(MASTER1, username="Ali_Usta", text="/start")); summarize("master1 /start auto-link", r)
    m1 = await M.master_repo.get_by_telegram_id(MASTER1)
    check(m1 is not None and m1.first_name == "Ali", "master1 linked by username (case-insensitive)")
    r = await send(msg(MASTER2, text="/usta")); summarize("master2 /usta", r)
    r = await send(msg(MASTER2, contact=Contact(phone_number="998934445566", first_name="V", user_id=OTHER)))
    check(texts(r) == [M.messages.NOT_OWN_CONTACT], "foreign contact rejected in /usta")
    r = await send(msg(MASTER2, contact=Contact(phone_number="998934445566", first_name="V", user_id=MASTER2)))
    summarize("master2 contact", r)
    m2 = await M.master_repo.get_by_telegram_id(MASTER2)
    check(m2 is not None and m2.first_name == "Vali", "master2 linked by phone")
    r = await send(msg(OTHER, text="/usta")); await send(msg(OTHER, contact=Contact(phone_number="+998934445566", first_name="V", user_id=OTHER)))
    check(await M.master_repo.get_by_telegram_id(OTHER) is None, "already-linked master cannot be re-linked by someone else")
    await send(msg(OTHER, text=M.messages.BTN_CANCEL))

    # ---- client order flow (client never pressed /start -> FK must still work)
    r = await send(msg(CLIENT, text=M.messages.BTN_ORDER)); summarize("order start", r)
    r = await send(cb(CLIENT, "service_1")); summarize("service chosen", r)
    r = await send(cb(CLIENT, "type_9")); check(any(getattr(c, "show_alert", False) for c in r), "type of another service rejected")
    r = await send(cb(CLIENT, "type_1")); summarize("type chosen", r)
    r = await send(msg(CLIENT, text=M.messages.BTN_BACK)); summarize("BACK from location", r)
    check(any(getattr(getattr(c, "reply_markup", None), "inline_keyboard", None) for c in r), "back from location shows service types")
    await send(cb(CLIENT, "type_2"))
    r = await send(msg(CLIENT, text="abc")); check(texts(r) == [M.messages.ADDRESS_TOO_SHORT], "short address rejected")
    r = await send(msg(CLIENT, contact=Contact(phone_number="1", first_name="x"))); check(texts(r) == [M.messages.LOCATION_EXPECTED], "wrong content in location step answered")
    await send(msg(CLIENT, text="Chilonzor 5-kvartal, 12-uy"))
    r = await send(msg(CLIENT, text=M.messages.BTN_BACK)); summarize("BACK from phone", r)
    check(texts(r) == [M.messages.SEND_LOCATION], "back from phone returns to location")
    r = await send(msg(CLIENT, location=Location(latitude=41.311081, longitude=69.240562))); summarize("location sent", r)
    r = await send(msg(CLIENT, text="hello")); check(texts(r) == [M.messages.ERROR_INVALID_PHONE], "invalid phone text answered")
    r = await send(msg(CLIENT, contact=Contact(phone_number="+998901234567", first_name="x", user_id=OTHER)))
    check(texts(r) == [M.messages.NOT_OWN_CONTACT], "foreign contact rejected in order")
    r = await send(msg(CLIENT, contact=Contact(phone_number="998901234567", first_name="x", user_id=CLIENT)))
    summarize("confirmation", r)
    check(any("+998901234567" in t and "Lokatsiya: 41.311081" in t for t in texts(r)), "confirmation shows phone + location")

    # double confirm concurrently
    start = len(session.calls)
    await asyncio.gather(dp.feed_update(bot, cb(CLIENT, "confirm_yes")), dp.feed_update(bot, cb(CLIENT, "confirm_yes")))
    summarize("double confirm", session.calls[start:])
    orders = await q("SELECT * FROM orders")
    check(len(orders) == 1, f"double confirm -> exactly one order (got {len(orders)})")
    o1 = orders[0]
    check(o1["status"] == "assigned" and o1["master_id"] in (1, 2), "order assigned to a master")
    first_master_tid = MASTER1 if o1["master_id"] == 1 else MASTER2
    other_master_tid = MASTER2 if first_master_tid == MASTER1 else MASTER1
    sent_to_master = [c for c in session.calls[start:] if getattr(c, "chat_id", None) == first_master_tid]
    check(any(type(c).__name__ == "SendLocation" for c in sent_to_master), "master received location")
    check(any("mo_accept_1" in str(getattr(c, "reply_markup", "")) for c in sent_to_master), "master received accept/reject buttons")
    check(any(getattr(c, "chat_id", None) == ADMIN and "Yangi buyurtma" in (c.text or "") for c in session.calls[start:]), "admin notified about new order")
    check(await M.user_repo.get_by_telegram_id(CLIENT) is not None, "client user row exists (FK ok)")

    # wrong master cannot accept
    r = await send(cb(other_master_tid, "mo_accept_1")); check(any(getattr(c, "show_alert", False) for c in r), "foreign master cannot accept")
    # reject -> reassigned to other master
    r = await send(cb(first_master_tid, "mo_reject_1")); summarize("master rejects", r)
    o = (await q("SELECT * FROM orders WHERE id=1"))[0]
    other_id = 2 if o1["master_id"] == 1 else 1
    check(o["master_id"] == other_id and o["status"] == "assigned", "order reassigned to other master")
    check(any(getattr(c, "chat_id", None) == CLIENT and "boshqa usta" in (c.text or "") for c in r), "client told about new master")
    # second reject -> none left
    r = await send(cb(other_master_tid, "mo_reject_1")); summarize("second reject", r)
    o = (await q("SELECT * FROM orders WHERE id=1"))[0]
    check(o["master_id"] is None and o["status"] == "pending", "no master left -> pending")
    check(any(getattr(c, "chat_id", None) == ADMIN and "rad etdi" in (c.text or "") for c in r), "admin told about rejection")

    # ---- second order with saved phone: accept + done
    await send(msg(CLIENT, text=M.messages.BTN_ORDER)); await send(cb(CLIENT, "service_1")); await send(cb(CLIENT, "type_1"))
    r = await send(msg(CLIENT, text="Yunusobod 4, 7-uy")); summarize("phone step offers saved phone", r)
    check(any("+998901234567" in str(getattr(c, "reply_markup", "")) for c in r), "saved phone offered")
    await send(msg(CLIENT, text="+998901234567"))
    r = await send(cb(CLIENT, "confirm_yes")); summarize("order 2 confirmed", r)
    o2 = (await q("SELECT * FROM orders WHERE id=2"))[0]
    tid = MASTER1 if o2["master_id"] == 1 else MASTER2
    r = await send(cb(tid, "mo_done_2")); check(any(getattr(c, "show_alert", False) for c in r), "done before accept rejected")
    r = await send(cb(tid, "mo_accept_2")); summarize("accept", r)
    check(any(getattr(c, "chat_id", None) == CLIENT and "qabul qildi" in (c.text or "") for c in r), "client told accepted")
    r = await send(cb(tid, "mo_accept_2")); check(any(getattr(c, "show_alert", False) for c in r), "second accept rejected")
    r = await send(cb(tid, "mo_done_2")); summarize("done", r)
    check((await q("SELECT status FROM orders WHERE id=2"))[0]["status"] == "done", "order 2 done")

    # ---- third order, client cancels from my orders
    await send(msg(CLIENT, text=M.messages.BTN_ORDER)); await send(cb(CLIENT, "service_1")); await send(cb(CLIENT, "type_1"))
    await send(msg(CLIENT, text="Sergeli 1, 2-uy")); await send(msg(CLIENT, text="901234567")); await send(cb(CLIENT, "confirm_yes"))
    r = await send(msg(CLIENT, text=M.messages.BTN_MY_ORDERS)); summarize("my orders", r)
    check(any("uc_ask_3" in str(getattr(c, "reply_markup", "")) and "uc_ask_1" in str(getattr(c, "reply_markup", "")) and "uc_ask_2" not in str(getattr(c, "reply_markup", "")) for c in r), "cancel buttons only for open orders")
    r = await send(cb(OTHER, "uc_yes_3")); check(any(getattr(c, "show_alert", False) for c in r), "other user cannot cancel")
    await send(cb(CLIENT, "uc_ask_3"))
    r = await send(cb(CLIENT, "uc_yes_3")); summarize("client cancels", r)
    check((await q("SELECT status FROM orders WHERE id=3"))[0]["status"] == "cancelled", "order 3 cancelled")

    # ---- admin lists & delete/restore
    for i in range(25):
        await M.db.execute("INSERT INTO orders(user_id,service_id,service_type_id,user_phone) VALUES ($1,1,1,'+998900000000')", CLIENT)
    r = await send(cb(ADMIN, "orders_page_0")); summarize("orders page 0", r)
    r2 = await send(cb(ADMIN, "orders_page_2")); summarize("orders page 2", r2)
    check(any("(3/3)" in t for t in texts(r2)), "orders paginated (3 pages)")
    r = await send(cb(ADMIN, "masters_page_0")); summarize("masters list", r)
    r = await send(cb(ADMIN, "admin_delete_master")); await send(cb(ADMIN, "del_master_1"))
    r = await send(cb(ADMIN, "del_yes_1")); summarize("deleted", r)
    check(not (await M.master_repo.get_by_id(1)).is_active, "master1 deactivated")
    r = await send(cb(ADMIN, "admin_delete_master")); check("del_master_1" not in str(r), "inactive master not offered for deletion")
    r = await send(cb(MASTER1, "mo_accept_1")); check(any(getattr(c, "show_alert", False) for c in r), "inactive master cannot act")
    await send(cb(ADMIN, "admin_restore_master")); await send(cb(ADMIN, "restore_master_1"))
    check((await M.master_repo.get_by_id(1)).is_active, "master1 restored")

    # ---- misc
    r = await send(cb(CLIENT, "confirm_yes")); summarize("stale callback", r)
    check(len(r) == 1 and type(r[0]).__name__ == "AnswerCallbackQuery", "stale callback answered")
    r = await send(msg(CLIENT, text="salom")); check(texts(r) == [M.messages.UNKNOWN_INPUT], "random text -> fallback")
    r = await send(msg(CLIENT, text="/admin")); check(any("admin huquqi" in t for t in texts(r)), "non-admin /admin still denied")
    # orders whose service was deleted must not crash
    await M.db.execute("UPDATE orders SET service_id=NULL WHERE id=(SELECT max(id) FROM orders)")
    r = await send(msg(CLIENT, text=M.messages.BTN_MY_ORDERS)); check(any("Noma'lum" in t for t in texts(r)), "deleted service shows Noma'lum (no crash)")
    # group chats ignored
    global uid
    uid += 1
    g = Update(update_id=uid, message=Message(message_id=uid, date=datetime.now(), chat=Chat(id=-5, type="group"), from_user=tg_user(CLIENT), text="/start"))
    start = len(session.calls); await dp.feed_update(bot, g); check(len(session.calls) == start, "group messages ignored")
    # error handler
    await M.db.pool.close()
    r = await send(msg(CLIENT, text=M.messages.BTN_ORDER)); summarize("db down", r)
    check(texts(r) == [M.messages.ERROR_GENERAL], "error handler answers user")

    await M.on_shutdown()
    print("\nFAILS:", FAILS if FAILS else "none")
    return not FAILS


if __name__ == "__main__":
    if not VERBOSE:
        logging.getLogger("aiogram").setLevel(logging.WARNING)
    sys.exit(0 if asyncio.run(run()) else 1)
