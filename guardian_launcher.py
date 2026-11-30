#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
لانچر ابری، مقاوم در برابر اختلال و ۱۰۰٪ امن نگهبان پرتفوی مفید برای GitHub Actions
================================================================================
ویژگی‌ها:
۱) فاقد هرگونه پسورد، توکن، نام کاربری یا کلید خصوصی در داخل کد (۱۰۰٪ امن برای ریپازیتوری Public گیت‌هاب)
۲) خواندن متغیرهای محیطی (GDRIVE_CLIENT_ID, GDRIVE_CLIENT_SECRET, GDRIVE_REFRESH_TOKEN, GDRIVE_FOLDER_ID)
   مستقیماً از GitHub Actions Secrets
۳) تلاش مجدد خودکار (تا ۵ بار با وقفه تصاعدی) در برابر خطاهای لحظه‌ای سرور گوگل (مانند HTTP 500/502/503/429 و تایم‌اوت شبکه)
   در هر سه مرحله دریافت توکن، جستجوی فایل و دانلود کد
۴) دانلود خودکار آخرین ویرایش فایل «portfolio_shield1_sim.py» از پوشه portfolio_guardian گوگل درایو
   و اجرای مستقیم آن در حافظه رم (RAM) بدون نیاز به کامیت مجدد در گیت‌هاب برای تغییرات بعدی
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

TARGET_SCRIPT_NAME = "portfolio_shield1_sim.py"
MAX_RETRY_ATTEMPTS = 5
RETRY_BACKOFF_SECONDS = (2, 4, 8, 16, 25)
NON_RETRYABLE_HTTP_CODES = (400, 401, 403, 404)


def _urlopen_with_retry(req, timeout, action_label):
    last_err = None
    for attempt in range(1, MAX_RETRY_ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", errors="replace").strip()[:250]
            except Exception:
                pass
            last_err = f"HTTP {e.code} {e.reason}" + (f" | {err_body}" if err_body else "")
            if e.code in NON_RETRYABLE_HTTP_CODES:
                print(f"[!] خطای غیرقابل‌تکرار در {action_label}: {last_err}")
                return None, None
            print(f"[!] تلاش {attempt} از {MAX_RETRY_ATTEMPTS} در {action_label} ناموفق بود: {last_err}")
        except Exception as e:
            last_err = str(e)
            print(f"[!] تلاش {attempt} از {MAX_RETRY_ATTEMPTS} در {action_label} با خطای شبکه مواجه شد: {last_err}")

        if attempt < MAX_RETRY_ATTEMPTS:
            wait_sec = RETRY_BACKOFF_SECONDS[min(attempt - 1, len(RETRY_BACKOFF_SECONDS) - 1)]
            print(f"[*] صبر {wait_sec} ثانیه‌ای پیش از تلاش مجدد برای {action_label}...")
            time.sleep(wait_sec)

    print(f"[!] خطا: {action_label} پس از {MAX_RETRY_ATTEMPTS} تلاش ناموفق ماند ({last_err}).")
    return None, None


def get_gdrive_access_token():
    client_id = os.environ.get("GDRIVE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("GDRIVE_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("GDRIVE_REFRESH_TOKEN", "").strip()
    folder_id = os.environ.get("GDRIVE_FOLDER_ID", "").strip()

    if not (client_id and client_secret and refresh_token and folder_id):
        print(
            "[!] خطا: متغیرهای محیطی گوگل درایو (GDRIVE_CLIENT_ID, GDRIVE_CLIENT_SECRET, GDRIVE_REFRESH_TOKEN, GDRIVE_FOLDER_ID) "
            "در GitHub Secrets یا محیط اجرا تنظیم نشده‌اند!"
        )
        return None, folder_id

    data = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    status, raw = _urlopen_with_retry(req, timeout=15.0, action_label="دریافت Access Token از گوگل درایو")
    if status == 200 and raw:
        try:
            body = json.loads(raw.decode("utf-8"))
            tok = body.get("access_token")
            if tok:
                return tok, folder_id
        except Exception as e:
            print(f"[!] خطا در پردازش پاسخ Access Token گوگل درایو: {e}")
    return None, folder_id


def gdrive_find_latest_file_id(access_token, folder_id, filename):
    q = f"'{folder_id}' in parents and name = '{filename}' and trashed = false"
    params = urllib.parse.urlencode(
        {
            "q": q,
            "fields": "files(id, name, modifiedTime, size)",
            "orderBy": "modifiedTime desc",
            "pageSize": 5,
        }
    )
    url = f"https://www.googleapis.com/drive/v3/files?{params}"
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {access_token}"}, method="GET"
    )
    status, raw = _urlopen_with_retry(req, timeout=15.0, action_label=f"جستجوی فایل {filename} در گوگل درایو")
    if status == 200 and raw:
        try:
            files = json.loads(raw.decode("utf-8")).get("files") or []
            if files:
                return files[0].get("id"), files[0].get("modifiedTime", "")
        except Exception as e:
            print(f"[!] خطا در پردازش نتیجه جستجوی فایل {filename}: {e}")
    return None, ""


def gdrive_download_file(access_token, file_id):
    url = f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media"
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {access_token}"}, method="GET"
    )
    status, raw = _urlopen_with_retry(req, timeout=25.0, action_label="دانلود اسکریپت از گوگل درایو")
    if status == 200 and raw:
        return raw.decode("utf-8", errors="replace")
    return None


def main():
    print("=" * 80)
    print("  لانچر ابری نگهبان پرتفوی مفید (بارگذاری مستقیم از Google Drive در RAM | مجهز به Retry خودکار)")
    print("=" * 80)

    access_token, folder_id = get_gdrive_access_token()
    if not access_token:
        sys.exit(1)

    fid, mod_time = gdrive_find_latest_file_id(
        access_token, folder_id, TARGET_SCRIPT_NAME
    )
    if not fid:
        print(
            f"[!] خطا: فایل «{TARGET_SCRIPT_NAME}» در پوشه گوگل درایو ({folder_id}) یافت نشد!"
        )
        sys.exit(1)

    print(
        f"[+] آخرین نسخه «{TARGET_SCRIPT_NAME}» در گوگل درایو یافت شد (آخرین ویرایش: {mod_time}). در حال بارگذاری در حافظه رم..."
    )
    remote_code = gdrive_download_file(access_token, fid)
    if not remote_code or len(remote_code) < 1000:
        print(f"[!] خطا: محتوای دانلودشده «{TARGET_SCRIPT_NAME}» ناقص یا خالی است!")
        sys.exit(1)

    print(
        f"[+] کد نگهبان پرتفوی مفید ({len(remote_code):,} بایت) با موفقیت در RAM بارگذاری شد. شروع اجرا...\n"
        + "=" * 80
    )
    exec_globals = {
        "__name__": "__main__",
        "__file__": os.path.join(
            os.path.dirname(os.path.abspath(__file__)), TARGET_SCRIPT_NAME
        ),
        "__builtins__": __builtins__,
    }
    exec(
        compile(remote_code, f"<gdrive_cloud:{TARGET_SCRIPT_NAME}>", "exec"),
        exec_globals,
    )


if __name__ == "__main__":
    main()
