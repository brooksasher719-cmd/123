#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
نگهبان هوشمند پرتفوی مفید — سپر اول: محافظ سهامِ در صف خرید و عرضه‌های اولیه (نسخه ۲.۶ — پایش و لاگ‌گیری فروش هم‌قیمت صف خرید در پیش‌گشایش + محافظ ۵ دقیقه طلایی)
========================================================================================================================
ویژگی‌های کلیدی نسخه ۲.۲:
۱) استقلال ۱۰۰٪ از پروژه سرخطی و شکارچی:
   - قطع کامل خواندن/نوشتن token.txt و ml_order_history.csv از پوشه sarkhati (جلوگیری از تداخل حساب‌ها).
   - تطبیق اجباری مالک توکن JWT (بر اساس phone_number / national_id) با MOFID_USERNAME تنظیم‌شده.
۲) ملاک دقیق و واقعی «روزهای متوالی صف خرید بدون ریزش» (Unbroken Buy-Queue Streak):
   - بدون وابستگی به تاریخچه سرخطی؛ شمارش صرفاً بر پایه قفل کامل کندل‌های روزهای اخیر در سقف مجاز (low == high == close)
     همراه با رشد مثبت سقف (هرگونه ریزش یا باز شدن صف در طول روز قبل، زنجیره صف را قطع می‌کند).
   - تفکیک کامل «سهم دارای سابقه صف خرید بدون ریزش از روزهای قبل» (پایش از ۰۸:۴۵ + لایه ۵ پشتیبان ۲ ثانیه‌ای)
     از «سهم عادی پرتفوی» (اگر امروز صف خرید شد، فقط با لایه‌های ۲ تا ۴ و مهلت ۴ ثانیه‌ای بازگشت پایش می‌شود و هرگز
     به اشتباه برچسب صف روزهای قبل نمی‌خورد).
۳) پایش موازی و پرسرعت روی پرتفوی‌های بزرگ (۲۰+ نماد) با ThreadPoolExecutor و Sessionهای ایزوله:
   - حذف فراخوانی تکراری MarketSheet/all، موازی‌سازی استعلام تابلو و عمق بازار، و تنظیم دقیق گام ۰.۵ ثانیه‌ای.
۴) ماتریس ۵ لایه‌ای + محافظ توقف نماد توسط ناظر (`IS/AR/...`) + راستی‌آزمایی ۱۰۰٪ واقع‌گرایانه پر شدن در حالت صوری.
۵) ذخیره لاگ روزانه مستقیماً در زیرپوشه logs (جلوگیری از تکثیر فایل لاگ در ریشه پوشه هنگام اجرای لوکال).
"""

import base64
import concurrent.futures
import csv
import datetime
import hashlib
from html.parser import HTMLParser
import json
import math
import os
import re
import secrets
import signal
import sys
import threading
import time
import urllib.parse
import requests
from requests.adapters import HTTPAdapter

# ==============================================================================
# ۱. تنظیمات اصلی «سپر اول نگهبان پرتفوی» (حالت ۱۰۰٪ تست صوری / Simulation Mode)
# ==============================================================================
SIMULATION_MODE = True  # True = فقط ثبت صوری و راستی‌آزمایی پر شدن روی داده‌های زنده بدون ارسال هیچ سفارش واقعی فروش

# مشخصات حساب اختصاصی نگهبان پرتفوی (کاملاً مستقل از سرخطی و شکارچی)
MOFID_USERNAME = os.environ.get("MOFID_USERNAME", "").strip() or ""
MOFID_PASSWORD = os.environ.get("MOFID_PASSWORD", "").strip() or ""
MIN_TOKEN_VALIDITY_MINUTES = 45
AUTH_TOKEN = ""
DEFAULT_EMOFID_SSO_COOKIES = {}

# نمادهای مستثنی در پرتفوی (صندوق‌های درآمد ثابت پارک نقدینگی و پشتوانه اعتبار که هرگز نباید فروخته شوند)
IGNORED_PORTFOLIO_ISINS = {
    "IRT3AVNF0001",  # صندوق سرمایه‌گذاری با درآمد ثابت آوند
    "IRT1KARD0001",  # کاردان
    "IRT1LBKH0001",  # لبخند
}
IGNORED_SYMBOL_KEYWORDS = ("آوند", "اوند", "حامی", "کاردان")

# بازه‌های زمانی پایش (به وقت رسمی تهران IRST - UTC+03:30)
PREMARKET_START_TIME_STR = "08:45:00"        # شروع رصد پیش‌گشایش برای سهام دارای صف خرید روزهای قبل
PREMARKET_CANCEL_MONITOR_START_STR = "08:51:00"  # شروع پایش پشیمانی پرشتاب خریداران در پیش‌گشایش
PREMARKET_SETTLE_TIME_STR = "08:53:30"       # پنجره تأیید نبود صف خالص پیش از قفل شدن حذف/ویرایش سفارش (۰۸:۵۵)
PREMARKET_FAILSAFE_CONFIRM_SEC = 4.0         # ۴ ثانیه تأیید مداوم نبود صف خالص (تا ۰۸:۵۳:۳۴ قفل می‌شود)
PREMARKET_ORDER_LOCK_CUTOFF_STR = "08:54:30" # مرز ایمن توقف ثبت سفارش پیش‌گشایش (۳۰ ثانیه حاشیه امنیت پیش از ۰۸:۵۵:۰۰ برای جلوگیری از حبس سفارش)
PREMARKET_SELL_AT_QUEUE_LOG_RATIO_PCT = 5.0      # حداقل نسبت فروش هم‌قیمت صف خرید به کل صف خرید (۵٪) برای ثبت هشدار پایش در لاگ
PREMARKET_SELL_AT_QUEUE_LOG_GROWTH_15S_PCT = 2.0 # یا حداقل جهش ۱۵ ثانیه‌ای فروش هم‌قیمت صف معادل ۲٪ حجم صف خرید
PREMARKET_SELL_AT_QUEUE_LOG_COOLDOWN_SEC = 15.0  # حداقل فاصله زمانی چاپ هشدار پایش برای هر نماد (جلوگیری از شلوغی لاگ)
CONTINUOUS_START_TIME_STR = "09:00:00"       # شروع معاملات پیوسته بازار
CONTINUOUS_SAFE_GRACE_TIME_STR = "09:00:06"  # ۶ ثانیه تنفس حراج بازگشایی رأس ۰۹:۰۰ برای تثبیت تابلوی پیوسته
MARKET_CLOSE_TIME_STR = "12:30:00"           # پایان بازار
RUN_DIAGNOSTIC_OUTSIDE_HOURS = True          # اجرای اسکن تشخیصی کامل پرتفوی و سابقه کندل‌ها حتی خارج از ساعت بازار

# فرکانس نمونه‌برداری زنده و تنظیمات موازی‌سازی برای پرتفوی‌های پرنماد (۲۰+ نماد)
PORTFOLIO_POLL_INTERVAL_SEC = 0.50           # گام دقیق نیم‌ثانیه‌ای (۲ بار در ثانیه)
DEEP_TELEMETRY_INTERVAL_SEC = 2.00           # استعلام حقیقی/حقوقی هر ۲ ثانیه (فقط برای نمادهای در صف / نزدیک سقف)
NORMAL_STOCK_SHEET_REFRESH_SEC = 5.00        # بازبینی دوره‌ای تابلو برای سهام عادی دور از سقف
PARALLEL_POLL_MAX_WORKERS = 10               # تعداد ترد موازی برای استعلام هم‌زمان تابلوی نمادها

# پارامترهای پیش‌گشایش (08:45:00 تا 08:59:59) ویژه سهام دارای زنجیره صف خرید واقعی بدون ریزش از روز قبل:
PREMARKET_PANIC_DROP_PCT = 55.0              # اگر در پیش‌گشایش بیش از ۵۵٪ اوج صف خرید پیش‌گشایش حذف شود
PREMARKET_CANCEL_BURST_10S_PCT = 20.0        # و سرعت حذف سفارش در ۱۰ ثانیه اخیر >= ۲۰٪ اوج صف باشد -> خروج پیش‌گشایش

# پارامترهای ماتریس ۵ لایه‌ای در بازار پیوسته (09:00:00 تا 12:30:00) — بدون وابستگی به ارزش ریالی ثابت صف:
# لایه ۲: فرسایش واقعی صف با معاملات سنگین (Real Queue Erosion)
LAYER2_EROSION_DROP_FROM_PEAK_PCT = 75.0     # کاهش حداقل ۷۵٪ از اوج صف خرید معتبر روز (باقی‌مانده <= ۲۵٪ اوج)
LAYER2_CRITICAL_DROP_FROM_PEAK_PCT = 85.0    # آستانه بحرانی کاهش ۸۵٪ از اوج صف خرید (خروج حتی در صورت کند شدن نرخ سوزش)
LAYER2_MAX_ACTIVE_WIPEOUT_SEC = 90.0         # حداکثر زمان تخمینی تا اتمام صف برای فعال شدن لایه ۲ هنگام سوزش فعال
LAYER2_MIN_REAL_TRADED_RATIO = 0.50          # حداقل ۵۰٪ از کاهش صف از لحظه اوج باید با معاملات واقعی خورده شده باشد
LAYER2_USER_QTY_SAFETY_MULTIPLE = 15.0       # ضریب ایمنی نسبت به تعداد سهام خودِ کاربر در پرتفوی

# لایه ۳: حمله رگباری / شتاب تخلیه آبشاری (Flash Dump Velocity)
LAYER3_FLASH_MIN_DROP_FROM_PEAK_PCT = 50.0   # حداقل ۵۰٪ از اوج صف خرید باید خورده شده باشد
LAYER3_FLASH_MAX_SECONDS_TO_WIPEOUT = 8.0    # زمان تخمینی تا صفر شدن کامل صف خرید با نرخ ۵ ثانیه اخیر <= ۸ ثانیه
LAYER3_FLASH_MIN_REAL_TRADE_RATIO_5S = 0.60  # حداقل ۶۰٪ ریزش ۵ ثانیه اخیر ناشی از معامله واقعی باشد

# لایه ۴: پشیمانی دسته‌جمعی خریداران با سرعت و شتاب بالای حذف سفارش (Buyer Remorse Rapid Cancel Panic)
LAYER4_CANCEL_MIN_TOTAL_DROP_PCT = 60.0      # مجموع افت صف نسبت به اوج به حداقل ۶۰٪ رسیده باشد
LAYER4_CANCEL_10S_DROP_PCT_OF_PEAK = 35.0    # در ۱۰ ثانیه اخیر، حداقل ۳۵٪ کل اوج صف صرفاً با «حذف سفارش» غیب شده باشد
LAYER4_CANCEL_MIN_VELOCITY_PCT_PER_SEC = 3.5 # سرعت حذف سفارش >= ۳.۵٪ اوج صف در هر ثانیه همراه با شتاب مثبت

# لایه ۵: حالت پشتیبان قطعی سهام دارای زنجیره صف خرید واقعی بدون ریزش (Hard Fallback / No-Queue Fail-Safe)
LAYER5_STREAK_FAILSAFE_CONFIRM_SEC = 2.0     # اگر سهم دارای صف خرید واقعی روز قبل است و صف خرید ندارد، پس از ۲ ثانیه تأیید خروج می‌زند
NON_STREAK_POST_BREAK_GRACE_SEC = 4.0        # برای سهم عادی که امروز صف خرید شده و صفش باز شده، ۴ ثانیه فرصت بازگشت
NORMAL_STOCK_OPENING_COOLDOWN_END_STR = "09:02:00"  # ۲ دقیقه سکوت ابتدایی بازار برای سهام عادی (جلوگیری از فروش روی نوسان حراج بازگشایی)
NORMAL_STOCK_QUEUE_CONFIRM_SEC = 10.0        # حداقل ۱۰ ثانیه پایداری مداوم صف خرید معتبر برای مسلح شدن سهم عادی (جلوگیری از شلیک روی صف‌های لحظه‌ای)
BUY_QUEUE_DOMINANCE_RATIO = 3.0              # نسبت یکپارچه و پیوسته تسلط تقاضای سقف بر عرضه هم‌سطح (حذف پرش ناگهانی ۲x به ۱۰x در ۰۹:۰۳)

# پارامترهای تشخیص قفل مجدد پس از فروش (Whipsaw / Re-Lock Detector)
RELOCK_MIN_RATIO_OF_PREV_PEAK = 0.50         # اگر پس از فروش، دوباره صف خرید تشکیل شد و به ۵۰٪ اوج قبلی رسید
RELOCK_SUSTAIN_SECONDS = 60.0                # و ۶۰ ثانیه پایدار ماند -> ثبت رویداد قفل مجدد (Re-Lock)


def get_tehran_now():
    """محاسبه دقیق ساعت رسمی تهران (IRST = UTC+03:30) مستقل از تایم‌زون سرور گیت‌هاب یا ویندوز"""
    utc_now = datetime.datetime.now(datetime.timezone.utc)
    tehran_tz = datetime.timezone(datetime.timedelta(hours=3, minutes=30))
    return utc_now.astimezone(tehran_tz)


# ==============================================================================
# ۲. مسیر فایل‌ها و ماژول همگام‌سازی خودکار، مستقل، ضدبازنویسی و غیرمسدودکننده با گوگل درایو
# ==============================================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = BASE_DIR
TOKEN_FILE = os.path.join(BASE_DIR, "token.txt")

TODAY_LOG_DATE_STR = get_tehran_now().strftime("%Y-%m-%d")
GUARDIAN_LOG_FILENAME = f"guardian_shield1_log_{TODAY_LOG_DATE_STR}.txt"
GDRIVE_LOGS_SUBFOLDER_NAME = "logs"

# ذخیره لاگ محلی مستقیماً درون زیرپوشه logs جهت جلوگیری از تکثیر فایل لاگ در ریشه پوشه درایو
LOCAL_LOGS_DIR = os.path.join(DATA_DIR, GDRIVE_LOGS_SUBFOLDER_NAME)
try:
    os.makedirs(LOCAL_LOGS_DIR, exist_ok=True)
except Exception:
    LOCAL_LOGS_DIR = DATA_DIR

GUARDIAN_LOG_TXT = os.path.join(LOCAL_LOGS_DIR, GUARDIAN_LOG_FILENAME)
GUARDIAN_SIGNALS_CSV = os.path.join(DATA_DIR, "guardian_shield1_signals.csv")
GUARDIAN_STATE_JSON = os.path.join(DATA_DIR, "guardian_shield1_state.json")

# شناسه پوشه اختصاصی نگهبان پرتفوی (کاملاً ایزوله از پوشه sarkhati)
DEFAULT_GDRIVE_FOLDER_ID = "1KkgW8YvKu6ZR2UjPHXHJRlQQhlnE7NE8"
DEFAULT_GDRIVE_CLIENT_ID = ""
DEFAULT_GDRIVE_CLIENT_SECRET = ""
DEFAULT_GDRIVE_REFRESH_TOKEN = ""

_LOCAL_FILE_LOCK = threading.Lock()
_GDRIVE_SYNC_LOCK = threading.Lock()
_GDRIVE_SYNC_STATE_LOCK = threading.Lock()
_GDRIVE_SYNC_ACTIVE = False
_GDRIVE_SYNC_PENDING = False
_GDRIVE_SYNC_THREAD = None
_STATE_SYNC_INITIALIZED = False
_CACHED_LOGS_FOLDER_ID = None
_SIGNAL_SEQ_COUNTER = 0
_SIGNAL_SEQ_LOCK = threading.Lock()

_THREAD_LOCAL_HTTP = threading.local()
_SHARED_POLL_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=PARALLEL_POLL_MAX_WORKERS)


def _get_thread_local_session():
    """ایجاد و نگهداری requests.Session اختصاصی برای هر ترد جهت تضمین Thread-Safety کامل در پایش موازی"""
    sess = getattr(_THREAD_LOCAL_HTTP, "session", None)
    if sess is None:
        sess = requests.Session()
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16, max_retries=1)
        sess.mount("https://", adapter)
        sess.mount("http://", adapter)
        _THREAD_LOCAL_HTTP.session = sess
    return sess


def _get_gdrive_access_token():
    client_id = os.environ.get("GDRIVE_CLIENT_ID", "").strip() or DEFAULT_GDRIVE_CLIENT_ID
    client_secret = os.environ.get("GDRIVE_CLIENT_SECRET", "").strip() or DEFAULT_GDRIVE_CLIENT_SECRET
    refresh_token = os.environ.get("GDRIVE_REFRESH_TOKEN", "").strip() or DEFAULT_GDRIVE_REFRESH_TOKEN
    folder_id = os.environ.get("GDRIVE_FOLDER_ID", "").strip() or DEFAULT_GDRIVE_FOLDER_ID

    if not (client_id and client_secret and refresh_token):
        return None, folder_id

    try:
        r = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=10.0,
        )
        if r.status_code == 200:
            return r.json().get("access_token"), folder_id
    except Exception:
        pass
    return None, folder_id


def _gdrive_find_file_id_checked(access_token, folder_id, filename):
    """برگرداندن (ok, file_id) تا خطای شبکه هرگز با نبودن فایل اشتباه گرفته نشود"""
    try:
        q = f"'{folder_id}' in parents and name = '{filename}' and trashed = false"
        r = requests.get(
            "https://www.googleapis.com/drive/v3/files",
            params={"q": q, "fields": "files(id, name, modifiedTime)", "orderBy": "modifiedTime desc", "pageSize": 5},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10.0,
        )
        if r.status_code == 200:
            files = r.json().get("files") or []
            return True, (files[0]["id"] if files else None)
    except Exception:
        pass
    return False, None


def _gdrive_find_or_create_subfolder(access_token, parent_folder_id, subfolder_name):
    """یافتن یا ساخت یک‌باره پوشه logs در گوگل درایو"""
    global _CACHED_LOGS_FOLDER_ID
    if subfolder_name == GDRIVE_LOGS_SUBFOLDER_NAME and _CACHED_LOGS_FOLDER_ID:
        return True, _CACHED_LOGS_FOLDER_ID
    try:
        q = (
            f"'{parent_folder_id}' in parents "
            f"and name = '{subfolder_name}' "
            f"and mimeType = 'application/vnd.google-apps.folder' "
            f"and trashed = false"
        )
        r = requests.get(
            "https://www.googleapis.com/drive/v3/files",
            params={"q": q, "fields": "files(id, name)", "pageSize": 5},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10.0,
        )
        if r.status_code != 200:
            return False, None
        files = r.json().get("files") or []
        if files:
            fid = files[0]["id"]
            if subfolder_name == GDRIVE_LOGS_SUBFOLDER_NAME:
                _CACHED_LOGS_FOLDER_ID = fid
            return True, fid

        r_create = requests.post(
            "https://www.googleapis.com/drive/v3/files",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json; charset=utf-8",
            },
            data=json.dumps({
                "name": subfolder_name,
                "mimeType": "application/vnd.google-apps.folder",
                "parents": [parent_folder_id],
            }).encode("utf-8"),
            timeout=10.0,
        )
        if r_create.status_code in (200, 201):
            fid = r_create.json().get("id")
            if fid:
                if subfolder_name == GDRIVE_LOGS_SUBFOLDER_NAME:
                    _CACHED_LOGS_FOLDER_ID = fid
                return True, fid
    except Exception:
        pass
    return False, None


def _gdrive_download_text(access_token, file_id):
    if not file_id:
        return None
    try:
        r = requests.get(
            f"https://www.googleapis.com/drive/v3/files/{file_id}",
            params={"alt": "media"},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=15.0,
        )
        if r.status_code == 200:
            return r.content.decode("utf-8", errors="replace")
    except Exception:
        pass
    return None


def _gdrive_upload_text(access_token, folder_id, filename, text_content, mime_type="text/plain", known_file_id="__AUTO__"):
    if known_file_id == "__AUTO__":
        ok_find, file_id = _gdrive_find_file_id_checked(access_token, folder_id, filename)
        if not ok_find:
            return False
    else:
        file_id = known_file_id

    data_bytes = text_content.encode("utf-8")
    try:
        if file_id:
            r = requests.patch(
                f"https://www.googleapis.com/upload/drive/v3/files/{file_id}",
                params={"uploadType": "media"},
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": f"{mime_type}; charset=utf-8",
                },
                data=data_bytes,
                timeout=20.0,
            )
            if r.status_code not in (200, 201):
                sys.stderr.write(f"[!] GDrive patch upload failed ({filename}): HTTP {r.status_code} | {r.text[:200]}\n")
            return r.status_code in (200, 201)
        else:
            meta = json.dumps({"name": filename, "parents": [folder_id]}).encode("utf-8")
            boundary = "===GDriveGuardianBoundary7MA4YWxk==="
            body = (
                f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode("utf-8")
                + meta
                + f"\r\n--{boundary}\r\nContent-Type: {mime_type}; charset=UTF-8\r\n\r\n".encode("utf-8")
                + data_bytes
                + f"\r\n--{boundary}--\r\n".encode("utf-8")
            )
            r = requests.post(
                "https://www.googleapis.com/upload/drive/v3/files",
                params={"uploadType": "multipart"},
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": f"multipart/related; boundary={boundary}",
                },
                data=body,
                timeout=20.0,
            )
            if r.status_code not in (200, 201):
                sys.stderr.write(f"[!] GDrive multipart upload failed ({filename}): HTTP {r.status_code} | {r.text[:200]}\n")
            return r.status_code in (200, 201)
    except Exception as e_up:
        sys.stderr.write(f"[!] GDrive upload exception ({filename}): {e_up}\n")
        return False


def pull_files_from_gdrive_on_startup():
    """همگام‌سازی اولیه صرفاً از پوشه اختصاصی portfolio_guardian (بدون هیچ ارتباطی با پوشه sarkhati)"""
    global _STATE_SYNC_INITIALIZED
    access_token, folder_id = _get_gdrive_access_token()
    if not access_token:
        return False

    synced_any = False
    # ۱) فایل‌های تجمعی اختصاصی در پوشه portfolio_guardian
    for fname, local_path in (
        ("guardian_shield1_state.json", GUARDIAN_STATE_JSON),
        ("guardian_shield1_signals.csv", GUARDIAN_SIGNALS_CSV),
        ("token.txt", TOKEN_FILE),
    ):
        ok_f, fid = _gdrive_find_file_id_checked(access_token, folder_id, fname)
        if not ok_f:
            continue
        if not fid:
            if fname == "guardian_shield1_state.json":
                _STATE_SYNC_INITIALIZED = True
            continue
        remote_txt = _gdrive_download_text(access_token, fid)
        if remote_txt and len(remote_txt.strip()) > 0:
            try:
                with _LOCAL_FILE_LOCK:
                    if not os.path.exists(local_path) or len(remote_txt.encode("utf-8")) >= os.path.getsize(local_path):
                        tmp_p = local_path + ".pull.tmp"
                        with open(tmp_p, "w", encoding="utf-8") as f:
                            f.write(remote_txt)
                        os.replace(tmp_p, local_path)
                        synced_any = True
                if fname == "guardian_shield1_state.json":
                    _STATE_SYNC_INITIALIZED = True
            except Exception:
                pass

    # ۲) فایل لاگ امروز از زیرپوشه logs (در صورت اجرای مجدد در همان روز)
    ok_dir, logs_fid = _gdrive_find_or_create_subfolder(access_token, folder_id, GDRIVE_LOGS_SUBFOLDER_NAME)
    if ok_dir and logs_fid:
        ok_l, fid_l = _gdrive_find_file_id_checked(access_token, logs_fid, GUARDIAN_LOG_FILENAME)
        if ok_l and fid_l:
            remote_log = _gdrive_download_text(access_token, fid_l)
            if remote_log and remote_log.strip():
                try:
                    with _LOCAL_FILE_LOCK:
                        if not os.path.exists(GUARDIAN_LOG_TXT) or len(remote_log.encode("utf-8")) >= os.path.getsize(GUARDIAN_LOG_TXT):
                            tmp_l = GUARDIAN_LOG_TXT + ".pull.tmp"
                            with open(tmp_l, "w", encoding="utf-8") as f:
                                f.write(remote_log)
                            os.replace(tmp_l, GUARDIAN_LOG_TXT)
                            synced_any = True
                except Exception:
                    pass

    if synced_any:
        print(f"[+] همگام‌سازی اولیه مستقل با پوشه نگهبان در گوگل درایو (لاگ روزانه: {GDRIVE_LOGS_SUBFOLDER_NAME}/{GUARDIAN_LOG_FILENAME}) با موفقیت انجام شد.")
    return synced_any


def push_guardian_files_to_gdrive():
    """آپلود امن و ضدبازنویسی لاگ روزانه (در پوشه logs)، جدول سیگنال‌ها و وضعیت نگهبان در گوگل درایو"""
    global _STATE_SYNC_INITIALIZED
    access_token, folder_id = _get_gdrive_access_token()
    if not access_token:
        return False

    st_txt = None
    local_csv = None
    local_log = None
    with _LOCAL_FILE_LOCK:
        if os.path.exists(GUARDIAN_STATE_JSON):
            try:
                with open(GUARDIAN_STATE_JSON, "r", encoding="utf-8") as f:
                    st_txt = f.read()
            except Exception:
                st_txt = None
        if os.path.exists(GUARDIAN_SIGNALS_CSV):
            try:
                with open(GUARDIAN_SIGNALS_CSV, "r", encoding="utf-8-sig") as f:
                    local_csv = f.read()
            except Exception:
                local_csv = None
    if os.path.exists(GUARDIAN_LOG_TXT):
        try:
            with open(GUARDIAN_LOG_TXT, "r", encoding="utf-8", errors="replace") as f:
                local_log = f.read()
        except Exception:
            local_log = None

    # ۱) آپلود امن guardian_shield1_state.json
    if st_txt and st_txt.strip():
        try:
            ok_st, fid_st = _gdrive_find_file_id_checked(access_token, folder_id, "guardian_shield1_state.json")
            if ok_st:
                allow_upload_state = True
                if fid_st and not _STATE_SYNC_INITIALIZED:
                    remote_st = _gdrive_download_text(access_token, fid_st)
                    if remote_st is None:
                        allow_upload_state = False
                    else:
                        try:
                            r_obj = json.loads(remote_st)
                            l_obj = json.loads(st_txt)
                            r_hist_cnt = len(r_obj.get("historical_signals") or []) + len(r_obj.get("today_signals_by_isin") or {})
                            l_hist_cnt = len(l_obj.get("historical_signals") or []) + len(l_obj.get("today_signals_by_isin") or {})
                            if r_hist_cnt > l_hist_cnt:
                                allow_upload_state = False
                            else:
                                _STATE_SYNC_INITIALIZED = True
                        except Exception:
                            allow_upload_state = False
                if allow_upload_state:
                    _gdrive_upload_text(
                        access_token, folder_id, "guardian_shield1_state.json", st_txt, "application/json", known_file_id=fid_st
                    )
        except Exception:
            pass

    # ۲) آپلود و ادغام امن guardian_shield1_signals.csv
    if local_csv and local_csv.strip():
        try:
            ok_csv, fid_csv = _gdrive_find_file_id_checked(access_token, folder_id, "guardian_shield1_signals.csv")
            if ok_csv:
                remote_csv = _gdrive_download_text(access_token, fid_csv) if fid_csv else ""
                if fid_csv and remote_csv is None:
                    pass
                else:
                    if remote_csv and remote_csv.strip():
                        r_lines = [ln for ln in remote_csv.lstrip("\ufeff").splitlines() if ln.strip()]
                        l_lines = [ln for ln in local_csv.lstrip("\ufeff").splitlines() if ln.strip()]
                        header = l_lines[0] if l_lines else (r_lines[0] if r_lines else "")
                        seen_ids = {}
                        order_keys = []
                        for src_lines in (r_lines[1:], l_lines[1:]):
                            for row_ln in src_lines:
                                sid = row_ln.split(",", 1)[0].strip()
                                if sid and sid not in ("SHIELD1-20261114-085114-0001", "SHIELD1-20261117-092046-0001"):
                                    if sid not in seen_ids:
                                        order_keys.append(sid)
                                    seen_ids[sid] = row_ln
                        merged_rows = ([header] if header else []) + [seen_ids[k] for k in order_keys]
                        final_csv = "\ufeff" + "\n".join(merged_rows) + "\n"
                    else:
                        final_csv = local_csv
                    _gdrive_upload_text(
                        access_token, folder_id, "guardian_shield1_signals.csv", final_csv, "text/csv", known_file_id=fid_csv
                    )
        except Exception:
            pass

    # ۳) آپلود امن لاگ روزانه سبک در زیرپوشه logs
    if local_log and local_log.strip():
        try:
            ok_dir, logs_fid = _gdrive_find_or_create_subfolder(access_token, folder_id, GDRIVE_LOGS_SUBFOLDER_NAME)
            if ok_dir and logs_fid:
                ok_log, fid_log = _gdrive_find_file_id_checked(access_token, logs_fid, GUARDIAN_LOG_FILENAME)
                if ok_log:
                    remote_log = _gdrive_download_text(access_token, fid_log) if fid_log else ""
                    if fid_log and remote_log is None:
                        pass
                    else:
                        if remote_log and remote_log.strip() and not local_log.startswith(remote_log[:min(200, len(remote_log))]):
                            combined_log = remote_log.rstrip() + "\n\n" + local_log.lstrip()
                        else:
                            combined_log = local_log
                        _gdrive_upload_text(
                            access_token, logs_fid, GUARDIAN_LOG_FILENAME, combined_log, "text/plain", known_file_id=fid_log
                        )
        except Exception:
            pass

    return True


def _gdrive_sync_worker():
    global _GDRIVE_SYNC_ACTIVE, _GDRIVE_SYNC_PENDING
    while True:
        with _GDRIVE_SYNC_LOCK:
            try:
                push_guardian_files_to_gdrive()
            except Exception:
                pass
        with _GDRIVE_SYNC_STATE_LOCK:
            if _GDRIVE_SYNC_PENDING:
                _GDRIVE_SYNC_PENDING = False
                continue
            _GDRIVE_SYNC_ACTIVE = False
            break


def request_gdrive_sync_async():
    """اجرای غیرمسدودکننده سینک درایو با صف تجمیعی و ترد غیر-daemon برای جلوگیری از فریز حلقه ۰.۵ ثانیه‌ای"""
    global _GDRIVE_SYNC_ACTIVE, _GDRIVE_SYNC_PENDING, _GDRIVE_SYNC_THREAD
    with _GDRIVE_SYNC_STATE_LOCK:
        if _GDRIVE_SYNC_ACTIVE:
            _GDRIVE_SYNC_PENDING = True
            return
        _GDRIVE_SYNC_ACTIVE = True
        _GDRIVE_SYNC_PENDING = False
        t = threading.Thread(target=_gdrive_sync_worker, name="GuardianGDriveSafeSync", daemon=False)
        _GDRIVE_SYNC_THREAD = t
        t.start()


def flush_and_wait_gdrive_sync(timeout=35.0):
    """انتظار برای اتمام ترد پس‌زمینه و اجرای یک سینک نهایی قطعی (Blocking) هنگام خروج/کرش"""
    with _GDRIVE_SYNC_STATE_LOCK:
        t = _GDRIVE_SYNC_THREAD
    if t is not None and t.is_alive():
        t.join(timeout=timeout)
    with _GDRIVE_SYNC_LOCK:
        try:
            push_guardian_files_to_gdrive()
        except Exception:
            pass


# ==============================================================================
# ۳. اندپوینت‌های رسمی Orbis و BourseView کارگزاری مفید
# ==============================================================================
OIDC_ISSUER = "https://login.emofid.com"
OIDC_AUTHORIZE_URL = f"{OIDC_ISSUER}/connect/authorize"
OIDC_TOKEN_URL = f"{OIDC_ISSUER}/connect/token"
OIDC_CLIENT_ID = "easy_pkce"
OIDC_REDIRECT_URI = "https://m.easytrader.ir/auth-callback"
OIDC_SCOPE = "easy2_api mts_api openid profile login_delegation-api"

API_BASE = "https://api-mts.orbis.easytrader.ir"
BV_BASE = "https://bv.emofid.com/gateway"

ASSET_PERFORMANCE_URL = f"{API_BASE}/assetmodule/api/performance"
ACTIVE_ORDERS_URL = f"{API_BASE}/core/api/order"
ORDER_REPORT_HISTORY_URL = f"{API_BASE}/easy/api/orderHistory/orderReport"
MARKET_DATA_V2_URL = f"{API_BASE}/symbols/api/marketdata/v2"
SYMBOL_INFO_DATA_URL = f"{API_BASE}/symbols/api/MarketData/symbol-info-data"
CHART_HISTORY_URL = f"{API_BASE}/chart/api/v2/datafeed/history"
MARKET_SHEET_ALL_URL_TPL = f"{API_BASE}/ms/api/MarketSheet/all/{{isin}}"
MARKET_SHEET_SUM_URL_TPL = f"{API_BASE}/ms/api/MarketSheet/sum/{{isin}}"
IND_INST_ORBIS_URL_TPL = f"{API_BASE}/easy/api/symbol-analysis/ind-inst?isin={{isin}}"
IND_INST_TRADE_POST_URL = f"{API_BASE}/symbols/api/MarketData/indInstTrade"
SAME_LOGIN_URL = f"{API_BASE}/easy/api/account/same-login"

BV_USER_PORTFOLIO_URL = f"{BV_BASE}/user/portfolio"
BV_STOCK_PATTERN_URL_TPL = f"{BV_BASE}/stockPattern?isin={{isin}}"
BV_STOCK_BID_ASK_URL_TPL = f"{BV_BASE}/stockBidAsk?symbol={{isin}}"
BV_STOCK_IND_INST_URL_TPL = f"{BV_BASE}/stockIndInst?isin={{isin}}"


def decode_symbol_state_code(state_code_raw):
    """رمزگشایی دقیق کد وضعیت نماد (stateCode) در هسته معاملات"""
    sc = str(state_code_raw or "A").strip().upper()
    mapping = {
        "A": ("مجاز (باز)", "green", True, True),
        "AR": ("مجاز-محفوظ (در انتظار بازگشایی)", "yellow", False, True),
        "AS": ("مجاز-متوقف", "yellow", False, False),
        "AG": ("مجاز-مسدود", "yellow", False, False),
        "I": ("ممنوع (بسته)", "red", False, False),
        "IS": ("ممنوع-متوقف (بسته توسط ناظر بازار)", "red", False, False),
        "IR": ("ممنوع-محفوظ (بسته)", "red", False, False),
        "IG": ("ممنوع-مسدود (بسته)", "red", False, False),
    }
    if sc in mapping:
        return mapping[sc]
    if sc.startswith("I"):
        return (f"ممنوع/بسته ({sc})", "red", False, False)
    if sc.startswith("A") and sc != "A":
        return (f"مجاز-محدود ({sc})", "yellow", False, sc == "AR")
    return ("مجاز (باز)", "green", True, True)


# حفظ دقیق نام ستون‌های CSV جهت سازگاری کامل با داده‌های تجمعی قبلی
CSV_COLUMNS = [
    "signal_id",
    "date",
    "symbol_name",
    "symbol_isin",
    "is_sarkhati_stock",
    "sarkhati_detection_reason",
    "consecutive_buy_queue_days",
    "streak_cumulative_return_pct",
    "user_quantity",
    "breakeven_price_rials",
    "high_allowed_price_rials",
    "trigger_layer",
    "signal_time",
    "signal_phase",
    "order_price_rials",
    "fill_verification_status",
    "verified_exit_price_rials",
    "verified_fill_time",
    "market_traded_after_signal",
    "remaining_queue_at_signal",
    "peak_buy_queue_vol",
    "queue_drop_from_peak_pct",
    "real_traded_ratio_of_drop",
    "burn_rate_shares_per_sec",
    "est_sec_to_wipeout",
    "cancel_drop_10s_pct",
    "cancel_velocity_pct_per_sec",
    "market_maker_vol_logged",
    "ind_buy_power",
    "ins_sell_vol",
    "net_proceeds_rials",
    "net_realized_profit_rials",
    "net_realized_profit_tomans",
    "net_realized_profit_pct",
    "re_locked_buy_queue",
    "re_lock_time",
    "min_price_after_exit",
    "max_price_after_exit",
    "last_price_1230",
    "close_price_1230",
    "saved_profit_vs_1230_rials",
    "saved_profit_vs_1230_tomans",
    "saved_profit_vs_1230_pct",
    "notes",
]


class GuardianTeeLogger:
    """ثبت همزمان خروجی ترمینال در فایل لاگ روزانه نگهبان (Thread-Safe)"""

    def __init__(self, orig_stream, log_path):
        self.orig_stream = orig_stream
        self.log_file = None
        self._lock = threading.Lock()
        try:
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            self.log_file = open(log_path, "a", encoding="utf-8")
            now_ir = get_tehran_now().strftime("%Y-%m-%d %H:%M:%S")
            self.log_file.write(
                f"\n{'='*84}\n=== شروع نشست نگهبان پرتفوی (سپر اول - نسخه ۲.۶ - حالت صوری) در تاریخ: {now_ir} (IRST) ===\n{'='*84}\n"
            )
            self.log_file.flush()
        except Exception:
            self.log_file = None

    def write(self, message):
        try:
            self.orig_stream.write(message)
        except Exception:
            pass
        with self._lock:
            if self.log_file:
                try:
                    self.log_file.write(message)
                    if "\n" in message:
                        self.log_file.flush()
                except Exception:
                    pass

    def flush(self):
        try:
            self.orig_stream.flush()
        except Exception:
            pass
        with self._lock:
            if self.log_file:
                try:
                    self.log_file.flush()
                except Exception:
                    pass

    def close(self):
        with self._lock:
            if self.log_file:
                try:
                    self.log_file.flush()
                    self.log_file.close()
                except Exception:
                    pass
                self.log_file = None


# ==============================================================================
# ۴. احراز هویت خودکار OIDC مستقل + تطبیق اجباری مالک توکن با MOFID_USERNAME
# ==============================================================================
class _LoginFormParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_form = False
        self.form_action = ""
        self.inputs = {}

    def handle_starttag(self, tag, attrs):
        attr_dict = dict(attrs)
        if tag.lower() == "form":
            method = (attr_dict.get("method") or "").upper()
            if method == "POST" or not self.form_action:
                self.in_form = True
                self.form_action = attr_dict.get("action") or ""
        elif tag.lower() == "input" and self.in_form:
            name = attr_dict.get("name")
            val = attr_dict.get("value", "")
            if name:
                self.inputs[name] = val

    def handle_endtag(self, tag):
        if tag.lower() == "form" and self.in_form:
            self.in_form = False


def _normalize_digits(s):
    if not s:
        return ""
    trans = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    return re.sub(r"\D+", "", str(s).translate(trans))


def decode_jwt_payload_safe(token_str):
    try:
        raw = token_str.strip()
        if raw.lower().startswith("bearer "):
            raw = raw[7:].strip()
        parts = raw.split(".")
        if len(parts) < 2:
            return None
        payload_b64 = parts[1]
        pad = (-len(payload_b64)) % 4
        if pad:
            payload_b64 += "=" * pad
        return json.loads(
            base64.urlsafe_b64decode(payload_b64.encode("ascii")).decode("utf-8")
        )
    except Exception:
        return None


def check_token_matches_configured_user(payload, configured_username):
    """تأیید قطعی اینکه توکن موجود متعلق به همان نام کاربری (موبایل یا کد ملی) تنظیم‌شده است"""
    if not isinstance(payload, dict):
        return False
    cfg_raw = str(configured_username or "").strip()
    if not cfg_raw:
        return True
    cfg_digits = _normalize_digits(cfg_raw)
    tok_phone = _normalize_digits(payload.get("phone_number") or "")
    tok_nid = _normalize_digits(payload.get("national_id") or "")
    tok_uname = str(payload.get("preferred_username") or payload.get("username") or "").strip().lower()

    if tok_uname and tok_uname == cfg_raw.lower():
        return True
    if cfg_digits:
        if tok_nid and cfg_digits == tok_nid:
            return True
        if tok_phone:
            if cfg_digits == tok_phone:
                return True
            if len(cfg_digits) >= 10 and len(tok_phone) >= 10 and cfg_digits[-10:] == tok_phone[-10:]:
                return True
        # اگر در JWT حداقل یکی از phone_number یا national_id وجود داشت ولی با کاربر ما نخواند -> مطمئناً حساب دیگری است!
        if tok_phone or tok_nid:
            return False
    return True


def check_token_remaining_minutes(token_str):
    payload = decode_jwt_payload_safe(token_str)
    if not payload or "exp" not in payload:
        return False, -999.0, payload
    rem_min = (float(payload["exp"]) - time.time()) / 60.0
    return rem_min > MIN_TOKEN_VALIDITY_MINUTES, round(rem_min, 1), payload


def fetch_mofid_token_headless():
    verifier_bytes = secrets.token_bytes(32)
    code_verifier = base64.urlsafe_b64encode(verifier_bytes).decode("ascii").rstrip("=")
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    state = secrets.token_urlsafe(16)
    nonce = secrets.token_urlsafe(16)

    s = requests.Session()
    s.headers.update(
        {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "fa-IR,fa;q=0.9,en-US;q=0.8,en;q=0.7",
        }
    )

    auth_params = {
        "client_id": OIDC_CLIENT_ID,
        "redirect_uri": OIDC_REDIRECT_URI,
        "response_type": "code",
        "scope": OIDC_SCOPE,
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    auth_url = f"{OIDC_AUTHORIZE_URL}?{urllib.parse.urlencode(auth_params)}"

    try:
        r_init = s.get(auth_url, allow_redirects=True, timeout=10.0)
        final_url = r_init.url
        html_text = r_init.text or ""

        if "code=" not in final_url:
            parser = _LoginFormParser()
            parser.feed(html_text)
            post_url = (
                urllib.parse.urljoin(final_url, parser.form_action)
                if parser.form_action
                else final_url
            )
            form_data = dict(parser.inputs)
            user_field = "Username"
            pass_field = "Password"
            for k in list(form_data.keys()):
                kl = k.lower()
                if "user" in kl or "mobile" in kl or "phone" in kl:
                    user_field = k
                elif "pass" in kl:
                    pass_field = k
            form_data[user_field] = str(MOFID_USERNAME).strip()
            form_data[pass_field] = str(MOFID_PASSWORD).strip()
            if "button" not in form_data and "Button" not in form_data:
                form_data["button"] = "login"

            r_login = s.post(
                post_url,
                data=form_data,
                headers={"Referer": final_url, "Origin": OIDC_ISSUER},
                allow_redirects=False,
                timeout=10.0,
            )
            curr_resp = r_login
            hop = 0
            while curr_resp.status_code in (301, 302, 303, 307, 308) and hop < 8:
                hop += 1
                loc = curr_resp.headers.get("Location") or ""
                if not loc:
                    break
                next_url = urllib.parse.urljoin(curr_resp.url, loc)
                if "code=" in next_url:
                    final_url = next_url
                    break
                curr_resp = s.get(next_url, allow_redirects=False, timeout=10.0)

        if "code=" in final_url:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(final_url).query)
            code_val = (qs.get("code") or [""])[0]
            if code_val:
                r_tok = s.post(
                    OIDC_TOKEN_URL,
                    data={
                        "client_id": OIDC_CLIENT_ID,
                        "code": code_val,
                        "redirect_uri": OIDC_REDIRECT_URI,
                        "code_verifier": code_verifier,
                        "grant_type": "authorization_code",
                    },
                    headers={
                        "Content-Type": "application/x-www-form-urlencoded",
                        "Origin": "https://m.easytrader.ir",
                        "Referer": "https://m.easytrader.ir/",
                    },
                    timeout=10.0,
                )
                if r_tok.status_code == 200:
                    access_jwt = (r_tok.json() or {}).get("access_token")
                    if access_jwt:
                        return f"Bearer {access_jwt}"
    except Exception:
        pass
    finally:
        s.close()
    return None


def ensure_valid_token():
    """بررسی اعتبار و تطابق قطعی مالک توکن با MOFID_USERNAME و ذخیره صرفاً در پوشه اختصاصی portfolio_guardian"""
    global AUTH_TOKEN
    candidates = []
    if AUTH_TOKEN and len(AUTH_TOKEN.strip()) > 30:
        candidates.append(AUTH_TOKEN.strip())
    if os.path.exists(TOKEN_FILE):
        try:
            with open(TOKEN_FILE, "r", encoding="utf-8") as f:
                t = f.read().strip()
            if len(t) > 30:
                candidates.append(t)
        except Exception:
            pass

    mismatch_seen = False
    for cand in candidates:
        norm = cand if cand.lower().startswith("bearer ") else f"Bearer {cand}"
        ok, rem_m, payload = check_token_remaining_minutes(norm)
        if ok:
            if not check_token_matches_configured_user(payload, MOFID_USERNAME):
                mismatch_seen = True
                continue
            AUTH_TOKEN = norm
            name = (payload or {}).get("display_name") or "کاربر مفید"
            return True, f"معتبر و منطبق با حساب تنظیم‌شده ({name} | اعتبار باقی‌مانده: {int(rem_m // 60)} ساعت و {int(rem_m % 60)} دقیقه)"

    if mismatch_seen:
        print("[*] توکن موجود متعلق به حساب دیگری بود و نادیده گرفته شد؛ در حال دریافت توکن اختصاصی برای حساب تنظیم‌شده...")
    else:
        print("[*] توکن فعلی منقضی/ناموجود است؛ در حال دریافت خودکار توکن ۱۲ ساعته اختصاصی نگهبان بدون مرورگر...")

    new_tok = fetch_mofid_token_headless()
    if new_tok:
        AUTH_TOKEN = new_tok
        try:
            with _LOCAL_FILE_LOCK:
                with open(TOKEN_FILE, "w", encoding="utf-8") as f:
                    f.write(new_tok)
        except Exception:
            pass
        try:
            acc_tok, folder_id = _get_gdrive_access_token()
            if acc_tok:
                # آپلود صرفاً در پوشه اختصاصی portfolio_guardian (هرگز در پوشه sarkhati نوشته نمی‌شود)
                _gdrive_upload_text(acc_tok, folder_id, "token.txt", new_tok, "text/plain")
        except Exception:
            pass
        _, rem_m, payload = check_token_remaining_minutes(new_tok)
        name = (payload or {}).get("display_name") or "کاربر مفید"
        return True, f"توکن اختصاصی جدید دریافت شد ({name} | اعتبار: {int(rem_m // 60)} ساعت و {int(rem_m % 60)} دقیقه)"

    return False, "عدم موفقیت در دریافت توکن"


def build_headers():
    tok = AUTH_TOKEN.strip()
    if tok and not tok.lower().startswith("bearer "):
        tok = f"Bearer {tok}"
    return {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "fa",
        "Authorization": tok,
        "Content-Type": "application/json",
        "Origin": "https://m.easytrader.ir",
        "Referer": "https://m.easytrader.ir/",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36",
    }


def configure_persistent_session(session):
    adapter = HTTPAdapter(pool_connections=20, pool_maxsize=40, max_retries=1)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def get_default_commission_rates(isin_code):
    prefix = (isin_code or "").upper()[:4]
    if prefix == "IRO1":
        return 0.003712, 0.008800
    elif prefix in ("IRO3", "IRO5", "IRO7"):
        return 0.003632, 0.008720
    elif prefix.startswith("IRT"):
        return 0.001160, 0.0011875
    return 0.003712, 0.008800


# ==============================================================================
# ۵. فاز ۱: اسکن موازی پرتفوی و تشخیص دقیق «روزهای متوالی صف خرید واقعی بدون ریزش»
# ==============================================================================
def fetch_symbol_multi_day_history(session, headers, isin):
    """
    شمارش دقیق روزهای متوالی «صف خرید واقعی بدون ریزش» (Unbroken Buy-Queue Streak):
    ملاک واقعی برای هر روز کامل‌شده: قفل کامل کندل در سقف مجاز (open == low == high == close
    با تلورانس حداکثر ۱ پله / ۰.۲٪) همراه با رشد مثبت سقف روزانه.
    هرگونه نوسان یا ریزش صف در طول روز (low < high) زنجیره را قطع می‌کند.
    """
    consecutive_bq_days = 0
    streak_return_pct = 0.0
    recent_summary = []

    now_ir = get_tehran_now()
    today_ir_str = now_ir.strftime("%Y-%m-%d")
    now_ir_hms = now_ir.strftime("%H:%M:%S")
    now_epoch = int(time.time()) + 86400
    candles = []

    get_headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}
    from_epoch = now_epoch - (45 * 86400)
    try:
        url = f"{CHART_HISTORY_URL}?symbol={urllib.parse.quote(isin + ':1')}&resolution=1D&from={from_epoch}&to={now_epoch}&countback=30"
        r = session.get(url, headers=get_headers, timeout=4.0)
        if r.status_code == 200 and r.text and r.text.strip().startswith("{"):
            data = r.json() or {}
            t_arr = data.get("t") or []
            o_arr = data.get("o") or []
            h_arr = data.get("h") or []
            l_arr = data.get("l") or []
            c_arr = data.get("c") or []
            v_arr = data.get("v") or []
            n = min(len(t_arr), len(o_arr), len(h_arr), len(l_arr), len(c_arr))
            for i in range(n):
                candles.append(
                    {
                        "t": int(t_arr[i]),
                        "date": datetime.datetime.fromtimestamp(int(t_arr[i]), datetime.timezone.utc).strftime("%Y-%m-%d"),
                        "o": float(o_arr[i]),
                        "h": float(h_arr[i]),
                        "l": float(l_arr[i]),
                        "c": float(c_arr[i]),
                        "v": int(v_arr[i]) if i < len(v_arr) else 0,
                        "has_ohlc": True,
                    }
                )
    except Exception:
        pass

    if len(candles) < 2:
        try:
            bv_url = BV_STOCK_PATTERN_URL_TPL.format(isin=isin)
            bv_headers = {
                "User-Agent": headers.get("User-Agent", "Mozilla/5.0"),
                "Accept": "application/json, text/plain, */*",
                "Referer": "https://bv.emofid.com/advanced-chart",
            }
            r_bv = session.get(bv_url, headers=bv_headers, timeout=4.0)
            if r_bv.status_code == 200 and r_bv.text and r_bv.text.strip().startswith("{"):
                dp = (r_bv.json() or {}).get("dailyprice") or []
                dp_rev = list(reversed(dp[:15]))
                for item in dp_rev:
                    c_val = float(item.get("close") or 0)
                    if c_val > 0:
                        candles.append(
                            {
                                "date": str(item.get("datePersian") or item.get("date") or ""),
                                "o": c_val,
                                "h": c_val,
                                "l": c_val,
                                "c": c_val,
                                "v": 0,
                                "has_ohlc": False,
                            }
                        )
        except Exception:
            pass

    if len(candles) >= 2:
        # اگر در میانه ساعات بازار امروز اجرا شدیم و کندل ناقص امروز در انتهای لیست است، آن را از شمارش روزهای قبل کنار بگذار
        end_idx = len(candles) - 1
        if candles[end_idx]["date"] == today_ir_str and now_ir_hms < MARKET_CLOSE_TIME_STR and end_idx >= 1:
            end_idx -= 1

        min_gain_pct = 1.80 if isin.upper().startswith("IRO7") else 2.35
        streak_start_price = candles[end_idx]["c"]
        streak_end_price = candles[end_idx]["c"]

        for idx in range(end_idx, 0, -1):
            curr_c = candles[idx]
            prev_c = candles[idx - 1]
            if prev_c["c"] <= 0:
                break
            daily_chg_pct = ((curr_c["c"] - prev_c["c"]) / prev_c["c"]) * 100.0
            tol = max(10.0, curr_c["h"] * 0.002)

            if curr_c.get("has_ohlc", True):
                closed_at_high = abs(curr_c["c"] - curr_c["h"]) <= tol
                no_intraday_break = abs(curr_c["h"] - curr_c["l"]) <= tol
                opened_at_high = abs(curr_c["o"] - curr_c["h"]) <= tol
                is_unbroken_bq_day = (
                    closed_at_high
                    and no_intraday_break
                    and opened_at_high
                    and (daily_chg_pct >= min_gain_pct)
                )
            else:
                is_unbroken_bq_day = (daily_chg_pct >= min_gain_pct)

            if is_unbroken_bq_day:
                day_tag = "قفل"
            elif abs(daily_chg_pct) < 0.05:
                day_tag = "متوقف/بدون‌تغییر"
            elif curr_c.get("has_ohlc", True) and abs(curr_c["h"] - curr_c["l"]) > tol and daily_chg_pct >= min_gain_pct:
                day_tag = "صف‌ریخته‌شده"
            else:
                day_tag = "عادی"

            recent_summary.append(f"{curr_c['date']}: {int(curr_c['c']):,} ({daily_chg_pct:+.2f}% | {day_tag})")

            if is_unbroken_bq_day:
                consecutive_bq_days += 1
                streak_start_price = prev_c["c"]
            else:
                # اگر آخرین روز نماد متوقف/بدون تغییر بود (مثل نماد متوقف‌شده IS)، روز قبلش را بررسی کن
                if idx == end_idx and abs(daily_chg_pct) < 0.05:
                    streak_end_price = prev_c["c"]
                    continue
                break

        if consecutive_bq_days > 0 and streak_start_price > 0:
            streak_return_pct = ((streak_end_price - streak_start_price) / streak_start_price) * 100.0
    elif len(candles) == 1:
        c0 = candles[0]
        recent_summary.append(f"{c0['date']}: {int(c0['c']):,} (روز عرضه اولیه — کف: {int(c0['l']):,} / سقف: {int(c0['h']):,})")
    elif isin.upper().startswith("IRO5") and len(candles) == 0:
        recent_summary.append("سهم تازه عرضه اولیه شده (روز اول معاملاتی پس از عرضه اولیه)")

    recent_vols = sorted(
        int(c["v"]) for c in candles[-20:]
        if c.get("has_ohlc", True) and int(c.get("v") or 0) > 0
    )
    if len(recent_vols) >= 5:
        trim_v = recent_vols[1:-1]
        avg_daily_vol_20d = int(round(sum(trim_v) / float(len(trim_v))))
    elif recent_vols:
        avg_daily_vol_20d = int(round(sum(recent_vols) / float(len(recent_vols))))
    else:
        avg_daily_vol_20d = 0

    return {
        "consecutive_buy_queue_days": consecutive_bq_days,
        "streak_cumulative_return_pct": round(streak_return_pct, 2),
        "recent_days_summary": " | ".join(recent_summary[:5]),
        "avg_daily_vol_20d": avg_daily_vol_20d,
    }


def compute_floating_min_buy_queue_threshold(isin, vol_30_avg, avg_daily_vol_20d, base_vol, max_valid_buy_vol, user_qty, high_allowed):
    """
    محاسبه کاملاً شناور و اختصاصی «حداقل حجم صف خرید واقعی و معتبر» متناسب با ویژگی‌های خاص هر سهم
    (بدون استفاده از هیچ عدد ریالی ثابت و سفت‌وسخت):
    - مبنای اول: درصد متناسب با نوع بازار از میانگین حجم روزانه سهم (۳۰ روزه یا میانگین تعدیل‌شده ۲۰ کندل اخیر)
    - مبنای دوم: تلفیق متعادل با حجم مبنای رسمی شرکت (baseVolume) برای جلوگیری از خطا در نمادهای کم‌معامله
    - مبنای سوم: حداقل ضریب نقدشوندگی خروج نسبت به حجم دارایی خود کاربر (۵ برابر دارایی)
    """
    prefix = str(isin or "").upper()[:4]
    if prefix == "IRO1":
        liq_ratio = 0.15
    elif prefix == "IRO3":
        liq_ratio = 0.15
    elif prefix == "IRO7":
        liq_ratio = 0.12
    elif prefix == "IRO5":
        liq_ratio = 0.10
    elif prefix.startswith("IRT"):
        liq_ratio = 0.12
    else:
        liq_ratio = 0.15

    eff_avg_vol = int(vol_30_avg or 0) if int(vol_30_avg or 0) > 0 else int(avg_daily_vol_20d or 0)
    b_vol = int(base_vol or 0)
    max_ord_v = int(max_valid_buy_vol or 0)
    u_qty = max(1, int(user_qty or 1))

    basis_parts = []
    if eff_avg_vol > 0 and b_vol > 0:
        vol_comp = int(round(eff_avg_vol * liq_ratio))
        base_comp = int(round(min(eff_avg_vol * 0.30, b_vol * 0.08)))
        liq_floor = max(vol_comp, base_comp)
        basis_parts.append(f"{int(liq_ratio*100)}% میانگین روزانه ({eff_avg_vol:,}) / تلفیق با حجم مبنا ({b_vol:,})")
    elif eff_avg_vol > 0:
        liq_floor = int(round(eff_avg_vol * liq_ratio))
        basis_parts.append(f"{int(liq_ratio*100)}% میانگین حجم روزانه سهم ({eff_avg_vol:,})")
    elif b_vol > 0:
        liq_floor = int(round(b_vol * 0.10))
        basis_parts.append(f"۱۰٪ حجم مبنای رسمی سهم ({b_vol:,})")
    elif max_ord_v > 0:
        liq_floor = int(round(max_ord_v * 1.5))
        basis_parts.append(f"۱.۵ برابر سقف سفارش مجاز تابلو ({max_ord_v:,})")
    else:
        liq_floor = max(u_qty * 10, 1000)
        basis_parts.append(f"پشتیبان نقدشوندگی ({u_qty:,}×۱۰ سهم)")

    user_floor = max(u_qty * 5, 1)
    min_q_vol = max(liq_floor, user_floor, 1)
    est_val_tomans = int(round((min_q_vol * int(high_allowed or 0)) / 10.0)) if int(high_allowed or 0) > 0 else 0
    return min_q_vol, est_val_tomans, " | ".join(basis_parts)


def register_orbis_session_properly(session, headers):
    get_headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}
    try:
        same_login_payload = {
            "uuid": "3f4c0707-7acf-4056-be93-93cc112ffe53",
            "appBuildNo": "57273",
            "width": 1536,
            "height": 960,
            "devicePlatform": "unknown",
            "platformInfo": headers.get("User-Agent", ""),
        }
        session.post(
            SAME_LOGIN_URL,
            data=json.dumps(same_login_payload).encode("utf-8"),
            headers=headers,
            timeout=3.0,
        )
    except Exception:
        pass
    try:
        session.get(f"{API_BASE}/easy/api/startsession", headers=get_headers, timeout=3.0)
    except Exception:
        pass


def fetch_bourseview_authenticated_portfolio():
    bv_sess = requests.Session()
    bv_sess.headers.update(
        {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
            "Accept-Language": "fa-IR,fa;q=0.9,en-US;q=0.8,en;q=0.7",
        }
    )
    for k, v in DEFAULT_EMOFID_SSO_COOKIES.items():
        bv_sess.cookies.set(k, v, domain="login.emofid.com")

    try:
        r_login_init = bv_sess.get(
            "https://bv.emofid.com/gateway/auth/mofid/login?returnUrl=/advanced-chart",
            headers={"Referer": "https://bv.emofid.com/map"},
            allow_redirects=True,
            timeout=8.0,
        )
        html_txt = r_login_init.text or ""
        curr_url = r_login_init.url

        if "Username" in html_txt or "Password" in html_txt or "/Login" in curr_url or "/Account/Login" in curr_url:
            parser1 = _LoginFormParser()
            parser1.feed(html_txt)
            post_url1 = urllib.parse.urljoin(curr_url, parser1.form_action) if parser1.form_action else curr_url
            form1 = dict(parser1.inputs)
            u_f, p_f = "Username", "Password"
            for fk in list(form1.keys()):
                if "user" in fk.lower() or "mobile" in fk.lower():
                    u_f = fk
                elif "pass" in fk.lower():
                    p_f = fk
            form1[u_f] = str(MOFID_USERNAME).strip()
            form1[p_f] = str(MOFID_PASSWORD).strip()
            if "button" not in form1 and "Button" not in form1:
                form1["button"] = "login"
            r_sub = bv_sess.post(
                post_url1,
                data=form1,
                headers={"Referer": curr_url, "Origin": OIDC_ISSUER},
                allow_redirects=True,
                timeout=8.0,
            )
            html_txt = r_sub.text or ""
            curr_url = r_sub.url

        parser2 = _LoginFormParser()
        parser2.feed(html_txt)
        if parser2.inputs and ("code" in parser2.inputs or "callback" in (parser2.form_action or "")):
            cb_url = urllib.parse.urljoin(curr_url, parser2.form_action) if parser2.form_action else "https://bv.emofid.com/gateway/auth/mofid/callback"
            bv_sess.post(
                cb_url,
                data=parser2.inputs,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Origin": OIDC_ISSUER,
                    "Referer": f"{OIDC_ISSUER}/",
                },
                allow_redirects=True,
                timeout=8.0,
            )

        r_port = bv_sess.get(
            BV_USER_PORTFOLIO_URL,
            headers={"Referer": "https://bv.emofid.com/advanced-chart", "Accept": "application/json"},
            timeout=6.0,
        )
        if r_port.status_code == 200 and r_port.text and r_port.text.strip().startswith("{"):
            return (r_port.json() or {}).get("portfolios") or []
    except Exception:
        pass
    finally:
        bv_sess.close()
    return []


def discover_and_classify_portfolio(session, headers):
    """
    کشف خودکار تمام سهام پرتفوی حساب فعلی و طبقه‌بندی موازی بر اساس معیار خالص
    «روزهای متوالی صف خرید واقعی بدون ریزش» (بدون هیچ وابستگی به فایل‌های سرخطی).
    """
    portfolio_map = {}
    ignored_holdings_info = []
    get_headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}

    register_orbis_session_properly(session, headers)

    perf_loaded = False
    for attempt in range(3):
        try:
            r_perf = session.get(ASSET_PERFORMANCE_URL, headers=get_headers, timeout=5.0)
            raw_txt = (r_perf.text or "").strip()
            if r_perf.status_code == 200 and raw_txt.startswith("{"):
                items = (json.loads(raw_txt) or {}).get("items") or []
                perf_loaded = True
                for it in items:
                    isin = str(it.get("symbolIsin") or "").strip()
                    name = str(it.get("symbolName") or "").strip()
                    qty = int(it.get("asset") or 0)
                    if not isin or qty <= 0:
                        continue
                    if isin in IGNORED_PORTFOLIO_ISINS or any(k in name for k in IGNORED_SYMBOL_KEYWORDS):
                        ignored_holdings_info.append(f"{name or isin} ({isin}): {qty:,} واحد (پارک نقدینگی - معاف از فروش)")
                        continue
                    portfolio_map[isin] = {
                        "symbol_isin": isin,
                        "symbol_name": name or isin,
                        "quantity": qty,
                        "breakeven_price_rials": float(it.get("breakevenPoint") or it.get("periodicBuyAveragePrice") or 0.0),
                        "buy_avg_price_rials": float(it.get("periodicBuyAveragePrice") or it.get("totalBuyAveragePrice") or 0.0),
                        "last_buy_date": str(it.get("date") or ""),
                        "persian_buy_date": str(it.get("persianDate") or ""),
                        "daily_bought_vol": int(it.get("dailyBoughtVolume") or 0),
                    }
                break
            else:
                time.sleep(0.35)
        except Exception:
            time.sleep(0.35)

    try:
        ports = fetch_bourseview_authenticated_portfolio()
        for p in ports:
            isin = str(p.get("isin") or "").strip()
            name = str(p.get("name") or "").strip()
            qty = int(p.get("count") or 0)
            p_type = str(p.get("type") or "").lower()
            if not isin or qty <= 0:
                continue
            if isin in IGNORED_PORTFOLIO_ISINS or any(k in name for k in IGNORED_SYMBOL_KEYWORDS) or (p_type == "fund" and isin.startswith("IRT3AVN")):
                if not any(isin in x for x in ignored_holdings_info):
                    ignored_holdings_info.append(f"{name or isin} ({isin}): {qty:,} واحد (پارک نقدینگی - معاف از فروش)")
                continue
            if isin not in portfolio_map:
                close_p = float(p.get("close") or p.get("vwap") or 0.0)
                portfolio_map[isin] = {
                    "symbol_isin": isin,
                    "symbol_name": name or isin,
                    "quantity": qty,
                    "breakeven_price_rials": close_p,
                    "buy_avg_price_rials": close_p,
                    "last_buy_date": "",
                    "persian_buy_date": "",
                    "daily_bought_vol": 0,
                }
            else:
                if not portfolio_map[isin].get("symbol_name") and name:
                    portfolio_map[isin]["symbol_name"] = name
    except Exception:
        pass

    if not portfolio_map and not perf_loaded:
        try:
            payload = {
                "sieveModel": {
                    "page": 1,
                    "pageSize": 100,
                    "filters": [{"column": "orderState", "operator": 9, "value": [5, 8]}],
                    "sort": {"column": "createDateTime", "dir": 1},
                },
                "searchTadbir": True,
            }
            r_rep = session.post(ORDER_REPORT_HISTORY_URL, data=json.dumps(payload).encode("utf-8"), headers=headers, timeout=5.0)
            if r_rep.status_code == 200 and r_rep.text and r_rep.text.strip().startswith("{"):
                recs = (r_rep.json() or {}).get("records") or []
                net_by_isin = {}
                for rec in sorted(recs, key=lambda x: str((x.get("orderReport") or {}).get("createDateTime") or "")):
                    rep = rec.get("orderReport") or {}
                    isin = str(rep.get("symbolIsin") or "").strip()
                    name = str(rep.get("symbolName") or "").strip()
                    side = int(rep.get("side") if rep.get("side") is not None else -1)
                    exec_q = int(rep.get("executedQuantity") or 0)
                    price = float(rep.get("price") or 0.0)
                    c_dt = str(rep.get("createDateTime") or "")
                    if not isin or exec_q <= 0:
                        continue
                    if isin in IGNORED_PORTFOLIO_ISINS or any(k in name for k in IGNORED_SYMBOL_KEYWORDS):
                        continue
                    st = net_by_isin.setdefault(isin, {"name": name or isin, "qty": 0, "last_price": price, "last_date": c_dt[:10]})
                    if name:
                        st["name"] = name
                    if side == 0:
                        st["qty"] += exec_q
                        if price > 0:
                            st["last_price"] = price
                        if c_dt:
                            st["last_date"] = c_dt[:10]
                    elif side == 1:
                        st["qty"] = max(0, st["qty"] - exec_q)
                for isin, st in net_by_isin.items():
                    if st["qty"] > 0:
                        portfolio_map[isin] = {
                            "symbol_isin": isin,
                            "symbol_name": st["name"],
                            "quantity": st["qty"],
                            "breakeven_price_rials": round(st["last_price"] * 1.0125, 2),
                            "buy_avg_price_rials": st["last_price"],
                            "last_buy_date": st["last_date"],
                            "persian_buy_date": "",
                            "daily_bought_vol": 0,
                        }
        except Exception:
            pass

    if ignored_holdings_info:
        print(f"[+] دارایی‌های پارک نقدینگی موجود در حساب (معاف از فروش سپر اول): {' | '.join(ignored_holdings_info)}")

    if not portfolio_map:
        return {}

    isins_list = list(portfolio_map.keys())
    live_snaps = {}
    try:
        r_md = session.post(MARKET_DATA_V2_URL, data=json.dumps(isins_list).encode("utf-8"), headers=headers, timeout=4.0)
        if r_md.status_code == 200 and r_md.text:
            arr = r_md.json() or []
            if isinstance(arr, list):
                for item in arr:
                    if isinstance(item, dict) and item.get("symbolIsin"):
                        live_snaps[str(item["symbolIsin"])] = item
    except Exception:
        pass

    active_sell_orders_by_isin = {}
    try:
        r_ord = session.get(ACTIVE_ORDERS_URL, headers=get_headers, timeout=4.0)
        if r_ord.status_code == 200 and r_ord.text:
            orders = (r_ord.json() or {}).get("orders") or []
            for o in orders:
                st_str = str(o.get("orderStateStr") or "")
                side = int(o.get("side") if o.get("side") is not None else -1)
                o_isin = str(o.get("symbolIsin") or "")
                if st_str in ("InMarket", "OnBoard", "OnSending", "PartiallyExecution") and side == 1:
                    active_sell_orders_by_isin[o_isin] = o
                if o_isin and o_isin not in portfolio_map and side == 0:
                    exec_q = int(o.get("executedQuantity") or 0)
                    if exec_q > 0:
                        p_ord = float(o.get("price") or 0.0)
                        portfolio_map[o_isin] = {
                            "symbol_isin": o_isin,
                            "symbol_name": str(o.get("symbolName") or o_isin),
                            "quantity": exec_q,
                            "breakeven_price_rials": round(p_ord * 1.0125, 2),
                            "buy_avg_price_rials": p_ord,
                            "last_buy_date": get_tehran_now().strftime("%Y-%m-%d"),
                            "persian_buy_date": "",
                            "daily_bought_vol": exec_q,
                        }
    except Exception:
        pass

    # استعلام موازی MarketSheet/all، symbol-info-data و کندل‌های روزانه برای تمام نمادهای پرتفوی
    def _enrich_one_symbol(isin):
        t_sess = _get_thread_local_session()
        info = portfolio_map[isin]
        snap = live_snaps.get(isin, {})
        high_allowed = int(snap.get("highAllowedPrice") or 0)
        low_allowed = int(snap.get("lowAllowedPrice") or 0)
        last_p = int(snap.get("lastTradedPrice") or snap.get("closingPrice") or 0)
        prev_close = int(snap.get("feeOfPreviousDaysClosingPrice") or snap.get("closingPrice") or last_p)
        best_buy_p = int(snap.get("bestBuyPrice") or 0)
        best_buy_q = int(snap.get("bestBuyQuantity") or 0)
        best_sell_p = int(snap.get("bestSellPrice") or 0)
        best_sell_q = int(snap.get("bestSellQuantity") or 0)

        try:
            r_ms0 = t_sess.get(MARKET_SHEET_ALL_URL_TPL.format(isin=isin), headers=get_headers, timeout=1.8)
            if r_ms0.status_code == 200 and r_ms0.text:
                ms0 = r_ms0.json() or {}
                b_sh0 = [x for x in (ms0.get("buySheets") or []) if isinstance(x, dict) and int(x.get("volume") or 0) > 0]
                s_sh0 = [x for x in (ms0.get("sellSheets") or []) if isinstance(x, dict) and int(x.get("volume") or 0) > 0]
                if b_sh0:
                    b_sh0.sort(key=lambda x: int(x.get("price") or 0), reverse=True)
                    best_buy_p = int(b_sh0[0].get("price") or 0)
                    best_buy_q = int(b_sh0[0].get("volume") or 0)
                else:
                    best_buy_p = 0
                    best_buy_q = 0
                if s_sh0:
                    s_sh0.sort(key=lambda x: int(x.get("price") or 0))
                    best_sell_p = int(s_sh0[0].get("price") or 0)
                    best_sell_q = int(s_sh0[0].get("volume") or 0)
                else:
                    best_sell_p = 0
                    best_sell_q = 0
        except Exception:
            pass

        def_bc, def_sc = get_default_commission_rates(isin)
        try:
            sell_comm = float(snap.get("sellRatio") or 0.0)
            if sell_comm <= 0 or sell_comm > 0.02:
                sell_comm = def_sc
        except Exception:
            sell_comm = def_sc

        vol_30_avg = 0
        base_vol = int(snap.get("baseVolume") or snap.get("baseVol") or 0)
        max_valid_buy_vol = int(snap.get("maxValidBuyVolume") or 0)
        try:
            r_si = t_sess.post(SYMBOL_INFO_DATA_URL, data=json.dumps({"isin": isin}).encode("utf-8"), headers=headers, timeout=3.0)
            if r_si.status_code == 200 and r_si.text:
                si = r_si.json() or {}
                vol_30_avg = int(si.get("volume30AVG") or si.get("volume90Avg") or 0)
                if not base_vol:
                    base_vol = int(si.get("baseVolume") or si.get("baseVol") or 0)
                if not max_valid_buy_vol:
                    max_valid_buy_vol = int(si.get("maxValidBuyVolume") or 0)
                if not high_allowed:
                    high_allowed = int(si.get("highAllowedPrice") or 0)
                if not prev_close:
                    prev_close = int(si.get("feeOfPreviousDaysClosingPrice") or si.get("closingPrice") or 0)
        except Exception:
            pass

        hist = fetch_symbol_multi_day_history(t_sess, headers, isin)
        consec_bq_days = hist["consecutive_buy_queue_days"]
        streak_ret_pct = hist["streak_cumulative_return_pct"]
        avg_daily_vol_20d = int(hist.get("avg_daily_vol_20d") or 0)
        min_real_queue_vol, min_real_queue_val_tomans, min_real_queue_basis = compute_floating_min_buy_queue_threshold(
            isin=isin,
            vol_30_avg=vol_30_avg,
            avg_daily_vol_20d=avg_daily_vol_20d,
            base_vol=base_vol,
            max_valid_buy_vol=max_valid_buy_vol,
            user_qty=info["quantity"],
            high_allowed=high_allowed,
        )

        breakeven = float(info.get("breakeven_price_rials") or 0.0)
        ref_curr_price = float(last_p or prev_close or high_allowed or breakeven)
        if breakeven <= 0 and ref_curr_price > 0:
            breakeven = ref_curr_price
            info["breakeven_price_rials"] = breakeven

        user_profit_pct = ((ref_curr_price - breakeven) / breakeven) * 100.0 if breakeven > 0 else 0.0

        competing_sell_init = best_sell_q if (0 < best_sell_p <= high_allowed and best_sell_q > 0) else 0
        has_strong_net_bq = (
            best_buy_p > 0
            and high_allowed > 0
            and best_buy_p == high_allowed
            and best_buy_q > max(info["quantity"] * 2, competing_sell_init * 3)
        )

        # معیار خالص و بدون وابستگی بیرونی: صرفاً وجود زنجیره واقعی صف خرید بدون ریزش از روز(های) قبل
        is_prior_buy_queue_streak = consec_bq_days >= 1
        classification_reasons = []
        if consec_bq_days >= 1:
            classification_reasons.append(
                f"{consec_bq_days} روز متوالی صف خرید واقعی بدون ریزش (بازدهی سلسله صف: +{streak_ret_pct:.2f}%)"
            )
        if has_strong_net_bq:
            classification_reasons.append(
                f"قفل در صف خرید سقف روزانه ({best_buy_q:,} سهم @ {best_buy_p:,} ریال)"
            )

        init_state_code = str(snap.get("stateCode") or snap.get("symbolState") or "A").strip().upper()
        init_state_title, init_state_color, init_open_cont, _ = decode_symbol_state_code(init_state_code)

        return isin, {
            "state_code": init_state_code,
            "state_title_fa": init_state_title,
            "state_color": init_state_color,
            "is_open_continuous": init_open_cont,
            "high_allowed_price_rials": high_allowed,
            "low_allowed_price_rials": low_allowed,
            "last_traded_price_rials": last_p,
            "prev_close_price_rials": prev_close,
            "best_buy_price_rials": best_buy_p,
            "best_buy_quantity": best_buy_q,
            "best_sell_price_rials": best_sell_p,
            "best_sell_quantity": best_sell_q,
            "sell_commission_rate": sell_comm,
            "volume_30_avg": vol_30_avg,
            "avg_daily_vol_20d": avg_daily_vol_20d,
            "base_vol": base_vol,
            "max_valid_buy_vol": max_valid_buy_vol,
            "min_real_queue_vol": min_real_queue_vol,
            "min_real_queue_val_tomans": min_real_queue_val_tomans,
            "min_real_queue_basis": min_real_queue_basis,
            "user_unrealized_profit_pct": round(user_profit_pct, 2),
            "consecutive_buy_queue_days": consec_bq_days,
            "streak_cumulative_return_pct": streak_ret_pct,
            "recent_days_summary": hist["recent_days_summary"],
            "is_prior_buy_queue_streak": is_prior_buy_queue_streak,
            # حفظ کلید زیر صرفاً جهت سازگاری با ستون CSV و گزارش‌های قبلی:
            "is_sarkhati_stock": is_prior_buy_queue_streak,
            "sarkhati_detection_reason": (
                " + ".join(classification_reasons)
                if classification_reasons
                else "سهم عادی پرتفوی (بدون صف خرید بدون ریزش در روز معاملاتی قبل)"
            ),
            "has_active_real_sell_order": isin in active_sell_orders_by_isin,
        }

    futs = [_SHARED_POLL_EXECUTOR.submit(_enrich_one_symbol, isin) for isin in portfolio_map.keys()]
    for fut in concurrent.futures.as_completed(futs, timeout=25.0):
        try:
            isin_done, upd = fut.result()
            portfolio_map[isin_done].update(upd)
        except Exception:
            pass

    return portfolio_map


def print_startup_portfolio_report(portfolio_map):
    streak_cnt = sum(1 for v in portfolio_map.values() if v.get("is_prior_buy_queue_streak"))
    normal_cnt = len(portfolio_map) - streak_cnt
    print(
        f"\n{'='*92}\n"
        f"=== گزارش شناسایی خودکار پرتفوی بر مبنای «صف خرید واقعی بدون ریزش» (کل: {len(portfolio_map)} نماد | دارای صف روز قبل: {streak_cnt} | عادی: {normal_cnt}) ===\n"
        f"{'='*92}"
    )
    if not portfolio_map:
        print(" [!] هیچ سهم فعالی (به جز صندوق‌های پارک نقدینگی مثل آوند) در پرتفوی یافت نشد.")
        print("=" * 92)
        return

    # مرتب‌سازی نمایشی: ابتدا سهام دارای بیشترین روزهای صف خرید بدون ریزش، سپس سهام عادی
    ordered = sorted(
        portfolio_map.items(),
        key=lambda kv: (kv[1].get("consecutive_buy_queue_days", 0), kv[1].get("streak_cumulative_return_pct", 0.0)),
        reverse=True,
    )
    for idx, (isin, info) in enumerate(ordered, start=1):
        mode_badge = (
            f"🔥 صف خرید واقعی بدون ریزش ({info['consecutive_buy_queue_days']} روز متوالی — پایش از 08:45 + لایه ۵ فعال)"
            if info.get("is_prior_buy_queue_streak")
            else "🛡️ سهم عادی پرتفوی (پایش صرفاً در صورت قفل شدن در صف خرید امروز — بدون لایه ۵)"
        )
        print(
            f" [{idx}] نماد: {info['symbol_name']} ({isin}) | وضعیت نماد: {info.get('state_title_fa', 'مجاز')} (کد: {info.get('state_code', 'A')}) | تعداد دارایی: {info['quantity']:,} سهم\n"
            f"     - قیمت سر‌به‌سر (با کارمزد): {int(info['breakeven_price_rials']):,} ریال | آخرین قیمت: {info['last_traded_price_rials']:,} ریال | سقف مجاز امروز: {info['high_allowed_price_rials']:,} ریال\n"
            f"     - سود تحقق‌نیافته کاربر: {info['user_unrealized_profit_pct']:+.2f}% | روزهای متوالی صف خرید بدون ریزش: {info['consecutive_buy_queue_days']} روز (رشد سلسله صف: +{info['streak_cumulative_return_pct']:.2f}%)\n"
            f"     - کندل‌های روزهای اخیر: {info['recent_days_summary'] or 'نامشخص'}\n"
            f"     - آستانه شناور صف خرید واقعی این سهم: {info.get('min_real_queue_vol', 0):,} سهم (~{info.get('min_real_queue_val_tomans', 0):,} تومان) [{info.get('min_real_queue_basis', 'شناور')}]\n"
            f"     - وضعیت فعلی تابلو: خرید {info['best_buy_quantity']:,} سهم @ {info['best_buy_price_rials']:,} ریال | فروش {info['best_sell_quantity']:,} سهم @ {info['best_sell_price_rials']:,} ریال\n"
            f"     - طبقه‌بندی نگهبان: {mode_badge}\n"
            f"     - توضیح: {info['sarkhati_detection_reason']}"
        )
        if idx < len(ordered):
            print(" " + "-" * 88)
    print("=" * 92)


# ==============================================================================
# ۶. موتور رهگیری موازی و لحظه‌ای صف خرید و ماتریس ۵ لایه‌ای
# ==============================================================================
class BuyQueueShieldTracker:
    """
    رهگیری نیم‌ثانیه‌ای وضعیت صف خرید، معاملات واقعی، سرعت و شتاب حذف سفارش‌ها
    و اجرای ماتریس ۵ لایه‌ای در حالت ۱۰۰٪ صوری روی کل پرتفوی بدون تداخل بین سهام صف‌دار و عادی.
    """

    def __init__(self, portfolio_map, sim_state):
        self.portfolio_map = portfolio_map
        self.sim_state = sim_state
        self.trackers = {}
        self.last_deep_telemetry_ts = {}
        self.last_normal_sheet_ts = {}

        for isin, info in portfolio_map.items():
            is_prior_streak = bool(info.get("is_prior_buy_queue_streak", False))
            self.trackers[isin] = {
                "isin": isin,
                "name": info["symbol_name"],
                "user_qty": int(info["quantity"]),
                "breakeven_price": float(info["breakeven_price_rials"]),
                "sell_comm_rate": float(info["sell_commission_rate"]),
                "is_prior_buy_queue_streak": is_prior_streak,
                # حفظ کلید هم‌نام برای سازگاری خروجی CSV (هرگز در طول روز برای سهم عادی به True تغییر نمی‌کند!)
                "is_sarkhati_stock": is_prior_streak,
                "sarkhati_reason": str(info["sarkhati_detection_reason"]),
                "consec_bq_days": int(info["consecutive_buy_queue_days"]),
                "streak_ret_pct": float(info["streak_cumulative_return_pct"]),
                "premarket_peak_queue_vol": 0,
                "premarket_peak_time": "",
                # تله‌متری فاز ۱: پایش فروش دقیقاً هم‌قیمت صف خرید در پیش‌گشایش (۰۸:۴۵ تا ۰۹:۰۰ — فقط رصد و لاگ، بدون شلیک مستقل)
                "pm_last_queue_price": 0,
                "pm_last_buy_q": 0,
                "pm_last_sell_at_q_vol": 0,
                "pm_last_sell_at_q_cnt": 0,
                "pm_last_sell_to_buy_pct": 0.0,
                "pm_last_sell_growth_15s_vol": 0,
                "pm_last_sell_growth_15s_pct": 0.0,
                "pm_pre_cutoff_peak_sell_at_q_vol": 0,
                "pm_pre_cutoff_peak_sell_to_buy_pct": 0.0,
                "pm_pre_cutoff_peak_sell_time": "",
                "pm_peak_sell_at_q_vol": 0,
                "pm_peak_sell_at_q_cnt": 0,
                "pm_peak_sell_to_buy_pct": 0.0,
                "pm_peak_sell_time": "",
                "pm_max_sell_growth_15s_vol": 0,
                "pm_max_sell_growth_15s_pct": 0.0,
                "pm_sell_last_log_ts": 0.0,
                "pm_sell_last_logged_ratio_pct": 0.0,
                "min_real_queue_vol": int(info.get("min_real_queue_vol") or max(int(info["quantity"]) * 5, 1)),
                "min_real_queue_val_tomans": int(info.get("min_real_queue_val_tomans") or 0),
                "min_real_queue_basis": str(info.get("min_real_queue_basis") or "شناور"),
                "seen_buy_queue_today": False,
                "normal_queue_sustain_since_ts": None,
                "continuous_session_initialized": False,
                "peak_buy_queue_vol": 0,
                "peak_buy_queue_time": "",
                "traded_vol_at_peak": 0,
                "history_samples": [],
                "queue_lost_since_ts": None,
                "fake_cancel_ignored_count": 0,
                "state_code": str(info.get("state_code") or "A"),
                "state_title_fa": str(info.get("state_title_fa") or "مجاز (باز)"),
                "is_halted_or_closed": not bool(info.get("is_open_continuous", True)),
                "halt_reason": "",
                "halt_logged_flag": False,
                "market_maker_vol_logged": 0,
                "ind_buy_power": 1.0,
                "ins_sell_vol": 0,
                "ind_buy_vol": 0,
                "ind_buy_num": 0,
                "ind_sell_vol": 0,
                "ind_sell_num": 0,
            }

    def select_isins_for_live_sheet(self, items_by_isin, now_ts):
        """
        انتخاب هوشمند نمادهایی که به استعلام لحظه‌ای MarketSheet/all نیاز دارند:
        - همه سهام دارای سابقه صف خرید بدون ریزش، سهام قفل‌شده در صف امروز، سیگنال‌های خارج‌شده امروز
          و هر سهمی که قیمت خرید یا آخرین معامله‌اش به ۱٪ سقف روزانه نزدیک شده باشد (هر ۰.۵ ثانیه).
        - سهام کاملاً عادی و دور از سقف فقط هر ۵ ثانیه یک‌بار (جهت حفظ سرعت ۰.۵ ثانیه‌ای روی ۲۰+ نماد).
        """
        exited_map = self.sim_state.get("today_signals_by_isin") or {}
        urgent_isins = []
        for isin, tr in self.trackers.items():
            if tr.get("is_halted_or_closed") and isin not in items_by_isin:
                continue
            item = items_by_isin.get(isin) or {}
            high_p = int(item.get("highAllowedPrice") or self.portfolio_map[isin].get("high_allowed_price_rials") or 0)
            best_buy_p = int(item.get("bestBuyPrice") or item.get("topBuyPrice") or 0)
            last_p = int(item.get("lastTradedPrice") or 0)
            near_ceiling = high_p > 0 and (best_buy_p >= int(high_p * 0.99) or last_p >= int(high_p * 0.99))

            if (
                tr["is_prior_buy_queue_streak"]
                or tr["seen_buy_queue_today"]
                or (isin in exited_map)
                or near_ceiling
            ):
                urgent_isins.append(isin)
            else:
                if (now_ts - self.last_normal_sheet_ts.get(isin, 0.0)) >= NORMAL_STOCK_SHEET_REFRESH_SEC:
                    self.last_normal_sheet_ts[isin] = now_ts
                    urgent_isins.append(isin)
        return urgent_isins

    def overlay_live_sheets_parallel(self, headers, items_by_isin, target_isins):
        """دریافت موازی و بدون تکرار MarketSheet/all برای نمادهای منتخب (بدون فریز حلقه ۰.۵ ثانیه‌ای)"""
        if not target_isins:
            return
        get_h = {k: v for k, v in headers.items() if k.lower() != "content-type"}

        def _fetch_sheet(isin_k):
            try:
                r = _get_thread_local_session().get(
                    MARKET_SHEET_ALL_URL_TPL.format(isin=isin_k),
                    headers=get_h,
                    timeout=0.9,
                )
                if r.status_code == 200 and r.text:
                    return isin_k, (r.json() or {})
            except Exception:
                pass
            return isin_k, None

        futs = [_SHARED_POLL_EXECUTOR.submit(_fetch_sheet, isin_k) for isin_k in target_isins]
        try:
            for fut in concurrent.futures.as_completed(futs, timeout=1.2):
                try:
                    isin_k, ms_live = fut.result()
                    if not isinstance(ms_live, dict) or isin_k not in items_by_isin:
                        continue
                    item = items_by_isin[isin_k]
                    b_sh = [x for x in (ms_live.get("buySheets") or []) if isinstance(x, dict) and int(x.get("volume") or 0) > 0]
                    s_sh = [x for x in (ms_live.get("sellSheets") or []) if isinstance(x, dict) and int(x.get("volume") or 0) > 0]
                    if b_sh:
                        b_sh.sort(key=lambda x: int(x.get("price") or 0), reverse=True)
                        item["bestBuyPrice"] = int(b_sh[0].get("price") or 0)
                        item["bestBuyQuantity"] = int(b_sh[0].get("volume") or 0)
                        if isin_k in self.trackers:
                            self.trackers[isin_k]["market_maker_vol_logged"] = int(b_sh[0].get("marketMaker") or 0)
                    else:
                        item["bestBuyPrice"] = 0
                        item["bestBuyQuantity"] = 0
                    high_p_ref = int(
                        item.get("highAllowedPrice")
                        or self.portfolio_map.get(isin_k, {}).get("high_allowed_price_rials")
                        or 0
                    )
                    queue_p_now = int(item.get("bestBuyPrice") or 0)
                    item["_sellAtBuyQueuePrice"] = queue_p_now
                    if s_sh:
                        s_sh.sort(key=lambda x: int(x.get("price") or 0))
                        item["bestSellPrice"] = int(s_sh[0].get("price") or 0)
                        item["bestSellQuantity"] = int(s_sh[0].get("volume") or 0)
                        if high_p_ref > 0:
                            item["_competingSellTotal"] = sum(
                                int(x.get("volume") or 0)
                                for x in s_sh
                                if 0 < int(x.get("price") or 0) <= high_p_ref
                            )
                        if queue_p_now > 0:
                            same_p_sells = [x for x in s_sh if int(x.get("price") or 0) == queue_p_now]
                            item["_sellAtBuyQueueVol"] = sum(int(x.get("volume") or 0) for x in same_p_sells)
                            item["_sellAtBuyQueueCount"] = sum(
                                int(x.get("count") or x.get("number") or x.get("orderCount") or 1)
                                for x in same_p_sells
                            )
                        else:
                            item["_sellAtBuyQueueVol"] = 0
                            item["_sellAtBuyQueueCount"] = 0
                    else:
                        item["bestSellPrice"] = 0
                        item["bestSellQuantity"] = 0
                        item["_competingSellTotal"] = 0
                        item["_sellAtBuyQueueVol"] = 0
                        item["_sellAtBuyQueueCount"] = 0
                except Exception:
                    pass
        except Exception:
            pass

    def update_deep_telemetry_batch_parallel(self, headers, active_isins):
        """
        استعلام موازی حقیقی/حقوقی صرفاً برای نمادهای فعالِ در نوبت ۲ ثانیه‌ای
        (فراخوانی تکراری MarketSheet/all که در نسخه ۲.۱ باعث کندی شدید می‌شد کاملاً حذف شد).
        """
        now_ts = time.time()
        due_isins = [
            isin for isin in active_isins
            if isin in self.trackers
            and not self.trackers[isin].get("is_halted_or_closed")
            and (now_ts - self.last_deep_telemetry_ts.get(isin, 0.0)) >= DEEP_TELEMETRY_INTERVAL_SEC
        ]
        if not due_isins:
            return
        for isin in due_isins:
            self.last_deep_telemetry_ts[isin] = now_ts

        get_headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}

        def _fetch_ii(isin):
            tr = self.trackers.get(isin)
            if not tr:
                return
            t_sess = _get_thread_local_session()
            try:
                updated_from_3s = False
                r_iit = t_sess.post(
                    IND_INST_TRADE_POST_URL,
                    data=json.dumps({"isin": isin}).encode("utf-8"),
                    headers=headers,
                    timeout=1.0,
                )
                if r_iit.status_code == 200 and r_iit.text:
                    dt_ii = r_iit.json() or {}
                    if isinstance(dt_ii, dict):
                        ib_v = int(dt_ii.get("indBuyVolume") or 0)
                        ib_n = int(dt_ii.get("indBuyNumber") or 0)
                        is_v = int(dt_ii.get("indSellVolume") or 0)
                        is_n = int(dt_ii.get("indSellNumber") or 0)
                        ins_s_v = int(dt_ii.get("insSellVolume") or 0)
                        if ib_v > 0 and ib_n > 0 and is_v > 0 and is_n > 0:
                            tr["ind_buy_power"] = round((ib_v / float(ib_n)) / (is_v / float(is_n)), 2)
                        tr["ins_sell_vol"] = ins_s_v
                        tr["ind_buy_vol"] = ib_v
                        tr["ind_buy_num"] = ib_n
                        tr["ind_sell_vol"] = is_v
                        tr["ind_sell_num"] = is_n
                        updated_from_3s = True
                if not updated_from_3s:
                    r_ii = t_sess.get(IND_INST_ORBIS_URL_TPL.format(isin=isin), headers=get_headers, timeout=1.1)
                    if r_ii.status_code != 200 or not r_ii.text:
                        r_ii = t_sess.get(BV_STOCK_IND_INST_URL_TPL.format(isin=isin), headers=get_headers, timeout=1.1)
                    if r_ii.status_code == 200 and r_ii.text:
                        d = r_ii.json() or {}
                        if isinstance(d, list) and d:
                            d = d[0]
                        if isinstance(d, dict):
                            buy_per = float(d.get("buyPerInd") or 0.0)
                            sell_per = float(d.get("sellPerInd") or 0.0)
                            raw_pow = float(d.get("indBuyPow") or 1.0)
                            if sell_per > 0 and buy_per > 0:
                                tr["ind_buy_power"] = round(buy_per / sell_per, 2)
                            else:
                                tr["ind_buy_power"] = round(raw_pow if raw_pow < 50.0 else (raw_pow / 100.0), 2)
                            tr["ins_sell_vol"] = int(d.get("insSellVol") or 0)
                            tr["bid_pressure"] = float(d.get("bidPres") or 0.0)
            except Exception:
                pass

        futs = [_SHARED_POLL_EXECUTOR.submit(_fetch_ii, isin) for isin in due_isins]
        try:
            concurrent.futures.wait(futs, timeout=1.3)
        except Exception:
            pass

    def process_snapshot_and_evaluate(self, isin, snap, now_ir):
        tr = self.trackers.get(isin)
        if not tr:
            return None

        now_ts = time.time()
        now_str = now_ir.strftime("%H:%M:%S")
        now_ms_str = now_ir.strftime("%H:%M:%S.%f")[:-3]

        high_p = int(snap.get("highAllowedPrice") or self.portfolio_map[isin].get("high_allowed_price_rials") or 0)
        best_buy_p = int(snap.get("bestBuyPrice") or snap.get("topBuyPrice") or 0)
        best_buy_q = int(snap.get("bestBuyQuantity") or snap.get("topBuyVolume") or 0)
        best_sell_p = int(snap.get("bestSellPrice") or snap.get("topSellPrice") or 0)
        best_sell_q = int(snap.get("bestSellQuantity") or snap.get("topSellVolume") or 0)
        last_p = int(snap.get("lastTradedPrice") or snap.get("closingPrice") or 0)
        close_p = int(snap.get("closingPrice") or last_p or 0)
        traded_vol = int(snap.get("totalNumberOfSharesTraded") or 0)

        if high_p <= 0:
            return None

        raw_state_code = str(
            snap.get("stateCode")
            or snap.get("symbolState")
            or self.portfolio_map[isin].get("state_code")
            or "A"
        ).strip().upper()
        state_title_fa, _, is_open_cont, is_open_pm = decode_symbol_state_code(raw_state_code)
        tr["state_code"] = raw_state_code
        tr["state_title_fa"] = state_title_fa

        is_in_premarket_window = (PREMARKET_START_TIME_STR <= now_str < CONTINUOUS_START_TIME_STR)
        is_in_continuous_window = (CONTINUOUS_START_TIME_STR <= now_str <= MARKET_CLOSE_TIME_STR)

        explicit_state_halted = (
            (is_in_continuous_window and not is_open_cont)
            or (is_in_premarket_window and not is_open_pm)
            or (not is_in_continuous_window and not is_in_premarket_window and raw_state_code.startswith("I"))
        )

        prev_hist = tr["history_samples"]
        prev_traded_vol = prev_hist[-1]["traded_vol"] if prev_hist else traded_vol
        delta_traded_now = max(0, traded_vol - prev_traded_vol)
        had_active_board_before = (
            tr["peak_buy_queue_vol"] > 0
            or tr["premarket_peak_queue_vol"] > 0
            or bool(prev_hist and (prev_hist[-1]["raw_buy_q"] > 0 or prev_hist[-1]["sell_q"] > 0))
        )
        order_book_purged_by_halt = (
            best_buy_p == 0
            and best_buy_q == 0
            and best_sell_p == 0
            and best_sell_q == 0
            and delta_traded_now == 0
            and (had_active_board_before or is_in_continuous_window)
        )

        if explicit_state_halted or order_book_purged_by_halt:
            tr["is_halted_or_closed"] = True
            tr["queue_lost_since_ts"] = None
            if explicit_state_halted:
                tr["halt_reason"] = f"وضعیت نماد بسته/متوقف است ({state_title_fa} — stateCode={raw_state_code})"
            else:
                tr["halt_reason"] = (
                    "توقف آنی نماد توسط ناظر بازار (تخلیه کامل مظنه‌های خرید و فروش 0@0 بدون معامله)"
                )
            if not tr.get("halt_logged_flag") and (is_in_premarket_window or is_in_continuous_window):
                print(
                    f"\n[⏸️ تشخیص توقف/بسته شدن نماد توسط ناظر بازار] {tr['name']} ({isin}) در ساعت {now_ms_str}\n"
                    f"   - علت: {tr['halt_reason']}\n"
                    f"   - اقدام نگهبان: تعلیق هوشمند شلیک فروش (جلوگیری از اشتباه گرفتن بسته شدن نماد با ریزش صف خرید)"
                )
                tr["halt_logged_flag"] = True
            return None
        else:
            if tr.get("is_halted_or_closed"):
                if tr.get("halt_logged_flag") and (best_buy_q > 0 or best_sell_q > 0):
                    print(
                        f"\n[▶️ بازگشایی مجدد نماد در بازار] {tr['name']} ({isin}) در ساعت {now_ms_str} | وضعیت: {state_title_fa} ({raw_state_code}) -> ازسرگیری پایش ۵ لایه‌ای"
                    )
                tr["is_halted_or_closed"] = False
                tr["halt_reason"] = ""
                tr["halt_logged_flag"] = False
                tr["queue_lost_since_ts"] = None

        raw_competing_sell_q = best_sell_q if (0 < best_sell_p <= high_p and best_sell_q > 0) else 0
        sheet_competing_sell_q = snap.get("_competingSellTotal")
        competing_sell_q = (
            max(raw_competing_sell_q, int(sheet_competing_sell_q))
            if sheet_competing_sell_q is not None
            else raw_competing_sell_q
        )
        net_ceiling_buy_q = max(0, best_buy_q - competing_sell_q) if best_buy_p == high_p else 0
        # در حراج پیش‌گشایش (۰۸:۴۵ تا ۰۹:۰۰) سفارش‌ها تا رأس ۰۹:۰۰ مچ نمی‌شوند و فروشنده زیر سقف (مثلاً ۵۰ سهم روی کف)
        # صف خرید میلیونی را باطل نمی‌کند؛ ملاک حراج پیش‌گشایش صرفاً خالص تقاضای سقف و نسبت تسلط خرید بر کل عرضه است.
        # در بازار پیوسته نیز فروشنده زیر سقف فقط زمانی صف را باطل می‌کند که سفارش خرید سقف از بین رفته باشد یا حجم عرضه معنادار باشد.
        has_sub_ceiling_seller = (
            is_in_continuous_window
            and (0 < best_sell_p < high_p and best_sell_q > 0)
            and (best_buy_p < high_p or best_sell_q >= max(tr["user_qty"], int(best_buy_q * 0.05)))
        )

        # تشخیص یکپارچه و بدون پرش آستانه برای قفل بودن صف خرید در سقف (فروشنده خارج از دامنه best_sell_p > high_p هرگز صف را باطل نمی‌کند)
        is_locked_buy_queue = (
            best_buy_p == high_p
            and net_ceiling_buy_q > 0
            and (not has_sub_ceiling_seller)
            and (
                competing_sell_q == 0
                or best_buy_q > max(int(competing_sell_q * BUY_QUEUE_DOMINANCE_RATIO), tr["user_qty"] * 3)
            )
        )

        # استخراج حجم و تعداد سفارش‌های فروش دقیقاً هم‌قیمت صف خرید (best_buy_p)
        if best_buy_p > 0 and best_buy_q > 0:
            if snap.get("_sellAtBuyQueueVol") is not None and int(snap.get("_sellAtBuyQueuePrice") or 0) == best_buy_p:
                sell_at_q_vol = int(snap.get("_sellAtBuyQueueVol") or 0)
                sell_at_q_cnt = int(snap.get("_sellAtBuyQueueCount") or 0)
            elif best_sell_p == best_buy_p and best_sell_q > 0:
                sell_at_q_vol = best_sell_q
                sell_at_q_cnt = 1
            else:
                sell_at_q_vol = 0
                sell_at_q_cnt = 0
        else:
            sell_at_q_vol = 0
            sell_at_q_cnt = 0

        sample = {
            "ts": now_ts,
            "time_str": now_ms_str,
            "buy_q": net_ceiling_buy_q if is_locked_buy_queue else 0,
            "raw_buy_q": best_buy_q,
            "buy_p": best_buy_p,
            "sell_q": best_sell_q,
            "sell_p": best_sell_p,
            "sell_at_queue_vol": sell_at_q_vol,
            "sell_at_queue_cnt": sell_at_q_cnt,
            "last_p": last_p,
            "close_p": close_p,
            "traded_vol": traded_vol,
            "high_p": high_p,
        }
        hist = tr["history_samples"]
        hist.append(sample)
        while len(hist) > 80 and (now_ts - hist[0]["ts"]) > 25.0:
            hist.pop(0)

        exited_signals = self.sim_state.get("today_signals_by_isin", {})
        if isin in exited_signals:
            self._update_post_exit_monitoring(isin, exited_signals[isin], sample, is_locked_buy_queue, tr, now_ts, now_ms_str)
            return None

        # بخش الف: پایش ویژه پیش‌گشایش (08:45:00 تا 08:59:59) — صرفاً برای سهام دارای صف خرید بدون ریزش از روز قبل
        if PREMARKET_START_TIME_STR <= now_str < CONTINUOUS_START_TIME_STR:
            if is_locked_buy_queue and net_ceiling_buy_q > tr["premarket_peak_queue_vol"]:
                tr["premarket_peak_queue_vol"] = net_ceiling_buy_q
                tr["premarket_peak_time"] = now_ms_str

            # تله‌متری فاز ۱: پایش و ثبت سفارش‌های فروش دقیقاً هم‌قیمت صف خرید (در کل بازه 08:45 تا 09:00، بدون شلیک مستقل)
            if best_buy_p > 0 and best_buy_q > 0:
                sell_to_buy_pct = (sell_at_q_vol / float(best_buy_q)) * 100.0
                s_15s = self._get_sample_ago(hist, now_ts, 15.0)
                if s_15s is not None and (5.0 <= (now_ts - s_15s["ts"]) <= 25.0) and int(s_15s.get("buy_p") or 0) == best_buy_p:
                    sell_g15_vol = sell_at_q_vol - int(s_15s.get("sell_at_queue_vol") or 0)
                    sell_g15_pct = (sell_g15_vol / float(best_buy_q)) * 100.0
                else:
                    sell_g15_vol = 0
                    sell_g15_pct = 0.0

                tr["pm_last_queue_price"] = best_buy_p
                tr["pm_last_buy_q"] = best_buy_q
                tr["pm_last_sell_at_q_vol"] = sell_at_q_vol
                tr["pm_last_sell_at_q_cnt"] = sell_at_q_cnt
                tr["pm_last_sell_to_buy_pct"] = round(sell_to_buy_pct, 2)
                tr["pm_last_sell_growth_15s_vol"] = sell_g15_vol
                tr["pm_last_sell_growth_15s_pct"] = round(sell_g15_pct, 2)

                if sell_at_q_vol > tr["pm_peak_sell_at_q_vol"]:
                    tr["pm_peak_sell_at_q_vol"] = sell_at_q_vol
                    tr["pm_peak_sell_at_q_cnt"] = sell_at_q_cnt
                    tr["pm_peak_sell_time"] = now_ms_str
                if sell_to_buy_pct > tr["pm_peak_sell_to_buy_pct"]:
                    tr["pm_peak_sell_to_buy_pct"] = round(sell_to_buy_pct, 2)
                if sell_g15_vol > tr["pm_max_sell_growth_15s_vol"]:
                    tr["pm_max_sell_growth_15s_vol"] = sell_g15_vol
                if sell_g15_pct > tr["pm_max_sell_growth_15s_pct"]:
                    tr["pm_max_sell_growth_15s_pct"] = round(sell_g15_pct, 2)

                if now_str < PREMARKET_ORDER_LOCK_CUTOFF_STR:
                    if sell_at_q_vol > tr["pm_pre_cutoff_peak_sell_at_q_vol"]:
                        tr["pm_pre_cutoff_peak_sell_at_q_vol"] = sell_at_q_vol
                        tr["pm_pre_cutoff_peak_sell_time"] = now_ms_str
                    if sell_to_buy_pct > tr["pm_pre_cutoff_peak_sell_to_buy_pct"]:
                        tr["pm_pre_cutoff_peak_sell_to_buy_pct"] = round(sell_to_buy_pct, 2)

                if tr["is_prior_buy_queue_streak"] or sell_at_q_vol > 0:
                    self.sim_state.setdefault("premarket_sell_telemetry_today", {})[isin] = {
                        "symbol_name": tr["name"],
                        "is_prior_buy_queue_streak": tr["is_prior_buy_queue_streak"],
                        "queue_price_rials": best_buy_p,
                        "last_buy_queue_vol": best_buy_q,
                        "last_sell_at_queue_vol": sell_at_q_vol,
                        "last_sell_at_queue_cnt": sell_at_q_cnt,
                        "last_sell_to_buy_pct": round(sell_to_buy_pct, 2),
                        "pre_cutoff_peak_sell_vol": tr["pm_pre_cutoff_peak_sell_at_q_vol"],
                        "pre_cutoff_peak_sell_to_buy_pct": tr["pm_pre_cutoff_peak_sell_to_buy_pct"],
                        "pre_cutoff_peak_sell_time": tr["pm_pre_cutoff_peak_sell_time"],
                        "full_pm_peak_sell_vol": tr["pm_peak_sell_at_q_vol"],
                        "full_pm_peak_sell_cnt": tr["pm_peak_sell_at_q_cnt"],
                        "full_pm_peak_sell_to_buy_pct": tr["pm_peak_sell_to_buy_pct"],
                        "full_pm_peak_sell_time": tr["pm_peak_sell_time"],
                        "max_sell_growth_15s_vol": tr["pm_max_sell_growth_15s_vol"],
                        "max_sell_growth_15s_pct": tr["pm_max_sell_growth_15s_pct"],
                        "updated_at": now_ms_str,
                    }

                if (
                    tr["is_prior_buy_queue_streak"]
                    and sell_at_q_vol > 0
                    and (
                        sell_to_buy_pct >= PREMARKET_SELL_AT_QUEUE_LOG_RATIO_PCT
                        or sell_g15_pct >= PREMARKET_SELL_AT_QUEUE_LOG_GROWTH_15S_PCT
                    )
                ):
                    cooldown_ok = (now_ts - float(tr["pm_sell_last_log_ts"])) >= PREMARKET_SELL_AT_QUEUE_LOG_COOLDOWN_SEC
                    ratio_jump_ok = sell_to_buy_pct >= (float(tr["pm_sell_last_logged_ratio_pct"]) + 5.0)
                    if cooldown_ok or ratio_jump_ok:
                        tr["pm_sell_last_log_ts"] = now_ts
                        tr["pm_sell_last_logged_ratio_pct"] = sell_to_buy_pct
                        win_lbl = "بازه قفل 08:55-09:00" if now_str >= PREMARKET_ORDER_LOCK_CUTOFF_STR else "پیش از مرز 08:54:30"
                        print(
                            f"  [📊 پایش فروش هم‌قیمت صف خرید | {win_lbl}] {tr['name']} ({isin}) @ {now_ms_str} | "
                            f"قیمت صف: {best_buy_p:,} ریال | فروش هم‌قیمت: {sell_at_q_vol:,} سهم ({sell_at_q_cnt} سفارش) "
                            f"در برابر صف خرید {best_buy_q:,} سهم (نسبت: {sell_to_buy_pct:.2f}% | رشد ۱۵ث: {sell_g15_vol:+,} سهم / {sell_g15_pct:+.2f}%)"
                        )

            if not tr["is_prior_buy_queue_streak"]:
                return None

            pm_peak = tr["premarket_peak_queue_vol"]
            pm_min_real_q = int(tr.get("min_real_queue_vol") or max(tr["user_qty"] * 5, 1))

            # قانون بورس: از 08:55:00 تا 09:00:00 امکان حذف یا ویرایش سفارش وجود ندارد!
            # بنابراین پس از 08:54:30 (۳۰ ثانیه حاشیه امنیت قبل از قفل سفارش‌ها) هیچ سفارش فروشی در پیش‌گشایش ثبت نمی‌شود
            # تا سرمایه کاربر بدون امکان ویرایش در حراج بازگشایی قفل نشود؛ در صورت ریزش صف، خروج در رأس 09:00 انجام می‌شود.
            if now_str >= PREMARKET_ORDER_LOCK_CUTOFF_STR:
                tr["queue_lost_since_ts"] = None
                return None

            # ۱) حالت پشتیبان نبود صف خالص پیش از قفل شدن سفارش‌ها (08:53:30 تا 08:54:30 با ۴ ثانیه تأیید مداوم)
            if now_str >= PREMARKET_SETTLE_TIME_STR and (not is_locked_buy_queue or best_buy_p < high_p):
                if tr["queue_lost_since_ts"] is None:
                    tr["queue_lost_since_ts"] = now_ts
                elif (now_ts - tr["queue_lost_since_ts"]) >= PREMARKET_FAILSAFE_CONFIRM_SEC:
                    target_order_p = best_buy_p if (best_buy_p > 0 and best_buy_p < high_p) else high_p
                    return self._trigger_simulated_exit(
                        isin=isin,
                        tr=tr,
                        sample=sample,
                        trigger_layer="PREMARKET_NO_QUEUE_FAILSAFE",
                        signal_phase="PRE_MARKET_0845_0900",
                        order_price=target_order_p,
                        drop_pct=100.0 if pm_peak > 0 else 0.0,
                        real_traded_ratio=0.0,
                        burn_rate=0.0,
                        est_wipeout=0.0,
                        cancel_10s_pct=100.0,
                        cancel_vel_pct=0.0,
                        reason_fa=(
                            f"ریزش/عدم تشکیل صف خرید خالص پیش از قفل شدن سفارش‌ها (ساعت {now_ms_str} — قبل از 08:54:30) روی سهم دارای {tr['consec_bq_days']} روز صف خرید "
                            f"(خرید سقف: {best_buy_q:,} در برابر کل عرضه تا سقف: {competing_sell_q:,} | خالص تقاضا: {net_ceiling_buy_q:,})؛ "
                            f"ثبت فروش پیش از 08:55 ({target_order_p:,} ریال)"
                        ),
                    )
            else:
                tr["queue_lost_since_ts"] = None
                # ۲) پشیمانی پرشتاب خریداران در پیش‌گشایش (08:51:00 تا 08:54:30 — قبل از ممنوعیت حذف سفارش در 08:55)
                if now_str >= PREMARKET_CANCEL_MONITOR_START_STR and is_locked_buy_queue and pm_peak > 0:
                    pm_drop_pct = ((pm_peak - net_ceiling_buy_q) / float(pm_peak)) * 100.0
                    s_10s = self._get_sample_ago(hist, now_ts, 10.0)
                    drop_10s_pct = (
                        ((s_10s["buy_q"] - net_ceiling_buy_q) / float(pm_peak)) * 100.0
                        if (s_10s and s_10s["buy_q"] > net_ceiling_buy_q)
                        else 0.0
                    )
                    pm_remaining_in_danger = net_ceiling_buy_q <= max(
                        int(pm_min_real_q * 1.5),
                        int(competing_sell_q * 5),
                        tr["user_qty"] * 10,
                    )
                    if pm_drop_pct >= PREMARKET_PANIC_DROP_PCT and pm_remaining_in_danger and (
                        drop_10s_pct >= PREMARKET_CANCEL_BURST_10S_PCT or net_ceiling_buy_q <= tr["user_qty"] * 5
                    ):
                        return self._trigger_simulated_exit(
                            isin=isin,
                            tr=tr,
                            sample=sample,
                            trigger_layer="PREMARKET_RAPID_CANCEL_PANIC",
                            signal_phase="PRE_MARKET_0845_0900",
                            order_price=high_p,
                            drop_pct=pm_drop_pct,
                            real_traded_ratio=0.0,
                            burn_rate=0.0,
                            est_wipeout=0.0,
                            cancel_10s_pct=drop_10s_pct,
                            cancel_vel_pct=drop_10s_pct / 10.0,
                            reason_fa=(
                                f"پشیمانی شدید خریداران پیش از 08:55 ({now_ms_str}): حذف {pm_drop_pct:.1f}% از اوج صف پیش‌گشایش "
                                f"({drop_10s_pct:.1f}% در ۱۰ ثانیه اخیر | صف خالص باقی‌مانده: {net_ceiling_buy_q:,} سهم) -> ثبت فروش در سقف ({high_p:,} ریال)"
                            ),
                        )
            return None

        # بخش ب: پایش بازار پیوسته (09:00:00 تا 12:30:00) — ماتریس ۵ لایه‌ای با اوج مستقل پیوسته و آستانه شناور هر سهم
        if now_str < CONTINUOUS_START_TIME_STR or now_str > MARKET_CLOSE_TIME_STR:
            return None

        # در آغاز بازار پیوسته، تایمرهای پیش‌گشایش و اوج پیش‌گشایش کاملاً از بازار پیوسته تفکیک می‌شوند
        if not tr.get("continuous_session_initialized"):
            tr["continuous_session_initialized"] = True
            tr["peak_buy_queue_vol"] = 0
            tr["peak_buy_queue_time"] = ""
            tr["traded_vol_at_peak"] = traded_vol
            tr["queue_lost_since_ts"] = None
            tr["normal_queue_sustain_since_ts"] = None
            tr["seen_buy_queue_today"] = False

        # در ۶ ثانیه نخست حراج بازگشایی (09:00:00 تا 09:00:06) هیچ قضاوت و اوج‌گیری پیوسته‌ای انجام نمی‌شود
        if now_str < CONTINUOUS_SAFE_GRACE_TIME_STR:
            return None

        # برای سهام عادی (بدون سابقه صف خرید روز قبل)، در ۲ دقیقه ابتدایی بازار (09:00 تا 09:02) پنجره سکوت کامل اعمال می‌شود
        if (not tr["is_prior_buy_queue_streak"]) and now_str < NORMAL_STOCK_OPENING_COOLDOWN_END_STR:
            tr["queue_lost_since_ts"] = None
            tr["normal_queue_sustain_since_ts"] = None
            return None

        eff_ceil_q = net_ceiling_buy_q if is_locked_buy_queue else 0
        min_real_q_vol = int(tr.get("min_real_queue_vol") or max(tr["user_qty"] * 5, 1))

        if is_locked_buy_queue:
            tr["queue_lost_since_ts"] = None
            if tr["is_prior_buy_queue_streak"]:
                # سهم دارای صف خرید واقعی از روزهای قبل: از همان 09:00:06 مسلح است
                tr["seen_buy_queue_today"] = True
            else:
                # سهم عادی: فقط وقتی صف خریدش از آستانه شناور اختصاصی خود سهم بزرگ‌تر باشد و ۱۰ ثانیه پایدار بماند مسلح می‌شود
                if not tr["seen_buy_queue_today"]:
                    if eff_ceil_q >= min_real_q_vol:
                        if tr["normal_queue_sustain_since_ts"] is None:
                            tr["normal_queue_sustain_since_ts"] = now_ts
                        elif (now_ts - tr["normal_queue_sustain_since_ts"]) >= NORMAL_STOCK_QUEUE_CONFIRM_SEC:
                            tr["seen_buy_queue_today"] = True
                            tr["peak_buy_queue_vol"] = eff_ceil_q
                            tr["peak_buy_queue_time"] = now_ms_str
                            tr["traded_vol_at_peak"] = traded_vol
                            print(
                                f"  [🛡️ مسلح شدن سهم عادی در صف خرید معتبر] {tr['name']} ({isin}) در ساعت {now_ms_str} | "
                                f"صف فعلی: {eff_ceil_q:,} سهم >= آستانه شناور سهم ({min_real_q_vol:,} سهم) پس از {NORMAL_STOCK_QUEUE_CONFIRM_SEC:.0f}s پایداری"
                            )
                    else:
                        tr["normal_queue_sustain_since_ts"] = None

            # به‌روزرسانی اوج صف خرید پیوسته (کاملاً مستقل از اوج پیش‌گشایش)
            if tr["seen_buy_queue_today"]:
                if eff_ceil_q > tr["peak_buy_queue_vol"]:
                    tr["peak_buy_queue_vol"] = eff_ceil_q
                    tr["peak_buy_queue_time"] = now_ms_str
                    tr["traded_vol_at_peak"] = traded_vol
                elif tr["peak_buy_queue_vol"] > 0 and eff_ceil_q < tr["peak_buy_queue_vol"]:
                    tot_drop = tr["peak_buy_queue_vol"] - eff_ceil_q
                    tot_traded = max(0, traded_vol - tr["traded_vol_at_peak"])
                    if tot_drop > 0 and (tot_traded / float(tot_drop)) < 0.15 and eff_ceil_q >= int(tr["peak_buy_queue_vol"] * 0.55):
                        tr["fake_cancel_ignored_count"] += 1
        else:
            if not tr["seen_buy_queue_today"]:
                tr["normal_queue_sustain_since_ts"] = None

        # مبنای اوج در بازار پیوسته منحصراً اوج بازار پیوسته است (تفکیک کامل از حذف‌های پیش‌گشایش ۰۸:۴۵-۰۹:۰۰)
        peak_q = tr["peak_buy_queue_vol"]
        curr_ceil_q = eff_ceil_q

        s_5s = self._get_sample_ago(hist, now_ts, 5.0)
        s_10s = self._get_sample_ago(hist, now_ts, 10.0)
        s_3s = self._get_sample_ago(hist, now_ts, 3.0)

        dt_5s = max(0.5, now_ts - s_5s["ts"]) if s_5s else 5.0
        dt_10s = max(1.0, now_ts - s_10s["ts"]) if s_10s else 10.0

        q_drop_5s = max(0, (s_5s["buy_q"] if s_5s else curr_ceil_q) - curr_ceil_q)
        traded_5s = max(0, traded_vol - (s_5s["traded_vol"] if s_5s else traded_vol))
        real_trade_ratio_5s = min(1.0, traded_5s / float(q_drop_5s)) if q_drop_5s > 0 else (1.0 if traded_5s > 0 else 0.0)
        burn_rate_per_sec = traded_5s / dt_5s
        est_sec_to_wipeout = (curr_ceil_q / burn_rate_per_sec) if burn_rate_per_sec > 1.0 else 9999.0

        q_drop_10s = max(0, (s_10s["buy_q"] if s_10s else curr_ceil_q) - curr_ceil_q)
        traded_10s = max(0, traded_vol - (s_10s["traded_vol"] if s_10s else traded_vol))
        pure_cancel_10s = max(0, q_drop_10s - traded_10s)
        pure_cancel_5s_recent = max(0, q_drop_5s - traded_5s)
        pure_cancel_5s_prev = max(0, pure_cancel_10s - pure_cancel_5s_recent)

        cancel_drop_10s_pct = ((pure_cancel_10s / float(peak_q)) * 100.0) if peak_q > 0 else 0.0
        cancel_vel_recent_pct_s = (((pure_cancel_5s_recent / dt_5s) / float(peak_q)) * 100.0) if peak_q > 0 else 0.0
        cancel_vel_prev_pct_s = (((pure_cancel_5s_prev / max(0.5, dt_10s - dt_5s)) / float(peak_q)) * 100.0) if peak_q > 0 else 0.0
        cancel_acceleration = cancel_vel_recent_pct_s - cancel_vel_prev_pct_s

        drop_from_peak_pct = (((peak_q - curr_ceil_q) / float(peak_q)) * 100.0) if peak_q > 0 else 0.0
        total_drop_since_peak = max(0, tr["peak_buy_queue_vol"] - curr_ceil_q)
        total_traded_since_peak = max(0, traded_vol - tr["traded_vol_at_peak"])
        real_traded_ratio_since_peak = (
            min(1.0, total_traded_since_peak / float(total_drop_since_peak))
            if total_drop_since_peak > 0
            else 0.0
        )
        slope_3s_negative = (s_3s is None) or (curr_ceil_q <= s_3s["buy_q"])

        # بررسی لایه‌های ۲، ۳ و ۴ زمانی که سهم هنوز در صف خرید سقف قرار دارد
        if is_locked_buy_queue and tr["seen_buy_queue_today"] and peak_q > 0:
            strictly_shrinking_3s = (s_3s is not None) and (curr_ceil_q < s_3s["buy_q"])
            queue_in_liquidity_danger = curr_ceil_q <= max(
                int(tr["user_qty"] * LAYER2_USER_QTY_SAFETY_MULTIPLE),
                int(min_real_q_vol * 1.5),
            )
            active_erosion_threat = (
                traded_5s > 0
                and strictly_shrinking_3s
                and (est_sec_to_wipeout <= LAYER2_MAX_ACTIVE_WIPEOUT_SEC or queue_in_liquidity_danger)
            )
            critical_deep_erosion = (
                drop_from_peak_pct >= LAYER2_CRITICAL_DROP_FROM_PEAK_PCT
                and queue_in_liquidity_danger
                and slope_3s_negative
            )
            if (
                drop_from_peak_pct >= LAYER2_EROSION_DROP_FROM_PEAK_PCT
                and real_traded_ratio_since_peak >= LAYER2_MIN_REAL_TRADED_RATIO
                and (active_erosion_threat or critical_deep_erosion)
            ):
                l2_mode_fa = (
                    f"سوزش فعال {int(burn_rate_per_sec):,} سهم/ثانیه (اتمام تخمینی: {est_sec_to_wipeout:.0f}s)"
                    if active_erosion_threat
                    else f"فرسایش بحرانی زیر آستانه نقدشوندگی ({curr_ceil_q:,} <= {int(min_real_q_vol * 1.5):,})"
                )
                return self._trigger_simulated_exit(
                    isin=isin,
                    tr=tr,
                    sample=sample,
                    trigger_layer="LAYER2_REAL_QUEUE_EROSION",
                    signal_phase="CONTINUOUS_AT_CEILING",
                    order_price=high_p,
                    drop_pct=drop_from_peak_pct,
                    real_traded_ratio=real_traded_ratio_since_peak,
                    burn_rate=burn_rate_per_sec,
                    est_wipeout=est_sec_to_wipeout,
                    cancel_10s_pct=cancel_drop_10s_pct,
                    cancel_vel_pct=cancel_vel_recent_pct_s,
                    reason_fa=(
                        f"فرسایش واقعی صف خرید (لایه ۲): ریزش {drop_from_peak_pct:.1f}% از اوج صف "
                        f"با {real_traded_ratio_since_peak*100:.1f}% معامله واقعی ({l2_mode_fa})؛ "
                        f"فروش صوری در سقف ({high_p:,} ریال) پیش از اتمام صف"
                    ),
                )

            if (
                drop_from_peak_pct >= LAYER3_FLASH_MIN_DROP_FROM_PEAK_PCT
                and real_trade_ratio_5s >= LAYER3_FLASH_MIN_REAL_TRADE_RATIO_5S
                and est_sec_to_wipeout <= LAYER3_FLASH_MAX_SECONDS_TO_WIPEOUT
            ):
                return self._trigger_simulated_exit(
                    isin=isin,
                    tr=tr,
                    sample=sample,
                    trigger_layer="LAYER3_FLASH_DUMP_VELOCITY",
                    signal_phase="CONTINUOUS_AT_CEILING",
                    order_price=high_p,
                    drop_pct=drop_from_peak_pct,
                    real_traded_ratio=real_trade_ratio_5s,
                    burn_rate=burn_rate_per_sec,
                    est_wipeout=est_sec_to_wipeout,
                    cancel_10s_pct=cancel_drop_10s_pct,
                    cancel_vel_pct=cancel_vel_recent_pct_s,
                    reason_fa=(
                        f"حمله رگباری به صف خرید (لایه ۳): خورده شدن {drop_from_peak_pct:.1f}% صف (حداقل ۵۰٪) "
                        f"با سرعت {int(burn_rate_per_sec):,} سهم/ثانیه (اتمام تخمینی صف: {est_sec_to_wipeout:.1f}s) -> شلیک صوری فوری در سقف ({high_p:,} ریال)"
                    ),
                )

            if (
                drop_from_peak_pct >= LAYER4_CANCEL_MIN_TOTAL_DROP_PCT
                and cancel_drop_10s_pct >= LAYER4_CANCEL_10S_DROP_PCT_OF_PEAK
                and cancel_vel_recent_pct_s >= LAYER4_CANCEL_MIN_VELOCITY_PCT_PER_SEC
                and cancel_acceleration >= 0.0
            ):
                return self._trigger_simulated_exit(
                    isin=isin,
                    tr=tr,
                    sample=sample,
                    trigger_layer="LAYER4_BUYER_CANCEL_PANIC",
                    signal_phase="CONTINUOUS_AT_CEILING",
                    order_price=high_p,
                    drop_pct=drop_from_peak_pct,
                    real_traded_ratio=real_traded_ratio_since_peak,
                    burn_rate=burn_rate_per_sec,
                    est_wipeout=est_sec_to_wipeout,
                    cancel_10s_pct=cancel_drop_10s_pct,
                    cancel_vel_pct=cancel_vel_recent_pct_s,
                    reason_fa=(
                        f"پشیمانی پرشتاب خریداران (لایه ۴): حذف ناگهانی {cancel_drop_10s_pct:.1f}% از کل صف در ۱۰ ثانیه "
                        f"(سرعت حذف: {cancel_vel_recent_pct_s:.2f}%/s با شتاب مثبت +{cancel_acceleration:.2f}%/s² و مجموع افت {drop_from_peak_pct:.1f}%) -> فروش صوری در سقف ({high_p:,} ریال)"
                    ),
                )

        # بررسی لایه ۵ (صرفاً برای سهام دارای صف خرید بدون ریزش روزهای قبل) و خروج تاییدی سهام عادیِ صف‌شده در امروز
        # محافظ قطعی ضدگلیچ: صرفاً وقتی در همین لحظه واقعاً صف خرید روی سقف وجود ندارد (یا عرضه هم‌سطح بر تقاضا غلبه کرده)
        queue_truly_absent_now = (
            (best_buy_p < high_p)
            or (net_ceiling_buy_q == 0)
            or has_sub_ceiling_seller
            or (competing_sell_q > 0 and best_buy_q <= int(competing_sell_q * BUY_QUEUE_DOMINANCE_RATIO))
        )
        if (not is_locked_buy_queue) and queue_truly_absent_now and now_str >= CONTINUOUS_SAFE_GRACE_TIME_STR:
            if tr["queue_lost_since_ts"] is None:
                tr["queue_lost_since_ts"] = now_ts
            lost_elapsed = now_ts - tr["queue_lost_since_ts"]

            if tr["is_prior_buy_queue_streak"] and lost_elapsed >= LAYER5_STREAK_FAILSAFE_CONFIRM_SEC:
                exit_order_p = best_buy_p if best_buy_p > 0 else (last_p if last_p > 0 else high_p)
                return self._trigger_simulated_exit(
                    isin=isin,
                    tr=tr,
                    sample=sample,
                    trigger_layer="LAYER5_STREAK_NO_QUEUE_FAILSAFE",
                    signal_phase="CONTINUOUS_POST_QUEUE_FAILSAFE",
                    order_price=exit_order_p,
                    drop_pct=100.0,
                    real_traded_ratio=real_traded_ratio_since_peak,
                    burn_rate=burn_rate_per_sec,
                    est_wipeout=0.0,
                    cancel_10s_pct=cancel_drop_10s_pct,
                    cancel_vel_pct=cancel_vel_recent_pct_s,
                    reason_fa=(
                        f"حالت پشتیبان قطعی صف خرید روزهای قبل (لایه ۵ — {tr['consec_bq_days']} روز صف بدون ریزش): سهم فاقد صف خرید است "
                        f"(بهترین خرید تابلو: {best_buy_p:,} ریال | فروشنده: {best_sell_q:,} @ {best_sell_p:,}) -> فروش صوری فوری در {exit_order_p:,} ریال"
                    ),
                )

            if (not tr["is_prior_buy_queue_streak"]) and tr["seen_buy_queue_today"] and lost_elapsed >= NON_STREAK_POST_BREAK_GRACE_SEC:
                exit_order_p = best_buy_p if best_buy_p > 0 else (last_p if last_p > 0 else high_p)
                return self._trigger_simulated_exit(
                    isin=isin,
                    tr=tr,
                    sample=sample,
                    trigger_layer="POST_BREAK_CONFIRMATION",
                    signal_phase="CONTINUOUS_POST_BREAK",
                    order_price=exit_order_p,
                    drop_pct=100.0,
                    real_traded_ratio=real_traded_ratio_since_peak,
                    burn_rate=burn_rate_per_sec,
                    est_wipeout=0.0,
                    cancel_10s_pct=cancel_drop_10s_pct,
                    cancel_vel_pct=cancel_vel_recent_pct_s,
                    reason_fa=(
                        f"باز شدن کامل صف خرید سهم عادی و عدم بازگشت پس از {NON_STREAK_POST_BREAK_GRACE_SEC:.0f} ثانیه -> "
                        f"فروش صوری در بهترین تقاضای تابلو ({exit_order_p:,} ریال)"
                    ),
                )

        return None

    @staticmethod
    def _get_sample_ago(hist, now_ts, target_sec_ago):
        if not hist:
            return None
        best_s = hist[0]
        for s in reversed(hist):
            if (now_ts - s["ts"]) >= target_sec_ago:
                return s
            best_s = s
        return best_s

    def _trigger_simulated_exit(
        self,
        isin,
        tr,
        sample,
        trigger_layer,
        signal_phase,
        order_price,
        drop_pct,
        real_traded_ratio,
        burn_rate,
        est_wipeout,
        cancel_10s_pct,
        cancel_vel_pct,
        reason_fa,
    ):
        """ثبت ۱۰۰٪ صوری سیگنال فروش (بدون ارسال هیچ سفارش واقعی به کارگزاری)"""
        now_ir = get_tehran_now()
        today_str = now_ir.strftime("%Y-%m-%d")
        global _SIGNAL_SEQ_COUNTER
        with _SIGNAL_SEQ_LOCK:
            _SIGNAL_SEQ_COUNTER += 1
            seq_no = _SIGNAL_SEQ_COUNTER
        sym_tag = isin[4:8] if len(isin) >= 8 else isin[-4:]
        sig_id = f"SHIELD1-{now_ir.strftime('%Y%m%d-%H%M%S')}-{sym_tag}-{seq_no:02d}"
        peak_q = tr["premarket_peak_queue_vol"] if signal_phase == "PRE_MARKET_0845_0900" else tr["peak_buy_queue_vol"]

        gross_rials = int(round(order_price * tr["user_qty"]))
        sell_comm_rials = int(round(gross_rials * tr["sell_comm_rate"]))
        net_proceeds = gross_rials - sell_comm_rials
        total_cost = int(round(tr["breakeven_price"] * tr["user_qty"]))
        net_profit_rials = net_proceeds - total_cost
        net_profit_pct = ((net_proceeds - total_cost) / float(total_cost)) * 100.0 if total_cost > 0 else 0.0

        sig_record = {
            "signal_id": sig_id,
            "date": today_str,
            "symbol_name": tr["name"],
            "symbol_isin": isin,
            "is_sarkhati_stock": tr["is_prior_buy_queue_streak"],
            "sarkhati_detection_reason": tr["sarkhati_reason"],
            "consecutive_buy_queue_days": tr["consec_bq_days"],
            "streak_cumulative_return_pct": tr["streak_ret_pct"],
            "user_quantity": tr["user_qty"],
            "breakeven_price_rials": round(tr["breakeven_price"], 2),
            "sell_commission_rate": tr["sell_comm_rate"],
            "high_allowed_price_rials": sample["high_p"],
            "trigger_layer": trigger_layer,
            "signal_time": sample["time_str"],
            "signal_epoch": sample["ts"],
            "signal_phase": signal_phase,
            "order_price_rials": order_price,
            "traded_vol_at_signal": sample["traded_vol"],
            "fill_verification_status": "PENDING_SIM_FILL",
            "verified_exit_price_rials": order_price,
            "verified_fill_time": "",
            "market_traded_after_signal": 0,
            "remaining_queue_at_signal": sample["buy_q"],
            "peak_buy_queue_vol": peak_q,
            "queue_drop_from_peak_pct": round(drop_pct, 2),
            "real_traded_ratio_of_drop": round(real_traded_ratio, 4),
            "burn_rate_shares_per_sec": round(burn_rate, 1),
            "est_sec_to_wipeout": round(est_wipeout, 2) if est_wipeout < 9000 else -1.0,
            "cancel_drop_10s_pct": round(cancel_10s_pct, 2),
            "cancel_velocity_pct_per_sec": round(cancel_vel_pct, 3),
            "market_maker_vol_logged": tr["market_maker_vol_logged"],
            "ind_buy_power": round(tr["ind_buy_power"], 2),
            "ins_sell_vol": tr["ins_sell_vol"],
            "net_proceeds_rials": net_proceeds,
            "net_realized_profit_rials": net_profit_rials,
            "net_realized_profit_tomans": round(net_profit_rials / 10.0),
            "net_realized_profit_pct": round(net_profit_pct, 2),
            "re_locked_buy_queue": False,
            "re_lock_time": "",
            "re_lock_candidate_since_ts": None,
            "min_price_after_exit": order_price if signal_phase == "PRE_MARKET_0845_0900" else (sample["last_p"] or order_price),
            "max_price_after_exit": order_price if signal_phase == "PRE_MARKET_0845_0900" else (sample["last_p"] or order_price),
            "last_price_1230": order_price if signal_phase == "PRE_MARKET_0845_0900" else (sample["last_p"] or order_price),
            "close_price_1230": order_price if signal_phase == "PRE_MARKET_0845_0900" else (sample["close_p"] or order_price),
            "saved_profit_vs_1230_rials": 0,
            "saved_profit_vs_1230_tomans": 0,
            "saved_profit_vs_1230_pct": 0.0,
            "notes": (
                f"{reason_fa} | پایش فروش هم‌قیمت صف پیش‌گشایش: اوج {tr['pm_peak_sell_at_q_vol']:,} سهم ({tr['pm_peak_sell_to_buy_pct']:.2f}% صف، قبل از 08:54:30: {tr['pm_pre_cutoff_peak_sell_to_buy_pct']:.2f}%)"
                if int(tr.get("pm_peak_sell_at_q_vol") or 0) > 0
                else reason_fa
            ),
        }

        self.sim_state.setdefault("today_signals_by_isin", {})[isin] = sig_record
        save_guardian_state(self.sim_state)
        upsert_signal_to_csv(sig_record)
        try:
            request_gdrive_sync_async()
        except Exception:
            pass

        print(
            f"\n{'!'*88}\n"
            f"[⚡ شلیک فروش صوری سپر اول ({trigger_layer})] شناسه: {sig_id}\n"
            f"  نماد: {tr['name']} ({isin}) | زمان شلیک: {sample['time_str']} | فاز: {signal_phase}\n"
            f"  تعداد سهام پرتفوی: {tr['user_qty']:,} سهم | قیمت سر‌به‌سر: {int(tr['breakeven_price']):,} ریال -> قیمت سفارش فروش صوری: {order_price:,} ریال\n"
            f"  وضعیت صف در لحظه شلیک: باقی‌مانده {sample['buy_q']:,} از اوج {peak_q:,} سهم (-{drop_pct:.1f}%)\n"
            f"  سود خالص قفل‌شده (پس از کسر کارمزد فروش): {net_profit_rials:+,} ریال ({round(net_profit_rials/10.0):+,} تومان | {net_profit_pct:+.2f}%)\n"
            f"  علت دقیق شلیک: {reason_fa}\n"
            f"{'!'*88}"
        )
        return sig_record

    def _update_post_exit_monitoring(self, isin, sig_rec, sample, is_locked_buy_queue, tr, now_ts, now_ms_str):
        changed = False
        elapsed_since_sig = now_ts - float(sig_rec.get("signal_epoch") or now_ts)
        traded_after = max(0, sample["traded_vol"] - int(sig_rec.get("traded_vol_at_signal") or 0))
        if traded_after != sig_rec.get("market_traded_after_signal"):
            sig_rec["market_traded_after_signal"] = traded_after

        if sig_rec.get("fill_verification_status") == "PENDING_SIM_FILL":
            now_str = now_ms_str[:8]
            user_qty = int(sig_rec["user_quantity"])
            ord_p = int(sig_rec["order_price_rials"])

            if sig_rec["signal_phase"] == "PRE_MARKET_0845_0900":
                if now_str >= "09:00:05":
                    actual_open_p = sample["buy_p"] if sample["buy_p"] > 0 else (sample["last_p"] or ord_p)
                    if is_locked_buy_queue or traded_after >= user_qty:
                        sig_rec["fill_verification_status"] = "VERIFIED_OPENING_AUCTION_FILL"
                        sig_rec["verified_exit_price_rials"] = actual_open_p
                    else:
                        sig_rec["fill_verification_status"] = "ADJUSTED_TO_OPENING_BID"
                        sig_rec["verified_exit_price_rials"] = actual_open_p
                    sig_rec["verified_fill_time"] = now_ms_str
                    self._recompute_verified_financials(sig_rec, tr)
                    changed = True
            else:
                if elapsed_since_sig >= 1.0:
                    if (sample["buy_p"] >= ord_p and sample["raw_buy_q"] >= user_qty) or (traded_after >= user_qty):
                        sig_rec["fill_verification_status"] = "VERIFIED_100PCT_CEILING_FILL"
                        sig_rec["verified_exit_price_rials"] = ord_p
                        sig_rec["verified_fill_time"] = now_ms_str
                        changed = True
                        print(
                            f"  [✓ راستی‌آزمایی پر شدن در هسته] سفارش فروش صوری {sig_rec['symbol_name']} ({user_qty:,} سهم @ {ord_p:,} ریال) "
                            f"در ساعت {now_ms_str} با قطعیت ۱۰۰٪ تأیید شد (حجم معامله‌شده پس از شلیک: {traded_after:,} سهم | صف باقی‌مانده: {sample['raw_buy_q']:,} سهم)."
                        )
                    elif elapsed_since_sig >= 5.0:
                        fallback_p = sample["buy_p"] if sample["buy_p"] > 0 else (sample["last_p"] or ord_p)
                        if traded_after > 0 and traded_after < user_qty:
                            fill_ratio = traded_after / float(user_qty)
                            blended_p = int(round(ord_p * fill_ratio + fallback_p * (1.0 - fill_ratio)))
                            sig_rec["fill_verification_status"] = f"PARTIAL_CEILING_BLENDED_{int(fill_ratio*100)}PCT"
                            sig_rec["verified_exit_price_rials"] = blended_p
                        else:
                            sig_rec["fill_verification_status"] = "ADJUSTED_TO_NEXT_BID_LEVEL"
                            sig_rec["verified_exit_price_rials"] = fallback_p
                        sig_rec["verified_fill_time"] = now_ms_str
                        self._recompute_verified_financials(sig_rec, tr)
                        changed = True
                        print(
                            f"  [i راستی‌آزمایی واقع‌گرایانه] سفارش فروش صوری {sig_rec['symbol_name']} با قیمت مؤثر واقعی "
                            f"{sig_rec['verified_exit_price_rials']:,} ریال ({sig_rec['fill_verification_status']}) ثبت نهایی شد."
                        )

        now_hms_post = now_ms_str[:8]
        # ثبت کف/سقف قیمتی پس از خروج و سود محافظت‌شده صرفاً از شروع بازار پیوسته (۰۹:۰۰) به بعد (جلوگیری از آلوده شدن با قیمت پایانی دیروز)
        if now_hms_post >= CONTINUOUS_START_TIME_STR:
            curr_mark_p = sample["buy_p"] if sample["buy_p"] > 0 else sample["last_p"]
            if curr_mark_p > 0:
                if curr_mark_p < int(sig_rec.get("min_price_after_exit") or curr_mark_p):
                    sig_rec["min_price_after_exit"] = curr_mark_p
                if curr_mark_p > int(sig_rec.get("max_price_after_exit") or curr_mark_p):
                    sig_rec["max_price_after_exit"] = curr_mark_p
                sig_rec["last_price_1230"] = curr_mark_p
            if sample["close_p"] > 0:
                sig_rec["close_price_1230"] = sample["close_p"]

            ver_exit_p = int(sig_rec.get("verified_exit_price_rials") or sig_rec["order_price_rials"])
            user_qty = int(sig_rec["user_quantity"])
            if curr_mark_p > 0:
                saved_rials = int(round((ver_exit_p - curr_mark_p) * user_qty * (1.0 - tr["sell_comm_rate"])))
                saved_pct = ((ver_exit_p - curr_mark_p) / float(ver_exit_p)) * 100.0 if ver_exit_p > 0 else 0.0
                sig_rec["saved_profit_vs_1230_rials"] = saved_rials
                sig_rec["saved_profit_vs_1230_tomans"] = round(saved_rials / 10.0)
                sig_rec["saved_profit_vs_1230_pct"] = round(saved_pct, 2)

        if not sig_rec.get("re_locked_buy_queue") and elapsed_since_sig >= 15.0 and now_hms_post >= CONTINUOUS_START_TIME_STR:
            prev_peak = max(1, int(sig_rec.get("peak_buy_queue_vol") or 1))
            min_relock_q = min(
                int(prev_peak * RELOCK_MIN_RATIO_OF_PREV_PEAK),
                max(int(tr.get("min_real_queue_vol") or 1), int(tr["user_qty"] * 10)),
            )
            if is_locked_buy_queue and sample["buy_q"] >= max(1, min_relock_q):
                if sig_rec.get("re_lock_candidate_since_ts") is None:
                    sig_rec["re_lock_candidate_since_ts"] = now_ts
                elif (now_ts - float(sig_rec["re_lock_candidate_since_ts"])) >= RELOCK_SUSTAIN_SECONDS:
                    sig_rec["re_locked_buy_queue"] = True
                    sig_rec["re_lock_time"] = now_ms_str
                    changed = True
                    print(
                        f"  [🔄 هشدار قفل مجدد صف خرید (Re-Lock)] نماد {sig_rec['symbol_name']} در ساعت {now_ms_str} "
                        f"مجدداً با حجم {sample['buy_q']:,} سهم در صف خرید قفل شد (تله نوسانی بازیگردان)."
                    )
            else:
                sig_rec["re_lock_candidate_since_ts"] = None

        if changed:
            save_guardian_state(self.sim_state)
            upsert_signal_to_csv(sig_rec)
            try:
                request_gdrive_sync_async()
            except Exception:
                pass

    @staticmethod
    def _recompute_verified_financials(sig_rec, tr):
        ver_p = int(sig_rec["verified_exit_price_rials"])
        qty = int(sig_rec["user_quantity"])
        gross = int(round(ver_p * qty))
        comm = int(round(gross * tr["sell_comm_rate"]))
        net_proc = gross - comm
        cost = int(round(tr["breakeven_price"] * qty))
        net_prof = net_proc - cost
        net_pct = ((net_proc - cost) / float(cost)) * 100.0 if cost > 0 else 0.0
        sig_rec["net_proceeds_rials"] = net_proc
        sig_rec["net_realized_profit_rials"] = net_prof
        sig_rec["net_realized_profit_tomans"] = round(net_prof / 10.0)
        sig_rec["net_realized_profit_pct"] = round(net_pct, 2)


# ==============================================================================
# ۷. ذخیره‌سازی اتمیک وضعیت پایدار، جدول CSV و گزارش تحلیلی پایان بازار
# ==============================================================================
def load_guardian_state():
    today_str = get_tehran_now().strftime("%Y-%m-%d")
    default_state = {
        "last_run_date": today_str,
        "account_username": MOFID_USERNAME,
        "today_signals_by_isin": {},
        "historical_signals": [],
        "premarket_sell_telemetry_today": {},
        "historical_premarket_sell_telemetry": [],
    }
    if os.path.exists(GUARDIAN_STATE_JSON):
        try:
            with _LOCAL_FILE_LOCK:
                with open(GUARDIAN_STATE_JSON, "r", encoding="utf-8") as f:
                    data = json.load(f)
            if isinstance(data, dict):
                td_sigs = data.get("today_signals_by_isin") or {}
                for k_isin in list(td_sigs.keys()):
                    s_obj = td_sigs[k_isin]
                    if isinstance(s_obj, dict) and (
                        s_obj.get("signal_id") in ("SHIELD1-20261114-085114-0001", "SHIELD1-20261117-092046-0001")
                        or (
                            s_obj.get("trigger_layer") == "PREMARKET_NO_QUEUE_FAILSAFE"
                            and int(s_obj.get("peak_buy_queue_vol") or 0) == 0
                            and int(s_obj.get("remaining_queue_at_signal") or 0) > 1000000
                        )
                        or (
                            s_obj.get("trigger_layer") in ("LAYER5_SARKHATI_NO_QUEUE_FAILSAFE", "LAYER5_STREAK_NO_QUEUE_FAILSAFE")
                            and "بهترین خرید تابلو: 0 ریال | فروشنده: 0 @ 0" in str(s_obj.get("notes") or "")
                        )
                    ):
                        del td_sigs[k_isin]
                if data.get("last_run_date") != today_str:
                    old_sigs = data.get("today_signals_by_isin") or {}
                    hist = data.get("historical_signals") or []
                    for _, s_val in old_sigs.items():
                        hist.append(s_val)
                    data["historical_signals"] = hist[-200:]
                    data["today_signals_by_isin"] = {}
                    old_pm_tel = data.get("premarket_sell_telemetry_today") or {}
                    if old_pm_tel:
                        hist_pm = data.get("historical_premarket_sell_telemetry") or []
                        hist_pm.append({"date": data.get("last_run_date"), "symbols": old_pm_tel})
                        data["historical_premarket_sell_telemetry"] = hist_pm[-30:]
                    data["premarket_sell_telemetry_today"] = {}
                    data["last_run_date"] = today_str
                data["account_username"] = MOFID_USERNAME
                return data
        except Exception:
            pass
    return default_state


def save_guardian_state(sim_state):
    try:
        tmp_path = GUARDIAN_STATE_JSON + ".tmp"
        with _LOCAL_FILE_LOCK:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(sim_state, f, ensure_ascii=False, indent=2)
                f.flush()
            os.replace(tmp_path, GUARDIAN_STATE_JSON)
    except Exception:
        pass


def upsert_signal_to_csv(sig_rec):
    with _LOCAL_FILE_LOCK:
        rows_by_id = {}
        order_ids = []
        if os.path.exists(GUARDIAN_SIGNALS_CSV):
            try:
                with open(GUARDIAN_SIGNALS_CSV, "r", encoding="utf-8-sig") as f:
                    reader = csv.DictReader(f)
                    for r in reader:
                        sid = r.get("signal_id")
                        if sid:
                            if sid not in rows_by_id:
                                order_ids.append(sid)
                            rows_by_id[sid] = r
            except Exception:
                pass

        sid = sig_rec["signal_id"]
        if sid not in rows_by_id:
            order_ids.append(sid)
        clean_row = {col: sig_rec.get(col, "") for col in CSV_COLUMNS}
        rows_by_id[sid] = clean_row

        try:
            tmp_csv = GUARDIAN_SIGNALS_CSV + ".tmp"
            with open(tmp_csv, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
                writer.writeheader()
                for k in order_ids:
                    writer.writerow(rows_by_id[k])
                f.flush()
            os.replace(tmp_csv, GUARDIAN_SIGNALS_CSV)
        except Exception:
            pass


def print_periodic_and_final_summary(shield_tracker, sim_state, title_prefix="گزارش وضعیت لحظه‌ای"):
    now_ir = get_tehran_now().strftime("%Y-%m-%d %H:%M:%S")
    exited_map = sim_state.get("today_signals_by_isin") or {}
    print(
        f"\n{'='*92}\n"
        f"=== {title_prefix} سپر اول نگهبان پرتفوی ({now_ir} IRST) | سیگنال‌های فروش صوری امروز: {len(exited_map)} ===\n"
        f"{'='*92}"
    )
    ordered_tr = sorted(
        shield_tracker.trackers.items(),
        key=lambda kv: (kv[0] in exited_map, kv[1]["consec_bq_days"], kv[1]["peak_buy_queue_vol"]),
        reverse=True,
    )
    for isin, tr in ordered_tr:
        hist = tr["history_samples"]
        last_s = hist[-1] if hist else {}
        curr_q = int(last_s.get("buy_q") or 0)
        now_hms_sum = get_tehran_now().strftime("%H:%M:%S")
        if now_hms_sum >= CONTINUOUS_START_TIME_STR:
            peak_q = max(tr["peak_buy_queue_vol"], curr_q) if tr.get("seen_buy_queue_today") else tr["peak_buy_queue_vol"]
        else:
            peak_q = max(tr["premarket_peak_queue_vol"], curr_q)
        drop_pct = max(0.0, ((peak_q - curr_q) / float(peak_q)) * 100.0) if peak_q > 0 else 0.0

        if isin in exited_map:
            sig = exited_map[isin]
            upsert_signal_to_csv(sig)
            print(
                f" [فروخته‌شده در حالت صوری] {tr['name']} ({isin}) | لایه شلیک: {sig['trigger_layer']} در ساعت {sig['signal_time']}\n"
                f"     - قیمت فروش تأییدشده: {sig['verified_exit_price_rials']:,} ریال ({sig['fill_verification_status']}) | سود خالص قفل‌شده: {sig['net_realized_profit_tomans']:+,} تومان ({sig['net_realized_profit_pct']:+.2f}%)\n"
                f"     - قیمت فعلی/پایان بازار: {sig['last_price_1230']:,} ریال (کف پس از فروش: {sig['min_price_after_exit']:,}) | سود محافظت‌شده از ریزش: {sig['saved_profit_vs_1230_tomans']:+,} تومان ({sig['saved_profit_vs_1230_pct']:+.2f}%)\n"
                f"     - وضعیت قفل مجدد صف خرید پس از فروش: "
                f"{'بله (در ساعت ' + sig['re_lock_time'] + ')' if sig['re_locked_buy_queue'] else ('خیر (خروج موفق در قله)' if int(sig.get('saved_profit_vs_1230_rials') or 0) > 0 else 'خیر (ولی نماد در سقف مجاز باقی ماند — بدون سود محافظت‌شده)')}"
            )
        else:
            if tr.get("is_halted_or_closed"):
                status_tag = f"⏸️ متوقف/بسته توسط ناظر بازار ({tr.get('state_title_fa', 'ممنوع/متوقف')} — کد: {tr.get('state_code', 'IS')})"
            elif curr_q > 0:
                status_tag = "قفل در صف خرید امن (SAFE_LOCKED)"
            else:
                status_tag = "بدون صف خرید"
            kind_lbl = f"صف خرید بدون ریزش ({tr['consec_bq_days']} روز)" if tr["is_prior_buy_queue_streak"] else "عادی"
            pm_sell_line = ""
            if int(tr.get("pm_peak_sell_at_q_vol") or 0) > 0:
                pm_sell_line = (
                    f"\n     - پایش فروش هم‌قیمت صف در پیش‌گشایش: اوج کل {tr['pm_peak_sell_at_q_vol']:,} سهم ({tr['pm_peak_sell_at_q_cnt']} سفارش | "
                    f"{tr['pm_peak_sell_to_buy_pct']:.2f}% صف در {tr['pm_peak_sell_time']}) | "
                    f"اوج پیش از 08:54:30: {tr['pm_pre_cutoff_peak_sell_at_q_vol']:,} سهم ({tr['pm_pre_cutoff_peak_sell_to_buy_pct']:.2f}%) | "
                    f"بیشترین رشد ۱۵ث: +{tr['pm_max_sell_growth_15s_vol']:,} سهم ({tr['pm_max_sell_growth_15s_pct']:+.2f}%)"
                )
            print(
                f" [در حال نگه‌داری و رصد] {tr['name']} ({isin}) | نوع: {kind_lbl} | وضعیت: {status_tag}\n"
                f"     - صف خرید فعلی: {curr_q:,} سهم | اوج صف امروز: {peak_q:,} سهم (افت از اوج: {drop_pct:.1f}%) | حذف‌های صوری نادیده‌گرفته‌شده: {tr['fake_cancel_ignored_count']} مورد"
                f"{pm_sell_line}"
            )
    print("=" * 92)



def print_premarket_sell_at_queue_report(shield_tracker, now_str, title_tag="مرز قفل سفارش‌ها (۰۸:۵۴:۳۰)"):
    """چاپ گزارش خلاصه وضعیت فروش‌های دقیقاً هم‌قیمت صف خرید برای سهام صف‌دار در پیش‌گشایش"""
    streak_items = [
        (isin, tr)
        for isin, tr in shield_tracker.trackers.items()
        if tr.get("is_prior_buy_queue_streak") or int(tr.get("pm_peak_sell_at_q_vol") or 0) > 0
    ]
    if not streak_items:
        return
    streak_items.sort(key=lambda kv: (kv[1].get("pm_peak_sell_to_buy_pct", 0.0), kv[1].get("consec_bq_days", 0)), reverse=True)
    print(
        f"\n{'='*92}\n"
        f"=== گزارش پایش فروش‌های دقیقاً هم‌قیمت صف خرید در پیش‌گشایش ({title_tag} | ساعت {now_str} IRST) ===\n"
        f"{'='*92}"
    )
    for isin, tr in streak_items:
        q_p = int(tr.get("pm_last_queue_price") or 0)
        b_q = int(tr.get("pm_last_buy_q") or 0)
        s_v = int(tr.get("pm_last_sell_at_q_vol") or 0)
        s_c = int(tr.get("pm_last_sell_at_q_cnt") or 0)
        s_r = float(tr.get("pm_last_sell_to_buy_pct") or 0.0)
        pk_v = int(tr.get("pm_peak_sell_at_q_vol") or 0)
        pk_r = float(tr.get("pm_peak_sell_to_buy_pct") or 0.0)
        g15_v = int(tr.get("pm_max_sell_growth_15s_vol") or 0)
        g15_p = float(tr.get("pm_max_sell_growth_15s_pct") or 0.0)
        print(
            f" - {tr['name']} ({isin}) | قیمت صف: {q_p:,} ریال | صف خرید: {b_q:,} | "
            f"فروش هم‌قیمت فعلی: {s_v:,} سهم ({s_c} سفارش | {s_r:.2f}%) | "
            f"اوج فروش هم‌قیمت: {pk_v:,} ({pk_r:.2f}%) | بیشترین رشد ۱۵ث: +{g15_v:,} ({g15_p:+.2f}%)"
        )
    print("=" * 92)

def main():
    sim_state = None

    def _handle_sigterm(signum, frame):
        raise KeyboardInterrupt("SIGTERM received")

    try:
        signal.signal(signal.SIGTERM, _handle_sigterm)
    except Exception:
        pass

    try:
        pull_files_from_gdrive_on_startup()
    except Exception:
        pass

    tee_logger = GuardianTeeLogger(sys.stdout, GUARDIAN_LOG_TXT)
    sys.stdout = tee_logger
    try:
        now_ir = get_tehran_now()
        is_manual_dispatch = (
            os.environ.get("GITHUB_EVENT_NAME", "") in ("workflow_dispatch", "push")
            or os.environ.get("FORCE_RUN_ON_WEEKEND") == "1"
        )
        if now_ir.weekday() in (3, 4) and not is_manual_dispatch:
            print("[*] امروز پنج‌شنبه/جمعه (تعطیل رسمی بورس ایران) است؛ اجرای خودکار بسته می‌شود.")
            return

        print(
            f"[+] سپر اول نگهبان پرتفوی (نسخه ۲.۶ — پایش فروش هم‌قیمت صف خرید در پیش‌گشایش + محافظ ۰۸:۵۴:۳۰ تا ۰۹:۰۰ + مهار لایه ۲ | "
            f"لاگ روزانه: {GDRIVE_LOGS_SUBFOLDER_NAME}/{GUARDIAN_LOG_FILENAME} | حالت ۱۰۰٪ صوری)"
        )
        tok_ok, tok_msg = ensure_valid_token()
        print(f"[{'+' if tok_ok else '!'}] وضعیت توکن احراز هویت کارگزاری مفید: {tok_msg}")
        if not tok_ok:
            return

        headers = build_headers()
        session = configure_persistent_session(requests.Session())
        try:
            session.post(SAME_LOGIN_URL, data=b"{}", headers=headers, timeout=2.5)
        except Exception:
            pass

        sim_state = load_guardian_state()
        portfolio_map = discover_and_classify_portfolio(session, headers)
        print_startup_portfolio_report(portfolio_map)

        if not portfolio_map:
            save_guardian_state(sim_state)
            return

        shield_tracker = BuyQueueShieldTracker(portfolio_map, sim_state)
        isins_list = list(portfolio_map.keys())

        # نمونه اولیه موازی
        try:
            r_init = session.post(MARKET_DATA_V2_URL, data=json.dumps(isins_list).encode("utf-8"), headers=headers, timeout=4.0)
            if r_init.status_code == 200 and r_init.text:
                init_items = {
                    str(it["symbolIsin"]): it
                    for it in (r_init.json() or [])
                    if isinstance(it, dict) and it.get("symbolIsin") in shield_tracker.trackers
                }
                init_urgent = shield_tracker.select_isins_for_live_sheet(init_items, time.time())
                shield_tracker.overlay_live_sheets_parallel(headers, init_items, init_urgent)
                shield_tracker.update_deep_telemetry_batch_parallel(headers, init_urgent)
                now_eval = get_tehran_now()
                for isin_k, item in init_items.items():
                    shield_tracker.process_snapshot_and_evaluate(isin_k, item, now_eval)
        except Exception:
            pass

        now_str = get_tehran_now().strftime("%H:%M:%S")
        if now_str > MARKET_CLOSE_TIME_STR or (now_ir.weekday() in (3, 4)):
            print(
                f"\n[*] ساعت فعلی تهران ({now_str}) خارج از بازه معاملات زنده بورس ({PREMARKET_START_TIME_STR} تا {MARKET_CLOSE_TIME_STR}) است.\n"
                f"    اسکن تشخیصی پرتفوی، بررسی کندل‌های روزهای اخیر و همگام‌سازی با گوگل درایو با موفقیت انجام شد."
            )
            print_periodic_and_final_summary(shield_tracker, sim_state, title_prefix="گزارش تشخیصی خارج از ساعت بازار")
            save_guardian_state(sim_state)
            return

        print(
            f"\n[*] حلقه پایش زنده و موازی «سپر اول نگهبان پرتفوی» (حالت صوری) فعال شد:\n"
            f"    - بازه پیش‌گشایش سهام دارای صف خرید روز قبل: {PREMARKET_START_TIME_STR} تا {CONTINUOUS_START_TIME_STR}\n"
            f"    - بازه بازار پیوسته (ماتریس ۵ لایه‌ای): {CONTINUOUS_START_TIME_STR} تا {MARKET_CLOSE_TIME_STR}\n"
            f"    - گام نمونه‌برداری دقیق: هر {PORTFOLIO_POLL_INTERVAL_SEC} ثانیه با {PARALLEL_POLL_MAX_WORKERS} ترد موازی روی {len(isins_list)} نماد پرتفوی..."
        )

        last_status_ts = time.time()
        last_gdrive_sync_ts = time.time()
        last_token_check_ts = time.time()
        pm_cutoff_report_printed = False

        while True:
            loop_t0 = time.time()
            now_ir = get_tehran_now()
            now_str = now_ir.strftime("%H:%M:%S")

            if now_str > MARKET_CLOSE_TIME_STR:
                print(f"\n[+] پایان ساعت معاملات بازار ({now_str} IRST)؛ جمع‌بندی نهایی عملکرد سپر اول نگهبان پرتفوی...")
                print_periodic_and_final_summary(shield_tracker, sim_state, title_prefix="گزارش نهایی پایان بازار (۱۲:۳۰)")
                save_guardian_state(sim_state)
                break

            if time.time() - last_token_check_ts >= 900.0:
                ensure_valid_token()
                headers = build_headers()
                last_token_check_ts = time.time()

            if now_str < "08:44:50":
                if time.time() - last_status_ts >= 60.0:
                    print(f"[{now_str} IRST] در انتظار شروع سفارش‌گیری پیش‌گشایش ({PREMARKET_START_TIME_STR})...")
                    last_status_ts = time.time()
                time.sleep(2.0)
                continue

            try:
                r_md = session.post(
                    MARKET_DATA_V2_URL,
                    data=json.dumps(isins_list).encode("utf-8"),
                    headers=headers,
                    timeout=2.0,
                )
                if r_md.status_code == 200 and r_md.text:
                    items = r_md.json() or []
                    if isinstance(items, list):
                        items_by_isin = {
                            str(it["symbolIsin"]): it
                            for it in items
                            if isinstance(it, dict) and str(it.get("symbolIsin") or "") in shield_tracker.trackers
                        }
                        if items_by_isin:
                            urgent_isins = shield_tracker.select_isins_for_live_sheet(items_by_isin, time.time())
                            shield_tracker.overlay_live_sheets_parallel(headers, items_by_isin, urgent_isins)
                            shield_tracker.update_deep_telemetry_batch_parallel(headers, urgent_isins)
                            now_eval = get_tehran_now()
                            for isin_k, item in items_by_isin.items():
                                shield_tracker.process_snapshot_and_evaluate(isin_k, item, now_eval)
            except Exception:
                pass

            if (not pm_cutoff_report_printed) and (PREMARKET_ORDER_LOCK_CUTOFF_STR <= now_str < CONTINUOUS_START_TIME_STR):
                pm_cutoff_report_printed = True
                print_premarket_sell_at_queue_report(shield_tracker, now_str, title_tag="مرز قفل سفارش‌ها (۰۸:۵۴:۳۰)")
                save_guardian_state(sim_state)

            if time.time() - last_status_ts >= 300.0:
                print_periodic_and_final_summary(shield_tracker, sim_state)
                last_status_ts = time.time()

            if time.time() - last_gdrive_sync_ts >= 300.0:
                try:
                    save_guardian_state(sim_state)
                    tee_logger.flush()
                    request_gdrive_sync_async()
                except Exception:
                    pass
                last_gdrive_sync_ts = time.time()

            loop_elapsed = time.time() - loop_t0
            sleep_rem = max(0.05, PORTFOLIO_POLL_INTERVAL_SEC - loop_elapsed)
            time.sleep(sleep_rem)

    except KeyboardInterrupt:
        print("\n[!] اجرای نگهبان پرتفوی متوقف شد؛ ذخیره وضعیت نهایی و همگام‌سازی با گوگل درایو...")
    finally:
        sys.stdout = tee_logger.orig_stream
        tee_logger.close()
        try:
            if sim_state is not None:
                save_guardian_state(sim_state)
            flush_and_wait_gdrive_sync(timeout=35.0)
        except Exception:
            pass


if __name__ == "__main__":
    main()
