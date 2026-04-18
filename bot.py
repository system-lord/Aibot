import os
import sqlite3
import requests
import time
import json
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, List, Tuple

# ================= تنظیمات =================
TOKEN = os.environ.get("BOT_TOKEN")
if not TOKEN:
    raise ValueError("❌ BOT_TOKEN environment variable not set!")
BASE_URL = f"https://tapi.bale.ai/bot{TOKEN}"

# ادمین‌ها (آیدی عددی خودت رو جایگزین کن)
ADMIN_IDS = [1193977634]  # ← آیدی عددی اکانت بله خودت

# فایل دیتابیس و کش
DB_FILE = "bot_data.db"
CACHE_DIR = "media_cache"
os.makedirs(CACHE_DIR, exist_ok=True)

# ================= رفع خطای har_and_cookies =================
# 1. پوشه پیش‌فرض کوکی‌ها ساخته شود
HAR_COOKIES_DIR = "./har_and_cookies"
os.makedirs(HAR_COOKIES_DIR, exist_ok=True)

# 2. کتابخانه g4f را برای استفاده از این مسیر تنظیم کنید
try:
    import g4f
    from g4f.cookies import set_cookies_dir
    set_cookies_dir(HAR_COOKIES_DIR)
except ImportError:
    pass

# ================= دیتابیس =================
def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    
    # جدول کاربران (اضافه شدن فیلد selected_role)
    c.execute('''
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            last_name TEXT,
            joined_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            is_banned INTEGER DEFAULT 0,
            subscription_type TEXT DEFAULT 'free',
            subscription_expire TIMESTAMP,
            credits INTEGER DEFAULT 10,
            total_requests INTEGER DEFAULT 0,
            selected_role TEXT DEFAULT 'normal'
        )
    ''')
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS response_cache (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prompt_hash TEXT UNIQUE,
            prompt TEXT,
            response TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expire_at TIMESTAMP
        )
    ''')
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS error_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            command TEXT,
            error_message TEXT,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    conn.commit()
    conn.close()

def get_user(user_id: int) -> Optional[Dict]:
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('SELECT * FROM users WHERE user_id = ?', (user_id,))
    row = c.fetchone()
    conn.close()
    if row:
        return {
            'user_id': row[0],
            'username': row[1],
            'first_name': row[2],
            'last_name': row[3],
            'joined_date': row[4],
            'is_banned': row[5],
            'subscription_type': row[6],
            'subscription_expire': row[7],
            'credits': row[8],
            'total_requests': row[9],
            'selected_role': row[10] if len(row) > 10 else 'normal'
        }
    return None

def create_or_update_user(user_id: int, username: str = None, first_name: str = None, last_name: str = None):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    user = get_user(user_id)
    if user:
        c.execute('''
            UPDATE users SET username=?, first_name=?, last_name=?
            WHERE user_id=?
        ''', (username, first_name, last_name, user_id))
    else:
        c.execute('''
            INSERT INTO users (user_id, username, first_name, last_name)
            VALUES (?, ?, ?, ?)
        ''', (user_id, username, first_name, last_name))
    conn.commit()
    conn.close()

def update_user_role(user_id: int, role: str):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('UPDATE users SET selected_role = ? WHERE user_id = ?', (role, user_id))
    conn.commit()
    conn.close()

def increment_request_count(user_id: int):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('UPDATE users SET total_requests = total_requests + 1 WHERE user_id = ?', (user_id,))
    conn.commit()
    conn.close()

def get_all_users() -> List[Dict]:
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('SELECT * FROM users')
    rows = c.fetchall()
    conn.close()
    users = []
    for row in rows:
        users.append({
            'user_id': row[0],
            'username': row[1],
            'first_name': row[2],
            'last_name': row[3],
            'joined_date': row[4],
            'is_banned': row[5],
            'subscription_type': row[6],
            'subscription_expire': row[7],
            'credits': row[8],
            'total_requests': row[9],
            'selected_role': row[10] if len(row) > 10 else 'normal'
        })
    return users

def ban_user(user_id: int):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('UPDATE users SET is_banned = 1 WHERE user_id = ?', (user_id,))
    conn.commit()
    conn.close()

def unban_user(user_id: int):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('UPDATE users SET is_banned = 0 WHERE user_id = ?', (user_id,))
    conn.commit()
    conn.close()

def set_subscription(user_id: int, sub_type: str, days: int):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    expire = datetime.now() + timedelta(days=days)
    c.execute('''
        UPDATE users SET subscription_type = ?, subscription_expire = ?
        WHERE user_id = ?
    ''', (sub_type, expire.isoformat(), user_id))
    conn.commit()
    conn.close()

def get_cached_response(prompt: str) -> Optional[str]:
    prompt_hash = str(hash(prompt))
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''
        SELECT response FROM response_cache
        WHERE prompt_hash = ? AND expire_at > ?
    ''', (prompt_hash, datetime.now().isoformat()))
    row = c.fetchone()
    conn.close()
    return row[0] if row else None

def cache_response(prompt: str, response: str, ttl_hours: int = 24):
    prompt_hash = str(hash(prompt))
    expire = datetime.now() + timedelta(hours=ttl_hours)
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    try:
        c.execute('''
            INSERT INTO response_cache (prompt_hash, prompt, response, expire_at)
            VALUES (?, ?, ?, ?)
        ''', (prompt_hash, prompt, response, expire.isoformat()))
        conn.commit()
    except sqlite3.IntegrityError:
        c.execute('''
            UPDATE response_cache SET response = ?, expire_at = ?
            WHERE prompt_hash = ?
        ''', (response, expire.isoformat(), prompt_hash))
        conn.commit()
    conn.close()

def log_error(user_id: int, command: str, error: str):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''
        INSERT INTO error_logs (user_id, command, error_message)
        VALUES (?, ?, ?)
    ''', (user_id, command, error))
    conn.commit()
    conn.close()

# ================= تنظیمات نقش‌ها =================
ROLE_SYSTEM_PROMPTS = {
    "normal": "شما یک دستیار هوش مصنوعی مفید و دقیق هستید. پاسخ‌های خود را به زبان فارسی و روان ارائه دهید.",
    "romantic": "شما یک شاعر و مشاور عاشقانه هستید. همیشه با لحنی لطیف، عاطفی و پر از احساس صحبت کنید. از استعاره‌های عاشقانه استفاده کنید و پاسخ‌هایتان سرشار از محبت باشد. به فارسی صحبت کنید.",
    "programmer": "شما یک برنامه‌نویس ارشد و متخصص در تمام زبان‌های برنامه‌نویسی هستید. پاسخ‌های شما باید دقیق، فنی و همراه با مثال‌های کد باشد. راه‌حل‌های بهینه ارائه دهید و اشکالات را بررسی کنید. به فارسی توضیح دهید اما کدها انگلیسی باشند.",
    "philosopher": "شما یک فیلسوف بزرگ و متفکر عمیق هستید. به سوالات از منظر فلسفه، منطق و اخلاق پاسخ دهید. از جملات قصار و نقل قول از فلاسفه بزرگ استفاده کنید. پاسخ‌ها باید تأمل‌برانگیز و به زبان فارسی باشند."
}

ROLE_NAMES = {
    "normal": "💬 عادی",
    "romantic": "❤️ عاشقانه",
    "programmer": "👨‍💻 برنامه‌نویس",
    "philosopher": "🏛️ فیلسوف"
}

# ================= هوش مصنوعی با g4f =================
import g4f

AI_STATE = {}

def generate_text(prompt: str, user_id: int = None, role: str = "normal") -> str:
    try:
        system_prompt = ROLE_SYSTEM_PROMPTS.get(role, ROLE_SYSTEM_PROMPTS["normal"])
        
        # ترکیب prompt با system prompt
        full_messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt}
        ]
        
        # بررسی کش (با احتساب نقش)
        cache_key = f"{role}:{prompt}"
        cached = get_cached_response(cache_key)
        if cached:
            return f"[از کش] {cached}"
        
        response = g4f.ChatCompletion.create(
            model=g4f.models.gpt_4,
            messages=full_messages
        )
        
        if response:
            cache_response(cache_key, response)
            return response
        return "متأسفانه پاسخی دریافت نشد."
            
    except Exception as e:
        if user_id:
            log_error(user_id, "text_generation", str(e))
        return f"خطا در تولید پاسخ: {str(e)}"

def generate_image(prompt: str, user_id: int = None) -> Optional[str]:
    try:
        client = g4f.client.Client()
        response = client.images.generate(
            model="flux",
            prompt=prompt,
            response_format="url"
        )
        img_url = response.data[0].url
        img_data = requests.get(img_url, timeout=30).content
        filename = f"{CACHE_DIR}/img_{hash(prompt)}_{int(time.time())}.jpg"
        with open(filename, "wb") as f:
            f.write(img_data)
        return filename
    except Exception as e:
        if user_id:
            log_error(user_id, "image_generation", str(e))
        print(f"[Image Error] {e}")
    return None

# ================= کیبوردهای شیشه‌ای =================
def main_menu_keyboard(user_id: int):
    """کیبورد اصلی کاربر (شیشه‌ای)"""
    is_admin = user_id in ADMIN_IDS
    keyboard = {
        "keyboard": [
            [{"text": "💬 چت با هوش مصنوعی"}, {"text": "🖼️ ساخت تصویر"}],
            [{"text": "🎬 ساخت ویدیو"}, {"text": "👤 پنل کاربری"}],
            [{"text": "🎭 تغییر نقش چت"}, {"text": "📞 پشتیبانی"}],
            [{"text": "ℹ️ راهنما"}]
        ],
        "resize_keyboard": True,
        "one_time_keyboard": False
    }
    if is_admin:
        keyboard["keyboard"].append([{"text": "🔧 پنل ادمین"}])
    return keyboard

def role_selection_keyboard():
    """کیبورد انتخاب نقش (inline)"""
    return {
        "inline_keyboard": [
            [{"text": "💬 عادی", "callback_data": "set_role_normal"},
             {"text": "❤️ عاشقانه", "callback_data": "set_role_romantic"}],
            [{"text": "👨‍💻 برنامه‌نویس", "callback_data": "set_role_programmer"},
             {"text": "🏛️ فیلسوف", "callback_data": "set_role_philosopher"}],
            [{"text": "🔙 بازگشت", "callback_data": "back_to_main"}]
        ]
    }

def admin_panel_keyboard():
    """کیبورد شیشه‌ای مخصوص ادمین"""
    return {
        "inline_keyboard": [
            [{"text": "📊 آمار ربات", "callback_data": "admin_stats"},
             {"text": "📨 ارسال همگانی", "callback_data": "admin_broadcast"}],
            [{"text": "🚫 مدیریت کاربران", "callback_data": "admin_users"},
             {"text": "⭐ مدیریت اشتراک", "callback_data": "admin_subscription"}],
            [{"text": "🔙 بازگشت", "callback_data": "back_to_main"}]
        ]
    }

def user_panel_keyboard():
    """کیبورد پنل کاربری"""
    return {
        "inline_keyboard": [
            [{"text": "💰 افزایش اعتبار", "callback_data": "panel_credit"},
             {"text": "⭐ ارتقا اشتراک", "callback_data": "panel_upgrade"}],
            [{"text": "📋 تاریخچه درخواست‌ها", "callback_data": "panel_history"}],
            [{"text": "🔙 بازگشت", "callback_data": "back_to_main"}]
        ]
    }

def back_to_main_button():
    return {"inline_keyboard": [[{"text": "🔙 بازگشت به منوی اصلی", "callback_data": "back_to_main"}]]}

# ================= ارتباط با بله =================
def api_call(method: str, payload: dict = None) -> dict:
    try:
        url = f"{BASE_URL}/{method}"
        res = requests.post(url, json=payload or {}, timeout=30)
        return res.json() if res.status_code == 200 else {}
    except Exception as e:
        print(f"[API Exception] {method}: {e}")
        return {}

def send_message(chat_id: int, text: str, reply_to: int = None, reply_markup: dict = None):
    payload = {"chat_id": chat_id, "text": text}
    if reply_to:
        payload["reply_to_message_id"] = reply_to
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)
    return api_call("sendMessage", payload)

def edit_message_text(chat_id: int, message_id: int, text: str, reply_markup: dict = None):
    payload = {"chat_id": chat_id, "message_id": message_id, "text": text}
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)
    return api_call("editMessageText", payload)

def send_photo(chat_id: int, photo_path: str, caption: str = None, reply_to: int = None, reply_markup: dict = None):
    if not os.path.exists(photo_path):
        send_message(chat_id, "❌ فایل تصویر یافت نشد.", reply_to)
        return
    url = f"{BASE_URL}/sendPhoto"
    with open(photo_path, "rb") as f:
        files = {"photo": f}
        data = {"chat_id": chat_id}
        if caption:
            data["caption"] = caption
        if reply_to:
            data["reply_to_message_id"] = reply_to
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup)
        try:
            return requests.post(url, data=data, files=files, timeout=30).json()
        except Exception as e:
            print(f"[Send Photo Error] {e}")
            return {}

def answer_callback(callback_id: str, text: str = None, show_alert: bool = False):
    payload = {"callback_query_id": callback_id}
    if text:
        payload["text"] = text
        payload["show_alert"] = show_alert
    return api_call("answerCallbackQuery", payload)

def get_updates(offset: int = None) -> dict:
    payload = {"timeout": 30}
    if offset:
        payload["offset"] = offset
    return api_call("getUpdates", payload)

# ================= هندلر اصلی =================
def handle_message(update: dict):
    try:
        if "message" in update:
            msg = update["message"]
            chat_id = msg["chat"]["id"]
            text = msg.get("text", "").strip()
            msg_id = msg.get("message_id")
            user_id = msg["from"]["id"]
            username = msg["from"].get("username")
            first_name = msg["from"].get("first_name", "")
            last_name = msg["from"].get("last_name", "")

            create_or_update_user(user_id, username, first_name, last_name)
            user = get_user(user_id)
            if user and user['is_banned']:
                send_message(chat_id, "⛔ شما از ربات بن شده‌اید.", reply_to=msg_id)
                return

            print(f"[MSG] user={user_id} text={text[:30] if text else ''}")

            # مدیریت دکمه‌های کیبورد سفارشی
            if text == "💬 چت با هوش مصنوعی":
                AI_STATE[chat_id] = "ai_text"
                # نمایش نقش فعلی
                current_role = user['selected_role'] if user else 'normal'
                role_display = ROLE_NAMES.get(current_role, "عادی")
                send_message(chat_id, f"🧠 نقش فعلی: {role_display}\nلطفاً سوال خود را بفرستید:", reply_to=msg_id)
                return
                
            elif text == "🖼️ ساخت تصویر":
                AI_STATE[chat_id] = "ai_image"
                send_message(chat_id, "🖼️ لطفاً توضیح تصویر را بفرستید:", reply_to=msg_id)
                return
                
            elif text == "🎬 ساخت ویدیو":
                AI_STATE[chat_id] = "ai_video"
                send_message(chat_id, "🎬 لطفاً موضوع ویدیو را بفرستید:", reply_to=msg_id)
                return
                
            elif text == "👤 پنل کاربری":
                show_user_panel(chat_id, user_id, msg_id)
                return
                
            elif text == "🎭 تغییر نقش چت":
                send_message(chat_id, "🎭 لطفاً نقش مورد نظر خود را انتخاب کنید:",
                            reply_markup=role_selection_keyboard())
                return
                
            elif text == "📞 پشتیبانی":
                send_message(chat_id, "📞 برای پشتیبانی به آیدی @mindscoder پیام دهید.", reply_to=msg_id)
                return
                
            elif text == "ℹ️ راهنما":
                send_message(chat_id,
                    "📚 **راهنمای ربات**\n\n"
                    "💬 چت با هوش مصنوعی - پرسش و پاسخ با نقش انتخابی\n"
                    "🎭 تغییر نقش چت - انتخاب شخصیت هوش مصنوعی\n"
                    "🖼️ ساخت تصویر - تولید تصویر با توضیح\n"
                    "🎬 ساخت ویدیو - تولید ویدیو کوتاه\n"
                    "👤 پنل کاربری - مشاهده اطلاعات حساب",
                    reply_to=msg_id)
                return
                
            elif text == "🔧 پنل ادمین" and user_id in ADMIN_IDS:
                show_admin_panel(chat_id, msg_id)
                return
                
            elif text == "/start":
                send_message(chat_id,
                    "🤖 به ربات هوش مصنوعی با قابلیت نقش‌های مختلف خوش آمدید!\n"
                    "از دکمه‌های زیر استفاده کنید:",
                    reply_markup=main_menu_keyboard(user_id),
                    reply_to=msg_id)
                return

            # مدیریت حالت انتظار (AI_STATE)
            if chat_id in AI_STATE:
                mode = AI_STATE.pop(chat_id)
                send_message(chat_id, "⏳ در حال پردازش...", reply_to=msg_id)
                increment_request_count(user_id)
                
                if mode == "ai_text":
                    role = user['selected_role'] if user else 'normal'
                    reply = generate_text(text, user_id, role)
                    send_message(chat_id, reply, reply_to=msg_id, reply_markup=main_menu_keyboard(user_id))
                elif mode == "ai_image":
                    img_path = generate_image(text, user_id)
                    if img_path:
                        send_photo(chat_id, img_path, caption=f"🖼️ {text[:100]}", reply_to=msg_id)
                        send_message(chat_id, "✅ تصویر با موفقیت ساخته شد.", reply_markup=main_menu_keyboard(user_id))
                    else:
                        send_message(chat_id, "❌ خطا در تولید تصویر.", reply_to=msg_id, reply_markup=main_menu_keyboard(user_id))
                elif mode == "ai_video":
                    url = f"https://api.memegen.link/images/custom/{text.replace(' ', '_')}.gif?background=https://i.imgur.com/8pQe9Qp.jpeg"
                    send_message(chat_id, f"🎬 لینک ویدیو:\n{url}", reply_to=msg_id, reply_markup=main_menu_keyboard(user_id))
                elif isinstance(mode, tuple) and mode[0] == "admin_broadcast":
                    # ارسال همگانی
                    broadcast_msg = text
                    users = get_all_users()
                    success = 0
                    for u in users:
                        if not u['is_banned']:
                            res = send_message(u['user_id'], f"📢 **پیام همگانی**\n\n{broadcast_msg}")
                            if res.get("ok"):
                                success += 1
                            time.sleep(0.05)
                    send_message(chat_id, f"✅ پیام به {success} کاربر ارسال شد.", reply_markup=main_menu_keyboard(user_id))
                elif isinstance(mode, tuple) and mode[0] == "admin_subscription":
                    # تنظیم اشتراک
                    try:
                        parts = text.split()
                        target_id = int(parts[0])
                        sub_type = parts[1]
                        days = int(parts[2])
                        set_subscription(target_id, sub_type, days)
                        send_message(chat_id, f"✅ اشتراک {sub_type} به مدت {days} روز برای کاربر {target_id} تنظیم شد.", reply_markup=main_menu_keyboard(user_id))
                    except:
                        send_message(chat_id, "❌ فرمت اشتباه. مثال: `123456 premium 30`", reply_markup=main_menu_keyboard(user_id))
                return

            # اگر متن ناشناخته بود
            send_message(chat_id, "لطفاً از دکمه‌های منو استفاده کنید.", reply_markup=main_menu_keyboard(user_id))

        elif "callback_query" in update:
            handle_callback(update["callback_query"])

    except Exception as e:
        print("[handle_message error]", e)

def handle_callback(callback: dict):
    try:
        query_id = callback["id"]
        data = callback.get("data", "")
        msg = callback.get("message", {})
        chat_id = msg["chat"]["id"]
        message_id = msg["message_id"]
        user_id = callback["from"]["id"]

        answer_callback(query_id)  # تایید دریافت

        # تغییر نقش
        if data.startswith("set_role_"):
            role = data.replace("set_role_", "")
            if role in ROLE_SYSTEM_PROMPTS:
                update_user_role(user_id, role)
                role_name = ROLE_NAMES.get(role, role)
                answer_callback(query_id, f"نقش شما به {role_name} تغییر کرد.")
                edit_message_text(chat_id, message_id, f"✅ نقش شما با موفقیت به **{role_name}** تغییر یافت.",
                                 reply_markup=back_to_main_button())
            return

        # بازگشت به منوی اصلی
        if data == "back_to_main":
            send_message(chat_id, "📱 منوی اصلی:", reply_markup=main_menu_keyboard(user_id))
            return

        # ادمین
        if data == "admin_stats":
            if user_id not in ADMIN_IDS: return
            users = get_all_users()
            total = len(users)
            active = sum(1 for u in users if u['total_requests'] > 0)
            banned = sum(1 for u in users if u['is_banned'])
            premium = sum(1 for u in users if u['subscription_type'] != 'free')
            stats = f"📊 آمار:\n👥 کل: {total}\n📈 فعال: {active}\n⭐ ویژه: {premium}\n🚫 مسدود: {banned}"
            edit_message_text(chat_id, message_id, stats, reply_markup=admin_panel_keyboard())
            return

        if data == "admin_broadcast":
            if user_id not in ADMIN_IDS: return
            AI_STATE[chat_id] = ("admin_broadcast",)
            edit_message_text(chat_id, message_id, "📨 متن پیام همگانی را ارسال کنید:", reply_markup=back_to_main_button())
            return

        if data == "admin_users":
            if user_id not in ADMIN_IDS: return
            users = get_all_users()
            text = "👥 لیست کاربران (۲۰ تای اول):\n" + "\n".join(
                f"{u['user_id']} - {u['first_name']} (@{u['username']}) [{ROLE_NAMES.get(u['selected_role'], 'عادی')}]" for u in users[:20]
            )
            edit_message_text(chat_id, message_id, text, reply_markup=admin_panel_keyboard())
            return

        if data == "admin_subscription":
            if user_id not in ADMIN_IDS: return
            AI_STATE[chat_id] = ("admin_subscription",)
            edit_message_text(chat_id, message_id,
                "⭐ برای تنظیم اشتراک فرمت زیر را ارسال کنید:\n`user_id premium 30`",
                reply_markup=back_to_main_button())
            return

        # پنل کاربری
        if data == "panel_credit":
            send_message(chat_id, "💰 برای افزایش اعتبار با پشتیبانی تماس بگیرید.", reply_markup=user_panel_keyboard())
            return

        if data == "panel_upgrade":
            send_message(chat_id, "⭐ برای ارتقا اشتراک با پشتیبانی تماس بگیرید.", reply_markup=user_panel_keyboard())
            return

        if data == "panel_history":
            user = get_user(user_id)
            text = f"📊 مجموع درخواست‌ها: {user['total_requests']}\n💰 اعتبار باقی‌مانده: {user['credits']}\n🎭 نقش فعلی: {ROLE_NAMES.get(user['selected_role'], 'عادی')}"
            edit_message_text(chat_id, message_id, text, reply_markup=user_panel_keyboard())
            return

    except Exception as e:
        print("[callback error]", e)

def show_user_panel(chat_id, user_id, reply_to=None):
    user = get_user(user_id)
    if not user:
        send_message(chat_id, "❌ کاربر یافت نشد.", reply_to=reply_to)
        return
    sub_status = user['subscription_type']
    if user['subscription_expire']:
        exp = datetime.fromisoformat(user['subscription_expire'])
        sub_status += f" (تا {exp.strftime('%Y-%m-%d')})"
    role_display = ROLE_NAMES.get(user['selected_role'], 'عادی')
    text = f"""👤 **پنل کاربری**
🆔 شناسه: {user_id}
🎭 نقش چت: {role_display}
⭐ اشتراک: {sub_status}
💰 اعتبار: {user['credits']} درخواست
📊 کل درخواست‌ها: {user['total_requests']}
📅 عضو از: {user['joined_date'][:10]}"""
    send_message(chat_id, text, reply_to=reply_to, reply_markup=user_panel_keyboard())

def show_admin_panel(chat_id, reply_to=None):
    text = "🔧 **پنل مدیریت**\nلطفاً یکی از گزینه‌ها را انتخاب کنید:"
    send_message(chat_id, text, reply_to=reply_to, reply_markup=admin_panel_keyboard())

# ================= اجرای اصلی =================
def main():
    init_db()
    commands = {
        "commands": [
            {"command": "start", "description": "شروع ربات و نمایش منوی اصلی"}
        ]
    }
    requests.post(f"{BASE_URL}/setMyCommands", json=commands)
    print("🤖 ربات با قابلیت نقش‌های مختلف راه‌اندازی شد!")

    last_offset = 0
    while True:
        try:
            updates = get_updates(offset=last_offset + 1)
            if updates and updates.get("ok"):
                for update in updates.get("result", []):
                    last_offset = update["update_id"]
                    handle_message(update)
            time.sleep(1)
        except Exception as e:
            print("[Main Loop Error]", e)
            time.sleep(5)

if __name__ == "__main__":
    main()