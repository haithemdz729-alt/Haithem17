import telebot
from telebot import types
import sqlite3
import datetime
import random
import time
import threading
import os

# ================== الإعدادات الأساسية ==================
BOT_TOKEN = "9279725146:AAHWSdK_3Xl-ccMSXBpKgsc0L6J2-gtbmSc"
OWNER_ID = 9162090295
OWNER_ID_2 = 8478099489  # تأكد إنه آيديك أو خليه None
DEFAULT_SUPPORT_LINK = "https://t.me/YourSupportUsername"
DB_PATH = "shop_bot.db"
# ========================================================
#
# دليل الألوان (Bot API 9.4+):
#   primary = أزرق   → تنقل / روابط / أكشن عادي
#   success = أخضر   → تأكيد / إضافة / أكشن إيجابي
#   danger  = أحمر   → حذف / إلغاء / رفض / حظر / رجوع للرئيسية
#
# ⚠️ يتطلب pyTelegramBotAPI >= 4.33.0
# ========================================================

bot = telebot.TeleBot(BOT_TOKEN, parse_mode=None)

# ================== قاعدة البيانات ==================
db_lock = threading.RLock()

def get_conn():
    return sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)

def db_execute(query, params=(), fetch=None):
    with db_lock:
        c = get_conn()
        try:
            cur = c.cursor()
            cur.execute(query, params)
            result = None
            if fetch == 'one':
                result = cur.fetchone()
            elif fetch == 'all':
                result = cur.fetchall()
            c.commit()
            return result
        finally:
            c.close()

def db_transaction(func):
    with db_lock:
        c = get_conn()
        try:
            result = func(c)
            c.commit()
            return result
        finally:
            c.close()

def init_db():
    with db_lock:
        c = get_conn()
        try:
            cur = c.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.execute('''CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                points INTEGER DEFAULT 0,
                referred_by INTEGER DEFAULT NULL,
                is_banned INTEGER DEFAULT 0,
                last_gift INTEGER DEFAULT 0
            )''')
            cur.execute('''CREATE TABLE IF NOT EXISTS admins (user_id INTEGER PRIMARY KEY)''')
            cur.execute('''CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT,
                price INTEGER,
                quantity INTEGER
            )''')
            cur.execute('''CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                product_id INTEGER,
                product_name TEXT,
                price INTEGER,
                status TEXT DEFAULT 'pending',
                created_at TEXT
            )''')
            cur.execute('''CREATE TABLE IF NOT EXISTS force_channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_username TEXT,
                channel_link TEXT
            )''')
            cur.execute('''CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)''')
            c.commit()
        finally:
            c.close()

init_db()

# ================== دوال مساعدة ==================
def ensure_user_exists(user_id, username=""):
    """يرجع True لو المستخدم جديد (أول مرة)، False لو موجود."""
    row = db_execute("SELECT user_id FROM users WHERE user_id=?", (user_id,), fetch='one')
    if row:
        return False
    db_execute("INSERT OR IGNORE INTO users (user_id, username, points, last_gift) VALUES (?, ?, 0, 0)", (user_id, username))
    return True

def is_admin(user_id):
    if user_id == OWNER_ID: return True
    if OWNER_ID_2 and user_id == OWNER_ID_2: return True
    return db_execute("SELECT user_id FROM admins WHERE user_id=?", (user_id,), fetch='one') is not None

def is_owner(user_id):
    if user_id == OWNER_ID: return True
    if OWNER_ID_2 and user_id == OWNER_ID_2: return True
    return False

def is_banned(user_id):
    row = db_execute("SELECT is_banned FROM users WHERE user_id=?", (user_id,), fetch='one')
    return row is not None and row[0] == 1

def get_user_points(user_id):
    row = db_execute("SELECT points FROM users WHERE user_id=?", (user_id,), fetch='one')
    return row[0] if row else 0

def update_points(user_id, amount):
    def _tx(c):
        cur = c.cursor()
        cur.execute("SELECT points FROM users WHERE user_id=?", (user_id,))
        row = cur.fetchone()
        if not row:
            return
        new_val = max(0, row[0] + amount)
        cur.execute("UPDATE users SET points=? WHERE user_id=?", (new_val, user_id))
    db_transaction(_tx)

def get_setting(key, default=""):
    row = db_execute("SELECT value FROM settings WHERE key=?", (key,), fetch='one')
    return row[0] if row else default

def set_setting(key, value):
    db_execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))

def check_subscription(user_id):
    channels = db_execute("SELECT channel_username FROM force_channels", fetch='all')
    if not channels:
        return True
    for ch in channels:
        name = ch[0]
        if "t.me/" in name:
            name = name.split("t.me/")[-1].replace("/", "")
        else:
            name = name.replace("@", "")
        if not name:
            continue
        try:
            member = bot.get_chat_member(f"@{name}", user_id)
            if member.status in ['left', 'kicked']:
                return False
        except Exception as e:
            print(f"[SUB CHECK ERROR] @{name}: {e}")
            continue
    return True

def guard(message_or_call, require_admin=False, require_owner=False):
    user_id = message_or_call.from_user.id
    chat_id = message_or_call.chat.id if hasattr(message_or_call, 'chat') else message_or_call.message.chat.id
    if is_banned(user_id):
        try: bot.send_message(chat_id, "🚫 أنت محظور.")
        except: pass
        return False
    if require_owner and not is_owner(user_id):
        try: bot.answer_callback_query(message_or_call.id, "❌ للمالك فقط!", show_alert=True)
        except: pass
        return False
    if require_admin and not is_admin(user_id):
        try: bot.answer_callback_query(message_or_call.id, "❌ للأدمن فقط!", show_alert=True)
        except: pass
        return False
    return True

def user_guard(message):
    ensure_user_exists(message.from_user.id, message.from_user.username or "")
    if is_banned(message.from_user.id):
        bot.send_message(message.from_user.id, "🚫 أنت محظور.")
        return False
    if not check_subscription(message.from_user.id):
        bot.send_message(message.from_user.id, "⚠️ يجب الاشتراك أولاً!", reply_markup=check_sub_markup())
        return False
    return True

# ================== زر القائمة الأزرق ==================
def setup_commands():
    cmds = [types.BotCommand("start", "مرحبا بك ")]
    for scope in (
        types.BotCommandScopeDefault(),
        types.BotCommandScopeAllPrivateChats(),
        types.BotCommandScopeAllGroupChats(),
    ):
        try:
            bot.set_my_commands(cmds, scope=scope)
        except Exception as e:
            print(f"[SET COMMANDS ERROR] {e}")
    try:
        bot.set_chat_menu_button(menu_button=types.MenuButtonCommands())
    except Exception as e:
        print(f"[MENU BUTTON ERROR] {e}")

# ================== الأزرار ==================
def main_menu(user_id):
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.row(
        types.KeyboardButton(get_setting("btn_account", "👤 حسابي"), style="primary"),
        types.KeyboardButton(get_setting("btn_ref", "🔗 رابط الإحالة"), style="primary"),
    )
    markup.row(
        types.KeyboardButton(get_setting("btn_shop", "🛍️ المتجر"), style="success"),
        types.KeyboardButton(get_setting("btn_points", "⭐ نقاطي"), style="success"),
    )
    markup.row(
        types.KeyboardButton(get_setting("btn_gift", "🎁 الهدية الأسبوعية"), style="success"),
        types.KeyboardButton(get_setting("btn_transfer", "💸 تحويل نقاط"), style="success"),
    )
    markup.row(
        types.KeyboardButton(get_setting("btn_invites", "🏆 عدد دعواتي"), style="primary"),
        types.KeyboardButton(get_setting("btn_support", "📞 تواصل مع الدعم"), style="primary"),
    )
    markup.row(
        types.KeyboardButton(get_setting("btn_home", "🏠 الرئيسية"), style="primary"),
    )
    if is_admin(user_id):
        markup.row(types.KeyboardButton("⚙️ لوحة التحكم", style="danger"))
    return markup

def back_button():
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="back_main", style="danger"))
    return markup

def check_sub_markup():
    markup = types.InlineKeyboardMarkup(row_width=1)
    channels = db_execute("SELECT channel_username, channel_link FROM force_channels", fetch='all')
    for ch in channels:
        markup.add(types.InlineKeyboardButton(f"📢 القناة: {ch[0]}", url=ch[1], style="primary"))
    markup.add(types.InlineKeyboardButton("✅ تحققت من الاشتراك", callback_data="check_sub", style="success"))
    return markup

def admin_panel_markup():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("📦 إدارة السلع", callback_data="admin_products", style="primary"),
        types.InlineKeyboardButton("📢 قنوات الاشتراك", callback_data="admin_channels", style="primary"),
        types.InlineKeyboardButton("👑 إدارة الآدمنز", callback_data="admin_admins", style="primary"),
        types.InlineKeyboardButton("🚫 الحظر", callback_data="admin_ban", style="danger"),
        types.InlineKeyboardButton("💰 إدارة النقاط", callback_data="admin_points_menu", style="primary"),
        types.InlineKeyboardButton("✏️ تعديل الأزرار", callback_data="admin_buttons", style="primary"),
        types.InlineKeyboardButton("📋 الطلبات المعلقة", callback_data="admin_orders", style="primary"),
        types.InlineKeyboardButton("✅ الطلبات المنفذة", callback_data="admin_done_orders", style="success"),
        types.InlineKeyboardButton("✏️ تعديل الرسالة الرئيسية", callback_data="admin_welcome", style="primary"),
        types.InlineKeyboardButton("📞 تعديل الدعم", callback_data="admin_support", style="primary"),
        types.InlineKeyboardButton("⚙️ إعدادات الإحالة", callback_data="admin_ref_settings", style="primary"),
        types.InlineKeyboardButton("💸 إعدادات التحويل", callback_data="admin_transfer_settings", style="primary"),
        types.InlineKeyboardButton("📊 الإحصائيات", callback_data="admin_stats", style="primary"),
        types.InlineKeyboardButton("📢 إذاعة رسالة", callback_data="admin_broadcast", style="primary"),
        types.InlineKeyboardButton("⬅️ رجوع", callback_data="back_main", style="danger")
    )
    return markup

# ================== /start ==================
@bot.message_handler(commands=['start'])
def start(message):
    user_id = message.from_user.id
    username = message.from_user.username or "بدون يوزر"
    full_name = message.from_user.full_name

    # ensure_user_exists يرجع True فقط لو المستخدم جديد فعلاً
    is_new_user = ensure_user_exists(user_id, username)

    if is_banned(user_id):
        bot.send_message(user_id, "🚫 أنت محظور.")
        return

    if not check_subscription(user_id):
        bot.send_message(user_id, "⚠️ اشتراك إجباري\n\nاشترك في القنوات ثم اضغط (تحققت).", reply_markup=check_sub_markup())
        return

    # إشعار المالك — مرة واحدة فقط عند أول تسجيل
    if is_new_user:
        try: bot.send_message(OWNER_ID, f"🆕 مستخدم جديد: {full_name} (@{username})\nID: {user_id}")
        except: pass

    # معالجة الإحالة
    args = message.text.split()
    if len(args) > 1:
        try:
            referred_by = int(args[1])
            if referred_by != user_id:
                row = db_execute("SELECT referred_by FROM users WHERE user_id=?", (user_id,), fetch='one')
                if row and row[0] is None:
                    db_execute("UPDATE users SET referred_by=? WHERE user_id=?", (referred_by, user_id))
                    ref_points = int(get_setting("referral_points", "1"))
                    update_points(referred_by, ref_points)
                    try: bot.send_message(referred_by, f"🎉 انضم شخص جديد عبر رابطك! +{ref_points} نقطة")
                    except: pass
        except: pass

    welcome_text = get_setting("welcome_text", "مرحبا بك! اختر من القائمة:")
    bot.send_message(user_id, welcome_text, reply_markup=main_menu(user_id))

@bot.callback_query_handler(func=lambda call: call.data == "check_sub")
def check_sub_callback(call):
    ensure_user_exists(call.from_user.id, call.from_user.username or "")
    if check_subscription(call.from_user.id):
        bot.answer_callback_query(call.id, "✅ تم التحقق!")
        try: bot.delete_message(call.message.chat.id, call.message.message_id)
        except: pass
        bot.send_message(call.from_user.id, "مرحبا بك!", reply_markup=main_menu(call.from_user.id))
    else:
        bot.answer_callback_query(call.id, "❌ لم تشترك!", show_alert=True)

@bot.callback_query_handler(func=lambda call: call.data == "back_main")
def back_main(call):
    if not guard(call): return
    try: bot.delete_message(call.message.chat.id, call.message.message_id)
    except: pass
    bot.send_message(call.from_user.id, "اختر من القائمة:", reply_markup=main_menu(call.from_user.id))

# ================== أزرار المستخدم ==================
@bot.message_handler(func=lambda m: m.text == get_setting("btn_account", "👤 حسابي"))
def my_account(message):
    if not user_guard(message): return
    user_id = message.from_user.id
    user = db_execute("SELECT username, points FROM users WHERE user_id=?", (user_id,), fetch='one')
    if user:
        refs = db_execute("SELECT COUNT(*) FROM users WHERE referred_by=?", (user_id,), fetch='one')[0]
        text = f"👤 حسابك:\n\n🆔 الآيدي: {user_id}\n🔗 اليوزر: @{user[0]}\n⭐ النقاط: {user[1]}\n👥 الإحالات: {refs}"
        bot.send_message(user_id, text, reply_markup=back_button())

@bot.message_handler(func=lambda m: m.text == get_setting("btn_ref", "🔗 رابط الإحالة"))
def ref_link(message):
    if not user_guard(message): return
    user_id = message.from_user.id
    bot_username = bot.get_me().username
    link = f"https://t.me/{bot_username}?start={user_id}"
    ref_points = get_setting("referral_points", "1")
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(types.InlineKeyboardButton("🚀 شارك الرابط", url=f"https://t.me/share/url?url={link}", style="primary"))
    markup.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="back_main", style="danger"))
    bot.send_message(user_id, f"🔗 رابط الإحالة:\n\n{link}\n\n📌 كل شخص = {ref_points} نقطة ✅", reply_markup=markup)

@bot.message_handler(func=lambda m: m.text == get_setting("btn_invites", "🏆 عدد دعواتي"))
def my_invites(message):
    if not user_guard(message): return
    invites = db_execute("SELECT COUNT(*) FROM users WHERE referred_by=?", (message.from_user.id,), fetch='one')[0]
    bot.send_message(message.from_user.id, f"🏆 عدد الدعوات: <b>{invites}</b>", reply_markup=back_button(), parse_mode='HTML')

@bot.message_handler(func=lambda m: m.text == get_setting("btn_support", "📞 تواصل مع الدعم"))
def support(message):
    if not user_guard(message): return
    support_link = get_setting("support_link", DEFAULT_SUPPORT_LINK)
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("💬 الدعم", url=support_link, style="primary"))
    markup.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="back_main", style="danger"))
    bot.send_message(message.from_user.id, "📞 للتواصل:", reply_markup=markup)

@bot.message_handler(func=lambda m: m.text == get_setting("btn_points", "⭐ نقاطي"))
def my_points(message):
    if not user_guard(message): return
    points = get_user_points(message.from_user.id)
    bot.send_message(message.from_user.id, f"⭐ رصيدك: {points} نقطة", reply_markup=back_button())

# ================== الهدية الأسبوعية ==================
@bot.message_handler(func=lambda m: m.text == get_setting("btn_gift", "🎁 الهدية الأسبوعية"))
def weekly_gift(message):
    if not user_guard(message): return
    user_id = message.from_user.id
    row = db_execute("SELECT last_gift FROM users WHERE user_id=?", (user_id,), fetch='one')
    last_gift = row[0] if row and row[0] else 0
    now = int(time.time())
    if now - last_gift < 604800:
        remaining = 604800 - (now - last_gift)
        d, h, m = remaining // 86400, (remaining % 86400) // 3600, (remaining % 3600) // 60
        bot.send_message(user_id, f"⏳ أخذت هديتك هذا الأسبوع!\n⌛ يتبقى: {d} يوم و {h} ساعة و {m} دقيقة")
        return
    gift = random.randint(1, 8)
    update_points(user_id, gift)
    db_execute("UPDATE users SET last_gift=? WHERE user_id=?", (now, user_id))
    bot.send_message(user_id, f"🎉 مبروك! هدية أسبوعية:\n⭐ +{gift} نقطة\n📅 عد بعد 7 أيام.", reply_markup=back_button())

# ================== تحويل النقاط (state-safe) ==================
pending_transfers = {}

@bot.message_handler(func=lambda m: m.text == get_setting("btn_transfer", "💸 تحويل نقاط"))
def transfer_points(message):
    if not user_guard(message): return
    user_id = message.from_user.id
    fee = int(get_setting("transfer_fee", "5"))
    min_amount = int(get_setting("transfer_min", "5"))
    max_amount = int(get_setting("transfer_max", "10"))
    pending_transfers[user_id] = {"step": "user", "fee": fee, "min": min_amount, "max": max_amount}
    msg = bot.send_message(user_id, f"💸 تحويل النقاط\n\nرسوم: {fee} | أدنى: {min_amount} | أقصى: {max_amount}\n\n📝 أرسل آيدي المستلم:")
    bot.register_next_step_handler(msg, transfer_get_user)

def transfer_get_user(message):
    user_id = message.from_user.id
    state = pending_transfers.get(user_id)
    if not state:
        bot.send_message(user_id, "❌ انتهت الجلسة. ابدأ من جديد."); return
    try: to_user = int(message.text.strip())
    except:
        bot.send_message(user_id, "❌ أرسل آيدي صحيح."); return
    if to_user == user_id:
        bot.send_message(user_id, "❌ لا يمكنك التحويل لنفسك!"); return
    target = db_execute("SELECT * FROM users WHERE user_id=?", (to_user,), fetch='one')
    if not target:
        bot.send_message(user_id, "❌ المستخدم غير مسجل!"); return
    if target[4] == 1:
        bot.send_message(user_id, "❌ المستخدم محظور!"); return
    state["to_user"] = to_user
    state["step"] = "amount"
    msg = bot.send_message(user_id, f"📤 إلى: {to_user}\nأرسل عدد النقاط:")
    bot.register_next_step_handler(msg, transfer_execute)

def transfer_execute(message):
    user_id = message.from_user.id
    state = pending_transfers.get(user_id)
    if not state or state.get("step") != "amount":
        bot.send_message(user_id, "❌ انتهت الجلسة."); return
    try: amount = int(message.text.strip())
    except:
        bot.send_message(user_id, "❌ أرسل رقم صحيح."); return
    fee = state["fee"]; to_user = state["to_user"]
    if amount < state["min"]:
        bot.send_message(user_id, f"❌ الأدنى {state['min']}."); return
    if amount > state["max"]:
        bot.send_message(user_id, f"❌ الأقصى {state['max']}."); return
    total_needed = amount + fee
    if get_user_points(user_id) < total_needed:
        bot.send_message(user_id, f"❌ رصيدك غير كافي. تحتاج {total_needed}."); return
    update_points(user_id, -total_needed)
    update_points(to_user, amount)
    del pending_transfers[user_id]
    bot.send_message(user_id, f"✅ تم التحويل!\n📤 {amount}\n💸 رسوم {fee}\n💰 رصيدك {get_user_points(user_id)}")
    try: bot.send_message(to_user, f"🎁 وصلك {amount} من {user_id}!")
    except: pass
    try: bot.send_message(OWNER_ID, f"💸 تحويل: {user_id} -> {to_user} | {amount}")
    except: pass

# ================== المتجر ==================
def show_shop(chat_id, user_id, message_id=None):
    points = get_user_points(user_id)
    products = db_execute("SELECT * FROM products WHERE quantity > 0", fetch='all')
    text = f"🛒 المتجر\n\n💵 رصيدك: {points}\n\nاختر الجائزة:"
    markup = types.InlineKeyboardMarkup(row_width=1)
    if not products: text += "\n\n⚠️ لا توجد منتجات."
    for p in products:
        markup.add(types.InlineKeyboardButton(f"🎁 {p[1]} | ⭐ {p[2]} (متوفر: {p[3]})", callback_data=f"buy_{p[0]}", style="primary"))
    markup.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="back_main", style="danger"))
    if message_id:
        try: bot.edit_message_text(text, chat_id, message_id, reply_markup=markup)
        except: bot.send_message(chat_id, text, reply_markup=markup)
    else:
        bot.send_message(chat_id, text, reply_markup=markup)

@bot.message_handler(func=lambda m: m.text == get_setting("btn_shop", "🛍️ المتجر"))
def shop(message):
    if not user_guard(message): return
    show_shop(message.chat.id, message.from_user.id)

@bot.callback_query_handler(func=lambda call: call.data.startswith("buy_"))
def buy_product(call):
    if not guard(call): return
    product_id = int(call.data.split("_")[1])
    p = db_execute("SELECT * FROM products WHERE id=?", (product_id,), fetch='one')
    if not p:
        bot.answer_callback_query(call.id, "❌ غير موجود!"); return
    if get_user_points(call.from_user.id) < p[2]:
        bot.answer_callback_query(call.id, "❌ رصيدك غير كافي!"); return
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(types.InlineKeyboardButton("✅ نعم", callback_data=f"confirm_buy_{product_id}", style="success"),
               types.InlineKeyboardButton("❌ لا", callback_data="back_shop_menu", style="danger"))
    bot.edit_message_text(f"❓ شراء: {p[1]} بـ {p[2]} نقطة؟", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == "back_shop_menu")
def back_shop_menu(call):
    if not guard(call): return
    show_shop(call.message.chat.id, call.from_user.id, call.message.message_id)

@bot.callback_query_handler(func=lambda call: call.data.startswith("confirm_buy_"))
def confirm_buy(call):
    if not guard(call): return
    product_id = int(call.data.split("_")[2])
    user_id = call.from_user.id
    p = db_execute("SELECT * FROM products WHERE id=?", (product_id,), fetch='one')
    if not p:
        bot.answer_callback_query(call.id, "❌ غير موجود!"); return
    points = get_user_points(user_id)
    if points < p[2]:
        bot.answer_callback_query(call.id, "❌ رصيدك غير كافي!"); return
    if p[3] <= 0:
        bot.answer_callback_query(call.id, "❌ الكمية غير متوفرة!"); return

    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    def _tx(c):
        cur = c.cursor()
        cur.execute("UPDATE users SET points = points - ? WHERE user_id=? AND points >= ?", (p[2], user_id, p[2]))
        if cur.rowcount == 0:
            return None
        cur.execute("UPDATE products SET quantity = quantity - 1 WHERE id=? AND quantity > 0", (product_id,))
        if cur.rowcount == 0:
            c.rollback()
            return None
        cur.execute("INSERT INTO orders (user_id, product_id, product_name, price, created_at) VALUES (?, ?, ?, ?, ?)",
                    (user_id, product_id, p[1], p[2], now))
        return cur.lastrowid

    order_id = db_transaction(_tx)
    if not order_id:
        bot.answer_callback_query(call.id, "❌ فشل الشراء (الكمية أو الرصيد).", show_alert=True); return

    support_link = get_setting("support_link", DEFAULT_SUPPORT_LINK)
    admin_markup = types.InlineKeyboardMarkup(row_width=2)
    admin_markup.add(types.InlineKeyboardButton("✅ تم التنفيذ", callback_data=f"admin_complete_{order_id}", style="success"),
                     types.InlineKeyboardButton("❌ لم يتم", callback_data=f"admin_reject_{order_id}", style="danger"))
    for owner in [OWNER_ID, OWNER_ID_2]:
        if not owner: continue
        try: bot.send_message(owner, f"🛒 طلب #{order_id}\n👤 {user_id}\n📦 {p[1]}\n💰 {p[2]}\n🕐 {now}", reply_markup=admin_markup)
        except: pass

    user_markup = types.InlineKeyboardMarkup(row_width=1)
    user_markup.add(types.InlineKeyboardButton("📞 تواصل مع المالك", url=support_link, style="primary"),
                    types.InlineKeyboardButton("⬅️ رجوع", callback_data="back_main", style="danger"))
    bot.edit_message_text(f"✅ تم طلبك #{order_id}\n📦 {p[1]}\n💰 {p[2]}\n\n⚠️ تواصل مع المالك.",
                          call.message.chat.id, call.message.message_id, reply_markup=user_markup)
    bot.answer_callback_query(call.id, "✅ تم الشراء!")

# ================== لوحة التحكم ==================
@bot.message_handler(func=lambda m: m.text == "⚙️ لوحة التحكم" and is_admin(m.from_user.id))
def admin_panel(message):
    bot.send_message(message.chat.id, "⚙️ لوحة التحكم:", reply_markup=admin_panel_markup())

@bot.callback_query_handler(func=lambda call: call.data == "admin_back")
def admin_back(call):
    if not guard(call, require_admin=True): return
    try: bot.edit_message_text("⚙️ لوحة التحكم:", call.message.chat.id, call.message.message_id, reply_markup=admin_panel_markup())
    except: bot.send_message(call.message.chat.id, "⚙️ لوحة التحكم:", reply_markup=admin_panel_markup())

# --- إذاعة ---
@bot.callback_query_handler(func=lambda call: call.data == "admin_broadcast")
def admin_broadcast(call):
    if not guard(call, require_admin=True): return
    msg = bot.send_message(call.message.chat.id, "أرسل الرسالة (نص/صورة/فيديو):")
    bot.register_next_step_handler(msg, lambda m: threading.Thread(target=do_broadcast, args=(m,)).start())

def do_broadcast(message):
    if not is_admin(message.from_user.id): return
    users = db_execute("SELECT user_id FROM users WHERE is_banned=0", fetch='all')
    sent, failed = 0, 0
    status_msg = bot.send_message(message.chat.id, "⏳ جاري الإرسال...")
    for u in users:
        try:
            bot.copy_message(u[0], message.chat.id, message.message_id)
            sent += 1
        except: failed += 1
        time.sleep(0.05)
    try: bot.edit_message_text(f"✅ أُرسلت: {sent}\n❌ فشلت: {failed}", message.chat.id, status_msg.message_id)
    except: pass

# --- إعدادات الإحالة ---
@bot.callback_query_handler(func=lambda call: call.data == "admin_ref_settings")
def admin_ref_settings(call):
    if not guard(call, require_admin=True): return
    current = get_setting("referral_points", "1")
    msg = bot.send_message(call.message.chat.id, f"⚙️ النقاط للإحالة الحالية: {current}\nأرسل الجديد:")
    bot.register_next_step_handler(msg, save_ref_points)

def save_ref_points(message):
    try:
        set_setting("referral_points", str(int(message.text)))
        bot.send_message(message.chat.id, "✅ تم.")
    except: bot.send_message(message.chat.id, "❌ أرسل رقم.")

# --- إعدادات التحويل ---
@bot.callback_query_handler(func=lambda call: call.data == "admin_transfer_settings")
def admin_transfer_settings(call):
    if not guard(call, require_owner=True): return
    fee = get_setting("transfer_fee", "5")
    min_amount = get_setting("transfer_min", "5")
    max_amount = get_setting("transfer_max", "10")
    msg = bot.send_message(call.message.chat.id, f"💸 الحالي:\nرسوم {fee} | أدنى {min_amount} | أقصى {max_amount}\n\nأرسل الرسوم الجديدة:")
    bot.register_next_step_handler(msg, save_transfer_fee)

def save_transfer_fee(message):
    if not is_owner(message.from_user.id): return
    try:
        set_setting("transfer_fee", str(int(message.text)))
        msg = bot.send_message(message.chat.id, "✅\nأرسل الحد الأدنى:")
        bot.register_next_step_handler(msg, save_transfer_min)
    except: bot.send_message(message.chat.id, "❌ أرسل رقم.")

def save_transfer_min(message):
    if not is_owner(message.from_user.id): return
    try:
        set_setting("transfer_min", str(int(message.text)))
        msg = bot.send_message(message.chat.id, "✅\nأرسل الحد الأقصى:")
        bot.register_next_step_handler(msg, save_transfer_max)
    except: bot.send_message(message.chat.id, "❌ أرسل رقم.")

def save_transfer_max(message):
    if not is_owner(message.from_user.id): return
    try:
        set_setting("transfer_max", str(int(message.text)))
        bot.send_message(message.chat.id, "✅ تم حفظ الإعدادات.")
    except: bot.send_message(message.chat.id, "❌ أرسل رقم.")

# --- إدارة النقاط ---
@bot.callback_query_handler(func=lambda call: call.data == "admin_points_menu")
def admin_points_menu(call):
    if not guard(call, require_admin=True): return
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("➕ إضافة نقاط", callback_data="points_add_user", style="success"),
        types.InlineKeyboardButton("➖ خصم نقاط", callback_data="points_remove_user", style="danger"),
        types.InlineKeyboardButton("🔄 تصفير الجميع", callback_data="points_reset_all", style="danger"),
        types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_back", style="primary")
    )
    bot.edit_message_text("💰 إدارة النقاط:", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == "points_add_user")
def points_add_user(call):
    if not guard(call, require_admin=True): return
    msg = bot.send_message(call.message.chat.id, "أرسل: الآيدي النقاط\nمثال: 123 50")
    bot.register_next_step_handler(msg, points_add_save)

def points_add_save(message):
    try:
        parts = message.text.split()
        uid, val = int(parts[0]), int(parts[1])
        ensure_user_exists(uid)
        update_points(uid, val)
        bot.send_message(message.chat.id, "✅ تمت الإضافة.")
    except: bot.send_message(message.chat.id, "❌ صيغة خاطئة.")

@bot.callback_query_handler(func=lambda call: call.data == "points_remove_user")
def points_remove_user(call):
    if not guard(call, require_admin=True): return
    msg = bot.send_message(call.message.chat.id, "أرسل: الآيدي النقاط\nمثال: 123 50")
    bot.register_next_step_handler(msg, points_remove_save)

def points_remove_save(message):
    try:
        parts = message.text.split()
        uid, val = int(parts[0]), int(parts[1])
        update_points(uid, -val)
        bot.send_message(message.chat.id, "✅ تم الخصم.")
    except: bot.send_message(message.chat.id, "❌ صيغة خاطئة.")

@bot.callback_query_handler(func=lambda call: call.data == "points_reset_all")
def points_reset_all(call):
    if not guard(call, require_owner=True): return
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("✅ نعم، صفّر", callback_data="confirm_reset_all", style="danger"),
               types.InlineKeyboardButton("❌ إلغاء", callback_data="admin_back", style="primary"))
    bot.edit_message_text("⚠️ هل أنت متأكد من تصفير نقاط جميع المستخدمين؟", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == "confirm_reset_all")
def confirm_reset_all(call):
    if not guard(call, require_owner=True): return
    db_execute("UPDATE users SET points=0")
    bot.answer_callback_query(call.id, "✅ تم التصفير!")

# --- تعديل الأزرار ---
@bot.callback_query_handler(func=lambda call: call.data == "admin_buttons")
def admin_buttons(call):
    if not guard(call, require_admin=True): return
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("✏️ حسابي", callback_data="edit_btn_account", style="primary"),
        types.InlineKeyboardButton("✏️ رابط الإحالة", callback_data="edit_btn_ref", style="primary"),
        types.InlineKeyboardButton("✏️ الدعم", callback_data="edit_btn_support", style="primary"),
        types.InlineKeyboardButton("✏️ المتجر", callback_data="edit_btn_shop", style="primary"),
        types.InlineKeyboardButton("✏️ نقاطي", callback_data="edit_btn_points", style="primary"),
        types.InlineKeyboardButton("✏️ الهدية", callback_data="edit_btn_gift", style="primary"),
        types.InlineKeyboardButton("✏️ التحويل", callback_data="edit_btn_transfer", style="primary"),
        types.InlineKeyboardButton("✏️ عدد الدعوات", callback_data="edit_btn_invites", style="primary"),
        types.InlineKeyboardButton("✏️ الرئيسية", callback_data="edit_btn_home", style="primary"),
        types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_back", style="danger")
    )
    bot.edit_message_text("✏️ اختر الزر:", call.message.chat.id, call.message.message_id, reply_markup=markup)

def edit_button_flow(call, btn_key, default_btn):
    if not guard(call, require_admin=True): return
    msg = bot.send_message(call.message.chat.id, f"أرسل الاسم الجديد:\nالحالي: {get_setting(btn_key, default_btn)}")
    bot.register_next_step_handler(msg, save_btn_name, btn_key)

def save_btn_name(message, btn_key):
    set_setting(btn_key, message.text)
    bot.send_message(message.chat.id, "✅ تم التحديث.")

@bot.callback_query_handler(func=lambda call: call.data == "edit_btn_account")
def edit_btn_account(call): edit_button_flow(call, "btn_account", "👤 حسابي")
@bot.callback_query_handler(func=lambda call: call.data == "edit_btn_ref")
def edit_btn_ref(call): edit_button_flow(call, "btn_ref", "🔗 رابط الإحالة")
@bot.callback_query_handler(func=lambda call: call.data == "edit_btn_support")
def edit_btn_support(call): edit_button_flow(call, "btn_support", "📞 تواصل مع الدعم")
@bot.callback_query_handler(func=lambda call: call.data == "edit_btn_shop")
def edit_btn_shop(call): edit_button_flow(call, "btn_shop", "🛍️ المتجر")
@bot.callback_query_handler(func=lambda call: call.data == "edit_btn_points")
def edit_btn_points(call): edit_button_flow(call, "btn_points", "⭐ نقاطي")
@bot.callback_query_handler(func=lambda call: call.data == "edit_btn_gift")
def edit_btn_gift(call): edit_button_flow(call, "btn_gift", "🎁 الهدية الأسبوعية")
@bot.callback_query_handler(func=lambda call: call.data == "edit_btn_transfer")
def edit_btn_transfer(call): edit_button_flow(call, "btn_transfer", "💸 تحويل نقاط")
@bot.callback_query_handler(func=lambda call: call.data == "edit_btn_invites")
def edit_btn_invites(call): edit_button_flow(call, "btn_invites", "🏆 عدد دعواتي")
@bot.callback_query_handler(func=lambda call: call.data == "edit_btn_home")
def edit_btn_home(call): edit_button_flow(call, "btn_home", "🏠 الرئيسية")

# --- إدارة السلع ---
@bot.callback_query_handler(func=lambda call: call.data == "admin_products")
def admin_products(call):
    if not guard(call, require_admin=True): return
    prods = db_execute("SELECT * FROM products", fetch='all')
    text = "📦 إدارة السلع:\n\n"
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(types.InlineKeyboardButton("➕ إضافة سلعة", callback_data="add_product", style="success"))
    for p in prods:
        text += f"🔹 {p[1]} | {p[2]} | {p[3]}\n"
        markup.add(types.InlineKeyboardButton(f"🗑️ حذف {p[1]}", callback_data=f"del_prod_{p[0]}", style="danger"))
    markup.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_back", style="primary"))
    bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == "add_product")
def add_product(call):
    if not guard(call, require_admin=True): return
    msg = bot.send_message(call.message.chat.id, "أرسل اسم السلعة:")
    bot.register_next_step_handler(msg, add_product_price)

def add_product_price(message):
    name = message.text
    msg = bot.send_message(message.chat.id, "أرسل السعر:")
    bot.register_next_step_handler(msg, add_product_qty, name)

def add_product_qty(message, name):
    try: price = int(message.text)
    except:
        bot.send_message(message.chat.id, "❌ أرسل رقم."); return
    msg = bot.send_message(message.chat.id, "أرسل الكمية:")
    bot.register_next_step_handler(msg, save_product, name, price)

def save_product(message, name, price):
    try: qty = int(message.text)
    except:
        bot.send_message(message.chat.id, "❌ أرسل رقم."); return
    db_execute("INSERT INTO products (name, price, quantity) VALUES (?, ?, ?)", (name, price, qty))
    bot.send_message(message.chat.id, f"✅ أضيفت: {name}")

@bot.callback_query_handler(func=lambda call: call.data.startswith("del_prod_"))
def del_product(call):
    if not guard(call, require_admin=True): return
    pid = int(call.data.split("_")[2])
    db_execute("DELETE FROM products WHERE id=?", (pid,))
    bot.answer_callback_query(call.id, "✅ تم الحذف!")
    admin_products(call)

# --- إدارة القنوات ---
@bot.callback_query_handler(func=lambda call: call.data == "admin_channels")
def admin_channels(call):
    if not guard(call, require_admin=True): return
    channels = db_execute("SELECT * FROM force_channels", fetch='all')
    text = "📢 القنوات:\n\n"
    markup = types.InlineKeyboardMarkup(row_width=1)
    if not channels: text += "⚠️ لا توجد قنوات."
    for ch in channels:
        text += f"🔹 @{ch[1]}\n"
        markup.add(types.InlineKeyboardButton(f"🗑️ حذف @{ch[1]}", callback_data=f"del_ch_{ch[0]}", style="danger"))
    markup.add(types.InlineKeyboardButton("➕ إضافة قناة", callback_data="add_channel", style="success"))
    markup.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_back", style="primary"))
    bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == "add_channel")
def add_channel(call):
    if not guard(call, require_admin=True): return
    msg = bot.send_message(call.message.chat.id, "أرسل معرف القناة (@MyChannel):")
    bot.register_next_step_handler(msg, add_channel_link)

def add_channel_link(message):
    text = message.text.strip()
    if "t.me/" in text: username = text.split("t.me/")[-1].replace("/", "")
    else: username = text.replace("@", "")
    msg = bot.send_message(message.chat.id, "أرسل رابط القناة:")
    bot.register_next_step_handler(msg, save_channel, username)

def save_channel(message, username):
    db_execute("INSERT INTO force_channels (channel_username, channel_link) VALUES (?, ?)", (username, message.text))
    bot.send_message(message.chat.id, f"✅ أضيفت @{username}!")

@bot.callback_query_handler(func=lambda call: call.data.startswith("del_ch_"))
def del_channel(call):
    if not guard(call, require_admin=True): return
    ch_id = int(call.data.split("_")[2])
    db_execute("DELETE FROM force_channels WHERE id=?", (ch_id,))
    bot.answer_callback_query(call.id, "✅ تم الحذف!")
    admin_channels(call)

# --- إدارة الآدمنز ---
@bot.callback_query_handler(func=lambda call: call.data == "admin_admins")
def admin_admins(call):
    if not guard(call, require_owner=True): return
    admins = db_execute("SELECT user_id FROM admins", fetch='all')
    text = "👑 الإداريون:\n\n"
    markup = types.InlineKeyboardMarkup(row_width=1)
    for a in admins:
        text += f"🔹 {a[0]}\n"
        markup.add(types.InlineKeyboardButton(f"🗑️ تنحية {a[0]}", callback_data=f"del_admin_{a[0]}", style="danger"))
    markup.add(types.InlineKeyboardButton("➕ رفع آدمن", callback_data="add_admin", style="success"))
    markup.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_back", style="primary"))
    bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == "add_admin")
def add_admin(call):
    if not guard(call, require_owner=True): return
    msg = bot.send_message(call.message.chat.id, "أرسل آيدي المستخدم:")
    bot.register_next_step_handler(msg, save_admin)

def save_admin(message):
    try: uid = int(message.text)
    except:
        bot.send_message(message.chat.id, "❌ أرسل آيدي صحيح."); return
    if uid == OWNER_ID or (OWNER_ID_2 and uid == OWNER_ID_2):
        bot.send_message(message.chat.id, "❌ هذا المالك أصلاً."); return
    db_execute("INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (uid,))
    bot.send_message(message.chat.id, f"✅ تم رفع {uid}.")

@bot.callback_query_handler(func=lambda call: call.data.startswith("del_admin_"))
def del_admin(call):
    if not guard(call, require_owner=True): return
    uid = int(call.data.split("_")[2])
    db_execute("DELETE FROM admins WHERE user_id=?", (uid,))
    bot.answer_callback_query(call.id, "✅ تم!")
    admin_admins(call)

# --- الحظر ---
@bot.callback_query_handler(func=lambda call: call.data == "admin_ban")
def admin_ban_menu(call):
    if not guard(call, require_owner=True): return
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("🚫 حظر", callback_data="ban_user", style="danger"),
        types.InlineKeyboardButton("✅ رفع الحظر", callback_data="unban_user", style="success"),
        types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_back", style="primary")
    )
    bot.edit_message_text("🚫 الحظر:", call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data == "ban_user")
def ban_user_prompt(call):
    if not guard(call, require_owner=True): return
    msg = bot.send_message(call.message.chat.id, "أرسل آيدي المستخدم:")
    bot.register_next_step_handler(msg, ban_user_save)

def ban_user_save(message):
    try: uid = int(message.text)
    except:
        bot.send_message(message.chat.id, "❌ آيدي خاطئ."); return
    db_execute("UPDATE users SET is_banned=1 WHERE user_id=?", (uid,))
    bot.send_message(message.chat.id, f"🚫 حظر {uid}.")

@bot.callback_query_handler(func=lambda call: call.data == "unban_user")
def unban_user_prompt(call):
    if not guard(call, require_owner=True): return
    msg = bot.send_message(call.message.chat.id, "أرسل آيدي المستخدم:")
    bot.register_next_step_handler(msg, unban_user_save)

def unban_user_save(message):
    try: uid = int(message.text)
    except:
        bot.send_message(message.chat.id, "❌ آيدي خاطئ."); return
    db_execute("UPDATE users SET is_banned=0 WHERE user_id=?", (uid,))
    bot.send_message(message.chat.id, f"✅ رُفع الحظر عن {uid}.")

# --- الطلبات ---
@bot.callback_query_handler(func=lambda call: call.data == "admin_orders")
def admin_orders(call):
    if not guard(call, require_admin=True): return
    orders = db_execute("SELECT * FROM orders WHERE status='pending'", fetch='all')
    markup = types.InlineKeyboardMarkup(row_width=2)
    text = "📋 الطلبات المعلقة:\n\n"
    if not orders: text += "لا يوجد."
    for o in orders:
        text += f"🔢 #{o[0]} | 👤 {o[1]} | 📦 {o[3]} | 💰 {o[4]}\n"
        markup.add(types.InlineKeyboardButton(f"✅ #{o[0]}", callback_data=f"admin_complete_{o[0]}", style="success"),
                   types.InlineKeyboardButton(f"❌ #{o[0]}", callback_data=f"admin_reject_{o[0]}", style="danger"))
    markup.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_back", style="primary"))
    try: bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=markup)
    except: pass

@bot.callback_query_handler(func=lambda call: call.data == "admin_done_orders")
def admin_done_orders(call):
    if not guard(call, require_admin=True): return
    orders = db_execute("SELECT * FROM orders WHERE status='completed'", fetch='all')
    text = "✅ المنفذة:\n\n"
    for o in orders:
        text += f"🔢 #{o[0]} | {o[3]} | {o[4]} | {o[6]}\n"
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_back", style="primary"))
    try: bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=markup)
    except: pass

@bot.callback_query_handler(func=lambda call: call.data.startswith("admin_complete_"))
def complete_order(call):
    if not guard(call, require_admin=True): return
    order_id = int(call.data.split("_")[2])
    o = db_execute("SELECT * FROM orders WHERE id=?", (order_id,), fetch='one')
    if not o:
        bot.answer_callback_query(call.id, "❌ غير موجود!"); return
    if o[5] != 'pending':
        bot.answer_callback_query(call.id, "⚠️ الطلب ليس معلقاً!", show_alert=True); return
    db_execute("UPDATE orders SET status='completed' WHERE id=? AND status='pending'", (order_id,))
    support_link = get_setting("support_link", DEFAULT_SUPPORT_LINK)
    try:
        bot.send_message(o[1], f"✅ تم طلبك #{order_id}!\n📦 {o[3]}",
                         reply_markup=types.InlineKeyboardMarkup().add(
                             types.InlineKeyboardButton("📞 تواصل", url=support_link, style="primary")))
    except: pass
    bot.answer_callback_query(call.id, "✅!")
    admin_orders(call)

@bot.callback_query_handler(func=lambda call: call.data.startswith("admin_reject_"))
def reject_order(call):
    if not guard(call, require_admin=True): return
    order_id = int(call.data.split("_")[2])
    o = db_execute("SELECT * FROM orders WHERE id=?", (order_id,), fetch='one')
    if not o:
        bot.answer_callback_query(call.id, "❌ غير موجود!"); return
    if o[5] != 'pending':
        bot.answer_callback_query(call.id, "⚠️ الطلب ليس معلقاً!", show_alert=True); return

    def _tx(c):
        cur = c.cursor()
        cur.execute("UPDATE orders SET status='rejected' WHERE id=? AND status='pending'", (order_id,))
        if cur.rowcount == 0:
            return False
        cur.execute("UPDATE users SET points = points + ? WHERE user_id=?", (o[4], o[1]))
        cur.execute("UPDATE products SET quantity = quantity + 1 WHERE id=?", (o[2],))
        return True

    if db_transaction(_tx):
        try: bot.send_message(o[1], f"❌ لم يتم #{order_id}.\nأرجعنا {o[4]} نقطة.")
        except: pass
    bot.answer_callback_query(call.id, "❌!")
    admin_orders(call)

# --- الإعدادات ---
@bot.callback_query_handler(func=lambda call: call.data == "admin_welcome")
def admin_welcome(call):
    if not guard(call, require_admin=True): return
    msg = bot.send_message(call.message.chat.id, "أرسل النص الجديد للترحيب:")
    bot.register_next_step_handler(msg, save_welcome)

def save_welcome(message):
    set_setting("welcome_text", message.text)
    bot.send_message(message.chat.id, "✅!")

@bot.callback_query_handler(func=lambda call: call.data == "admin_support")
def edit_support(call):
    if not guard(call, require_admin=True): return
    msg = bot.send_message(call.message.chat.id, "أرسل رابط الدعم:")
    bot.register_next_step_handler(msg, save_support)

def save_support(message):
    set_setting("support_link", message.text)
    bot.send_message(message.chat.id, "✅!")

@bot.callback_query_handler(func=lambda call: call.data == "admin_stats")
def admin_stats(call):
    if not guard(call, require_admin=True): return
    users = db_execute("SELECT COUNT(*) FROM users", fetch='one')[0]
    orders = db_execute("SELECT COUNT(*) FROM orders", fetch='one')[0]
    pending = db_execute("SELECT COUNT(*) FROM orders WHERE status='pending'", fetch='one')[0]
    delivered = db_execute("SELECT COUNT(*) FROM orders WHERE status='completed'", fetch='one')[0]
    text = f"📊 الإحصائيات:\n\n👥 المستخدمون: {users}\n🛒 الطلبات: {orders}\n⏳ معلقة: {pending}\n✅ منفذة: {delivered}"
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="admin_back", style="primary"))
    bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.message_handler(func=lambda m: m.text == get_setting("btn_home", "🏠 الرئيسية"))
def back_main_menu(message):
    if not user_guard(message): return
    welcome_text = get_setting("welcome_text", "مرحبا!")
    bot.send_message(message.from_user.id, welcome_text, reply_markup=main_menu(message.from_user.id))

# ================== تشغيل ==================
if __name__ == "__main__":
    print("✅ البوت يعمل...")
    print(f"PID: {os.getpid()}")
    print(f"SQLite: {sqlite3.sqlite_version}")
    setup_commands()
    while True:
        try:
            bot.infinity_polling(skip_pending=True, timeout=30, long_polling_timeout=25)
        except Exception as e:
            print(f"[POLLING ERROR] {e}")
            time.sleep(5)
