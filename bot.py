# -*- coding: utf-8 -*-
# ============================================================
#  بوت نقاط كامل - نسخة موسعة
#  الهدية 1 نقطة | رسوم تحويل 5 | مكافأة إحالة 1 | متصدرين بالإحالات
#  pip install pyTelegramBotAPI flask
# ============================================================

import os
import time
import json
import random
import string
import sqlite3
import threading
import traceback
from datetime import datetime, timedelta

import telebot
from telebot import types
from flask import Flask

# ============================================================
#  الإعدادات
# ============================================================

BOT_TOKEN = "9010776315:AAHO-BBnzS30MJtyz7vBtSuWvdqj5HSubg8"
ADMIN_IDS = "9162090295,8478099489"
             if x.strip().isdigit()]

DB_PATH = os.getenv("DB_PATH", "")
if not DB_PATH:
    DB_PATH = "/data/bot_data.db" if os.path.isdir("/data") else "bot_data.db"

START_IMAGE_PATH = "start.jpg"

DEFAULT_SUPPORT_LINK = "https://t.me/username"
DEFAULT_WELCOME = (
    "👋 أهلاً {name}!\n\n"
    "🆔 آيديك: <code>{id}</code>\n"
    "⭐ نقاطك: <b>{points}</b>\n\n"
    "اختر من القائمة تحت 👇"
)

GIFT_MIN, GIFT_MAX = 1, 1
GIFT_COOLDOWN = 24 * 3600
REF_BONUS = 1
TRANSFER_MIN = 10
TRANSFER_FEE = 5
FLOOD_LIMIT = 8
FLOOD_WINDOW = 5

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")
DB_LOCK = threading.RLock()
FLOOD = {}

# ============================================================
#  قاعدة البيانات
# ============================================================

def db_execute(query, params=(), fetch=None):
    with DB_LOCK:
        con = sqlite3.connect(DB_PATH, timeout=15)
        try:
            cur = con.cursor()
            cur.execute(query, params)
            if fetch == "one":
                result = cur.fetchone()
            elif fetch == "all":
                result = cur.fetchall()
            else:
                result = None
            con.commit()
            return result
        finally:
            con.close()


def init_db():
    con = sqlite3.connect(DB_PATH, timeout=15)
    cur = con.cursor()
    cur.executescript("""
    CREATE TABLE IF NOT EXISTS users(
        user_id     INTEGER PRIMARY KEY,
        username    TEXT,
        first_name  TEXT,
        points      INTEGER DEFAULT 0,
        ref_by      INTEGER DEFAULT 0,
        ref_count   INTEGER DEFAULT 0,
        banned      INTEGER DEFAULT 0,
        joined_at   TEXT,
        last_gift   REAL DEFAULT 0,
        last_seen   TEXT
    );
    CREATE TABLE IF NOT EXISTS products(
        id      INTEGER PRIMARY KEY AUTOINCREMENT,
        name    TEXT,
        price   INTEGER,
        stock   INTEGER DEFAULT -1,
        active  INTEGER DEFAULT 1
    );
    CREATE TABLE IF NOT EXISTS orders(
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id     INTEGER,
        product_name TEXT,
        price       INTEGER,
        status      TEXT DEFAULT 'pending',
        created_at  TEXT
    );
    CREATE TABLE IF NOT EXISTS settings(
        key TEXT PRIMARY KEY,
        value TEXT
    );
    CREATE TABLE IF NOT EXISTS admins(
        user_id INTEGER PRIMARY KEY
    );
    CREATE TABLE IF NOT EXISTS codes(
        code     TEXT PRIMARY KEY,
        points   INTEGER,
        max_uses INTEGER DEFAULT 1,
        uses     INTEGER DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS logs(
        id   INTEGER PRIMARY KEY AUTOINCREMENT,
        text TEXT,
        ts   TEXT
    );
    """)
    con.commit()
    con.close()
    for a in ADMIN_IDS:
        db_execute("INSERT OR IGNORE INTO admins(user_id) VALUES(?)", (a,))
    defaults = {
        "btn_shop": "🛍️ المتجر",
        "btn_points": "⭐ نقاطي",
        "btn_gift": "🎁 الهدية اليومية",
        "btn_ref": "🔗 رابط الإحالة",
        "btn_transfer": "💸 تحويل نقاط",
        "btn_support": "📞 الدعم",
        "btn_profile": "🧾 معلوماتي",
        "btn_top": "🏆 المتصدرين",
        "btn_redeem": "🎟️ كود شحن",
        "welcome_text": DEFAULT_WELCOME,
        "support_link": DEFAULT_SUPPORT_LINK,
        "start_image": "",
        "channel": "",
        "force_join": "0",
        "gift_min": str(GIFT_MIN),
        "gift_max": str(GIFT_MAX),
        "gift_cd": str(GIFT_COOLDOWN),
        "ref_bonus": str(REF_BONUS),
        "transfer_min": str(TRANSFER_MIN),
        "transfer_fee": str(TRANSFER_FEE),
        "maintenance": "0",
        "db_version": "0",
    }
    for k, v in defaults.items():
        db_execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?,?)", (k, v))


def migrate_db():
    """ترحيل مرة وحدة فقط - كيصلح القيم القديمة فالداتابيز الموجودة."""
    try:
        ver = int(get_setting("db_version", "0") or 0)
    except ValueError:
        ver = 0
    if ver < 2:
        db_execute("UPDATE settings SET value='1' WHERE key='gift_min'")
        db_execute("UPDATE settings SET value='1' WHERE key='gift_max'")
        db_execute("INSERT OR IGNORE INTO settings(key,value) VALUES('gift_cd','86400')")
        db_execute("INSERT OR IGNORE INTO settings(key,value) VALUES('transfer_fee','5')")
        log_action("migration v2: gift=1, fee=5")
        print("✅ migration v2")
    if ver < 3:
        db_execute("UPDATE settings SET value='1' WHERE key='ref_bonus'")
        log_action("migration v3: ref_bonus=1")
        print("✅ migration v3")
    if ver < 3:
        set_setting("db_version", "3")


def get_setting(key, default=""):
    r = db_execute("SELECT value FROM settings WHERE key=?", (key,), fetch="one")
    return r[0] if r and r[0] is not None else default


def set_setting(key, value):
    db_execute("INSERT INTO settings(key, value) VALUES(?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def get_int_setting(key, default):
    try:
        return int(get_setting(key, str(default)) or default)
    except (ValueError, TypeError):
        return default


def log_action(text):
    db_execute("INSERT INTO logs(text, ts) VALUES(?,?)",
               (text, datetime.now().strftime("%Y-%m-%d %H:%M")))


# ============================================================
#  المستخدمين
# ============================================================

def ensure_user(u):
    r = db_execute("SELECT * FROM users WHERE user_id=?", (u.id,), fetch="one")
    if r:
        db_execute("UPDATE users SET username=?, first_name=?, last_seen=? WHERE user_id=?",
                   (u.username, u.first_name, datetime.now().strftime("%Y-%m-%d %H:%M"), u.id))
        return r
    db_execute("INSERT INTO users(user_id, username, first_name, joined_at, last_seen) "
               "VALUES(?,?,?,?,?)",
               (u.id, u.username, u.first_name,
                datetime.now().strftime("%Y-%m-%d %H:%M"),
                datetime.now().strftime("%Y-%m-%d %H:%M")))
    return db_execute("SELECT * FROM users WHERE user_id=?", (u.id,), fetch="one")


def get_user(uid):
    return db_execute("SELECT * FROM users WHERE user_id=?", (uid,), fetch="one")


def get_points(uid):
    u = get_user(uid)
    return u[3] if u else 0


def update_points(uid, delta):
    db_execute("UPDATE users SET points = MAX(0, points + ?) WHERE user_id=?", (delta, uid))


def is_admin(uid):
    return bool(db_execute("SELECT 1 FROM admins WHERE user_id=?", (uid,), fetch="one"))


def is_banned(uid):
    u = get_user(uid)
    return bool(u and u[6])


def rank_of(uid):
    """الترتيب حسب عدد الإحالات."""
    r = db_execute("SELECT COUNT(*)+1 FROM users WHERE ref_count > "
                   "(SELECT ref_count FROM users WHERE user_id=?)", (uid,), fetch="one")
    return r[0] if r else 0


# ============================================================
#  الحماية
# ============================================================

def guard(call, require_admin=False):
    uid = call.from_user.id
    if is_banned(uid):
        safe_answer(call, "🚫 أنت محظور من استخدام البوت", alert=True)
        return False
    if require_admin and not is_admin(uid):
        safe_answer(call, "⛔ هذا للأدمن فقط", alert=True)
        return False
    return True


def safe_answer(call, text="", alert=False):
    try:
        bot.answer_callback_query(call.id, text, show_alert=alert)
    except Exception:
        pass


def flood_ok(uid):
    now = time.time()
    arr = [t for t in FLOOD.get(uid, []) if now - t < FLOOD_WINDOW]
    arr.append(now)
    FLOOD[uid] = arr
    return len(arr) <= FLOOD_LIMIT


def check_join(uid):
    if get_setting("force_join", "0") != "1":
        return True
    ch = get_setting("channel", "")
    if not ch:
        return True
    try:
        m = bot.get_chat_member(ch, uid)
        return m.status in ("member", "administrator", "creator")
    except Exception:
        return True


# ============================================================
#  كيبوردات
# ============================================================

def btn(key):
    return get_setting(key, key)


def main_menu():
    m = types.InlineKeyboardMarkup(row_width=2)
    m.row(
        types.InlineKeyboardButton(btn("btn_shop"), callback_data="shop", style="primary"),
        types.InlineKeyboardButton(btn("btn_points"), callback_data="my_points", style="success"),
    )
    m.row(
        types.InlineKeyboardButton(btn("btn_ref"), callback_data="my_ref", style="primary"),
        types.InlineKeyboardButton(btn("btn_transfer"), callback_data="transfer", style="primary"),
    )
    m.row(
        types.InlineKeyboardButton(btn("btn_gift"), callback_data="daily_gift", style="success"),
        types.InlineKeyboardButton(btn("btn_top"), callback_data="top", style="primary"),
    )
    m.row(
        types.InlineKeyboardButton(btn("btn_profile"), callback_data="profile", style="primary"),
        types.InlineKeyboardButton(btn("btn_redeem"), callback_data="redeem", style="primary"),
    )
    m.row(types.InlineKeyboardButton(btn("btn_support"), url=get_support_link(), style="primary"))
    return m


def get_support_link():
    link = get_setting("support_link", DEFAULT_SUPPORT_LINK)
    return link if link.startswith("http") else DEFAULT_SUPPORT_LINK


def back_btn(data="main_menu", label="⬅️ رجوع"):
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton(label, callback_data=data, style="danger"))
    return m


def join_kb():
    m = types.InlineKeyboardMarkup()
    ch = get_setting("channel", "")
    if ch:
        m.add(types.InlineKeyboardButton("📢 اشترك بالقناة", url=f"https://t.me/{ch.lstrip('@')}",
                                         style="primary"))
    m.add(types.InlineKeyboardButton("✅ تحقق", callback_data="check_join", style="success"))
    return m


# ============================================================
#  إرسال رسالة البداية (بصورة)
# ============================================================

def send_start(chat_id, text, markup):
    file_id = get_setting("start_image", "")
    caption = text[:1020]
    rest = text[1020:]

    def _photo(src):
        try:
            bot.send_photo(chat_id, src, caption=caption, reply_markup=markup)
            if rest:
                bot.send_message(chat_id, rest)
            return True
        except Exception:
            return False

    if file_id and _photo(file_id):
        return
    if os.path.exists(START_IMAGE_PATH):
        try:
            with open(START_IMAGE_PATH, "rb") as f:
                if _photo(f):
                    return
        except Exception:
            pass
    bot.send_message(chat_id, text, reply_markup=markup)


def build_welcome(u):
    txt = get_setting("welcome_text", DEFAULT_WELCOME)
    return (txt.replace("{name}", u.first_name or "صديقي")
               .replace("{points}", str(get_points(u.id)))
               .replace("{id}", str(u.id)))


# ============================================================
#  /start
# ============================================================

@bot.message_handler(commands=["start"])
def cmd_start(message):
    u = message.from_user
    if is_banned(u.id):
        bot.reply_to(message, "🚫 أنت محظور.")
        return

    row = ensure_user(u)

    args = message.text.split(maxsplit=1)
    if len(args) > 1 and args[1].startswith("ref_"):
        try:
            ref_id = int(args[1].replace("ref_", ""))
        except ValueError:
            ref_id = 0
        if ref_id and ref_id != u.id and row[4] == 0:
            db_execute("UPDATE users SET ref_by=? WHERE user_id=?", (ref_id, u.id))
            bonus = get_int_setting("ref_bonus", REF_BONUS)
            db_execute("UPDATE users SET ref_count = ref_count + 1 WHERE user_id=?", (ref_id,))
            update_points(ref_id, bonus)
            try:
                bot.send_message(ref_id, f"🎉 انضم شخص برابطك! +{bonus} نقطة")
            except Exception:
                pass

    if not check_join(u.id):
        bot.send_message(message.chat.id, "📢 لازم تشترك بالقناة أولاً:", reply_markup=join_kb())
        return

    if get_setting("maintenance", "0") == "1" and not is_admin(u.id):
        bot.send_message(message.chat.id, "🛠️ البوت في صيانة، رجع بعدين.")
        return

    send_start(message.chat.id, build_welcome(u), main_menu())


@bot.message_handler(commands=["menu"])
def cmd_menu(message):
    ensure_user(message.from_user)
    bot.send_message(message.chat.id, "📋 القائمة الرئيسية:", reply_markup=main_menu())


@bot.callback_query_handler(func=lambda c: c.data == "check_join")
def cb_check_join(call):
    if not check_join(call.from_user.id):
        safe_answer(call, "❌ ما زلت مشترك؟", alert=True)
        return
    safe_answer(call, "✅ تم")
    u = ensure_user(call.from_user)
    send_start(call.message.chat.id, build_welcome(u), main_menu())


@bot.callback_query_handler(func=lambda c: c.data == "main_menu")
def cb_main_menu(call):
    if not guard(call):
        return
    txt = build_welcome(call.from_user)
    try:
        bot.edit_message_text(txt, call.message.chat.id, call.message.message_id,
                              reply_markup=main_menu())
    except Exception:
        bot.send_message(call.message.chat.id, txt, reply_markup=main_menu())
    safe_answer(call)


# ============================================================
#  المتجر
# ============================================================

@bot.callback_query_handler(func=lambda c: c.data == "shop")
def cb_shop(call):
    if not guard(call):
        return
    prods = db_execute("SELECT * FROM products WHERE active=1 ORDER BY price ASC", fetch="all")
    txt = "🛍️ <b>المتجر</b>\n\n⭐ نقاطك: <b>{}</b>\n\n".format(get_points(call.from_user.id))
    m = types.InlineKeyboardMarkup(row_width=1)
    if not prods:
        txt += "لا توجد منتجات حالياً."
    for p in prods:
        stock = "∞" if p[3] < 0 else p[3]
        txt += f"• {p[1]} — <b>{p[2]}</b> نقطة | مخزون: {stock}\n"
        if p[3] != 0:
            m.add(types.InlineKeyboardButton(f"🛒 {p[1]} ({p[2]})",
                                             callback_data=f"buy_{p[0]}", style="success"))
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="main_menu", style="danger"))
    try:
        bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=m)
    except Exception:
        bot.send_message(call.message.chat.id, txt, reply_markup=m)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data.startswith("buy_"))
def cb_buy(call):
    if not guard(call):
        return
    pid = int(call.data.split("_")[1])
    p = db_execute("SELECT * FROM products WHERE id=? AND active=1", (pid,), fetch="one")
    if not p:
        safe_answer(call, "❌ المنتج غير موجود", alert=True)
        return
    if p[3] == 0:
        safe_answer(call, "❌ نفد المخزون", alert=True)
        return
    uid = call.from_user.id
    if get_points(uid) < p[2]:
        safe_answer(call, "❌ نقاطك ما تكفي", alert=True)
        return

    update_points(uid, -p[2])
    if p[3] > 0:
        db_execute("UPDATE products SET stock = stock - 1 WHERE id=?", (pid,))
        if p[3] - 1 == 0:
            db_execute("UPDATE products SET active=0 WHERE id=?", (pid,))
    db_execute("INSERT INTO orders(user_id, product_name, price, created_at) VALUES(?,?,?,?)",
               (uid, p[1], p[2], datetime.now().strftime("%Y-%m-%d %H:%M")))
    oid = db_execute("SELECT last_insert_rowid()", fetch="one")[0]

    safe_answer(call, "✅ تم إرسال طلبك")
    bot.send_message(uid, f"🧾 تم تسجيل طلبك #{oid}\n📦 {p[1]}\n💰 {p[2]} نقطة\n⏳ بانتظار موافقة الإدارة.")
    for a in db_execute("SELECT user_id FROM admins", fetch="all"):
        try:
            bot.send_message(a[0], f"🔔 طلب جديد #{oid} من {uid} — {p[1]}")
        except Exception:
            pass
    log_action(f"طلب #{oid} من {uid} للمنتج {p[1]}")


# ============================================================
#  نقاطي / معلوماتي / المتصدرين (بالإحالات)
# ============================================================

@bot.callback_query_handler(func=lambda c: c.data == "my_points")
def cb_points(call):
    if not guard(call):
        return
    uid = call.from_user.id
    u = get_user(uid)
    txt = (f"⭐ <b>نقاطك</b>\n\n💰 الرصيد: <b>{get_points(uid)}</b>\n"
           f"👥 إحالاتك: {u[5]}\n🏅 ترتيبك بالإحالات: #{rank_of(uid)}")
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id,
                          reply_markup=back_btn())
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "profile")
def cb_profile(call):
    if not guard(call):
        return
    uid = call.from_user.id
    u = get_user(uid)
    txt = (f"🧾 <b>معلوماتي</b>\n\n"
           f"🆔 <code>{uid}</code>\n"
           f"👤 {u[2]}\n"
           f"⭐ النقاط: {u[3]}\n"
           f"👥 الإحالات: {u[5]}\n"
           f"📅 الانضمام: {u[7]}\n"
           f"🏅 ترتيبك بالإحالات: #{rank_of(uid)}")
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id,
                          reply_markup=back_btn())
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "top")
def cb_top(call):
    if not guard(call):
        return
    rows = db_execute("SELECT user_id, first_name, ref_count FROM users "
                      "WHERE banned=0 AND ref_count > 0 "
                      "ORDER BY ref_count DESC LIMIT 10", fetch="all")
    txt = "🏆 <b>أفضل الداعين</b>\n\n"
    medals = ["🥇", "🥈", "🥉"]
    for i, r in enumerate(rows):
        head = medals[i] if i < 3 else f"{i+1}."
        txt += f"{head} {r[1] or 'مستخدم'} — {r[2]} دعوة\n"
    if not rows:
        txt += "لا يوجد أحد بعد."
    txt += f"\n👤 إحالاتك: {get_user(call.from_user.id)[5]}"
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id,
                          reply_markup=back_btn())
    safe_answer(call)


# ============================================================
#  الهدية اليومية
# ============================================================

@bot.callback_query_handler(func=lambda c: c.data == "daily_gift")
def cb_gift(call):
    if not guard(call):
        return
    uid = call.from_user.id
    u = get_user(uid)
    now = time.time()
    cooldown = max(60, get_int_setting("gift_cd", GIFT_COOLDOWN))
    last = u[8] or 0
    if now - last < cooldown:
        left = int(cooldown - (now - last))
        h, m = left // 3600, (left % 3600) // 60
        safe_answer(call, f"⏳ رجع بعد {h}س {m}د", alert=True)
        return
    lo = max(1, get_int_setting("gift_min", GIFT_MIN))
    hi = max(lo, get_int_setting("gift_max", GIFT_MAX))
    amount = random.randint(lo, hi)
    update_points(uid, amount)
    db_execute("UPDATE users SET last_gift=? WHERE user_id=?", (now, uid))
    safe_answer(call, f"🎁 +{amount} نقطة", alert=True)
    try:
        bot.edit_message_text(
            f"🎁 أخذت هديتك اليومية: <b>+{amount}</b> نقطة\n⭐ رصيدك: {get_points(uid)}",
            call.message.chat.id, call.message.message_id, reply_markup=back_btn())
    except Exception:
        pass


# ============================================================
#  الإحالة
# ============================================================

@bot.callback_query_handler(func=lambda c: c.data == "my_ref")
def cb_ref(call):
    if not guard(call):
        return
    uid = call.from_user.id
    u = get_user(uid)
    try:
        me = bot.get_me().username
        link = f"https://t.me/{me}?start=ref_{uid}"
    except Exception:
        link = "تعذر توليد الرابط"
    bonus = get_setting("ref_bonus", str(REF_BONUS))
    txt = (f"🔗 <b>رابط الإحالة</b>\n\n<code>{link}</code>\n\n"
           f"👥 عدد إحالاتك: {u[5]}\n"
           f"🎁 مكافأة كل إحالة: {bonus} نقطة\n"
           f"🏅 ترتيبك بالإحالات: #{rank_of(uid)}")
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton("📤 مشاركة", url=f"https://t.me/share/url?url={link}",
                                     style="success"))
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="main_menu", style="danger"))
    try:
        bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=m)
    except Exception:
        bot.send_message(call.message.chat.id, txt, reply_markup=m)
    safe_answer(call)


# ============================================================
#  التحويل (رسوم على المرسل)
# ============================================================

@bot.callback_query_handler(func=lambda c: c.data == "transfer")
def cb_transfer(call):
    if not guard(call):
        return
    uid = call.from_user.id
    fee = get_int_setting("transfer_fee", TRANSFER_FEE)
    minimum = get_int_setting("transfer_min", TRANSFER_MIN)
    if get_points(uid) < minimum + fee:
        safe_answer(call, f"❌ تحتاج {minimum + fee} نقطة على الأقل", alert=True)
        return
    msg = bot.send_message(
        call.message.chat.id,
        f"💸 أرسل: <code>الآيدي المبلغ</code>\n"
        f"مثال: <code>123456789 50</code>\n\n"
        f"⚠️ الحد الأدنى: {minimum} نقطة\n"
        f"🧾 رسوم التحويل: <b>{fee}</b> نقطة (تتخصم منك فوق المبلغ)\n"
        f"⭐ رصيدك: {get_points(uid)}")
    bot.register_next_step_handler(msg, do_transfer, uid)
    safe_answer(call)


def do_transfer(message, uid):
    parts = (message.text or "").split()
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        bot.send_message(message.chat.id, "❌ صيغة خاطئة. أرسل: الآيدي المبلغ")
        return
    to_id, amount = int(parts[0]), int(parts[1])
    minimum = get_int_setting("transfer_min", TRANSFER_MIN)
    fee = get_int_setting("transfer_fee", TRANSFER_FEE)
    total = amount + fee

    if to_id == uid:
        bot.send_message(message.chat.id, "❌ ما تقدر تحول لنفسك.")
        return
    if amount < minimum:
        bot.send_message(message.chat.id, f"❌ الحد الأدنى {minimum} نقطة.")
        return
    if get_points(uid) < total:
        bot.send_message(message.chat.id,
                         f"❌ رصيدك ما يكفي.\nالمطلوب: {total} ({amount} + {fee} رسوم)")
        return
    if not get_user(to_id):
        bot.send_message(message.chat.id, "❌ المستخدم غير موجود بالبوت.")
        return

    update_points(uid, -total)
    update_points(to_id, amount)
    log_action(f"تحويل {amount} من {uid} إلى {to_id} (رسوم {fee})")
    bot.send_message(message.chat.id,
                     f"✅ حوّلت {amount} نقطة.\n🧾 الرسوم: {fee}\n⭐ رصيدك: {get_points(uid)}")
    try:
        bot.send_message(to_id, f"💸 وصلك تحويل {amount} نقطة من {uid}.")
    except Exception:
        pass


# ============================================================
#  كود الشحن
# ============================================================

@bot.callback_query_handler(func=lambda c: c.data == "redeem")
def cb_redeem(call):
    if not guard(call):
        return
    msg = bot.send_message(call.message.chat.id, "🎟️ أرسل الكود:")
    bot.register_next_step_handler(msg, do_redeem, call.from_user.id)
    safe_answer(call)


def do_redeem(message, uid):
    code = (message.text or "").strip()
    c = db_execute("SELECT * FROM codes WHERE code=?", (code,), fetch="one")
    if not c:
        bot.send_message(message.chat.id, "❌ كود غير صحيح.")
        return
    if c[3] >= c[2]:
        bot.send_message(message.chat.id, "❌ الكود استنفد.")
        return
    db_execute("UPDATE codes SET uses = uses + 1 WHERE code=?", (code,))
    update_points(uid, c[1])
    bot.send_message(message.chat.id, f"✅ تم شحن <b>{c[1]}</b> نقطة.\n⭐ رصيدك: {get_points(uid)}")


# ============================================================
#  لوحة الأدمن
# ============================================================

def admin_panel_kb():
    m = types.InlineKeyboardMarkup(row_width=2)
    m.row(types.InlineKeyboardButton("📊 إحصائيات", callback_data="admin_stats", style="primary"),
          types.InlineKeyboardButton("👥 المستخدمون", callback_data="admin_users", style="primary"))
    m.row(types.InlineKeyboardButton("📋 الطلبات", callback_data="admin_orders", style="success"),
          types.InlineKeyboardButton("📦 المنتجات", callback_data="admin_products", style="primary"))
    m.row(types.InlineKeyboardButton("🎟️ الأكواد", callback_data="admin_codes", style="primary"),
          types.InlineKeyboardButton("👑 الأدمنية", callback_data="admin_admins", style="primary"))
    m.row(types.InlineKeyboardButton("📢 إذاعة", callback_data="admin_broadcast", style="success"),
          types.InlineKeyboardButton("✏️ الأزرار", callback_data="admin_buttons", style="primary"))
    m.row(types.InlineKeyboardButton("👋 رسالة الترحيب", callback_data="admin_welcome", style="primary"),
          types.InlineKeyboardButton("🖼️ صورة البداية", callback_data="admin_start_image", style="primary"))
    m.row(types.InlineKeyboardButton("📞 رابط الدعم", callback_data="admin_support", style="primary"),
          types.InlineKeyboardButton("📢 قناة الاشتراك", callback_data="admin_channel", style="primary"))
    m.row(types.InlineKeyboardButton("🎁 إعدادات الهدية", callback_data="admin_gift_cfg", style="primary"),
          types.InlineKeyboardButton("🔗 مكافأة الإحالة", callback_data="admin_ref_cfg", style="primary"))
    m.row(types.InlineKeyboardButton("💸 إعدادات التحويل", callback_data="admin_transfer_cfg", style="primary"),
          types.InlineKeyboardButton("🛠️ صيانة", callback_data="admin_maintenance", style="danger"))
    m.row(types.InlineKeyboardButton("🗂️ اللوج", callback_data="admin_logs", style="primary"),
          types.InlineKeyboardButton("💾 نسخة احتياطية", callback_data="admin_backup", style="success"))
    m.row(types.InlineKeyboardButton("⬅️ إغلاق", callback_data="admin_close", style="danger"))
    return m


@bot.message_handler(commands=["admin"])
def cmd_admin(message):
    if not is_admin(message.from_user.id):
        bot.reply_to(message, "⛔ للأدمن فقط")
        return
    bot.send_message(message.chat.id, "🛠️ <b>لوحة الأدمن</b>", reply_markup=admin_panel_kb())


@bot.callback_query_handler(func=lambda c: c.data == "admin_panel")
def cb_admin_panel(call):
    if not guard(call, require_admin=True):
        return
    bot.edit_message_text("🛠️ <b>لوحة الأدمن</b>", call.message.chat.id,
                          call.message.message_id, reply_markup=admin_panel_kb())
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "admin_close")
def cb_admin_close(call):
    if not guard(call, require_admin=True):
        return
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "admin_stats")
def cb_admin_stats(call):
    if not guard(call, require_admin=True):
        return
    users = db_execute("SELECT COUNT(*) FROM users", fetch="one")[0]
    banned = db_execute("SELECT COUNT(*) FROM users WHERE banned=1", fetch="one")[0]
    points = db_execute("SELECT COALESCE(SUM(points),0) FROM users", fetch="one")[0]
    refs = db_execute("SELECT COALESCE(SUM(ref_count),0) FROM users", fetch="one")[0]
    orders = db_execute("SELECT COUNT(*) FROM orders", fetch="one")[0]
    pend = db_execute("SELECT COUNT(*) FROM orders WHERE status='pending'", fetch="one")[0]
    today = datetime.now().strftime("%Y-%m-%d")
    new_today = db_execute("SELECT COUNT(*) FROM users WHERE joined_at LIKE ?",
                           (today + "%",), fetch="one")[0]
    txt = (f"📊 <b>إحصائيات</b>\n\n"
           f"👥 المستخدمون: {users}\n🆕 اليوم: {new_today}\n🚫 المحظورون: {banned}\n"
           f"⭐ مجموع النقاط: {points}\n👥 مجموع الإحالات: {refs}\n"
           f"📋 الطلبات: {orders} (معلقة: {pend})")
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id,
                          reply_markup=back_btn("admin_panel"))
    safe_answer(call)


# ---------- المستخدمون ----------

@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_users"))
def cb_admin_users(call):
    if not guard(call, require_admin=True):
        return
    page = 0
    if "_" in call.data[11:]:
        try:
            page = max(0, int(call.data.split("_")[2]))
        except ValueError:
            page = 0
    rows = db_execute("SELECT user_id, first_name, points, banned FROM users "
                      "ORDER BY points DESC LIMIT 10 OFFSET ?", (page * 10,), fetch="all")
    txt = f"👥 <b>المستخدمون</b> — صفحة {page + 1}\n\n"
    m = types.InlineKeyboardMarkup(row_width=2)
    for r in rows:
        flag = "🚫" if r[3] else "✅"
        txt += f"{flag} {r[1] or 'مستخدم'} — <code>{r[0]}</code> — {r[2]}⭐\n"
        m.add(types.InlineKeyboardButton(f"⚙️ {r[0]}", callback_data=f"admin_user_{r[0]}",
                                         style="primary"))
    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️", callback_data=f"admin_users_{page-1}",
                                              style="primary"))
    nav.append(types.InlineKeyboardButton("🔎 بحث", callback_data="admin_search",
                                          style="success"))
    nav.append(types.InlineKeyboardButton("➡️", callback_data=f"admin_users_{page+1}",
                                          style="primary"))
    m.row(*nav)
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_panel", style="danger"))
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=m)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "admin_search")
def cb_admin_search(call):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(call.message.chat.id, "🔎 أرسل الآيدي أو اليوزر:")
    bot.register_next_step_handler(msg, do_admin_search)
    safe_answer(call)


def do_admin_search(message):
    q = (message.text or "").strip().lstrip("@")
    if q.isdigit():
        u = get_user(int(q))
    else:
        u = db_execute("SELECT * FROM users WHERE username=?", (q,), fetch="one")
    if not u:
        bot.send_message(message.chat.id, "❌ غير موجود.")
        return
    show_user_card(message.chat.id, u)


def show_user_card(chat_id, u):
    txt = (f"👤 <b>{u[2]}</b>\n🆔 <code>{u[0]}</code>\n"
           f"⭐ النقاط: {u[3]}\n👥 الإحالات: {u[5]}\n"
           f"🚫 محظور: {'نعم' if u[6] else 'لا'}")
    m = types.InlineKeyboardMarkup(row_width=2)
    m.row(types.InlineKeyboardButton("➕ نقاط", callback_data=f"admin_addpts_{u[0]}", style="success"),
          types.InlineKeyboardButton("➖ خصم", callback_data=f"admin_subpts_{u[0]}", style="danger"))
    if u[6]:
        m.add(types.InlineKeyboardButton("✅ فك الحظر", callback_data=f"admin_unban_{u[0]}",
                                         style="success"))
    else:
        m.add(types.InlineKeyboardButton("🚫 حظر", callback_data=f"admin_ban_{u[0]}", style="danger"))
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_users", style="primary"))
    bot.send_message(chat_id, txt, reply_markup=m)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_user_"))
def cb_admin_user(call):
    if not guard(call, require_admin=True):
        return
    try:
        uid = int(call.data.split("_")[2])
    except (IndexError, ValueError):
        return
    u = get_user(uid)
    if not u:
        safe_answer(call, "❌ غير موجود", alert=True)
        return
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass
    show_user_card(call.message.chat.id, u)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_ban_"))
def cb_admin_ban(call):
    if not guard(call, require_admin=True):
        return
    uid = int(call.data.split("_")[2])
    db_execute("UPDATE users SET banned=1 WHERE user_id=?", (uid,))
    log_action(f"حظر {uid} بواسطة {call.from_user.id}")
    safe_answer(call, "🚫 حُظر")
    try:
        bot.send_message(uid, "🚫 تم حظرك من البوت.")
    except Exception:
        pass


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_unban_"))
def cb_admin_unban(call):
    if not guard(call, require_admin=True):
        return
    uid = int(call.data.split("_")[2])
    db_execute("UPDATE users SET banned=0 WHERE user_id=?", (uid,))
    log_action(f"فك حظر {uid} بواسطة {call.from_user.id}")
    safe_answer(call, "✅ فُك الحظر")
    try:
        bot.send_message(uid, "✅ تم فك حظرك.")
    except Exception:
        pass


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_addpts_"))
def cb_admin_addpts(call):
    if not guard(call, require_admin=True):
        return
    uid = int(call.data.split("_")[2])
    msg = bot.send_message(call.message.chat.id, f"➕ كم نقطة تزيد لـ {uid}؟")
    bot.register_next_step_handler(msg, lambda m: apply_pts(m, uid, 1))
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_subpts_"))
def cb_admin_subpts(call):
    if not guard(call, require_admin=True):
        return
    uid = int(call.data.split("_")[2])
    msg = bot.send_message(call.message.chat.id, f"➖ كم نقطة تخصم من {uid}؟")
    bot.register_next_step_handler(msg, lambda m: apply_pts(m, uid, -1))
    safe_answer(call)


def apply_pts(message, uid, sign):
    if not (message.text or "").strip().isdigit():
        bot.send_message(message.chat.id, "❌ رقم غير صحيح.")
        return
    amount = int(message.text.strip()) * sign
    update_points(uid, amount)
    log_action(f"تعديل نقاط {uid}: {amount:+d} بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, f"✅ صار رصيده {get_points(uid)}")
    try:
        bot.send_message(uid, f"⭐ تعديل رصيدك: {amount:+d}\nالرصيد الآن: {get_points(uid)}")
    except Exception:
        pass


# ---------- المنتجات ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_products")
def cb_admin_products(call):
    if not guard(call, require_admin=True):
        return
    rows = db_execute("SELECT * FROM products ORDER BY id DESC", fetch="all")
    txt = "📦 <b>المنتجات</b>\n\n"
    m = types.InlineKeyboardMarkup(row_width=2)
    for p in rows:
        st = "∞" if p[3] < 0 else p[3]
        txt += f"#{p[0]} {p[1]} — {p[2]}⭐ — مخزون {st} — {'مفعل' if p[4] else 'موقوف'}\n"
        m.row(
            types.InlineKeyboardButton(f"✏️ #{p[0]}", callback_data=f"admin_prod_edit_{p[0]}",
                                       style="primary"),
            types.InlineKeyboardButton(f"🗑️ #{p[0]}", callback_data=f"admin_prod_del_{p[0]}",
                                       style="danger"),
        )
    m.add(types.InlineKeyboardButton("➕ منتج جديد", callback_data="admin_prod_add",
                                     style="success"))
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_panel", style="danger"))
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=m)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "admin_prod_add")
def cb_prod_add(call):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(call.message.chat.id, "أرسل: الاسم | السعر | المخزون (-1 = لا نهائي)")
    bot.register_next_step_handler(msg, save_prod)
    safe_answer(call)


def save_prod(message):
    parts = [x.strip() for x in (message.text or "").split("|")]
    if len(parts) != 3:
        bot.send_message(message.chat.id, "❌ صيغة خاطئة.")
        return
    try:
        price, stock = int(parts[1]), int(parts[2])
    except ValueError:
        bot.send_message(message.chat.id, "❌ السعر والمخزون أرقام.")
        return
    db_execute("INSERT INTO products(name, price, stock) VALUES(?,?,?)", (parts[0], price, stock))
    log_action(f"إضافة منتج {parts[0]} بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ أُضيف المنتج.")


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_prod_del_"))
def cb_prod_del(call):
    if not guard(call, require_admin=True):
        return
    pid = int(call.data.split("_")[3])
    db_execute("DELETE FROM products WHERE id=?", (pid,))
    log_action(f"حذف منتج {pid} بواسطة {call.from_user.id}")
    safe_answer(call, "🗑️ حُذف")
    cb_admin_products(call)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_prod_edit_"))
def cb_prod_edit(call):
    if not guard(call, require_admin=True):
        return
    pid = int(call.data.split("_")[3])
    p = db_execute("SELECT * FROM products WHERE id=?", (pid,), fetch="one")
    if not p:
        safe_answer(call, "❌ غير موجود", alert=True)
        return
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton("✏️ الاسم", callback_data=f"admin_pf_name_{pid}",
                                     style="primary"))
    m.add(types.InlineKeyboardButton("💰 السعر", callback_data=f"admin_pf_price_{pid}",
                                     style="primary"))
    m.add(types.InlineKeyboardButton("📦 المخزون", callback_data=f"admin_pf_stock_{pid}",
                                     style="primary"))
    m.add(types.InlineKeyboardButton("🔁 تفعيل/إيقاف", callback_data=f"admin_pf_toggle_{pid}",
                                     style="success"))
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_products", style="danger"))
    bot.edit_message_text(f"✏️ تعديل: {p[1]}", call.message.chat.id, call.message.message_id,
                          reply_markup=m)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_pf_"))
def cb_prod_field(call):
    if not guard(call, require_admin=True):
        return
    try:
        _, _, field, pid = call.data.split("_")
        pid = int(pid)
    except (ValueError, IndexError):
        return
    if field == "toggle":
        db_execute("UPDATE products SET active = 1 - active WHERE id=?", (pid,))
        safe_answer(call, "🔁 تم")
        return
    msg = bot.send_message(call.message.chat.id, f"أرسل القيمة الجديدة لـ {field}:")
    bot.register_next_step_handler(msg, lambda m: save_prod_field(m, pid, field))
    safe_answer(call)


def save_prod_field(message, pid, field):
    if field not in ("name", "price", "stock"):
        return
    val = (message.text or "").strip()
    if field in ("price", "stock"):
        if not val.lstrip("-").isdigit():
            bot.send_message(message.chat.id, "❌ رقم غير صحيح.")
            return
        val = int(val)
    db_execute(f"UPDATE products SET {field}=? WHERE id=?", (val, pid))
    log_action(f"تعديل منتج {pid} حقل {field} بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ حُفظ")


# ---------- الطلبات ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_orders")
def admin_orders(call):
    if not guard(call, require_admin=True):
        return
    orders = db_execute("SELECT * FROM orders WHERE status='pending'", fetch="all")
    markup = types.InlineKeyboardMarkup(row_width=2)
    text = "📋 الطلبات المعلقة:\n\n"
    if not orders:
        text += "لا يوجد."
    for o in orders:
        text += f"🔢 #{o[0]} | 👤 {o[1]} | 📦 {o[2]} | 💰 {o[3]}\n"
        markup.add(
            types.InlineKeyboardButton(f"✅ #{o[0]}", callback_data=f"admin_complete_{o[0]}",
                                       style="success"),
            types.InlineKeyboardButton(f"❌ #{o[0]}", callback_data=f"admin_reject_{o[0]}",
                                       style="danger"),
        )
    markup.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_panel", style="primary"))
    bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=markup)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_complete_"))
def complete_order(call):
    if not guard(call, require_admin=True):
        return
    order_id = int(call.data.split("_")[2])
    o = db_execute("SELECT * FROM orders WHERE id=?", (order_id,), fetch="one")
    if not o or o[4] != "pending":
        safe_answer(call, "⚠️ الطلب غير معلق", alert=True)
        return
    db_execute("UPDATE orders SET status='completed' WHERE id=?", (order_id,))
    support_link = get_support_link()
    try:
        bot.send_message(o[1], f"✅ تم طلبك #{order_id}!\n📦 {o[2]}",
                         reply_markup=types.InlineKeyboardMarkup().add(
                             types.InlineKeyboardButton("📞 تواصل", url=support_link,
                                                        style="primary")))
    except Exception:
        pass
    log_action(f"قبول طلب {order_id} بواسطة {call.from_user.id}")
    safe_answer(call, "✅!")
    admin_orders(call)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_reject_"))
def reject_order(call):
    if not guard(call, require_admin=True):
        return
    order_id = int(call.data.split("_")[2])
    o = db_execute("SELECT * FROM orders WHERE id=?", (order_id,), fetch="one")
    if not o or o[4] != "pending":
        safe_answer(call, "⚠️ الطلب غير معلق", alert=True)
        return
    db_execute("UPDATE orders SET status='rejected' WHERE id=?", (order_id,))
    update_points(o[1], o[3])
    try:
        bot.send_message(o[1], f"❌ تم رفض طلبك #{order_id}، ورجعتلك نقاطك.")
    except Exception:
        pass
    log_action(f"رفض طلب {order_id} بواسطة {call.from_user.id}")
    safe_answer(call, "❌!")
    admin_orders(call)


# ---------- الأكواد ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_codes")
def cb_admin_codes(call):
    if not guard(call, require_admin=True):
        return
    rows = db_execute("SELECT * FROM codes ORDER BY code DESC LIMIT 15", fetch="all")
    txt = "🎟️ <b>الأكواد</b>\n\n"
    for c in rows:
        txt += f"<code>{c[0]}</code> — {c[1]}⭐ — {c[3]}/{c[2]}\n"
    if not rows:
        txt += "لا يوجد."
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton("➕ توليد كود", callback_data="admin_code_add",
                                     style="success"))
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_panel", style="danger"))
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=m)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "admin_code_add")
def cb_code_add(call):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(call.message.chat.id, "أرسل: النقاط | عدد الاستخدامات")
    bot.register_next_step_handler(msg, save_code)
    safe_answer(call)


def save_code(message):
    parts = (message.text or "").split("|")
    if len(parts) != 2 or not all(p.strip().isdigit() for p in parts):
        bot.send_message(message.chat.id, "❌ صيغة خاطئة.")
        return
    pts, uses = int(parts[0].strip()), int(parts[1].strip())
    code = "".join(random.choices(string.ascii_uppercase + string.digits, k=10))
    db_execute("INSERT INTO codes(code, points, max_uses) VALUES(?,?,?)", (code, pts, uses))
    log_action(f"توليد كود {code} بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, f"✅ الكود: <code>{code}</code>")


# ---------- الأدمنية ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_admins")
def cb_admin_admins(call):
    if not guard(call, require_admin=True):
        return
    rows = db_execute("SELECT user_id FROM admins", fetch="all")
    txt = "👑 <b>الأدمنية</b>\n\n" + "\n".join(f"<code>{r[0]}</code>" for r in rows)
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton("➕ إضافة أدمن", callback_data="admin_add_admin",
                                     style="success"))
    m.add(types.InlineKeyboardButton("➖ حذف أدمن", callback_data="admin_del_admin",
                                     style="danger"))
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_panel", style="primary"))
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=m)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data in ("admin_add_admin", "admin_del_admin"))
def cb_admin_member(call):
    if not guard(call, require_admin=True):
        return
    add = call.data == "admin_add_admin"
    msg = bot.send_message(call.message.chat.id, "أرسل الآيدي:")
    bot.register_next_step_handler(msg, lambda m: change_admin(m, add))
    safe_answer(call)


def change_admin(message, add):
    if not (message.text or "").strip().isdigit():
        bot.send_message(message.chat.id, "❌ آيدي غير صحيح.")
        return
    uid = int(message.text.strip())
    if add:
        db_execute("INSERT OR IGNORE INTO admins(user_id) VALUES(?)", (uid,))
        bot.send_message(message.chat.id, "✅ أُضيف")
    else:
        if uid in ADMIN_IDS:
            bot.send_message(message.chat.id, "⚠️ أدمن أساسي، ما ينحذف.")
            return
        db_execute("DELETE FROM admins WHERE user_id=?", (uid,))
        bot.send_message(message.chat.id, "🗑️ حُذف")
    log_action(f"تعديل أدمن {uid} بواسطة {message.from_user.id}")


# ---------- تعديل الأزرار ----------

@bot.callback_query_handler(func=lambda call: call.data == "admin_buttons")
def admin_buttons(call):
    if not guard(call, require_admin=True):
        return
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("✏️ المتجر", callback_data="edit_btn_shop", style="primary"),
        types.InlineKeyboardButton("✏️ نقاطي", callback_data="edit_btn_points", style="primary"),
        types.InlineKeyboardButton("✏️ الهدية", callback_data="edit_btn_gift", style="primary"),
        types.InlineKeyboardButton("✏️ رابط الإحالة", callback_data="edit_btn_ref", style="primary"),
        types.InlineKeyboardButton("✏️ التحويل", callback_data="edit_btn_transfer", style="primary"),
        types.InlineKeyboardButton("✏️ الدعم", callback_data="edit_btn_support", style="primary"),
        types.InlineKeyboardButton("✏️ معلوماتي", callback_data="edit_btn_profile", style="primary"),
        types.InlineKeyboardButton("✏️ المتصدرين", callback_data="edit_btn_top", style="primary"),
        types.InlineKeyboardButton("✏️ كود الشحن", callback_data="edit_btn_redeem", style="primary"),
        types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_panel", style="danger"),
    )
    bot.edit_message_text("✏️ اختر الزر:", call.message.chat.id, call.message.message_id,
                          reply_markup=markup)
    safe_answer(call)


def edit_button_flow(call, btn_key, default_btn):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(call.message.chat.id,
                           f"أرسل الاسم الجديد:\nالحالي: {get_setting(btn_key, default_btn)}")
    bot.register_next_step_handler(msg, save_btn_name, btn_key)
    safe_answer(call)


def save_btn_name(message, btn_key):
    set_setting(btn_key, (message.text or "").strip())
    log_action(f"تعديل زر {btn_key} بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ تم التحديث.")


@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_shop")
def edit_btn_shop(call): edit_button_flow(call, "btn_shop", "🛍️ المتجر")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_points")
def edit_btn_points(call): edit_button_flow(call, "btn_points", "⭐ نقاطي")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_gift")
def edit_btn_gift(call): edit_button_flow(call, "btn_gift", "🎁 الهدية اليومية")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_ref")
def edit_btn_ref(call): edit_button_flow(call, "btn_ref", "🔗 رابط الإحالة")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_transfer")
def edit_btn_transfer(call): edit_button_flow(call, "btn_transfer", "💸 تحويل نقاط")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_support")
def edit_btn_support(call): edit_button_flow(call, "btn_support", "📞 الدعم")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_profile")
def edit_btn_profile(call): edit_button_flow(call, "btn_profile", "🧾 معلوماتي")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_top")
def edit_btn_top(call): edit_button_flow(call, "btn_top", "🏆 المتصدرين")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_redeem")
def edit_btn_redeem(call): edit_button_flow(call, "btn_redeem", "🎟️ كود شحن")


# ---------- الترحيب / الصورة / الدعم / القناة ----------

@bot.callback_query_handler(func=lambda call: call.data == "admin_welcome")
def admin_welcome(call):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(call.message.chat.id,
                           "أرسل رسالة الترحيب (HTML):\nالمتغيرات: {name}، {points}، {id}")
    bot.register_next_step_handler(msg, save_welcome_text)
    safe_answer(call)


def save_welcome_text(message):
    set_setting("welcome_text", message.html_text or message.text)
    log_action(f"تعديل رسالة الترحيب بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ تم الحفظ!")


@bot.callback_query_handler(func=lambda call: call.data == "admin_start_image")
def admin_start_image(call):
    if not guard(call, require_admin=True):
        return
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton("🗑️ حذف الصورة", callback_data="admin_start_image_del",
                                     style="danger"))
    msg = bot.send_message(call.message.chat.id, "🖼️ أرسل الصورة الجديدة للبداية:",
                           reply_markup=m)
    bot.register_next_step_handler(msg, save_start_image)
    safe_answer(call)


def save_start_image(message):
    if not message.photo:
        bot.send_message(message.chat.id, "❌ أرسل صورة.")
        return
    set_setting("start_image", message.photo[-1].file_id)
    log_action(f"تعديل صورة البداية بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ تم حفظ صورة البداية.")


@bot.callback_query_handler(func=lambda c: c.data == "admin_start_image_del")
def cb_start_image_del(call):
    if not guard(call, require_admin=True):
        return
    set_setting("start_image", "")
    safe_answer(call, "🗑️ حُذفت")
    bot.edit_message_text("✅ حُذفت صورة البداية.", call.message.chat.id, call.message.message_id)


@bot.callback_query_handler(func=lambda call: call.data == "admin_support")
def admin_support(call):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(call.message.chat.id, "أرسل رابط الدعم الجديد:")
    bot.register_next_step_handler(msg, save_support)
    safe_answer(call)


def save_support(message):
    link = (message.text or "").strip()
    if not link.startswith("http"):
        bot.send_message(message.chat.id, "❌ لازم يبدأ بـ http")
        return
    set_setting("support_link", link)
    log_action(f"تعديل رابط الدعم بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ تم حفظ رابط الدعم!")


@bot.callback_query_handler(func=lambda c: c.data == "admin_channel")
def admin_channel(call):
    if not guard(call, require_admin=True):
        return
    m = types.InlineKeyboardMarkup(row_width=2)
    m.add(types.InlineKeyboardButton("✅ تفعيل", callback_data="admin_fj_on", style="success"),
          types.InlineKeyboardButton("❌ إيقاف", callback_data="admin_fj_off", style="danger"))
    msg = bot.send_message(call.message.chat.id,
                           f"📢 القناة الحالية: {get_setting('channel', 'لا يوجد')}\n"
                           "أرسل معرف القناة (@name) أو - للإلغاء:", reply_markup=m)
    bot.register_next_step_handler(msg, save_channel)
    safe_answer(call)


def save_channel(message):
    ch = (message.text or "").strip()
    if ch == "-":
        set_setting("channel", "")
    else:
        set_setting("channel", ch if ch.startswith("@") else "@" + ch)
    bot.send_message(message.chat.id, "✅ حُفظت القناة.")


@bot.callback_query_handler(func=lambda c: c.data in ("admin_fj_on", "admin_fj_off"))
def cb_force_join(call):
    if not guard(call, require_admin=True):
        return
    set_setting("force_join", "1" if call.data == "admin_fj_on" else "0")
    safe_answer(call, "✅ حُفظ")


# ---------- إعدادات الهدية ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_gift_cfg")
def cb_gift_cfg(call):
    if not guard(call, require_admin=True):
        return
    txt = (f"🎁 الحد الأدنى: {get_setting('gift_min')}\n"
           f"🎁 الحد الأعلى: {get_setting('gift_max')}\n"
           f"⏳ الكولداون (ثانية): {get_setting('gift_cd')}\n\n"
           "أرسل: الحد الأدنى | الحد الأعلى | الكولداون\n"
           "مثال لهدية نقطة واحدة كل 24 ساعة: <code>1 | 1 | 86400</code>")
    msg = bot.send_message(call.message.chat.id, txt)
    bot.register_next_step_handler(msg, save_gift_cfg)
    safe_answer(call)


def save_gift_cfg(message):
    parts = [p.strip() for p in (message.text or "").split("|")]
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        bot.send_message(message.chat.id, "❌ صيغة خاطئة.")
        return
    set_setting("gift_min", parts[0])
    set_setting("gift_max", parts[1])
    set_setting("gift_cd", parts[2])
    log_action(f"تعديل إعدادات الهدية بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ حُفظت إعدادات الهدية.")


# ---------- مكافأة الإحالة ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_ref_cfg")
def cb_ref_cfg(call):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(
        call.message.chat.id,
        f"🔗 مكافأة الإحالة الحالية: <b>{get_setting('ref_bonus')}</b> نقطة\n\n"
        "أرسل العدد الجديد (0 = بلا مكافأة):")
    bot.register_next_step_handler(msg, save_ref_cfg)
    safe_answer(call)


def save_ref_cfg(message):
    v = (message.text or "").strip()
    if not v.isdigit():
        bot.send_message(message.chat.id, "❌ رقم غير صحيح.")
        return
    set_setting("ref_bonus", v)
    log_action(f"تعديل مكافأة الإحالة إلى {v} بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, f"✅ مكافأة الإحالة ولّات {v} نقطة.")


# ---------- إعدادات التحويل ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_transfer_cfg")
def cb_transfer_cfg(call):
    if not guard(call, require_admin=True):
        return
    txt = (f"💸 الحد الأدنى للتحويل: {get_setting('transfer_min')}\n"
           f"🧾 رسوم التحويل: {get_setting('transfer_fee')}\n\n"
           "أرسل: الحد الأدنى | الرسوم")
    msg = bot.send_message(call.message.chat.id, txt)
    bot.register_next_step_handler(msg, save_transfer_cfg)
    safe_answer(call)


def save_transfer_cfg(message):
    parts = [p.strip() for p in (message.text or "").split("|")]
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        bot.send_message(message.chat.id, "❌ صيغة خاطئة.")
        return
    set_setting("transfer_min", parts[0])
    set_setting("transfer_fee", parts[1])
    log_action(f"تعديل إعدادات التحويل بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ حُفظت إعدادات التحويل.")


# ---------- الصيانة / اللوج / النسخ ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_maintenance")
def cb_maintenance(call):
    if not guard(call, require_admin=True):
        return
    cur = get_setting("maintenance", "0")
    new = "0" if cur == "1" else "1"
    set_setting("maintenance", new)
    safe_answer(call, "🛠️ مفعل" if new == "1" else "✅ شغال")


@bot.callback_query_handler(func=lambda c: c.data == "admin_logs")
def cb_logs(call):
    if not guard(call, require_admin=True):
        return
    rows = db_execute("SELECT text, ts FROM logs ORDER BY id DESC LIMIT 20", fetch="all")
    txt = "🗂️ <b>آخر الأحداث</b>\n\n" + ("\n".join(f"• {r[1]} — {r[0]}" for r in rows) or "فارغ")
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id,
                          reply_markup=back_btn("admin_panel"))
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "admin_backup")
def cb_backup(call):
    if not guard(call, require_admin=True):
        return
    try:
        with open(DB_PATH, "rb") as f:
            bot.send_document(call.message.chat.id, f, caption="💾 نسخة احتياطية")
    except Exception as e:
        bot.send_message(call.message.chat.id, f"❌ {e}")
    safe_answer(call)


# ---------- الإذاعة ----------

@bot.callback_query_handler(func=lambda call: call.data == "admin_broadcast")
def admin_broadcast(call):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(call.message.chat.id, "أرسل الرسالة (نص/صورة/فيديو):")
    bot.register_next_step_handler(msg, lambda m: threading.Thread(
        target=do_broadcast, args=(m,)).start())
    safe_answer(call)


def do_broadcast(message):
    users = db_execute("SELECT user_id FROM users WHERE banned=0", fetch="all")
    sent, failed = 0, 0
    status_msg = bot.send_message(message.chat.id, "⏳ جاري الإرسال...")
    for u in users:
        try:
            bot.copy_message(u[0], message.chat.id, message.message_id)
            sent += 1
        except Exception:
            failed += 1
        time.sleep(0.05)
    try:
        bot.edit_message_text(f"✅ أُرسلت: {sent}\n❌ فشلت: {failed}",
                              message.chat.id, status_msg.message_id)
    except Exception:
        pass
    log_action(f"إذاعة بواسطة {message.from_user.id}: {sent}/{failed}")


# ============================================================
#  رسائل عامة
# ============================================================

@bot.message_handler(content_types=["text"])
def fallback(message):
    if not flood_ok(message.from_user.id):
        return
    if message.text.startswith("/"):
        return
    ensure_user(message.from_user)
    bot.send_message(message.chat.id, "📋 استعمل القائمة:", reply_markup=main_menu())


# ============================================================
#  التشغيل
# ============================================================

def setup_bot():
    try:
        bot.set_my_commands([
            types.BotCommand("start", "البدء"),
            types.BotCommand("menu", "القائمة الرئيسية"),
            types.BotCommand("admin", "لوحة الأدمن"),
        ])
        bot.set_chat_menu_button(menu_button=types.MenuButtonCommands())
    except Exception as e:
        print("[SETUP]", e)
      # -*- coding: utf-8 -*-
# ============================================================
#  بوت نقاط كامل - نسخة موسعة
#  الهدية 1 نقطة | رسوم تحويل 5 | مكافأة إحالة 1 | متصدرين بالإحالات
#  pip install pyTelegramBotAPI flask
# ============================================================

import os
import time
import json
import random
import string
import sqlite3
import threading
import traceback
from datetime import datetime, timedelta

import telebot
from telebot import types
from flask import Flask

# ============================================================
#  الإعدادات
# ============================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "9010776315:AAHO-BBnzS30MJtyz7vBtSuWvdqj5HSubg8")
ADMIN_IDS = [int(x) for x in os.getenv("ADMIN_IDS", "9162090295,8478099489").split(",")
             if x.strip().isdigit()]

DB_PATH = os.getenv("DB_PATH", "")
if not DB_PATH:
    DB_PATH = "/data/bot_data.db" if os.path.isdir("/data") else "bot_data.db"

START_IMAGE_PATH = "start.jpg"

DEFAULT_SUPPORT_LINK = "https://t.me/username"
DEFAULT_WELCOME = (
    "👋 أهلاً {name}!\n\n"
    "🆔 آيديك: <code>{id}</code>\n"
    "⭐ نقاطك: <b>{points}</b>\n\n"
    "اختر من القائمة تحت 👇"
)

GIFT_MIN, GIFT_MAX = 1, 1
GIFT_COOLDOWN = 24 * 3600
REF_BONUS = 1
TRANSFER_MIN = 10
TRANSFER_FEE = 5
FLOOD_LIMIT = 8
FLOOD_WINDOW = 5

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")
DB_LOCK = threading.RLock()
FLOOD = {}

# ============================================================
#  قاعدة البيانات
# ============================================================

def db_execute(query, params=(), fetch=None):
    with DB_LOCK:
        con = sqlite3.connect(DB_PATH, timeout=15)
        try:
            cur = con.cursor()
            cur.execute(query, params)
            if fetch == "one":
                result = cur.fetchone()
            elif fetch == "all":
                result = cur.fetchall()
            else:
                result = None
            con.commit()
            return result
        finally:
            con.close()


def init_db():
    con = sqlite3.connect(DB_PATH, timeout=15)
    cur = con.cursor()
    cur.executescript("""
    CREATE TABLE IF NOT EXISTS users(
        user_id     INTEGER PRIMARY KEY,
        username    TEXT,
        first_name  TEXT,
        points      INTEGER DEFAULT 0,
        ref_by      INTEGER DEFAULT 0,
        ref_count   INTEGER DEFAULT 0,
        banned      INTEGER DEFAULT 0,
        joined_at   TEXT,
        last_gift   REAL DEFAULT 0,
        last_seen   TEXT
    );
    CREATE TABLE IF NOT EXISTS products(
        id      INTEGER PRIMARY KEY AUTOINCREMENT,
        name    TEXT,
        price   INTEGER,
        stock   INTEGER DEFAULT -1,
        active  INTEGER DEFAULT 1
    );
    CREATE TABLE IF NOT EXISTS orders(
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id     INTEGER,
        product_name TEXT,
        price       INTEGER,
        status      TEXT DEFAULT 'pending',
        created_at  TEXT
    );
    CREATE TABLE IF NOT EXISTS settings(
        key TEXT PRIMARY KEY,
        value TEXT
    );
    CREATE TABLE IF NOT EXISTS admins(
        user_id INTEGER PRIMARY KEY
    );
    CREATE TABLE IF NOT EXISTS codes(
        code     TEXT PRIMARY KEY,
        points   INTEGER,
        max_uses INTEGER DEFAULT 1,
        uses     INTEGER DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS logs(
        id   INTEGER PRIMARY KEY AUTOINCREMENT,
        text TEXT,
        ts   TEXT
    );
    """)
    con.commit()
    con.close()
    for a in ADMIN_IDS:
        db_execute("INSERT OR IGNORE INTO admins(user_id) VALUES(?)", (a,))
    defaults = {
        "btn_shop": "🛍️ المتجر",
        "btn_points": "⭐ نقاطي",
        "btn_gift": "🎁 الهدية اليومية",
        "btn_ref": "🔗 رابط الإحالة",
        "btn_transfer": "💸 تحويل نقاط",
        "btn_support": "📞 الدعم",
        "btn_profile": "🧾 معلوماتي",
        "btn_top": "🏆 المتصدرين",
        "btn_redeem": "🎟️ كود شحن",
        "welcome_text": DEFAULT_WELCOME,
        "support_link": DEFAULT_SUPPORT_LINK,
        "start_image": "",
        "channel": "",
        "force_join": "0",
        "gift_min": str(GIFT_MIN),
        "gift_max": str(GIFT_MAX),
        "gift_cd": str(GIFT_COOLDOWN),
        "ref_bonus": str(REF_BONUS),
        "transfer_min": str(TRANSFER_MIN),
        "transfer_fee": str(TRANSFER_FEE),
        "maintenance": "0",
        "db_version": "0",
    }
    for k, v in defaults.items():
        db_execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?,?)", (k, v))


def migrate_db():
    """ترحيل مرة وحدة فقط - كيصلح القيم القديمة فالداتابيز الموجودة."""
    try:
        ver = int(get_setting("db_version", "0") or 0)
    except ValueError:
        ver = 0
    if ver < 2:
        db_execute("UPDATE settings SET value='1' WHERE key='gift_min'")
        db_execute("UPDATE settings SET value='1' WHERE key='gift_max'")
        db_execute("INSERT OR IGNORE INTO settings(key,value) VALUES('gift_cd','86400')")
        db_execute("INSERT OR IGNORE INTO settings(key,value) VALUES('transfer_fee','5')")
        log_action("migration v2: gift=1, fee=5")
        print("✅ migration v2")
    if ver < 3:
        db_execute("UPDATE settings SET value='1' WHERE key='ref_bonus'")
        log_action("migration v3: ref_bonus=1")
        print("✅ migration v3")
    if ver < 3:
        set_setting("db_version", "3")


def get_setting(key, default=""):
    r = db_execute("SELECT value FROM settings WHERE key=?", (key,), fetch="one")
    return r[0] if r and r[0] is not None else default


def set_setting(key, value):
    db_execute("INSERT INTO settings(key, value) VALUES(?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def get_int_setting(key, default):
    try:
        return int(get_setting(key, str(default)) or default)
    except (ValueError, TypeError):
        return default


def log_action(text):
    db_execute("INSERT INTO logs(text, ts) VALUES(?,?)",
               (text, datetime.now().strftime("%Y-%m-%d %H:%M")))


# ============================================================
#  المستخدمين
# ============================================================

def ensure_user(u):
    r = db_execute("SELECT * FROM users WHERE user_id=?", (u.id,), fetch="one")
    if r:
        db_execute("UPDATE users SET username=?, first_name=?, last_seen=? WHERE user_id=?",
                   (u.username, u.first_name, datetime.now().strftime("%Y-%m-%d %H:%M"), u.id))
        return r
    db_execute("INSERT INTO users(user_id, username, first_name, joined_at, last_seen) "
               "VALUES(?,?,?,?,?)",
               (u.id, u.username, u.first_name,
                datetime.now().strftime("%Y-%m-%d %H:%M"),
                datetime.now().strftime("%Y-%m-%d %H:%M")))
    return db_execute("SELECT * FROM users WHERE user_id=?", (u.id,), fetch="one")


def get_user(uid):
    return db_execute("SELECT * FROM users WHERE user_id=?", (uid,), fetch="one")


def get_points(uid):
    u = get_user(uid)
    return u[3] if u else 0


def update_points(uid, delta):
    db_execute("UPDATE users SET points = MAX(0, points + ?) WHERE user_id=?", (delta, uid))


def is_admin(uid):
    return bool(db_execute("SELECT 1 FROM admins WHERE user_id=?", (uid,), fetch="one"))


def is_banned(uid):
    u = get_user(uid)
    return bool(u and u[6])


def rank_of(uid):
    """الترتيب حسب عدد الإحالات."""
    r = db_execute("SELECT COUNT(*)+1 FROM users WHERE ref_count > "
                   "(SELECT ref_count FROM users WHERE user_id=?)", (uid,), fetch="one")
    return r[0] if r else 0


# ============================================================
#  الحماية
# ============================================================

def guard(call, require_admin=False):
    uid = call.from_user.id
    if is_banned(uid):
        safe_answer(call, "🚫 أنت محظور من استخدام البوت", alert=True)
        return False
    if require_admin and not is_admin(uid):
        safe_answer(call, "⛔ هذا للأدمن فقط", alert=True)
        return False
    return True


def safe_answer(call, text="", alert=False):
    try:
        bot.answer_callback_query(call.id, text, show_alert=alert)
    except Exception:
        pass


def flood_ok(uid):
    now = time.time()
    arr = [t for t in FLOOD.get(uid, []) if now - t < FLOOD_WINDOW]
    arr.append(now)
    FLOOD[uid] = arr
    return len(arr) <= FLOOD_LIMIT


def check_join(uid):
    if get_setting("force_join", "0") != "1":
        return True
    ch = get_setting("channel", "")
    if not ch:
        return True
    try:
        m = bot.get_chat_member(ch, uid)
        return m.status in ("member", "administrator", "creator")
    except Exception:
        return True


# ============================================================
#  كيبوردات
# ============================================================

def btn(key):
    return get_setting(key, key)


def main_menu():
    m = types.InlineKeyboardMarkup(row_width=2)
    m.row(
        types.InlineKeyboardButton(btn("btn_shop"), callback_data="shop", style="primary"),
        types.InlineKeyboardButton(btn("btn_points"), callback_data="my_points", style="success"),
    )
    m.row(
        types.InlineKeyboardButton(btn("btn_ref"), callback_data="my_ref", style="primary"),
        types.InlineKeyboardButton(btn("btn_transfer"), callback_data="transfer", style="primary"),
    )
    m.row(
        types.InlineKeyboardButton(btn("btn_gift"), callback_data="daily_gift", style="success"),
        types.InlineKeyboardButton(btn("btn_top"), callback_data="top", style="primary"),
    )
    m.row(
        types.InlineKeyboardButton(btn("btn_profile"), callback_data="profile", style="primary"),
        types.InlineKeyboardButton(btn("btn_redeem"), callback_data="redeem", style="primary"),
    )
    m.row(types.InlineKeyboardButton(btn("btn_support"), url=get_support_link(), style="primary"))
    return m


def get_support_link():
    link = get_setting("support_link", DEFAULT_SUPPORT_LINK)
    return link if link.startswith("http") else DEFAULT_SUPPORT_LINK


def back_btn(data="main_menu", label="⬅️ رجوع"):
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton(label, callback_data=data, style="danger"))
    return m


def join_kb():
    m = types.InlineKeyboardMarkup()
    ch = get_setting("channel", "")
    if ch:
        m.add(types.InlineKeyboardButton("📢 اشترك بالقناة", url=f"https://t.me/{ch.lstrip('@')}",
                                         style="primary"))
    m.add(types.InlineKeyboardButton("✅ تحقق", callback_data="check_join", style="success"))
    return m


# ============================================================
#  إرسال رسالة البداية (بصورة)
# ============================================================

def send_start(chat_id, text, markup):
    file_id = get_setting("start_image", "")
    caption = text[:1020]
    rest = text[1020:]

    def _photo(src):
        try:
            bot.send_photo(chat_id, src, caption=caption, reply_markup=markup)
            if rest:
                bot.send_message(chat_id, rest)
            return True
        except Exception:
            return False

    if file_id and _photo(file_id):
        return
    if os.path.exists(START_IMAGE_PATH):
        try:
            with open(START_IMAGE_PATH, "rb") as f:
                if _photo(f):
                    return
        except Exception:
            pass
    bot.send_message(chat_id, text, reply_markup=markup)


def build_welcome(u):
    txt = get_setting("welcome_text", DEFAULT_WELCOME)
    return (txt.replace("{name}", u.first_name or "صديقي")
               .replace("{points}", str(get_points(u.id)))
               .replace("{id}", str(u.id)))


# ============================================================
#  /start
# ============================================================

@bot.message_handler(commands=["start"])
def cmd_start(message):
    u = message.from_user
    if is_banned(u.id):
        bot.reply_to(message, "🚫 أنت محظور.")
        return

    row = ensure_user(u)

    args = message.text.split(maxsplit=1)
    if len(args) > 1 and args[1].startswith("ref_"):
        try:
            ref_id = int(args[1].replace("ref_", ""))
        except ValueError:
            ref_id = 0
        if ref_id and ref_id != u.id and row[4] == 0:
            db_execute("UPDATE users SET ref_by=? WHERE user_id=?", (ref_id, u.id))
            bonus = get_int_setting("ref_bonus", REF_BONUS)
            db_execute("UPDATE users SET ref_count = ref_count + 1 WHERE user_id=?", (ref_id,))
            update_points(ref_id, bonus)
            try:
                bot.send_message(ref_id, f"🎉 انضم شخص برابطك! +{bonus} نقطة")
            except Exception:
                pass

    if not check_join(u.id):
        bot.send_message(message.chat.id, "📢 لازم تشترك بالقناة أولاً:", reply_markup=join_kb())
        return

    if get_setting("maintenance", "0") == "1" and not is_admin(u.id):
        bot.send_message(message.chat.id, "🛠️ البوت في صيانة، رجع بعدين.")
        return

    send_start(message.chat.id, build_welcome(u), main_menu())


@bot.message_handler(commands=["menu"])
def cmd_menu(message):
    ensure_user(message.from_user)
    bot.send_message(message.chat.id, "📋 القائمة الرئيسية:", reply_markup=main_menu())


@bot.callback_query_handler(func=lambda c: c.data == "check_join")
def cb_check_join(call):
    if not check_join(call.from_user.id):
        safe_answer(call, "❌ ما زلت مشترك؟", alert=True)
        return
    safe_answer(call, "✅ تم")
    u = ensure_user(call.from_user)
    send_start(call.message.chat.id, build_welcome(u), main_menu())


@bot.callback_query_handler(func=lambda c: c.data == "main_menu")
def cb_main_menu(call):
    if not guard(call):
        return
    txt = build_welcome(call.from_user)
    try:
        bot.edit_message_text(txt, call.message.chat.id, call.message.message_id,
                              reply_markup=main_menu())
    except Exception:
        bot.send_message(call.message.chat.id, txt, reply_markup=main_menu())
    safe_answer(call)


# ============================================================
#  المتجر
# ============================================================

@bot.callback_query_handler(func=lambda c: c.data == "shop")
def cb_shop(call):
    if not guard(call):
        return
    prods = db_execute("SELECT * FROM products WHERE active=1 ORDER BY price ASC", fetch="all")
    txt = "🛍️ <b>المتجر</b>\n\n⭐ نقاطك: <b>{}</b>\n\n".format(get_points(call.from_user.id))
    m = types.InlineKeyboardMarkup(row_width=1)
    if not prods:
        txt += "لا توجد منتجات حالياً."
    for p in prods:
        stock = "∞" if p[3] < 0 else p[3]
        txt += f"• {p[1]} — <b>{p[2]}</b> نقطة | مخزون: {stock}\n"
        if p[3] != 0:
            m.add(types.InlineKeyboardButton(f"🛒 {p[1]} ({p[2]})",
                                             callback_data=f"buy_{p[0]}", style="success"))
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="main_menu", style="danger"))
    try:
        bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=m)
    except Exception:
        bot.send_message(call.message.chat.id, txt, reply_markup=m)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data.startswith("buy_"))
def cb_buy(call):
    if not guard(call):
        return
    pid = int(call.data.split("_")[1])
    p = db_execute("SELECT * FROM products WHERE id=? AND active=1", (pid,), fetch="one")
    if not p:
        safe_answer(call, "❌ المنتج غير موجود", alert=True)
        return
    if p[3] == 0:
        safe_answer(call, "❌ نفد المخزون", alert=True)
        return
    uid = call.from_user.id
    if get_points(uid) < p[2]:
        safe_answer(call, "❌ نقاطك ما تكفي", alert=True)
        return

    update_points(uid, -p[2])
    if p[3] > 0:
        db_execute("UPDATE products SET stock = stock - 1 WHERE id=?", (pid,))
        if p[3] - 1 == 0:
            db_execute("UPDATE products SET active=0 WHERE id=?", (pid,))
    db_execute("INSERT INTO orders(user_id, product_name, price, created_at) VALUES(?,?,?,?)",
               (uid, p[1], p[2], datetime.now().strftime("%Y-%m-%d %H:%M")))
    oid = db_execute("SELECT last_insert_rowid()", fetch="one")[0]

    safe_answer(call, "✅ تم إرسال طلبك")
    bot.send_message(uid, f"🧾 تم تسجيل طلبك #{oid}\n📦 {p[1]}\n💰 {p[2]} نقطة\n⏳ بانتظار موافقة الإدارة.")
    for a in db_execute("SELECT user_id FROM admins", fetch="all"):
        try:
            bot.send_message(a[0], f"🔔 طلب جديد #{oid} من {uid} — {p[1]}")
        except Exception:
            pass
    log_action(f"طلب #{oid} من {uid} للمنتج {p[1]}")


# ============================================================
#  نقاطي / معلوماتي / المتصدرين (بالإحالات)
# ============================================================

@bot.callback_query_handler(func=lambda c: c.data == "my_points")
def cb_points(call):
    if not guard(call):
        return
    uid = call.from_user.id
    u = get_user(uid)
    txt = (f"⭐ <b>نقاطك</b>\n\n💰 الرصيد: <b>{get_points(uid)}</b>\n"
           f"👥 إحالاتك: {u[5]}\n🏅 ترتيبك بالإحالات: #{rank_of(uid)}")
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id,
                          reply_markup=back_btn())
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "profile")
def cb_profile(call):
    if not guard(call):
        return
    uid = call.from_user.id
    u = get_user(uid)
    txt = (f"🧾 <b>معلوماتي</b>\n\n"
           f"🆔 <code>{uid}</code>\n"
           f"👤 {u[2]}\n"
           f"⭐ النقاط: {u[3]}\n"
           f"👥 الإحالات: {u[5]}\n"
           f"📅 الانضمام: {u[7]}\n"
           f"🏅 ترتيبك بالإحالات: #{rank_of(uid)}")
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id,
                          reply_markup=back_btn())
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "top")
def cb_top(call):
    if not guard(call):
        return
    rows = db_execute("SELECT user_id, first_name, ref_count FROM users "
                      "WHERE banned=0 AND ref_count > 0 "
                      "ORDER BY ref_count DESC LIMIT 10", fetch="all")
    txt = "🏆 <b>أفضل الداعين</b>\n\n"
    medals = ["🥇", "🥈", "🥉"]
    for i, r in enumerate(rows):
        head = medals[i] if i < 3 else f"{i+1}."
        txt += f"{head} {r[1] or 'مستخدم'} — {r[2]} دعوة\n"
    if not rows:
        txt += "لا يوجد أحد بعد."
    txt += f"\n👤 إحالاتك: {get_user(call.from_user.id)[5]}"
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id,
                          reply_markup=back_btn())
    safe_answer(call)


# ============================================================
#  الهدية اليومية
# ============================================================

@bot.callback_query_handler(func=lambda c: c.data == "daily_gift")
def cb_gift(call):
    if not guard(call):
        return
    uid = call.from_user.id
    u = get_user(uid)
    now = time.time()
    cooldown = max(60, get_int_setting("gift_cd", GIFT_COOLDOWN))
    last = u[8] or 0
    if now - last < cooldown:
        left = int(cooldown - (now - last))
        h, m = left // 3600, (left % 3600) // 60
        safe_answer(call, f"⏳ رجع بعد {h}س {m}د", alert=True)
        return
    lo = max(1, get_int_setting("gift_min", GIFT_MIN))
    hi = max(lo, get_int_setting("gift_max", GIFT_MAX))
    amount = random.randint(lo, hi)
    update_points(uid, amount)
    db_execute("UPDATE users SET last_gift=? WHERE user_id=?", (now, uid))
    safe_answer(call, f"🎁 +{amount} نقطة", alert=True)
    try:
        bot.edit_message_text(
            f"🎁 أخذت هديتك اليومية: <b>+{amount}</b> نقطة\n⭐ رصيدك: {get_points(uid)}",
            call.message.chat.id, call.message.message_id, reply_markup=back_btn())
    except Exception:
        pass


# ============================================================
#  الإحالة
# ============================================================

@bot.callback_query_handler(func=lambda c: c.data == "my_ref")
def cb_ref(call):
    if not guard(call):
        return
    uid = call.from_user.id
    u = get_user(uid)
    try:
        me = bot.get_me().username
        link = f"https://t.me/{me}?start=ref_{uid}"
    except Exception:
        link = "تعذر توليد الرابط"
    bonus = get_setting("ref_bonus", str(REF_BONUS))
    txt = (f"🔗 <b>رابط الإحالة</b>\n\n<code>{link}</code>\n\n"
           f"👥 عدد إحالاتك: {u[5]}\n"
           f"🎁 مكافأة كل إحالة: {bonus} نقطة\n"
           f"🏅 ترتيبك بالإحالات: #{rank_of(uid)}")
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton("📤 مشاركة", url=f"https://t.me/share/url?url={link}",
                                     style="success"))
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="main_menu", style="danger"))
    try:
        bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=m)
    except Exception:
        bot.send_message(call.message.chat.id, txt, reply_markup=m)
    safe_answer(call)


# ============================================================
#  التحويل (رسوم على المرسل)
# ============================================================

@bot.callback_query_handler(func=lambda c: c.data == "transfer")
def cb_transfer(call):
    if not guard(call):
        return
    uid = call.from_user.id
    fee = get_int_setting("transfer_fee", TRANSFER_FEE)
    minimum = get_int_setting("transfer_min", TRANSFER_MIN)
    if get_points(uid) < minimum + fee:
        safe_answer(call, f"❌ تحتاج {minimum + fee} نقطة على الأقل", alert=True)
        return
    msg = bot.send_message(
        call.message.chat.id,
        f"💸 أرسل: <code>الآيدي المبلغ</code>\n"
        f"مثال: <code>123456789 50</code>\n\n"
        f"⚠️ الحد الأدنى: {minimum} نقطة\n"
        f"🧾 رسوم التحويل: <b>{fee}</b> نقطة (تتخصم منك فوق المبلغ)\n"
        f"⭐ رصيدك: {get_points(uid)}")
    bot.register_next_step_handler(msg, do_transfer, uid)
    safe_answer(call)


def do_transfer(message, uid):
    parts = (message.text or "").split()
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        bot.send_message(message.chat.id, "❌ صيغة خاطئة. أرسل: الآيدي المبلغ")
        return
    to_id, amount = int(parts[0]), int(parts[1])
    minimum = get_int_setting("transfer_min", TRANSFER_MIN)
    fee = get_int_setting("transfer_fee", TRANSFER_FEE)
    total = amount + fee

    if to_id == uid:
        bot.send_message(message.chat.id, "❌ ما تقدر تحول لنفسك.")
        return
    if amount < minimum:
        bot.send_message(message.chat.id, f"❌ الحد الأدنى {minimum} نقطة.")
        return
    if get_points(uid) < total:
        bot.send_message(message.chat.id,
                         f"❌ رصيدك ما يكفي.\nالمطلوب: {total} ({amount} + {fee} رسوم)")
        return
    if not get_user(to_id):
        bot.send_message(message.chat.id, "❌ المستخدم غير موجود بالبوت.")
        return

    update_points(uid, -total)
    update_points(to_id, amount)
    log_action(f"تحويل {amount} من {uid} إلى {to_id} (رسوم {fee})")
    bot.send_message(message.chat.id,
                     f"✅ حوّلت {amount} نقطة.\n🧾 الرسوم: {fee}\n⭐ رصيدك: {get_points(uid)}")
    try:
        bot.send_message(to_id, f"💸 وصلك تحويل {amount} نقطة من {uid}.")
    except Exception:
        pass


# ============================================================
#  كود الشحن
# ============================================================

@bot.callback_query_handler(func=lambda c: c.data == "redeem")
def cb_redeem(call):
    if not guard(call):
        return
    msg = bot.send_message(call.message.chat.id, "🎟️ أرسل الكود:")
    bot.register_next_step_handler(msg, do_redeem, call.from_user.id)
    safe_answer(call)


def do_redeem(message, uid):
    code = (message.text or "").strip()
    c = db_execute("SELECT * FROM codes WHERE code=?", (code,), fetch="one")
    if not c:
        bot.send_message(message.chat.id, "❌ كود غير صحيح.")
        return
    if c[3] >= c[2]:
        bot.send_message(message.chat.id, "❌ الكود استنفد.")
        return
    db_execute("UPDATE codes SET uses = uses + 1 WHERE code=?", (code,))
    update_points(uid, c[1])
    bot.send_message(message.chat.id, f"✅ تم شحن <b>{c[1]}</b> نقطة.\n⭐ رصيدك: {get_points(uid)}")


# ============================================================
#  لوحة الأدمن
# ============================================================

def admin_panel_kb():
    m = types.InlineKeyboardMarkup(row_width=2)
    m.row(types.InlineKeyboardButton("📊 إحصائيات", callback_data="admin_stats", style="primary"),
          types.InlineKeyboardButton("👥 المستخدمون", callback_data="admin_users", style="primary"))
    m.row(types.InlineKeyboardButton("📋 الطلبات", callback_data="admin_orders", style="success"),
          types.InlineKeyboardButton("📦 المنتجات", callback_data="admin_products", style="primary"))
    m.row(types.InlineKeyboardButton("🎟️ الأكواد", callback_data="admin_codes", style="primary"),
          types.InlineKeyboardButton("👑 الأدمنية", callback_data="admin_admins", style="primary"))
    m.row(types.InlineKeyboardButton("📢 إذاعة", callback_data="admin_broadcast", style="success"),
          types.InlineKeyboardButton("✏️ الأزرار", callback_data="admin_buttons", style="primary"))
    m.row(types.InlineKeyboardButton("👋 رسالة الترحيب", callback_data="admin_welcome", style="primary"),
          types.InlineKeyboardButton("🖼️ صورة البداية", callback_data="admin_start_image", style="primary"))
    m.row(types.InlineKeyboardButton("📞 رابط الدعم", callback_data="admin_support", style="primary"),
          types.InlineKeyboardButton("📢 قناة الاشتراك", callback_data="admin_channel", style="primary"))
    m.row(types.InlineKeyboardButton("🎁 إعدادات الهدية", callback_data="admin_gift_cfg", style="primary"),
          types.InlineKeyboardButton("🔗 مكافأة الإحالة", callback_data="admin_ref_cfg", style="primary"))
    m.row(types.InlineKeyboardButton("💸 إعدادات التحويل", callback_data="admin_transfer_cfg", style="primary"),
          types.InlineKeyboardButton("🛠️ صيانة", callback_data="admin_maintenance", style="danger"))
    m.row(types.InlineKeyboardButton("🗂️ اللوج", callback_data="admin_logs", style="primary"),
          types.InlineKeyboardButton("💾 نسخة احتياطية", callback_data="admin_backup", style="success"))
    m.row(types.InlineKeyboardButton("⬅️ إغلاق", callback_data="admin_close", style="danger"))
    return m


@bot.message_handler(commands=["admin"])
def cmd_admin(message):
    if not is_admin(message.from_user.id):
        bot.reply_to(message, "⛔ للأدمن فقط")
        return
    bot.send_message(message.chat.id, "🛠️ <b>لوحة الأدمن</b>", reply_markup=admin_panel_kb())


@bot.callback_query_handler(func=lambda c: c.data == "admin_panel")
def cb_admin_panel(call):
    if not guard(call, require_admin=True):
        return
    bot.edit_message_text("🛠️ <b>لوحة الأدمن</b>", call.message.chat.id,
                          call.message.message_id, reply_markup=admin_panel_kb())
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "admin_close")
def cb_admin_close(call):
    if not guard(call, require_admin=True):
        return
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "admin_stats")
def cb_admin_stats(call):
    if not guard(call, require_admin=True):
        return
    users = db_execute("SELECT COUNT(*) FROM users", fetch="one")[0]
    banned = db_execute("SELECT COUNT(*) FROM users WHERE banned=1", fetch="one")[0]
    points = db_execute("SELECT COALESCE(SUM(points),0) FROM users", fetch="one")[0]
    refs = db_execute("SELECT COALESCE(SUM(ref_count),0) FROM users", fetch="one")[0]
    orders = db_execute("SELECT COUNT(*) FROM orders", fetch="one")[0]
    pend = db_execute("SELECT COUNT(*) FROM orders WHERE status='pending'", fetch="one")[0]
    today = datetime.now().strftime("%Y-%m-%d")
    new_today = db_execute("SELECT COUNT(*) FROM users WHERE joined_at LIKE ?",
                           (today + "%",), fetch="one")[0]
    txt = (f"📊 <b>إحصائيات</b>\n\n"
           f"👥 المستخدمون: {users}\n🆕 اليوم: {new_today}\n🚫 المحظورون: {banned}\n"
           f"⭐ مجموع النقاط: {points}\n👥 مجموع الإحالات: {refs}\n"
           f"📋 الطلبات: {orders} (معلقة: {pend})")
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id,
                          reply_markup=back_btn("admin_panel"))
    safe_answer(call)


# ---------- المستخدمون ----------

@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_users"))
def cb_admin_users(call):
    if not guard(call, require_admin=True):
        return
    page = 0
    if "_" in call.data[11:]:
        try:
            page = max(0, int(call.data.split("_")[2]))
        except ValueError:
            page = 0
    rows = db_execute("SELECT user_id, first_name, points, banned FROM users "
                      "ORDER BY points DESC LIMIT 10 OFFSET ?", (page * 10,), fetch="all")
    txt = f"👥 <b>المستخدمون</b> — صفحة {page + 1}\n\n"
    m = types.InlineKeyboardMarkup(row_width=2)
    for r in rows:
        flag = "🚫" if r[3] else "✅"
        txt += f"{flag} {r[1] or 'مستخدم'} — <code>{r[0]}</code> — {r[2]}⭐\n"
        m.add(types.InlineKeyboardButton(f"⚙️ {r[0]}", callback_data=f"admin_user_{r[0]}",
                                         style="primary"))
    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️", callback_data=f"admin_users_{page-1}",
                                              style="primary"))
    nav.append(types.InlineKeyboardButton("🔎 بحث", callback_data="admin_search",
                                          style="success"))
    nav.append(types.InlineKeyboardButton("➡️", callback_data=f"admin_users_{page+1}",
                                          style="primary"))
    m.row(*nav)
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_panel", style="danger"))
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=m)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "admin_search")
def cb_admin_search(call):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(call.message.chat.id, "🔎 أرسل الآيدي أو اليوزر:")
    bot.register_next_step_handler(msg, do_admin_search)
    safe_answer(call)


def do_admin_search(message):
    q = (message.text or "").strip().lstrip("@")
    if q.isdigit():
        u = get_user(int(q))
    else:
        u = db_execute("SELECT * FROM users WHERE username=?", (q,), fetch="one")
    if not u:
        bot.send_message(message.chat.id, "❌ غير موجود.")
        return
    show_user_card(message.chat.id, u)


def show_user_card(chat_id, u):
    txt = (f"👤 <b>{u[2]}</b>\n🆔 <code>{u[0]}</code>\n"
           f"⭐ النقاط: {u[3]}\n👥 الإحالات: {u[5]}\n"
           f"🚫 محظور: {'نعم' if u[6] else 'لا'}")
    m = types.InlineKeyboardMarkup(row_width=2)
    m.row(types.InlineKeyboardButton("➕ نقاط", callback_data=f"admin_addpts_{u[0]}", style="success"),
          types.InlineKeyboardButton("➖ خصم", callback_data=f"admin_subpts_{u[0]}", style="danger"))
    if u[6]:
        m.add(types.InlineKeyboardButton("✅ فك الحظر", callback_data=f"admin_unban_{u[0]}",
                                         style="success"))
    else:
        m.add(types.InlineKeyboardButton("🚫 حظر", callback_data=f"admin_ban_{u[0]}", style="danger"))
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_users", style="primary"))
    bot.send_message(chat_id, txt, reply_markup=m)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_user_"))
def cb_admin_user(call):
    if not guard(call, require_admin=True):
        return
    try:
        uid = int(call.data.split("_")[2])
    except (IndexError, ValueError):
        return
    u = get_user(uid)
    if not u:
        safe_answer(call, "❌ غير موجود", alert=True)
        return
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass
    show_user_card(call.message.chat.id, u)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_ban_"))
def cb_admin_ban(call):
    if not guard(call, require_admin=True):
        return
    uid = int(call.data.split("_")[2])
    db_execute("UPDATE users SET banned=1 WHERE user_id=?", (uid,))
    log_action(f"حظر {uid} بواسطة {call.from_user.id}")
    safe_answer(call, "🚫 حُظر")
    try:
        bot.send_message(uid, "🚫 تم حظرك من البوت.")
    except Exception:
        pass


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_unban_"))
def cb_admin_unban(call):
    if not guard(call, require_admin=True):
        return
    uid = int(call.data.split("_")[2])
    db_execute("UPDATE users SET banned=0 WHERE user_id=?", (uid,))
    log_action(f"فك حظر {uid} بواسطة {call.from_user.id}")
    safe_answer(call, "✅ فُك الحظر")
    try:
        bot.send_message(uid, "✅ تم فك حظرك.")
    except Exception:
        pass


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_addpts_"))
def cb_admin_addpts(call):
    if not guard(call, require_admin=True):
        return
    uid = int(call.data.split("_")[2])
    msg = bot.send_message(call.message.chat.id, f"➕ كم نقطة تزيد لـ {uid}؟")
    bot.register_next_step_handler(msg, lambda m: apply_pts(m, uid, 1))
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_subpts_"))
def cb_admin_subpts(call):
    if not guard(call, require_admin=True):
        return
    uid = int(call.data.split("_")[2])
    msg = bot.send_message(call.message.chat.id, f"➖ كم نقطة تخصم من {uid}؟")
    bot.register_next_step_handler(msg, lambda m: apply_pts(m, uid, -1))
    safe_answer(call)


def apply_pts(message, uid, sign):
    if not (message.text or "").strip().isdigit():
        bot.send_message(message.chat.id, "❌ رقم غير صحيح.")
        return
    amount = int(message.text.strip()) * sign
    update_points(uid, amount)
    log_action(f"تعديل نقاط {uid}: {amount:+d} بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, f"✅ صار رصيده {get_points(uid)}")
    try:
        bot.send_message(uid, f"⭐ تعديل رصيدك: {amount:+d}\nالرصيد الآن: {get_points(uid)}")
    except Exception:
        pass


# ---------- المنتجات ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_products")
def cb_admin_products(call):
    if not guard(call, require_admin=True):
        return
    rows = db_execute("SELECT * FROM products ORDER BY id DESC", fetch="all")
    txt = "📦 <b>المنتجات</b>\n\n"
    m = types.InlineKeyboardMarkup(row_width=2)
    for p in rows:
        st = "∞" if p[3] < 0 else p[3]
        txt += f"#{p[0]} {p[1]} — {p[2]}⭐ — مخزون {st} — {'مفعل' if p[4] else 'موقوف'}\n"
        m.row(
            types.InlineKeyboardButton(f"✏️ #{p[0]}", callback_data=f"admin_prod_edit_{p[0]}",
                                       style="primary"),
            types.InlineKeyboardButton(f"🗑️ #{p[0]}", callback_data=f"admin_prod_del_{p[0]}",
                                       style="danger"),
        )
    m.add(types.InlineKeyboardButton("➕ منتج جديد", callback_data="admin_prod_add",
                                     style="success"))
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_panel", style="danger"))
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=m)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "admin_prod_add")
def cb_prod_add(call):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(call.message.chat.id, "أرسل: الاسم | السعر | المخزون (-1 = لا نهائي)")
    bot.register_next_step_handler(msg, save_prod)
    safe_answer(call)


def save_prod(message):
    parts = [x.strip() for x in (message.text or "").split("|")]
    if len(parts) != 3:
        bot.send_message(message.chat.id, "❌ صيغة خاطئة.")
        return
    try:
        price, stock = int(parts[1]), int(parts[2])
    except ValueError:
        bot.send_message(message.chat.id, "❌ السعر والمخزون أرقام.")
        return
    db_execute("INSERT INTO products(name, price, stock) VALUES(?,?,?)", (parts[0], price, stock))
    log_action(f"إضافة منتج {parts[0]} بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ أُضيف المنتج.")


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_prod_del_"))
def cb_prod_del(call):
    if not guard(call, require_admin=True):
        return
    pid = int(call.data.split("_")[3])
    db_execute("DELETE FROM products WHERE id=?", (pid,))
    log_action(f"حذف منتج {pid} بواسطة {call.from_user.id}")
    safe_answer(call, "🗑️ حُذف")
    cb_admin_products(call)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_prod_edit_"))
def cb_prod_edit(call):
    if not guard(call, require_admin=True):
        return
    pid = int(call.data.split("_")[3])
    p = db_execute("SELECT * FROM products WHERE id=?", (pid,), fetch="one")
    if not p:
        safe_answer(call, "❌ غير موجود", alert=True)
        return
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton("✏️ الاسم", callback_data=f"admin_pf_name_{pid}",
                                     style="primary"))
    m.add(types.InlineKeyboardButton("💰 السعر", callback_data=f"admin_pf_price_{pid}",
                                     style="primary"))
    m.add(types.InlineKeyboardButton("📦 المخزون", callback_data=f"admin_pf_stock_{pid}",
                                     style="primary"))
    m.add(types.InlineKeyboardButton("🔁 تفعيل/إيقاف", callback_data=f"admin_pf_toggle_{pid}",
                                     style="success"))
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_products", style="danger"))
    bot.edit_message_text(f"✏️ تعديل: {p[1]}", call.message.chat.id, call.message.message_id,
                          reply_markup=m)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_pf_"))
def cb_prod_field(call):
    if not guard(call, require_admin=True):
        return
    try:
        _, _, field, pid = call.data.split("_")
        pid = int(pid)
    except (ValueError, IndexError):
        return
    if field == "toggle":
        db_execute("UPDATE products SET active = 1 - active WHERE id=?", (pid,))
        safe_answer(call, "🔁 تم")
        return
    msg = bot.send_message(call.message.chat.id, f"أرسل القيمة الجديدة لـ {field}:")
    bot.register_next_step_handler(msg, lambda m: save_prod_field(m, pid, field))
    safe_answer(call)


def save_prod_field(message, pid, field):
    if field not in ("name", "price", "stock"):
        return
    val = (message.text or "").strip()
    if field in ("price", "stock"):
        if not val.lstrip("-").isdigit():
            bot.send_message(message.chat.id, "❌ رقم غير صحيح.")
            return
        val = int(val)
    db_execute(f"UPDATE products SET {field}=? WHERE id=?", (val, pid))
    log_action(f"تعديل منتج {pid} حقل {field} بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ حُفظ")


# ---------- الطلبات ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_orders")
def admin_orders(call):
    if not guard(call, require_admin=True):
        return
    orders = db_execute("SELECT * FROM orders WHERE status='pending'", fetch="all")
    markup = types.InlineKeyboardMarkup(row_width=2)
    text = "📋 الطلبات المعلقة:\n\n"
    if not orders:
        text += "لا يوجد."
    for o in orders:
        text += f"🔢 #{o[0]} | 👤 {o[1]} | 📦 {o[2]} | 💰 {o[3]}\n"
        markup.add(
            types.InlineKeyboardButton(f"✅ #{o[0]}", callback_data=f"admin_complete_{o[0]}",
                                       style="success"),
            types.InlineKeyboardButton(f"❌ #{o[0]}", callback_data=f"admin_reject_{o[0]}",
                                       style="danger"),
        )
    markup.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_panel", style="primary"))
    bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=markup)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_complete_"))
def complete_order(call):
    if not guard(call, require_admin=True):
        return
    order_id = int(call.data.split("_")[2])
    o = db_execute("SELECT * FROM orders WHERE id=?", (order_id,), fetch="one")
    if not o or o[4] != "pending":
        safe_answer(call, "⚠️ الطلب غير معلق", alert=True)
        return
    db_execute("UPDATE orders SET status='completed' WHERE id=?", (order_id,))
    support_link = get_support_link()
    try:
        bot.send_message(o[1], f"✅ تم طلبك #{order_id}!\n📦 {o[2]}",
                         reply_markup=types.InlineKeyboardMarkup().add(
                             types.InlineKeyboardButton("📞 تواصل", url=support_link,
                                                        style="primary")))
    except Exception:
        pass
    log_action(f"قبول طلب {order_id} بواسطة {call.from_user.id}")
    safe_answer(call, "✅!")
    admin_orders(call)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin_reject_"))
def reject_order(call):
    if not guard(call, require_admin=True):
        return
    order_id = int(call.data.split("_")[2])
    o = db_execute("SELECT * FROM orders WHERE id=?", (order_id,), fetch="one")
    if not o or o[4] != "pending":
        safe_answer(call, "⚠️ الطلب غير معلق", alert=True)
        return
    db_execute("UPDATE orders SET status='rejected' WHERE id=?", (order_id,))
    update_points(o[1], o[3])
    try:
        bot.send_message(o[1], f"❌ تم رفض طلبك #{order_id}، ورجعتلك نقاطك.")
    except Exception:
        pass
    log_action(f"رفض طلب {order_id} بواسطة {call.from_user.id}")
    safe_answer(call, "❌!")
    admin_orders(call)


# ---------- الأكواد ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_codes")
def cb_admin_codes(call):
    if not guard(call, require_admin=True):
        return
    rows = db_execute("SELECT * FROM codes ORDER BY code DESC LIMIT 15", fetch="all")
    txt = "🎟️ <b>الأكواد</b>\n\n"
    for c in rows:
        txt += f"<code>{c[0]}</code> — {c[1]}⭐ — {c[3]}/{c[2]}\n"
    if not rows:
        txt += "لا يوجد."
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton("➕ توليد كود", callback_data="admin_code_add",
                                     style="success"))
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_panel", style="danger"))
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=m)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "admin_code_add")
def cb_code_add(call):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(call.message.chat.id, "أرسل: النقاط | عدد الاستخدامات")
    bot.register_next_step_handler(msg, save_code)
    safe_answer(call)


def save_code(message):
    parts = (message.text or "").split("|")
    if len(parts) != 2 or not all(p.strip().isdigit() for p in parts):
        bot.send_message(message.chat.id, "❌ صيغة خاطئة.")
        return
    pts, uses = int(parts[0].strip()), int(parts[1].strip())
    code = "".join(random.choices(string.ascii_uppercase + string.digits, k=10))
    db_execute("INSERT INTO codes(code, points, max_uses) VALUES(?,?,?)", (code, pts, uses))
    log_action(f"توليد كود {code} بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, f"✅ الكود: <code>{code}</code>")


# ---------- الأدمنية ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_admins")
def cb_admin_admins(call):
    if not guard(call, require_admin=True):
        return
    rows = db_execute("SELECT user_id FROM admins", fetch="all")
    txt = "👑 <b>الأدمنية</b>\n\n" + "\n".join(f"<code>{r[0]}</code>" for r in rows)
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton("➕ إضافة أدمن", callback_data="admin_add_admin",
                                     style="success"))
    m.add(types.InlineKeyboardButton("➖ حذف أدمن", callback_data="admin_del_admin",
                                     style="danger"))
    m.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_panel", style="primary"))
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, reply_markup=m)
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data in ("admin_add_admin", "admin_del_admin"))
def cb_admin_member(call):
    if not guard(call, require_admin=True):
        return
    add = call.data == "admin_add_admin"
    msg = bot.send_message(call.message.chat.id, "أرسل الآيدي:")
    bot.register_next_step_handler(msg, lambda m: change_admin(m, add))
    safe_answer(call)


def change_admin(message, add):
    if not (message.text or "").strip().isdigit():
        bot.send_message(message.chat.id, "❌ آيدي غير صحيح.")
        return
    uid = int(message.text.strip())
    if add:
        db_execute("INSERT OR IGNORE INTO admins(user_id) VALUES(?)", (uid,))
        bot.send_message(message.chat.id, "✅ أُضيف")
    else:
        if uid in ADMIN_IDS:
            bot.send_message(message.chat.id, "⚠️ أدمن أساسي، ما ينحذف.")
            return
        db_execute("DELETE FROM admins WHERE user_id=?", (uid,))
        bot.send_message(message.chat.id, "🗑️ حُذف")
    log_action(f"تعديل أدمن {uid} بواسطة {message.from_user.id}")


# ---------- تعديل الأزرار ----------

@bot.callback_query_handler(func=lambda call: call.data == "admin_buttons")
def admin_buttons(call):
    if not guard(call, require_admin=True):
        return
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("✏️ المتجر", callback_data="edit_btn_shop", style="primary"),
        types.InlineKeyboardButton("✏️ نقاطي", callback_data="edit_btn_points", style="primary"),
        types.InlineKeyboardButton("✏️ الهدية", callback_data="edit_btn_gift", style="primary"),
        types.InlineKeyboardButton("✏️ رابط الإحالة", callback_data="edit_btn_ref", style="primary"),
        types.InlineKeyboardButton("✏️ التحويل", callback_data="edit_btn_transfer", style="primary"),
        types.InlineKeyboardButton("✏️ الدعم", callback_data="edit_btn_support", style="primary"),
        types.InlineKeyboardButton("✏️ معلوماتي", callback_data="edit_btn_profile", style="primary"),
        types.InlineKeyboardButton("✏️ المتصدرين", callback_data="edit_btn_top", style="primary"),
        types.InlineKeyboardButton("✏️ كود الشحن", callback_data="edit_btn_redeem", style="primary"),
        types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_panel", style="danger"),
    )
    bot.edit_message_text("✏️ اختر الزر:", call.message.chat.id, call.message.message_id,
                          reply_markup=markup)
    safe_answer(call)


def edit_button_flow(call, btn_key, default_btn):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(call.message.chat.id,
                           f"أرسل الاسم الجديد:\nالحالي: {get_setting(btn_key, default_btn)}")
    bot.register_next_step_handler(msg, save_btn_name, btn_key)
    safe_answer(call)


def save_btn_name(message, btn_key):
    set_setting(btn_key, (message.text or "").strip())
    log_action(f"تعديل زر {btn_key} بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ تم التحديث.")


@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_shop")
def edit_btn_shop(call): edit_button_flow(call, "btn_shop", "🛍️ المتجر")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_points")
def edit_btn_points(call): edit_button_flow(call, "btn_points", "⭐ نقاطي")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_gift")
def edit_btn_gift(call): edit_button_flow(call, "btn_gift", "🎁 الهدية اليومية")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_ref")
def edit_btn_ref(call): edit_button_flow(call, "btn_ref", "🔗 رابط الإحالة")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_transfer")
def edit_btn_transfer(call): edit_button_flow(call, "btn_transfer", "💸 تحويل نقاط")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_support")
def edit_btn_support(call): edit_button_flow(call, "btn_support", "📞 الدعم")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_profile")
def edit_btn_profile(call): edit_button_flow(call, "btn_profile", "🧾 معلوماتي")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_top")
def edit_btn_top(call): edit_button_flow(call, "btn_top", "🏆 المتصدرين")
@bot.callback_query_handler(func=lambda c: c.data == "edit_btn_redeem")
def edit_btn_redeem(call): edit_button_flow(call, "btn_redeem", "🎟️ كود شحن")


# ---------- الترحيب / الصورة / الدعم / القناة ----------

@bot.callback_query_handler(func=lambda call: call.data == "admin_welcome")
def admin_welcome(call):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(call.message.chat.id,
                           "أرسل رسالة الترحيب (HTML):\nالمتغيرات: {name}، {points}، {id}")
    bot.register_next_step_handler(msg, save_welcome_text)
    safe_answer(call)


def save_welcome_text(message):
    set_setting("welcome_text", message.html_text or message.text)
    log_action(f"تعديل رسالة الترحيب بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ تم الحفظ!")


@bot.callback_query_handler(func=lambda call: call.data == "admin_start_image")
def admin_start_image(call):
    if not guard(call, require_admin=True):
        return
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton("🗑️ حذف الصورة", callback_data="admin_start_image_del",
                                     style="danger"))
    msg = bot.send_message(call.message.chat.id, "🖼️ أرسل الصورة الجديدة للبداية:",
                           reply_markup=m)
    bot.register_next_step_handler(msg, save_start_image)
    safe_answer(call)


def save_start_image(message):
    if not message.photo:
        bot.send_message(message.chat.id, "❌ أرسل صورة.")
        return
    set_setting("start_image", message.photo[-1].file_id)
    log_action(f"تعديل صورة البداية بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ تم حفظ صورة البداية.")


@bot.callback_query_handler(func=lambda c: c.data == "admin_start_image_del")
def cb_start_image_del(call):
    if not guard(call, require_admin=True):
        return
    set_setting("start_image", "")
    safe_answer(call, "🗑️ حُذفت")
    bot.edit_message_text("✅ حُذفت صورة البداية.", call.message.chat.id, call.message.message_id)


@bot.callback_query_handler(func=lambda call: call.data == "admin_support")
def admin_support(call):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(call.message.chat.id, "أرسل رابط الدعم الجديد:")
    bot.register_next_step_handler(msg, save_support)
    safe_answer(call)


def save_support(message):
    link = (message.text or "").strip()
    if not link.startswith("http"):
        bot.send_message(message.chat.id, "❌ لازم يبدأ بـ http")
        return
    set_setting("support_link", link)
    log_action(f"تعديل رابط الدعم بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ تم حفظ رابط الدعم!")


@bot.callback_query_handler(func=lambda c: c.data == "admin_channel")
def admin_channel(call):
    if not guard(call, require_admin=True):
        return
    m = types.InlineKeyboardMarkup(row_width=2)
    m.add(types.InlineKeyboardButton("✅ تفعيل", callback_data="admin_fj_on", style="success"),
          types.InlineKeyboardButton("❌ إيقاف", callback_data="admin_fj_off", style="danger"))
    msg = bot.send_message(call.message.chat.id,
                           f"📢 القناة الحالية: {get_setting('channel', 'لا يوجد')}\n"
                           "أرسل معرف القناة (@name) أو - للإلغاء:", reply_markup=m)
    bot.register_next_step_handler(msg, save_channel)
    safe_answer(call)


def save_channel(message):
    ch = (message.text or "").strip()
    if ch == "-":
        set_setting("channel", "")
    else:
        set_setting("channel", ch if ch.startswith("@") else "@" + ch)
    bot.send_message(message.chat.id, "✅ حُفظت القناة.")


@bot.callback_query_handler(func=lambda c: c.data in ("admin_fj_on", "admin_fj_off"))
def cb_force_join(call):
    if not guard(call, require_admin=True):
        return
    set_setting("force_join", "1" if call.data == "admin_fj_on" else "0")
    safe_answer(call, "✅ حُفظ")


# ---------- إعدادات الهدية ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_gift_cfg")
def cb_gift_cfg(call):
    if not guard(call, require_admin=True):
        return
    txt = (f"🎁 الحد الأدنى: {get_setting('gift_min')}\n"
           f"🎁 الحد الأعلى: {get_setting('gift_max')}\n"
           f"⏳ الكولداون (ثانية): {get_setting('gift_cd')}\n\n"
           "أرسل: الحد الأدنى | الحد الأعلى | الكولداون\n"
           "مثال لهدية نقطة واحدة كل 24 ساعة: <code>1 | 1 | 86400</code>")
    msg = bot.send_message(call.message.chat.id, txt)
    bot.register_next_step_handler(msg, save_gift_cfg)
    safe_answer(call)


def save_gift_cfg(message):
    parts = [p.strip() for p in (message.text or "").split("|")]
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        bot.send_message(message.chat.id, "❌ صيغة خاطئة.")
        return
    set_setting("gift_min", parts[0])
    set_setting("gift_max", parts[1])
    set_setting("gift_cd", parts[2])
    log_action(f"تعديل إعدادات الهدية بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ حُفظت إعدادات الهدية.")


# ---------- مكافأة الإحالة ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_ref_cfg")
def cb_ref_cfg(call):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(
        call.message.chat.id,
        f"🔗 مكافأة الإحالة الحالية: <b>{get_setting('ref_bonus')}</b> نقطة\n\n"
        "أرسل العدد الجديد (0 = بلا مكافأة):")
    bot.register_next_step_handler(msg, save_ref_cfg)
    safe_answer(call)


def save_ref_cfg(message):
    v = (message.text or "").strip()
    if not v.isdigit():
        bot.send_message(message.chat.id, "❌ رقم غير صحيح.")
        return
    set_setting("ref_bonus", v)
    log_action(f"تعديل مكافأة الإحالة إلى {v} بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, f"✅ مكافأة الإحالة ولّات {v} نقطة.")


# ---------- إعدادات التحويل ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_transfer_cfg")
def cb_transfer_cfg(call):
    if not guard(call, require_admin=True):
        return
    txt = (f"💸 الحد الأدنى للتحويل: {get_setting('transfer_min')}\n"
           f"🧾 رسوم التحويل: {get_setting('transfer_fee')}\n\n"
           "أرسل: الحد الأدنى | الرسوم")
    msg = bot.send_message(call.message.chat.id, txt)
    bot.register_next_step_handler(msg, save_transfer_cfg)
    safe_answer(call)


def save_transfer_cfg(message):
    parts = [p.strip() for p in (message.text or "").split("|")]
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        bot.send_message(message.chat.id, "❌ صيغة خاطئة.")
        return
    set_setting("transfer_min", parts[0])
    set_setting("transfer_fee", parts[1])
    log_action(f"تعديل إعدادات التحويل بواسطة {message.from_user.id}")
    bot.send_message(message.chat.id, "✅ حُفظت إعدادات التحويل.")


# ---------- الصيانة / اللوج / النسخ ----------

@bot.callback_query_handler(func=lambda c: c.data == "admin_maintenance")
def cb_maintenance(call):
    if not guard(call, require_admin=True):
        return
    cur = get_setting("maintenance", "0")
    new = "0" if cur == "1" else "1"
    set_setting("maintenance", new)
    safe_answer(call, "🛠️ مفعل" if new == "1" else "✅ شغال")


@bot.callback_query_handler(func=lambda c: c.data == "admin_logs")
def cb_logs(call):
    if not guard(call, require_admin=True):
        return
    rows = db_execute("SELECT text, ts FROM logs ORDER BY id DESC LIMIT 20", fetch="all")
    txt = "🗂️ <b>آخر الأحداث</b>\n\n" + ("\n".join(f"• {r[1]} — {r[0]}" for r in rows) or "فارغ")
    bot.edit_message_text(txt, call.message.chat.id, call.message.message_id,
                          reply_markup=back_btn("admin_panel"))
    safe_answer(call)


@bot.callback_query_handler(func=lambda c: c.data == "admin_backup")
def cb_backup(call):
    if not guard(call, require_admin=True):
        return
    try:
        with open(DB_PATH, "rb") as f:
            bot.send_document(call.message.chat.id, f, caption="💾 نسخة احتياطية")
    except Exception as e:
        bot.send_message(call.message.chat.id, f"❌ {e}")
    safe_answer(call)


# ---------- الإذاعة ----------

@bot.callback_query_handler(func=lambda call: call.data == "admin_broadcast")
def admin_broadcast(call):
    if not guard(call, require_admin=True):
        return
    msg = bot.send_message(call.message.chat.id, "أرسل الرسالة (نص/صورة/فيديو):")
    bot.register_next_step_handler(msg, lambda m: threading.Thread(
        target=do_broadcast, args=(m,)).start())
    safe_answer(call)


def do_broadcast(message):
    users = db_execute("SELECT user_id FROM users WHERE banned=0", fetch="all")
    sent, failed = 0, 0
    status_msg = bot.send_message(message.chat.id, "⏳ جاري الإرسال...")
    for u in users:
        try:
            bot.copy_message(u[0], message.chat.id, message.message_id)
            sent += 1
        except Exception:
            failed += 1
        time.sleep(0.05)
    try:
        bot.edit_message_text(f"✅ أُرسلت: {sent}\n❌ فشلت: {failed}",
                              message.chat.id, status_msg.message_id)
    except Exception:
        pass
    log_action(f"إذاعة بواسطة {message.from_user.id}: {sent}/{failed}")


# ============================================================
#  رسائل عامة
# ============================================================

@bot.message_handler(content_types=["text"])
def fallback(message):
    if not flood_ok(message.from_user.id):
        return
    if message.text.startswith("/"):
        return
    ensure_user(message.from_user)
    bot.send_message(message.chat.id, "📋 استعمل القائمة:", reply_markup=main_menu())


# ============================================================
#  التشغيل
# ============================================================

def setup_bot():
    try:
        bot.set_my_commands([
            types.BotCommand("start", "البدء"),
            types.BotCommand("menu", "القائمة الرئيسية"),
            types.BotCommand("admin", "لوحة الأدمن"),
        ])
        bot.set_chat_menu_button(menu_button=types.MenuButtonCommands())
    except Exception as e:
        print("[SETUP]", e)
      init_db()
setup_bot()
