#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
لانچر هوشمند، فوق‌سریع و تک‌نسخه‌ای سرخطی مفید (launcher.py — نسخه ۵: یکپارچه sarkhati.py برای PC و موبایل + sarkhati_config.json + بدون کش Temp)
-------------------------------------------------------------------------------------------------------------------------------------------
ویژگی‌ها:
۱) تک‌نسخه‌ای کامل: روی تمام دستگاه‌ها (ویندوز، لینوکس/گیت‌هاب، Termux و Pydroid 3) جدیدترین نسخه واحد «sarkhati.py» را اجرا می‌کند.
۲) کشف ۱۰۰٪ زنده فایل‌ها صرفاً از پوشه فعال sarkhati بدون هیچ کش شناسه یا کد در پوشه Temp (روی PC و موبایل).
۳) بارگذاری جداگانه تنظیمات روزانه (لیست نمادها، نام کاربری و رمز عبور) از فایل sarkhati_config.json بدون نیاز به دستکاری کد اصلی.
   - اگر نسخه محلی sarkhati_config.json کنار لانچر جدیدتر از گوگل درایو باشد، نسخه جدیدتر اعمال و همزمان به درایو ارسال می‌شود.
۴) تضمین بارگذاری اجباری و زنده sarkhati.py و ml_model_state.json از گوگل درایو با تلاش مجدد اختصاصی.
۵) پاک‌سازی خودکار تمام فایل‌های کش منسوخ Temp در بدو شروع روی تمام دستگاه‌ها.
"""

import base64
import datetime
import glob
import json
import os
import platform
import re
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request

GDRIVE_FOLDER_ID = ""
DEFAULT_GDRIVE_CLIENT_ID = ""
DEFAULT_GDRIVE_CLIENT_SECRET = ""
DEFAULT_GDRIVE_REFRESH_TOKEN = ""

UNIFIED_SCRIPT_FILENAME = "sarkhati.py"


def _normalize_digits(text):
    persian_digits = "۰۱۲۳۴۵۶۷۸۹"
    arabic_digits = "٠١٢٣٤٥٦٧٨٩"
    for i in range(10):
        text = text.replace(persian_digits[i], str(i)).replace(arabic_digits[i], str(i))
    return text.strip()


def _parse_rfc3339_to_epoch(ts_str):
    if not ts_str:
        return 0.0
    try:
        s = str(ts_str).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.datetime.fromisoformat(s).timestamp()
    except Exception:
        return 0.0


def _cleanup_all_legacy_temp_caches():
    """حذف خودکار تمام فایل‌های کش منسوخ Temp روی همه دستگاه‌ها (PC و موبایل)."""
    try:
        tdir = tempfile.gettempdir()
        patterns = [
            os.path.join(tdir, ".sarkhati_folder_ids_*.json"),
            os.path.join(tdir, ".sarkhati_cloud_ram_backup.json"),
            os.path.join(tdir, ".sarkhati_cloud_cache_*.py"),
        ]
        for pat in patterns:
            for fp in glob.glob(pat):
                try:
                    os.remove(fp)
                except Exception:
                    pass
    except Exception:
        pass


def detect_execution_platform():
    """تشخیص دقیق محیط اجرا (Termux، Pydroid 3، اندروید، ویندوز یا لینوکس) با فایل هدف واحد sarkhati.py"""
    env_keys = set(os.environ.keys())
    prefix = os.environ.get("PREFIX", "").lower()
    plat_str = platform.platform().lower()
    exe_str = (sys.executable or "").lower()
    home_str = os.environ.get("HOME", "").lower()
    path_str = os.environ.get("PATH", "").lower()

    is_termux = (
        "TERMUX_VERSION" in env_keys
        or "com.termux" in prefix
        or "com.termux" in exe_str
        or "com.termux" in home_str
    )
    if is_termux:
        return "MOBILE", UNIFIED_SCRIPT_FILENAME, "موبایل اندروید (Termux)"

    is_pydroid = (
        "pydroid" in exe_str
        or "pydroid" in home_str
        or "pydroid" in path_str
        or "ru.iiec.pydroid" in home_str
    )
    if is_pydroid:
        return "MOBILE", UNIFIED_SCRIPT_FILENAME, "موبایل اندروید (Pydroid 3)"

    is_mobile = (
        "ANDROID_ROOT" in env_keys
        or "ANDROID_DATA" in env_keys
        or "android" in plat_str
    )
    if is_mobile:
        return "MOBILE", UNIFIED_SCRIPT_FILENAME, "موبایل اندروید"

    if sys.platform == "emscripten" or "emscripten" in plat_str or "_pyodide" in sys.modules:
        return "EMSCRIPTEN", UNIFIED_SCRIPT_FILENAME, "موبایل (Acode / Pyodide WebAssembly - فاقد سوکت شبکه مستقیم)"
    if sys.platform == "win32":
        return "PC", UNIFIED_SCRIPT_FILENAME, "ویندوز (PC)"
    return "PC", UNIFIED_SCRIPT_FILENAME, f"کامپیوتر ({platform.system()})"


def prompt_target_time():
    """دریافت ساعت اجرای سرخطی از کاربر (یا آرگومان خط فرمان)"""
    if len(sys.argv) > 1:
        raw_arg = _normalize_digits(sys.argv[1])
        if raw_arg.lower() in ("auto", "none", "08:45", "08:45:00", "default"):
            return None
        if re.match(r"^\d{1,2}:\d{1,2}$", raw_arg):
            h, m = raw_arg.split(":")
            return f"{int(h):02d}:{int(m):02d}:00"
        if re.match(r"^\d{1,2}:\d{1,2}:\d{1,2}$", raw_arg):
            h, m, s = raw_arg.split(":")
            return f"{int(h):02d}:{int(m):02d}:{int(s):02d}"

    print("=" * 72)
    print(" لانچر هوشمند ابری سرخطی مفید (نسخه ۵ — تک‌نسخه‌ای sarkhati.py | بدون کش Temp)")
    print("=" * 72)
    try:
        user_in = input(
            "[?] ساعت اجرای کد را وارد کنید (مثلاً 08:30:00 برای تست، یا فقط Enter بزنید برای سرخطی اصلی 08:45:00): "
        )
    except EOFError:
        user_in = ""

    clean_in = _normalize_digits(user_in or "")
    if not clean_in or clean_in.lower() in ("none", "auto", "default"):
        print("[+] حالت انتخاب‌شده: سرخطی اصلی خودکار (08:45:00)")
        return None

    if re.match(r"^\d{1,2}:\d{1,2}$", clean_in):
        h, m = clean_in.split(":")
        formatted = f"{int(h):02d}:{int(m):02d}:00"
        print(f"[+] ساعت هدف انتخاب‌شده برای اجرا: {formatted}")
        return formatted

    if re.match(r"^\d{1,2}:\d{1,2}:\d{1,2}$", clean_in):
        h, m, s = clean_in.split(":")
        formatted = f"{int(h):02d}:{int(m):02d}:{int(s):02d}"
        print(f"[+] ساعت هدف انتخاب‌شده برای اجرا: {formatted}")
        return formatted

    print(f"[!] فرمت ساعت «{clean_in}» استاندارد نبود؛ به طور خودکار روی ساعت اصلی بازار (08:45:00) تنظیم شد.")
    return None


def get_gdrive_access_token(timeout_sec=3.0):
    client_id = os.environ.get("GDRIVE_CLIENT_ID", "").strip() or DEFAULT_GDRIVE_CLIENT_ID
    client_secret = os.environ.get("GDRIVE_CLIENT_SECRET", "").strip() or DEFAULT_GDRIVE_CLIENT_SECRET
    refresh_token = os.environ.get("GDRIVE_REFRESH_TOKEN", "").strip() or DEFAULT_GDRIVE_REFRESH_TOKEN
    folder_id = os.environ.get("GDRIVE_FOLDER_ID", "").strip() or GDRIVE_FOLDER_ID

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
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            if resp.status == 200:
                body = json.loads(resp.read().decode("utf-8"))
                return body.get("access_token"), folder_id
    except Exception:
        pass
    return None, folder_id


def gdrive_resolve_active_folder_files(access_token, folder_id, timeout_sec=3.0):
    """کشف ۱۰۰٪ زنده و بدون کش از داخل پوشه فعال sarkhati (شناسه و زمان آخرین ویرایش هر فایل)."""
    q = f"'{folder_id}' in parents and trashed = false"
    params = urllib.parse.urlencode(
        {"q": q, "fields": "files(id,name,modifiedTime)", "orderBy": "modifiedTime desc", "pageSize": 50}
    )
    url = f"https://www.googleapis.com/drive/v3/files?{params}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {access_token}"}, method="GET")
    fresh_ids = {}
    fresh_mtimes = {}
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            if resp.status == 200:
                body = json.loads(resp.read().decode("utf-8"))
                for f_obj in (body.get("files") or []):
                    fn = f_obj.get("name")
                    fid = f_obj.get("id")
                    if fn and fid and fn not in fresh_ids:
                        fresh_ids[fn] = fid
                        fresh_mtimes[fn] = _parse_rfc3339_to_epoch(f_obj.get("modifiedTime"))
    except Exception:
        pass
    return fresh_ids, fresh_mtimes


def gdrive_download_file_by_id(access_token, file_id, timeout_sec=4.0):
    url = f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {access_token}"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            if resp.status == 200:
                return resp.read().decode("utf-8", errors="replace")
    except Exception:
        pass
    return None


def gdrive_upload_json_text(access_token, folder_id, file_id, filename, text_content, timeout_sec=4.0):
    raw_bytes = text_content.encode("utf-8")
    try:
        if file_id:
            url = f"https://www.googleapis.com/upload/drive/v3/files/{file_id}?uploadType=media"
            req = urllib.request.Request(
                url,
                data=raw_bytes,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json; charset=UTF-8",
                },
                method="PATCH",
            )
        else:
            boundary = "===GDriveLauncherCfgBoundary==="
            meta = json.dumps({"name": filename, "parents": [folder_id]}).encode("utf-8")
            body = (
                f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode("utf-8")
                + meta
                + f"\r\n--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode("utf-8")
                + raw_bytes
                + f"\r\n--{boundary}--\r\n".encode("utf-8")
            )
            url = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart"
            req = urllib.request.Request(
                url,
                data=body,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": f"multipart/related; boundary={boundary}",
                },
                method="POST",
            )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            return resp.status in (200, 201)
    except Exception:
        return False


def _extract_script_version_score(txt):
    if not txt:
        return (0, 0)
    matches = re.findall(r'(?:"version"\s*:\s*"|SCRIPT_VERSION\s*=\s*"|\b)(\d+)\.(\d+)-[A-Za-z0-9_]+', txt)
    if matches:
        return max((int(a), int(b)) for a, b in matches)
    m2 = re.search(r'"version"\s*:\s*"(\d+)\.(\d+)', txt)
    if m2:
        return (int(m2.group(1)), int(m2.group(2)))
    return (1, 0)


def _find_local_folder_fallback_script(script_filename):
    """جستجوی پشتیبان صرفاً از فایل sarkhati.py همگام‌شده کنار لانچر (بدون هیچ استفاده‌ای از Temp)."""
    base_dir = os.path.dirname(os.path.abspath(globals().get("__file__") or "launcher.py"))
    cand_names = [script_filename]
    if UNIFIED_SCRIPT_FILENAME not in cand_names:
        cand_names.append(UNIFIED_SCRIPT_FILENAME)

    candidates = []
    for cname in cand_names:
        cand_path = os.path.join(base_dir, cname)
        if os.path.exists(cand_path):
            try:
                mtime = os.path.getmtime(cand_path)
                with open(cand_path, "r", encoding="utf-8") as rf:
                    txt = rf.read()
                if len(txt) > 1000:
                    ver_score = _extract_script_version_score(txt)
                    candidates.append((ver_score, mtime, txt, f"فایل همگام‌شده پوشه محلی ({cname})"))
            except Exception:
                pass
    if candidates:
        candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return candidates[0][2], candidates[0][3]
    return None, None


def _read_local_config_if_present(base_dir):
    cfg_path = os.path.join(base_dir, "sarkhati_config.json")
    if os.path.exists(cfg_path):
        try:
            mtime = os.path.getmtime(cfg_path)
            with open(cfg_path, "r", encoding="utf-8-sig") as rf:
                txt = rf.read().strip()
            if txt:
                json.loads(txt)
                return txt, mtime
        except Exception:
            pass
    return None, 0.0


def main():
    chosen_time = prompt_target_time()
    _, script_filename, plat_label = detect_execution_platform()
    _cleanup_all_legacy_temp_caches()

    print(f"[+] پلتفرم شناسایی‌شده: {plat_label} -> فایل هدف ابری (تک‌نسخه‌ای): {script_filename}")

    os.environ["SARKHATI_TARGET_TIME_OVERRIDE"] = chosen_time if chosen_time else "None"
    os.environ["SARKHATI_EXEC_PLATFORM_LABEL"] = plat_label

    base_dir = os.path.dirname(os.path.abspath(globals().get("__file__") or "launcher.py"))
    offline_code, offline_label = _find_local_folder_fallback_script(script_filename)
    local_cfg_txt, local_cfg_mtime = _read_local_config_if_present(base_dir)
    has_fallback = bool(offline_code)
    max_wait_sec = 12.0

    print(f"[*] در حال دریافت زنده آخرین نسخه و تنظیمات از پوشه sarkhati گوگل درایو (حداکثر انتظار: {max_wait_sec:.1f} ثانیه)...", flush=True)
    t0 = time.time()
    cloud_results = {
        "script": None,
        "token.txt": None,
        "ml_model_state.json": None,
        "sarkhati_config.json": None,
        "access_token": None,
        "folder_id": GDRIVE_FOLDER_ID,
        "active_ids": {},
        "active_mtimes": {},
    }

    def _parallel_cloud_loader():
        acc_tok, folder_id = get_gdrive_access_token(timeout_sec=3.0 if has_fallback else 4.0)
        if not acc_tok:
            return
        cloud_results["access_token"] = acc_tok
        cloud_results["folder_id"] = folder_id
        os.environ["SARKHATI_GDRIVE_ACCESS_TOKEN"] = acc_tok

        active_ids, active_mtimes = gdrive_resolve_active_folder_files(
            acc_tok, folder_id, timeout_sec=3.0 if has_fallback else 3.5
        )
        cloud_results["active_ids"] = active_ids or {}
        cloud_results["active_mtimes"] = active_mtimes or {}

        def _dl(key_name, fid):
            if not fid:
                return
            txt = gdrive_download_file_by_id(acc_tok, fid, timeout_sec=3.5 if has_fallback else 4.5)
            if txt and len(txt.strip()) > 10:
                cloud_results[key_name] = txt

        t_list = [
            threading.Thread(target=_dl, args=("script", active_ids.get(script_filename)), daemon=True),
            threading.Thread(target=_dl, args=("token.txt", active_ids.get("token.txt")), daemon=True),
            threading.Thread(target=_dl, args=("ml_model_state.json", active_ids.get("ml_model_state.json")), daemon=True),
            threading.Thread(target=_dl, args=("sarkhati_config.json", active_ids.get("sarkhati_config.json")), daemon=True),
        ]
        for th in t_list:
            th.start()
        for th in t_list:
            th.join(timeout=4.5 if has_fallback else 6.0)

        # تلاش مجدد اختصاصی برای فایل اصلی و فایل‌های حیاتی
        for key_name, fname in (
            ("script", script_filename),
            ("ml_model_state.json", "ml_model_state.json"),
            ("sarkhati_config.json", "sarkhati_config.json"),
        ):
            if not cloud_results.get(key_name):
                cfid = (cloud_results.get("active_ids") or {}).get(fname)
                if not cfid:
                    ref_ids, ref_mtimes = gdrive_resolve_active_folder_files(acc_tok, folder_id, timeout_sec=3.0)
                    if ref_ids:
                        cloud_results["active_ids"] = ref_ids
                        cloud_results["active_mtimes"] = ref_mtimes
                        cfid = ref_ids.get(fname)
                if cfid:
                    for _ in range(2):
                        ctxt = gdrive_download_file_by_id(acc_tok, cfid, timeout_sec=4.5)
                        if ctxt and len(ctxt.strip()) > 10:
                            cloud_results[key_name] = ctxt
                            break

    loader_thread = threading.Thread(target=_parallel_cloud_loader, daemon=True)
    loader_thread.start()
    loader_thread.join(timeout=max_wait_sec)
    elapsed_ms = (time.time() - t0) * 1000.0

    remote_code = cloud_results.get("script")
    preloaded_ram_files = {}
    if cloud_results.get("token.txt"):
        preloaded_ram_files["token.txt"] = cloud_results["token.txt"].strip()
    if cloud_results.get("ml_model_state.json"):
        preloaded_ram_files["ml_model_state.json"] = cloud_results["ml_model_state.json"]

    # انتخاب هوشمند جدیدترین sarkhati_config.json (درایو یا محلی در صورت ویرایش تازه قبل از سینک Drive Desktop)
    drive_cfg_txt = cloud_results.get("sarkhati_config.json")
    drive_cfg_mtime = float((cloud_results.get("active_mtimes") or {}).get("sarkhati_config.json") or 0.0)
    cfg_source_note = ""
    if local_cfg_txt and ((not drive_cfg_txt) or (local_cfg_mtime > drive_cfg_mtime + 2.0)):
        preloaded_ram_files["sarkhati_config.json"] = local_cfg_txt
        cfg_source_note = "sarkhati_config.json محلی جدیدتر (همگام‌سازی خودکار به درایو)"
        if cloud_results.get("access_token"):
            threading.Thread(
                target=gdrive_upload_json_text,
                args=(
                    cloud_results["access_token"],
                    cloud_results["folder_id"],
                    (cloud_results.get("active_ids") or {}).get("sarkhati_config.json"),
                    "sarkhati_config.json",
                    local_cfg_txt,
                ),
                daemon=True,
            ).start()
    elif drive_cfg_txt:
        preloaded_ram_files["sarkhati_config.json"] = drive_cfg_txt
        cfg_source_note = "sarkhati_config.json زنده درایو"

    if remote_code and len(remote_code) > 1000:
        parts_ok = []
        if "ml_model_state.json" in preloaded_ram_files:
            parts_ok.append("ml_model_state.json زنده")
        if cfg_source_note:
            parts_ok.append(cfg_source_note)
        info_badge = " + ".join(parts_ok) if parts_ok else "هشدار: فایل‌های مدل/تنظیمات دریافت نشد"
        print(f"[+] آخرین نسخه زنده «{script_filename}» ({info_badge}) در {elapsed_ms:.0f}ms مستقیماً از گوگل درایو در رم بارگذاری شد (بدون کش Temp).")
        skip_inner_gdrive = True
    elif offline_code:
        remote_code = offline_code
        skip_inner_gdrive = True
        print(f"[+] گوگل درایو در {elapsed_ms:.0f}ms پاسخ نداد؛ اجرای فوری از روی {offline_label}!")
    else:
        print(f"[!] خطا: امکان دریافت {script_filename} از گوگل درایو وجود نداشت (اتصال اینترنت/VPN را بررسی کنید).")
        sys.exit(1)

    if preloaded_ram_files:
        try:
            b64_payload = base64.b64encode(
                json.dumps(preloaded_ram_files, ensure_ascii=False).encode("utf-8")
            ).decode("ascii")
            os.environ["SARKHATI_PRELOADED_RAM_B64"] = b64_payload
        except Exception:
            pass

    exec_globals = {
        "__name__": "__main__",
        "__file__": os.path.join(base_dir, script_filename),
        "__builtins__": __builtins__,
        "_PRELOADED_CLOUD_RAM_FILES": preloaded_ram_files,
        "_PRELOADED_GDRIVE_FILE_IDS": cloud_results.get("active_ids") or {},
        "_PRELOADED_GDRIVE_SKIP": skip_inner_gdrive,
    }
    exec(compile(remote_code, f"<gdrive_cloud:{script_filename}>", "exec"), exec_globals)


if __name__ == "__main__":
    main()
