import os
import re
import glob
import json
import time
import html
import requests
from datetime import datetime, timezone, timedelta

# توقيت المدينة المنورة (UTC+3)
AST_TZ = timezone(timedelta(hours=3))

# النافذة الزمنية الممتدة (من 4 أغسطس 2025 وحتى نهاية نوفمبر 2026 لاصطياد الرفع المتأخر)
YT_START_ISO = "2025-08-04T00:00:00Z"
YT_END_ISO = "2026-11-30T23:59:59Z"
TS_WINDOW_START = int(datetime(2025, 8, 4, 0, 0, 0, tzinfo=AST_TZ).timestamp())

YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "").strip()
SERPER_API_KEY = os.getenv("SERPER_API_KEY", "").strip()

# مصفوفة البحث المزدوجة: (1) فلوقات عمرة أغسطس 2025  (2) توثيق الدفن الطويل
SEARCH_MATRIX = {
    "Russian_Caucasus": {
        "label": "🇷🇺 روسيا والقوقاز",
        "vlogs": [
            "умра август 2025 медина",
            "медина август 2025 влог",
            "медина баки влог 2025",
            "кладбище баки медина влог"
        ],
        "docs": [
            "как хоронят в медине баки",
            "похороны на кладбище баки медина",
            "джаннат аль баки похороны"
        ]
    },
    "Central_Asia": {
        "label": "🇰🇿 كازاخستان وآسيا الوسطى",
        "vlogs": [
            "умра тамыз 2025 мәдина",
            "мәдина 2025 влог бақи",
            "umra avgust 2025 madina",
            "madina baqi qabristoni 2025"
        ],
        "docs": [
            "бақи зираты жерлеу",
            "baqi qabristoni dafn marosimi"
        ]
    },
    "French": {
        "label": "🇫🇷 فرنسي ومغاربي",
        "vlogs": [
            "omra aout 2025 medine",
            "omra août 2025 médine vlog",
            "médine cimetière baqi vlog 2025",
            "visite baqi médine 2025"
        ],
        "docs": [
            "enterrement baqi médine",
            "comment se passe un enterrement médine"
        ]
    },
    "Arabic_Maghrebi": {
        "label": "🇩🇿 عربي وجزائري",
        "vlogs": [
            "عمرة أغسطس 2025 المدينة",
            "عمرة صفر 1447 المدينة المنورة",
            "جولة في مقبرة البقيع 2025",
            "زيارة البقيع بعد الفجر 2025"
        ],
        "docs": [
            "طريقة الدفن في مقبرة البقيع",
            "كيفية الدفن في البقيع"
        ]
    }
}

# كلمات استبعاد صارمة للضوضاء والسبام
SPAM_BLOCKLIST = [
    "whatsappstatus", "whatsapp status", "islamicstatus", "islamic status", "naat",
    "duet", "subscribemychannel", "hanma", "grappler", "yujiro", "anime", "manga",
    "gaming", "pubg", "roblox", "free fire", "minecraft", "recipe", "cooking",
    "تفسير حلم", "تفسير الاحلام", "مسلسل", "حلقة", "فيلم", "لعبة", "حالات واتس",
    "ستوريات", "لطميات", "موالد", "المولد النبوي", "بقيع اسوان", "وادي السلام"
]

# كلمات إلزامية لضمان أن الفيديو مرتبط بالمدينة المنورة أو البقيع أو العمرة
RELEVANCE_WORDS = [
    "بقيع", "البقيع", "الغرقد", "المدينة", "المدينه", "عمرة", "عمره", "دفن", "جناز", "مقبر",
    "baqi", "baki", "baqee", "madina", "medina", "médine", "medine", "omra", "umra", "umrah",
    "cimetière", "cimetiere", "enterrement", "inhumation",
    "баки", "бақи", "бақеъ", "медина", "мәдина", "умра", "кладбище", "похороны", "хоронят",
    "жерлеу", "зираты", "qabriston", "dafn"
]

results_db = {}
ignored_urls = set()
ignored_yt_ids = set()
skipped_from_backup = 0


def extract_yt_id(url):
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", url or "")
    return m.group(1) if m else None


def load_ignored_from_backups():
    """قراءة ملفات الحفظ المرفوعة في المستودع لاستبعاد ما شاهدته أو حذفته سابقاً"""
    backup_files = sorted(set(glob.glob("*backup*.json") + glob.glob("ignored*.json")))
    for path in backup_files:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            starred = set(data.get("starred", []))
            trashed = data.get("trashed", [])
            seen = list(data.get("seen", {}).keys()) if isinstance(data.get("seen"), dict) else []

            for u in trashed + seen:
                if u in starred:
                    continue
                ignored_urls.add(u.split("?")[0] if ("tiktok.com" in u or "instagram.com" in u) else u)
                ignored_urls.add(u)
                yt_id = extract_yt_id(u)
                if yt_id:
                    ignored_yt_ids.add(yt_id)
            print(f"[*] تم تحميل سجل الاستبعاد من: {path} ({len(ignored_urls)} رابط محجوب).")
        except Exception as e:
            print(f"[!] تعذر قراءة ملف الحفظ {path}: {e}")


def is_already_ignored(url):
    global skipped_from_backup
    clean = url.split("?")[0] if ("tiktok.com" in url or "instagram.com" in url) else url
    if url in ignored_urls or clean in ignored_urls:
        skipped_from_backup += 1
        return True
    yt_id = extract_yt_id(url)
    if yt_id and yt_id in ignored_yt_ids:
        skipped_from_backup += 1
        return True
    return False


def is_valid_video_url(url):
    """رفض روابط تحويل جوجل المكسورة والمنشورات النصية قبل حفظها"""
    if not url or not url.startswith("http"):
        return False
    u = url.lower()
    # رفض روابط جوجل المشفرة والمكسورة
    if "google.com/goto" in u or "google.com/url" in u or "google.com/search" in u:
        return False
    # رفض منشورات وصور فيسبوك النصية (نقبل الفيديو والريلز فقط)
    if "facebook.com" in u and any(x in u for x in ["/posts/", "/photos/", "/permalink/", "/story.php"]):
        return False
    # رفض منشورات الصور في إنستغرام (نقبل الريلز فقط)
    if "instagram.com/p/" in u:
        return False
    # رفض صفحات قنوات تيلجرام النصية
    if "t.me/s/" in u:
        return False
    return True


def is_clean_and_relevant(title, snippet):
    text = f"{title} {snippet}".lower()
    for bad in SPAM_BLOCKLIST:
        if bad in text:
            return False
    for req in RELEVANCE_WORDS:
        if req in text:
            return True
    return False


def parse_iso_duration(iso_str):
    if not iso_str:
        return -1
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso_str)
    if not m:
        return -1
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)


def parse_clock_duration(dur_str):
    if not dur_str:
        return -1
    parts = re.findall(r"\d+", str(dur_str))
    if not parts:
        return -1
    nums = [int(p) for p in parts]
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    if len(nums) == 1:
        return nums[0]
    return -1


def format_duration(seconds):
    if seconds is None or seconds < 0:
        return "غير محددة"
    mins, secs = divmod(int(seconds), 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def decode_tiktok_timestamp(url):
    match = re.search(r"/video/(\d{19})", url)
    if match:
        vid_id = int(match.group(1))
        unix_ts = vid_id >> 32
        dt = datetime.fromtimestamp(unix_ts, tz=AST_TZ)
        return dt.strftime("%Y-%m-%d %H:%M"), unix_ts
    return None, 0


def detect_platform(url):
    u = url.lower()
    if "youtube.com" in u or "youtu.be" in u:
        return "YouTube"
    if "vk.com" in u or "vkvideo.ru" in u or "ok.ru" in u:
        return "VK"
    if "tiktok.com" in u:
        return "TikTok"
    if "facebook.com" in u or "fb.watch" in u:
        return "Facebook"
    if "instagram.com" in u:
        return "Instagram"
    if "dailymotion.com" in u:
        return "Dailymotion"
    return "Other"


def mentions_baqi_explicitly(title, snippet):
    text = f"{title} {snippet}".lower()
    return any(w in text for w in [
        "بقيع", "البقيع", "الغرقد", "دفن", "جناز", "قبر",
        "baqi", "baki", "baqee", "enterrement", "cimetière", "cimetiere",
        "баки", "бақи", "бақеъ", "кладбище", "похороны", "хоронят", "жерлеу", "qabriston", "dafn"
    ])


def add_result(url, title, platform, group_key, kind, published_at, thumbnail="", snippet="", duration_sec=-1, views=-1):
    if not is_valid_video_url(url):
        return
    if is_already_ignored(url):
        return
    if not is_clean_and_relevant(title or "", snippet or ""):
        return
    # استبعاد المقاطع القصيرة جداً (< 45 ثانية) إذا كانت مدتها معروفة
    if 0 <= duration_sec < 45:
        return

    clean_url = url.split("?")[0] if ("tiktok.com" in url or "instagram.com" in url) else url
    yt_id = extract_yt_id(clean_url)
    if yt_id:
        clean_url = f"https://www.youtube.com/watch?v={yt_id}"

    baqi_hit = mentions_baqi_explicitly(title or "", snippet or "")

    if clean_url in results_db:
        ex = results_db[clean_url]
        if thumbnail and not ex["thumbnail"]:
            ex["thumbnail"] = thumbnail
        if duration_sec > ex["duration_sec"]:
            ex["duration_sec"] = duration_sec
        if baqi_hit:
            ex["baqi_hit"] = True
        return

    results_db[clean_url] = {
        "url": clean_url,
        "title": title or "مقطع توثيقي",
        "platform": platform,
        "group": group_key,
        "kind": kind,  # "vlog" or "doc"
        "published_at": published_at,
        "thumbnail": thumbnail,
        "snippet": snippet or "",
        "duration_sec": duration_sec,
        "views": views,
        "baqi_hit": baqi_hit
    }


def search_youtube_long_and_medium():
    """1. إجبار YouTube API على جلب الفيديوهات المتوسطة (4-20 دقيقة) والطويلة (+20 دقيقة) فقط"""
    if not YOUTUBE_API_KEY:
        print("[!] YOUTUBE_API_KEY غير متوفر.")
        return

    print("[*] 1/3 جاري البحث في YouTube (فيديوهات متوسطة وطويلة فقط من أغسطس 2025 حتى اليوم)...")
    found_ids = {}
    quota_hit = False

    for group_key, gdata in SEARCH_MATRIX.items():
        if quota_hit:
            break
        # فحص استعلامات الفلوقات (متوسط + طويل)
        for kw in gdata["vlogs"]:
            if quota_hit:
                break
            for dur_filter in ["medium", "long"]:
                params = {
                    "part": "snippet",
                    "type": "video",
                    "videoDuration": dur_filter,
                    "q": kw,
                    "publishedAfter": YT_START_ISO,
                    "publishedBefore": YT_END_ISO,
                    "maxResults": 30,
                    "order": "relevance",
                    "key": YOUTUBE_API_KEY
                }
                try:
                    res = requests.get("https://www.googleapis.com/youtube/v3/search", params=params, timeout=12)
                    if res.status_code in [403, 429]:
                        print("[!] وصلت حصة YouTube اليومية للحد الأقصى؛ سيتم استكمال البحث عبر المحركات الأخرى.")
                        quota_hit = True
                        break
                    if res.status_code == 200:
                        for item in res.json().get("items", []):
                            vid_id = item["id"]["videoId"]
                            if vid_id not in found_ids:
                                found_ids[vid_id] = (item["snippet"], group_key, "vlog")
                except Exception as e:
                    print(f"[!] خطأ يوتيوب: {e}")
                time.sleep(0.15)

        # فحص استعلامات التوثيق الطويل للدفن (متوسط 4-20 دقيقة)
        for kw in gdata["docs"]:
            if quota_hit:
                break
            params = {
                "part": "snippet",
                "type": "video",
                "videoDuration": "medium",
                "q": kw,
                "publishedAfter": YT_START_ISO,
                "publishedBefore": YT_END_ISO,
                "maxResults": 30,
                "order": "relevance",
                "key": YOUTUBE_API_KEY
            }
            try:
                res = requests.get("https://www.googleapis.com/youtube/v3/search", params=params, timeout=12)
                if res.status_code in [403, 429]:
                    quota_hit = True
                    break
                if res.status_code == 200:
                    for item in res.json().get("items", []):
                        vid_id = item["id"]["videoId"]
                        if vid_id not in found_ids:
                            found_ids[vid_id] = (item["snippet"], group_key, "doc")
            except Exception as e:
                print(f"[!] خطأ يوتيوب: {e}")
            time.sleep(0.15)

    # جلب المدة الدقيقة وعدد المشاهدات بدفعات من 50 فيديو (تكلفة شبه معدومة)
    id_list = list(found_ids.keys())
    meta_map = {}
    for i in range(0, len(id_list), 50):
        batch = id_list[i:i + 50]
        try:
            res = requests.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "contentDetails,statistics", "id": ",".join(batch), "key": YOUTUBE_API_KEY},
                timeout=12
            )
            if res.status_code == 200:
                for item in res.json().get("items", []):
                    dur = parse_iso_duration(item.get("contentDetails", {}).get("duration", ""))
                    views = int(item.get("statistics", {}).get("viewCount", -1))
                    meta_map[item["id"]] = (dur, views)
        except Exception as e:
            print(f"[!] خطأ جلب تفاصيل يوتيوب: {e}")

    for vid_id, (snip, group_key, kind) in found_ids.items():
        url = f"https://www.youtube.com/watch?v={vid_id}"
        pub = snip.get("publishedAt", "")[:10]
        thumb = snip.get("thumbnails", {}).get("high", {}).get("url", "")
        dur, views = meta_map.get(vid_id, (-1, -1))
        add_result(
            url, snip.get("title", ""), "YouTube", group_key, kind,
            pub, thumb, snip.get("description", ""), dur, views
        )


def serper_video_search(query, group_key, kind, endpoint="videos", forced_platform=None):
    if not SERPER_API_KEY:
        return
    headers = {"X-API-KEY": SERPER_API_KEY, "Content-Type": "application/json"}
    try:
        res = requests.post(
            f"https://google.serper.dev/{endpoint}",
            headers=headers,
            json={"q": query},
            timeout=15
        )
        if res.status_code != 200:
            return
        data = res.json()
        items = data.get("videos", []) if endpoint == "videos" else data.get("organic", [])
        for item in items:
            link = item.get("link", "")
            if not is_valid_video_url(link):
                continue
            title = item.get("title", "")
            snippet = item.get("snippet", "")
            date_str = item.get("date", "أغسطس 2025 – 2026")
            thumb = item.get("imageUrl", "")
            dur_sec = parse_clock_duration(item.get("duration", ""))
            platform = forced_platform if forced_platform else detect_platform(link)

            if platform == "TikTok":
                tt_date, unix_ts = decode_tiktok_timestamp(link)
                if tt_date:
                    date_str = tt_date
                    if unix_ts < TS_WINDOW_START:
                        continue

            add_result(link, title, platform, group_key, kind, date_str, thumb, snippet, dur_sec)
    except Exception as e:
        print(f"[!] تنبيه Serper: {e}")


def search_external_video_platforms():
    """2. مسح منصات الفيديو الحقيقية فقط (VK Video, OK Video, Facebook Watch/Reel, TikTok, Dailymotion)"""
    if not SERPER_API_KEY:
        print("[!] SERPER_API_KEY غير متوفر.")
        return

    print("[*] 2/3 جاري مسح منصات الفيديو الخارجية النظيفة (VK Video, Facebook Watch, TikTok, Dailymotion)...")
    date_filter = "after:2025-08-03"

    for group_key, gdata in SEARCH_MATRIX.items():
        all_queries = [(q, "vlog") for q in gdata["vlogs"]] + [(q, "doc") for q in gdata["docs"]]
        for kw, kind in all_queries:
            # محرك الفيديوهات لجلب الصور المصغرة والمدة
            serper_video_search(f"{kw} {date_filter}", group_key, kind, endpoint="videos")
            time.sleep(0.15)

        # استهداف روابط الفيديو الحقيقية فقط (بدون posts نصية أو روابط مكسورة)
        for kw in gdata["docs"]:
            if group_key in ["Russian_Caucasus", "Central_Asia"]:
                serper_video_search(f"site:vk.com/video {kw} {date_filter}", group_key, "doc", endpoint="search", forced_platform="VK")
                time.sleep(0.12)
                serper_video_search(f"site:vkvideo.ru {kw} {date_filter}", group_key, "doc", endpoint="search", forced_platform="VK")
                time.sleep(0.12)
                serper_video_search(f"site:ok.ru/video {kw} {date_filter}", group_key, "doc", endpoint="search", forced_platform="VK")
                time.sleep(0.12)
            else:
                serper_video_search(f"site:facebook.com/watch {kw} {date_filter}", group_key, "doc", endpoint="search", forced_platform="Facebook")
                time.sleep(0.12)
                serper_video_search(f"site:facebook.com/reel {kw} {date_filter}", group_key, "doc", endpoint="search", forced_platform="Facebook")
                time.sleep(0.12)
                serper_video_search(f"site:dailymotion.com/video {kw} {date_filter}", group_key, "doc", endpoint="search", forced_platform="Dailymotion")
                time.sleep(0.12)


def enrich_thumbnails():
    """3. استخراج صور المعاينة لروابط TikTok و VK و Dailymotion"""
    print("[*] 3/3 جاري استخراج صور المعاينة للروابط الخارجية...")
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    count = 0
    for item in results_db.values():
        if item["thumbnail"]:
            continue
        url = item["url"]
        plat = item["platform"]
        try:
            if plat == "TikTok" and "/video/" in url:
                r = requests.get("https://www.tiktok.com/oembed", params={"url": url}, timeout=5)
                if r.status_code == 200 and r.json().get("thumbnail_url"):
                    item["thumbnail"] = r.json()["thumbnail_url"]
                    count += 1
            elif plat in ["VK", "Dailymotion"]:
                r = requests.get(url, headers=headers, timeout=5)
                if r.status_code == 200:
                    m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', r.text, re.IGNORECASE)
                    if not m:
                        m = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', r.text, re.IGNORECASE)
                    if m and m.group(1).startswith("http"):
                        item["thumbnail"] = m.group(1)
                        count += 1
        except Exception:
            pass
    print(f"[+] تم استخراج {count} صورة معاينة إضافية.")


def extract_embed_url(url, platform):
    if platform == "YouTube":
        yt_id = extract_yt_id(url)
        if yt_id:
            return f"https://www.youtube.com/embed/{yt_id}?autoplay=1"
    elif platform == "TikTok":
        m = re.search(r"/video/(\d{19})", url)
        if m:
            return f"https://www.tiktok.com/embed/v2/{m.group(1)}"
    elif platform == "Dailymotion":
        m = re.search(r"/video/([a-zA-Z0-9]+)", url)
        if m:
            return f"https://www.dailymotion.com/embed/video/{m.group(1)}?autoplay=1"
    return ""


def generate_vlogs_html():
    """بناء صفحة vlogs.html النقية لصيد الفلوقات والتوثيق الطويل"""
    # ترتيب: الفيديوهات التي تذكر البقيع/الدفن صراحة أولاً، ثم التوثيقية ثم الفلوقات الأطول
    sorted_items = sorted(
        results_db.values(),
        key=lambda x: (
            not x["baqi_hit"],
            0 if x["kind"] == "doc" else 1,
            -x["duration_sec"]
        )
    )

    total_cnt = len(sorted_items)
    baqi_cnt = sum(1 for x in sorted_items if x["baqi_hit"])
    vlog_cnt = sum(1 for x in sorted_items if x["kind"] == "vlog")
    doc_cnt = sum(1 for x in sorted_items if x["kind"] == "doc")
    long20_cnt = sum(1 for x in sorted_items if x["duration_sec"] >= 1200)

    grp_counts = {k: 0 for k in SEARCH_MATRIX}
    plat_counts = {}
    for x in sorted_items:
        grp_counts[x["group"]] = grp_counts.get(x["group"], 0) + 1
        plat_counts[x["platform"]] = plat_counts.get(x["platform"], 0) + 1

    group_btns = f'<button class="filter-btn grp-btn active" onclick="setGroup(\'all\', this)">كل اللغات ({total_cnt})</button>\n'
    for gk, gdata in SEARCH_MATRIX.items():
        group_btns += f'<button class="filter-btn grp-btn" onclick="setGroup(\'{gk}\', this)">{gdata["label"]} ({grp_counts.get(gk, 0)})</button>\n'

    plat_btns = f'<button class="filter-btn plat-btn active" onclick="setPlat(\'all\', this)">كل المنصات ({total_cnt})</button>\n'
    for plat, cnt in sorted(plat_counts.items(), key=lambda kv: -kv[1]):
        plat_btns += f'<button class="filter-btn plat-btn" onclick="setPlat(\'{plat}\', this)">{plat} ({cnt})</button>\n'

    cards_html = ""
    for idx, item in enumerate(sorted_items):
        url_esc = html.escape(item["url"], quote=True)
        title_esc = html.escape(item["title"])
        snip_esc = html.escape(item["snippet"][:190])
        date_esc = html.escape(item["published_at"])
        grp_label = SEARCH_MATRIX.get(item["group"], {}).get("label", item["group"])
        dur_sec = item["duration_sec"]
        dur_txt = format_duration(dur_sec)
        embed_url = html.escape(extract_embed_url(item["url"], item["platform"]), quote=True)

        kind_badge = (
            '<span class="badge doc-b">🎥 توثيق دفن</span>'
            if item["kind"] == "doc"
            else '<span class="badge vlog-b">🧭 فلوق عمرة/المدينة</span>'
        )
        baqi_badge = '<span class="badge baqi-b">📍 يذكر البقيع/الدفن</span>' if item["baqi_hit"] else ""
        views_txt = f" • 👁️ {item['views']:,} مشاهدة" if item["views"] >= 0 else ""

        dur_overlay = f'<span class="dur-overlay">⏱️ {dur_txt}</span>'
        if item["thumbnail"]:
            thumb_esc = html.escape(item["thumbnail"], quote=True)
            media_inner = f'<img src="{thumb_esc}" loading="lazy" alt="preview" onerror="this.style.display=\'none\'">{dur_overlay}'
        else:
            media_inner = f'<div class="no-thumb">{item["platform"]} — اضغط للفتح</div>{dur_overlay}'

        play_btn = (
            f'<button class="play-btn" data-embed="{embed_url}" onclick="playInline(this)">▶️ معاينة هنا</button>'
            if embed_url else ""
        )

        card_cls = "card baqi-card" if item["baqi_hit"] else "card"
        search_blob = html.escape(f"{item['title']} {item['snippet']} {item['platform']} {grp_label} {item['published_at']}".lower(), quote=True)

        cards_html += f"""
        <div class="{card_cls}" id="card-{idx}" data-url="{url_esc}" data-kind="{item['kind']}" data-baqi="{str(item['baqi_hit']).lower()}" data-group="{item['group']}" data-platform="{item['platform']}" data-dur="{dur_sec}" data-search="{search_blob}">
            <div class="media-box">
                {media_inner}
            </div>
            <div class="card-body">
                <div class="tags">
                    <span class="badge plat">{item['platform']}</span>
                    <span class="badge grp">{grp_label}</span>
                    {kind_badge}
                    {baqi_badge}
                </div>
                <div class="seen-stamp" style="display:none;"></div>
                <h3><a href="{url_esc}" target="_blank" rel="noopener" onclick="markSeenFromEl(this)">{title_esc}</a></h3>
                <p class="date">📅 {date_esc}{views_txt}</p>
                <p class="snippet">{snip_esc}</p>
                <div class="card-actions">
                    <a class="open-btn" href="{url_esc}" target="_blank" rel="noopener" onclick="markSeenFromEl(this)">فتح الفيديو ↗</a>
                    {play_btn}
                    <button class="star-btn" onclick="toggleStarFromEl(this)" title="حفظ في المفضلة / مشتبه به">⭐</button>
                    <button class="seen-btn" onclick="toggleSeenFromEl(this)" title="تحديد كمشاهد أو غير مشاهد">👁️</button>
                    <button class="trash-btn" onclick="trashFromEl(this)" title="استبعاد وإخفاء نهائياً">🗑️</button>
                </div>
            </div>
        </div>
        """

    html_template = """<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>صيد فلوقات العمرة والتوثيق الطويل — البقيع (2025–2026)</title>
    <style>
        body { font-family: system-ui, -apple-system, sans-serif; background: #0b1120; color: #f8fafc; margin: 0; padding: 18px; }
        .header { max-width: 1280px; margin: 0 auto 20px; background: #1e293b; padding: 20px; border-radius: 14px; border: 1px solid #334155; }
        h2 { margin: 0 0 10px; font-size: 20px; color: #f1f5f9; }
        .top-bar { display: flex; gap: 12px; flex-wrap: wrap; align-items: center; background: #0f172a; padding: 12px 14px; border-radius: 10px; margin-bottom: 12px; font-size: 13.5px; }
        .file-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-right: auto; }
        .io-btn { background: #0284c7; color: #fff; border: none; padding: 7px 13px; border-radius: 8px; cursor: pointer; font-weight: bold; font-size: 12.5px; }
        .io-btn:hover { background: #0369a1; }
        .io-btn.secondary { background: #334155; border: 1px solid #64748b; }
        .search-box { width: 100%; padding: 11px 14px; border-radius: 8px; border: 1px solid #475569; background: #0f172a; color: #fff; font-size: 14.5px; box-sizing: border-box; margin-bottom: 10px; }
        .filter-title { font-size: 12px; color: #94a3b8; margin: 10px 0 5px; font-weight: bold; }
        .filters { display: flex; gap: 7px; flex-wrap: wrap; }
        .filter-btn { background: #334155; color: #f8fafc; border: 1px solid transparent; padding: 7px 12px; border-radius: 8px; cursor: pointer; font-weight: bold; font-size: 12.5px; transition: 0.15s; }
        .filter-btn.active, .filter-btn:hover { background: #2563eb; border-color: #60a5fa; }
        .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 18px; max-width: 1280px; margin: 0 auto; }
        .card { background: #1e293b; border-radius: 12px; overflow: hidden; border: 1px solid #334155; display: flex; flex-direction: column; transition: 0.2s; }
        .baqi-card { border: 2px solid #22c55e; }
        .card.seen-card { opacity: 0.48; border-color: #475569 !important; box-shadow: none !important; }
        .card.starred-card { border: 2px solid #f59e0b !important; box-shadow: 0 0 18px rgba(245, 158, 11, 0.35) !important; opacity: 1 !important; }
        .media-box { width: 100%; background: #000; position: relative; min-height: 110px; }
        .media-box img { width: 100%; height: 190px; object-fit: cover; display: block; }
        .media-box iframe { width: 100%; height: 260px; border: none; display: block; }
        .no-thumb { width: 100%; height: 120px; background: #090d16; display: flex; align-items: center; justify-content: center; color: #94a3b8; font-size: 13px; text-align: center; padding: 10px; box-sizing: border-box; }
        .dur-overlay { position: absolute; bottom: 8px; left: 8px; padding: 3px 8px; border-radius: 6px; font-size: 12px; font-weight: bold; color: #fff; background: rgba(15, 23, 42, 0.9); border: 1px solid #334155; }
        .card-body { padding: 14px; flex: 1; display: flex; flex-direction: column; }
        .tags { display: flex; gap: 5px; flex-wrap: wrap; margin-bottom: 8px; }
        .badge { font-size: 11px; padding: 3px 7px; border-radius: 6px; color: #fff; font-weight: bold; }
        .plat { background: #475569; }
        .grp { background: #0369a1; }
        .doc-b { background: #7c3aed; }
        .vlog-b { background: #0f766e; }
        .baqi-b { background: #16a34a; }
        .seen-stamp { font-size: 11.5px; color: #86efac; background: #052e16; border: 1px solid #166534; padding: 4px 8px; border-radius: 6px; margin-bottom: 8px; font-weight: bold; }
        h3 { margin: 0 0 7px; font-size: 14.5px; line-height: 1.45; }
        h3 a { color: #38bdf8; text-decoration: none; }
        .date { font-size: 12.5px; color: #fde047; margin: 0 0 7px; font-weight: bold; }
        .snippet { font-size: 12.5px; color: #cbd5e1; margin: 0 0 12px; flex: 1; word-break: break-word; }
        .card-actions { display: flex; gap: 6px; align-items: center; }
        .open-btn { flex: 1; text-align: center; background: #2563eb; color: #fff; text-decoration: none; padding: 8px; border-radius: 6px; font-size: 13px; font-weight: bold; }
        .play-btn { background: #059669; color: #fff; border: none; padding: 8px 10px; border-radius: 6px; cursor: pointer; font-size: 12.5px; font-weight: bold; }
        .star-btn, .seen-btn, .trash-btn { background: #334155; border: 1px solid #475569; color: #fff; padding: 7px 9px; border-radius: 6px; cursor: pointer; font-size: 13px; }
        .star-btn.active { background: #f59e0b; color: #000; border-color: #f59e0b; }
        .trash-btn:hover { background: #dc2626; border-color: #dc2626; }
    </style>
</head>
<body>
    <div class="header">
        <h2>🧭 صيد فلوقات العمرة والتوثيق الطويل — البقيع (أغسطس 2025 وحتى 2026)</h2>
        <div class="top-bar">
            <span>📦 نتائج نقية جديدة: <strong>__TOTAL__</strong></span>
            <span>🧹 استُبعد تلقائياً من سجلك السابق: <strong>__SKIPPED__</strong></span>
            <span>👁️ شاهدته هنا: <strong id="seenCount">0</strong></span>
            <span>⭐ المفضلة: <strong id="starCount">0</strong></span>
            <span>🔍 المعروض الآن: <strong id="visCount">__TOTAL__</strong></span>
            <div class="file-actions">
                <button class="io-btn" onclick="downloadBackupFile()">💾 تحميل ملف الحفظ (.json)</button>
                <button class="io-btn secondary" onclick="document.getElementById('backupInput').click()">📂 استعادة من ملف</button>
                <input type="file" id="backupInput" accept=".json" style="display:none" onchange="loadBackupFile(event)">
            </div>
        </div>

        <input type="text" id="searchInput" class="search-box" placeholder="🔍 ابحث فوراً (مثال: بقيع، أغسطس، صفر، август، aout، 2025)..." oninput="applyFilters()">

        <div class="filter-title">1️⃣ فلتر نوع المقطع وحالة المشاهدة (المقاطع أقل من 45 ثانية والروابط المكسورة محذوفة من المصدر):</div>
        <div class="filters">
            <button class="filter-btn mode-btn active" onclick="setMode('all', this)">الكل (__TOTAL__)</button>
            <button class="filter-btn mode-btn" style="border-color:#22c55e" onclick="setMode('baqi', this)">📍 يذكر البقيع/الدفن صراحة (__BAQI__)</button>
            <button class="filter-btn mode-btn" style="border-color:#7c3aed" onclick="setMode('doc', this)">🎥 توثيق دفن طويل (__DOC__)</button>
            <button class="filter-btn mode-btn" style="border-color:#0f766e" onclick="setMode('vlog', this)">🧭 فلوقات عمرة أغسطس 2025 (__VLOG__)</button>
            <button class="filter-btn mode-btn" style="border-color:#eab308" onclick="setMode('long20', this)">🎬 فلوقات +20 دقيقة (__LONG20__)</button>
            <button class="filter-btn mode-btn" style="border-color:#38bdf8" onclick="setMode('unseen', this)">🙈 لم أشاهده بعد</button>
            <button class="filter-btn mode-btn" style="border-color:#f59e0b" onclick="setMode('starred', this)">⭐ المفضلة والمشتبه به</button>
        </div>

        <div class="filter-title">2️⃣ فلتر المجموعة اللغوية والمنصة:</div>
        <div class="filters">
            __GROUP_BTNS__
        </div>
        <div class="filters" style="margin-top:7px;">
            __PLAT_BTNS__
        </div>
    </div>

    <div class="grid" id="cardsGrid">
        __CARDS__
    </div>

    <script>
        const STORAGE_KEY = 'baqi_vlogs_state_v1';
        let state = { seen: {}, starred: [], trashed: [] };
        let curMode = 'all';
        let curGroup = 'all';
        let curPlat = 'all';

        function loadState() {
            try {
                const raw = localStorage.getItem(STORAGE_KEY);
                if (raw) {
                    const parsed = JSON.parse(raw);
                    state.seen = parsed.seen || {};
                    state.starred = parsed.starred || [];
                    state.trashed = parsed.trashed || [];
                }
            } catch (e) {}
        }

        function saveState() {
            localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
            document.getElementById('seenCount').textContent = Object.keys(state.seen).length;
            document.getElementById('starCount').textContent = state.starred.length;
        }

        function nowStamp() {
            const d = new Date();
            const pad = n => String(n).padStart(2, '0');
            return `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
        }

        function syncUI() {
            document.querySelectorAll('.card').forEach(card => {
                const url = card.dataset.url;
                const stampEl = card.querySelector('.seen-stamp');
                const starBtn = card.querySelector('.star-btn');

                if (state.seen[url]) {
                    card.classList.add('seen-card');
                    stampEl.textContent = '✔️ شوهد في: ' + state.seen[url];
                    stampEl.style.display = 'block';
                } else {
                    card.classList.remove('seen-card');
                    stampEl.style.display = 'none';
                }

                if (state.starred.includes(url)) {
                    card.classList.add('starred-card');
                    starBtn.classList.add('active');
                } else {
                    card.classList.remove('starred-card');
                    starBtn.classList.remove('active');
                }
            });
            saveState();
        }

        function markSeenFromEl(el) {
            const url = el.closest('.card').dataset.url;
            state.seen[url] = nowStamp();
            syncUI();
            if (curMode === 'unseen') applyFilters();
        }

        function toggleSeenFromEl(el) {
            const url = el.closest('.card').dataset.url;
            if (state.seen[url]) delete state.seen[url];
            else state.seen[url] = nowStamp();
            syncUI();
            applyFilters();
        }

        function toggleStarFromEl(el) {
            const url = el.closest('.card').dataset.url;
            const i = state.starred.indexOf(url);
            if (i >= 0) state.starred.splice(i, 1);
            else state.starred.push(url);
            syncUI();
            applyFilters();
        }

        function trashFromEl(el) {
            const url = el.closest('.card').dataset.url;
            if (!state.trashed.includes(url)) state.trashed.push(url);
            saveState();
            applyFilters();
        }

        function playInline(btn) {
            const card = btn.closest('.card');
            const embedUrl = btn.dataset.embed;
            if (embedUrl) {
                card.querySelector('.media-box').innerHTML =
                    `<iframe src="${embedUrl}" allow="autoplay; encrypted-media" allowfullscreen></iframe>`;
                markSeenFromEl(btn);
            }
        }

        function downloadBackupFile() {
            const blob = new Blob([JSON.stringify(state, null, 2)], { type: 'application/json' });
            const a = document.createElement('a');
            const d = new Date().toISOString().slice(0, 10);
            a.href = URL.createObjectURL(blob);
            a.download = `baqi_vlogs_backup_${d}.json`;
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            URL.revokeObjectURL(a.href);
        }

        function loadBackupFile(event) {
            const file = event.target.files[0];
            if (!file) return;
            const reader = new FileReader();
            reader.onload = function(e) {
                try {
                    const loaded = JSON.parse(e.target.result);
                    state.seen = Object.assign({}, state.seen, loaded.seen || {});
                    state.starred = Array.from(new Set([...state.starred, ...(loaded.starred || [])]));
                    state.trashed = Array.from(new Set([...state.trashed, ...(loaded.trashed || [])]));
                    syncUI();
                    applyFilters();
                    alert('تمت استعادة ملف الحفظ بنجاح!');
                } catch (err) {
                    alert('تعذر قراءة الملف؛ تأكد من اختيار ملف .json الصحيح.');
                }
            };
            reader.readAsText(file);
            event.target.value = '';
        }

        function setMode(val, btn) {
            curMode = val;
            document.querySelectorAll('.mode-btn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            applyFilters();
        }
        function setGroup(val, btn) {
            curGroup = val;
            document.querySelectorAll('.grp-btn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            applyFilters();
        }
        function setPlat(val, btn) {
            curPlat = val;
            document.querySelectorAll('.plat-btn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            applyFilters();
        }

        function applyFilters() {
            const q = document.getElementById('searchInput').value.toLowerCase().trim();
            let visible = 0;
            document.querySelectorAll('.card').forEach(card => {
                const url = card.dataset.url;
                if (state.trashed.includes(url) && curMode !== 'starred') {
                    card.style.display = 'none';
                    return;
                }
                const kind = card.dataset.kind;
                const isBaqi = card.dataset.baqi === 'true';
                const grp = card.dataset.group;
                const plat = card.dataset.platform;
                const dur = parseInt(card.dataset.dur || '-1', 10);
                const text = card.dataset.search || '';

                let okMode = true;
                if (curMode === 'baqi') okMode = isBaqi;
                else if (curMode === 'doc') okMode = (kind === 'doc');
                else if (curMode === 'vlog') okMode = (kind === 'vlog');
                else if (curMode === 'long20') okMode = (dur >= 1200);
                else if (curMode === 'unseen') okMode = !state.seen[url];
                else if (curMode === 'starred') okMode = state.starred.includes(url);

                const okGrp = (curGroup === 'all') || (grp === curGroup);
                const okPlat = (curPlat === 'all') || (plat === curPlat);
                const okSearch = (!q) || text.includes(q);

                if (okMode && okGrp && okPlat && okSearch) {
                    card.style.display = 'flex';
                    visible++;
                } else {
                    card.style.display = 'none';
                }
            });
            document.getElementById('visCount').textContent = visible;
        }

        window.addEventListener('DOMContentLoaded', () => {
            loadState();
            syncUI();
            applyFilters();
        });
    </script>
</body>
</html>"""

    final_html = (
        html_template
        .replace("__TOTAL__", str(total_cnt))
        .replace("__SKIPPED__", str(skipped_from_backup))
        .replace("__BAQI__", str(baqi_cnt))
        .replace("__DOC__", str(doc_cnt))
        .replace("__VLOG__", str(vlog_cnt))
        .replace("__LONG20__", str(long20_cnt))
        .replace("__GROUP_BTNS__", group_btns)
        .replace("__PLAT_BTNS__", plat_btns)
        .replace("__CARDS__", cards_html)
    )

    with open("vlogs.html", "w", encoding="utf-8") as f:
        f.write(final_html)
    with open("vlogs.json", "w", encoding="utf-8") as f:
        json.dump(sorted_items, f, ensure_ascii=False, indent=2)
    print(f"[+] اكتمل صيد الفلوقات والتوثيق الطويل! الإجمالي: {total_cnt} | تم تجاهل {skipped_from_backup} رابط من سجلك السابق.")


if __name__ == "__main__":
    load_ignored_from_backups()
    search_youtube_long_and_medium()
    search_external_video_platforms()
    enrich_thumbnails()
    generate_vlogs_html()
