import os
import re
import json
import time
import html
import requests
from datetime import datetime, timezone, timedelta

# توقيت المدينة المنورة (UTC+3)
AST_TZ = timezone(timedelta(hours=3))

# الطوابع الزمنية المحسوبة بدقة برمجياً
TS_WINDOW_START = int(datetime(2025, 8, 4, 0, 0, 0, tzinfo=AST_TZ).timestamp())
TS_BURIAL_DAY_START = int(datetime(2025, 8, 5, 3, 30, 0, tzinfo=AST_TZ).timestamp())
TS_BURIAL_DAY_END = int(datetime(2025, 8, 5, 23, 59, 59, tzinfo=AST_TZ).timestamp())
TS_SQUARE_END = int(datetime(2025, 8, 8, 23, 59, 59, tzinfo=AST_TZ).timestamp())
TS_WINDOW_END = int(datetime(2025, 10, 20, 23, 59, 59, tzinfo=AST_TZ).timestamp())

YT_START_ISO = "2025-08-04T00:00:00Z"
YT_END_ISO = "2025-10-20T23:59:59Z"

YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "").strip()
SERPER_API_KEY = os.getenv("SERPER_API_KEY", "").strip()

# مصفوفة الاستهداف الجراحي (توثيق عملية وكيفية الدفن فقط)
TARGET_GROUPS = {
    "Russian_Caucasus": {
        "label": "🇷🇺 روسيا والقوقاز",
        "queries": [
            "как хоронят в медине баки",
            "похороны на кладбище баки",
            "кладбище баки похороны медина",
            "джаннат аль баки похороны",
            "кладбище аль баки медина",
            "похороны в медине баки",
            "дафн баки медина"
        ]
    },
    "Central_Asia": {
        "label": "🇰🇿 كازاخستان وآسيا الوسطى",
        "queries": [
            "бақи зираты жерлеу",
            "мәдина бақи зираты",
            "баки зираты мадина",
            "baqi qabristoni dafn",
            "madina baqi qabristoni",
            "jannatul baqi dafn marosimi",
            "қабристони бақеъ дафн"
        ]
    },
    "French": {
        "label": "🇫🇷 فرنسي",
        "queries": [
            "enterrement baqi médine",
            "enterrement cimetière baqi",
            "comment se passe un enterrement médine",
            "inhumation baqi médine",
            "funérailles al baqi médine",
            "cimetière al baqi médine"
        ]
    },
    "Arabic_Maghrebi": {
        "label": "🇩🇿 عربي وجزائري توثيقي",
        "queries": [
            "طريقة الدفن في البقيع",
            "كيفية الدفن في مقبرة البقيع",
            "عملية الدفن في البقيع",
            "دفن ميت في البقيع",
            "لحظة الدفن في البقيع",
            "تشييع ودفن في البقيع",
            "مقبرة البقيع دفن الفجر"
        ]
    }
}

# كلمات استبعاد صارمة للمقاطع الوهمية والسبام والحالات الهندية/الباكستانية المتكررة
SPAM_BLOCKLIST = [
    "whatsappstatus", "whatsapp status", "islamicstatus", "islamic status", "naat",
    "duet", "subscribemychannel", "hanma", "grappler", "yujiro", "anime", "manga",
    "gaming", "pubg", "roblox", "free fire", "minecraft", "recipe", "cooking",
    "تفسير حلم", "تفسير الاحلام", "مسلسل", "حلقة", "فيلم", "لعبة", "حالات واتس", "ستوريات"
]

# كلمات إلزامية يجب أن يظهر أحدها لتأكيد صلة الفيديو بالبقيع أو الدفن
REQUIRED_KEYWORDS = [
    "بقيع", "البقيع", "الغرقد", "مقبر", "دفن", "جناز", "قبر", "تشييع",
    "baqi", "baki", "baqee", "cimetière", "cimetiere", "enterrement", "inhumation", "funérailles", "funerailles",
    "баки", "бақи", "бақеъ", "кладбище", "похороны", "хоронят", "жерлеу", "зираты", "qabriston", "dafn", "қабристони"
]

results_db = {}


def is_clean_and_relevant(title, snippet):
    text = f"{title} {snippet}".lower()
    for bad in SPAM_BLOCKLIST:
        if bad in text:
            return False
    for req in REQUIRED_KEYWORDS:
        if req in text:
            return True
    return False


def parse_iso_duration(iso_str):
    """تحويل مدة يوتيوب مثل PT2M15S إلى ثوانٍ"""
    if not iso_str:
        return -1
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso_str)
    if not m:
        return -1
    hours = int(m.group(1) or 0)
    mins = int(m.group(2) or 0)
    secs = int(m.group(3) or 0)
    return hours * 3600 + mins * 60 + secs


def parse_clock_duration(dur_str):
    """تحويل مدة نصية مثل 2:45 أو 1:05:10 إلى ثوانٍ"""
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
        return "مدة غير محددة"
    mins, secs = divmod(int(seconds), 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def duration_bucket(seconds):
    if seconds is None or seconds < 0:
        return "unknown"
    if seconds >= 60:
        return "long"
    if seconds >= 20:
        return "medium"
    return "short"


def decode_tiktok_timestamp(url):
    match = re.search(r"/video/(\d{19})", url)
    if match:
        vid_id = int(match.group(1))
        unix_ts = vid_id >> 32
        dt = datetime.fromtimestamp(unix_ts, tz=AST_TZ)
        return dt.strftime("%Y-%m-%d %H:%M (توقيت المدينة)"), unix_ts
    return None, 0


def detect_platform(url):
    u = url.lower()
    if "youtube.com" in u or "youtu.be" in u:
        return "YouTube"
    if "tiktok.com" in u:
        return "TikTok"
    if "vk.com" in u or "vkvideo.ru" in u or "ok.ru" in u:
        return "VK"
    if "t.me/" in u or "telegram.me" in u:
        return "Telegram"
    if "instagram.com" in u:
        return "Instagram"
    if "facebook.com" in u or "fb.watch" in u:
        return "Facebook"
    if "dailymotion.com" in u:
        return "Dailymotion"
    if "x.com" in u or "twitter.com" in u:
        return "X"
    return "Other"


def classify_tier(date_text, unix_ts=0):
    if unix_ts > 0:
        if TS_BURIAL_DAY_START <= unix_ts <= TS_BURIAL_DAY_END:
            return 1
        if TS_WINDOW_START <= unix_ts <= TS_SQUARE_END:
            return 2
        return 3

    d_str = str(date_text)
    if any(x in d_str for x in ["2025-08-05", "5 Aug 2025", "Aug 5, 2025", "05.08.2025", "5 أغسطس", "11 صفر"]):
        return 1
    if any(x in d_str for x in [
        "2025-08-04", "2025-08-06", "2025-08-07", "2025-08-08",
        "Aug 4, 2025", "Aug 6, 2025", "Aug 7, 2025", "Aug 8, 2025",
        "04.08.2025", "06.08.2025", "07.08.2025", "08.08.2025"
    ]):
        return 2
    return 3


def add_result(url, title, platform, group_key, published_at, thumbnail="", snippet="", tier=3, duration_sec=-1):
    if not url:
        return
    clean_url = url.split("?")[0] if ("tiktok.com" in url or "instagram.com" in url) else url

    if not is_clean_and_relevant(title or "", snippet or ""):
        return

    if clean_url in results_db:
        existing = results_db[clean_url]
        if tier < existing["tier"]:
            existing["tier"] = tier
        if thumbnail and not existing["thumbnail"]:
            existing["thumbnail"] = thumbnail
        if duration_sec >= 0 and existing["duration_sec"] < 0:
            existing["duration_sec"] = duration_sec
        return

    results_db[clean_url] = {
        "url": clean_url,
        "title": title or "مقطع توثيقي",
        "platform": platform,
        "group": group_key,
        "published_at": published_at,
        "thumbnail": thumbnail,
        "snippet": snippet or "",
        "tier": tier,
        "duration_sec": duration_sec
    }


def search_youtube_focused():
    """1. بحث يوتيوب الدقيق + سحب المدة الزمنية الدقيقة لكل فيديو دفعة واحدة"""
    if not YOUTUBE_API_KEY:
        print("[!] YOUTUBE_API_KEY غير موجود.")
        return

    print("[*] 1/4 جاري مسح YouTube للمقاطع التوثيقية (أغسطس - أكتوبر 2025)...")
    found_ids = {}

    for group_key, gdata in TARGET_GROUPS.items():
        for kw in gdata["queries"]:
            params = {
                "part": "snippet",
                "type": "video",
                "q": kw,
                "publishedAfter": YT_START_ISO,
                "publishedBefore": YT_END_ISO,
                "maxResults": 35,
                "order": "relevance",
                "key": YOUTUBE_API_KEY
            }
            try:
                res = requests.get("https://www.googleapis.com/youtube/v3/search", params=params, timeout=12)
                if res.status_code in [403, 429]:
                    print("[!] امتلأت حصة يوتيوب اليومية، سيتم إكمال البحث عبر المحركات الأخرى.")
                    break
                if res.status_code == 200:
                    for item in res.json().get("items", []):
                        vid_id = item["id"]["videoId"]
                        snip = item["snippet"]
                        if vid_id not in found_ids:
                            found_ids[vid_id] = (snip, group_key)
            except Exception as e:
                print(f"[!] خطأ يوتيوب: {e}")
            time.sleep(0.15)

    # جلب مدة الفيديوهات بدفعات من 50 فيديو (تكلفة 1 نقطة فقط لكل 50 فيديو!)
    id_list = list(found_ids.keys())
    durations_map = {}
    for i in range(0, len(id_list), 50):
        batch = id_list[i:i + 50]
        try:
            res = requests.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "contentDetails", "id": ",".join(batch), "key": YOUTUBE_API_KEY},
                timeout=12
            )
            if res.status_code == 200:
                for item in res.json().get("items", []):
                    dur_iso = item.get("contentDetails", {}).get("duration", "")
                    durations_map[item["id"]] = parse_iso_duration(dur_iso)
        except Exception as e:
            print(f"[!] خطأ جلب مدة يوتيوب: {e}")

    for vid_id, (snip, group_key) in found_ids.items():
        url = f"https://www.youtube.com/watch?v={vid_id}"
        pub = snip.get("publishedAt", "")
        thumb = snip.get("thumbnails", {}).get("high", {}).get("url", "")
        dur = durations_map.get(vid_id, -1)
        add_result(
            url, snip.get("title", ""), "YouTube", group_key,
            pub, thumb, snip.get("description", ""), classify_tier(pub), dur
        )


def search_tiktok_focused():
    """2. مسح تيك توك المباشر مع المدة وصور المعاينة للفترة (أغسطس - أكتوبر 2025)"""
    print("[*] 2/4 جاري المسح المباشر لـ TikTok للمجموعات المستهدفة...")
    for group_key, gdata in TARGET_GROUPS.items():
        for kw in gdata["queries"][:5]:
            for cursor in [0, 30]:
                try:
                    res = requests.post(
                        "https://www.tikwm.com/api/feed/search",
                        data={"keywords": kw, "count": 30, "cursor": cursor},
                        headers={"User-Agent": "Mozilla/5.0"},
                        timeout=12
                    )
                    if res.status_code == 200:
                        data = res.json().get("data", {})
                        videos = data.get("videos", []) if isinstance(data, dict) else []
                        for v in videos:
                            c_time = int(v.get("create_time", 0))
                            if TS_WINDOW_START <= c_time <= TS_WINDOW_END:
                                vid_id = v.get("video_id", "")
                                author = v.get("author", {}).get("unique_id", "user")
                                url = f"https://www.tiktok.com/@{author}/video/{vid_id}"
                                title = v.get("title") or f"فيديو تيك توك (@{author})"
                                thumb = v.get("cover", "")
                                dur = int(v.get("duration", -1))
                                dt_str = datetime.fromtimestamp(c_time, tz=AST_TZ).strftime("%Y-%m-%d %H:%M (توقيت المدينة)")
                                add_result(
                                    url, title, "TikTok", group_key,
                                    dt_str, thumb, title, classify_tier(dt_str, c_time), dur
                                )
                except Exception as e:
                    print(f"[!] تنبيه TikTok: {e}")
                time.sleep(0.8)


def serper_call(query, group_key, endpoint="videos", forced_platform=None):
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
            title = item.get("title", "")
            snippet = item.get("snippet", "")
            date_str = item.get("date", "أغسطس - أكتوبر 2025")
            thumb = item.get("imageUrl", "")
            dur_sec = parse_clock_duration(item.get("duration", ""))
            unix_ts = 0
            platform = forced_platform if forced_platform else detect_platform(link)

            if platform == "TikTok":
                tt_date, unix_ts = decode_tiktok_timestamp(link)
                if tt_date:
                    date_str = tt_date
                    if unix_ts < TS_WINDOW_START or unix_ts > TS_WINDOW_END:
                        continue

            tier = classify_tier(f"{date_str} {title} {snippet}", unix_ts)
            add_result(link, title, platform, group_key, date_str, thumb, snippet, tier, dur_sec)
    except Exception as e:
        print(f"[!] تنبيه Serper: {e}")


def search_social_focused():
    """3. مسح VK و Telegram و Facebook و Instagram و TikTok عبر محرك الفيديوهات والويب"""
    if not SERPER_API_KEY:
        print("[!] SERPER_API_KEY غير موجود.")
        return

    print("[*] 3/4 جاري مسح VK و Telegram و Facebook و Instagram و TikTok للمجموعات الـ 4...")
    date_window = "after:2025-08-03 before:2025-10-21"

    for group_key, gdata in TARGET_GROUPS.items():
        for kw in gdata["queries"]:
            # أولاً: محرك الفيديوهات (يجلب الصور المصغرة والمدة لمعظم المنصات)
            serper_call(f"{kw} {date_window}", group_key, endpoint="videos")
            time.sleep(0.15)

            # ثانياً: استهداف المنصات المناسبة لكل مجموعة لغوية
            if group_key in ["Russian_Caucasus", "Central_Asia"]:
                target_sites = [("VK", "site:vk.com"), ("VK", "site:ok.ru"), ("Telegram", "site:t.me"), ("TikTok", "site:tiktok.com")]
            else:
                target_sites = [("Facebook", "site:facebook.com"), ("Instagram", "site:instagram.com"), ("TikTok", "site:tiktok.com"), ("Telegram", "site:t.me")]

            for plat_name, site_op in target_sites:
                serper_call(f"{site_op} {kw} {date_window}", group_key, endpoint="search", forced_platform=plat_name)
                time.sleep(0.12)


def enrich_missing_thumbnails():
    """4. جلب صور المعاينة المفقودة لمقاطع TikTok و VK و Telegram و Dailymotion"""
    print("[*] 4/4 جاري استخراج صور المعاينة (Thumbnails) للروابط الخارجية...")
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    enriched = 0

    for item in results_db.values():
        if item["thumbnail"]:
            continue
        url = item["url"]
        plat = item["platform"]

        try:
            if plat == "TikTok" and "/video/" in url:
                r = requests.get("https://www.tiktok.com/oembed", params={"url": url}, timeout=5)
                if r.status_code == 200:
                    j = r.json()
                    if j.get("thumbnail_url"):
                        item["thumbnail"] = j["thumbnail_url"]
                        enriched += 1
            elif plat in ["VK", "Telegram", "Dailymotion"]:
                r = requests.get(url, headers=headers, timeout=5)
                if r.status_code == 200:
                    m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', r.text, re.IGNORECASE)
                    if not m:
                        m = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', r.text, re.IGNORECASE)
                    if m and m.group(1).startswith("http"):
                        item["thumbnail"] = m.group(1)
                        enriched += 1
        except Exception:
            pass

    print(f"[+] تم استخراج {enriched} صورة معاينة إضافية للروابط الخارجية.")


def extract_embed_url(url, platform):
    if platform == "YouTube":
        m = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", url)
        if m:
            return f"https://www.youtube.com/embed/{m.group(1)}?autoplay=1"
    elif platform == "TikTok":
        m = re.search(r"/video/(\d{19})", url)
        if m:
            return f"https://www.tiktok.com/embed/v2/{m.group(1)}"
    elif platform == "Dailymotion":
        m = re.search(r"/video/([a-zA-Z0-9]+)", url)
        if m:
            return f"https://www.dailymotion.com/embed/video/{m.group(1)}?autoplay=1"
    return ""


def generate_focused_html():
    """توليد صفحة focused.html النظيفة مع فلتر المدة وحفظ/استعادة ملف .json"""
    # ترتيب ذكي: الأطول والأقرب ليوم الدفن يظهر في المقدمة
    sorted_items = sorted(
        results_db.values(),
        key=lambda x: (
            x["tier"],
            0 if x["duration_sec"] >= 60 else (1 if x["duration_sec"] >= 20 else 2),
            -x["duration_sec"]
        )
    )

    total_count = len(sorted_items)
    long_count = sum(1 for x in sorted_items if x["duration_sec"] >= 60)
    med_count = sum(1 for x in sorted_items if 20 <= x["duration_sec"] < 60)
    t1_count = sum(1 for x in sorted_items if x["tier"] == 1)
    t2_count = sum(1 for x in sorted_items if x["tier"] == 2)

    group_counts = {k: 0 for k in TARGET_GROUPS}
    plat_counts = {}
    for x in sorted_items:
        group_counts[x["group"]] = group_counts.get(x["group"], 0) + 1
        plat_counts[x["platform"]] = plat_counts.get(x["platform"], 0) + 1

    group_btns = f'<button class="filter-btn grp-btn active" onclick="setGroup(\'all\', this)">كل المجموعات ({total_count})</button>\n'
    for gk, gdata in TARGET_GROUPS.items():
        group_btns += f'<button class="filter-btn grp-btn" onclick="setGroup(\'{gk}\', this)">{gdata["label"]} ({group_counts.get(gk, 0)})</button>\n'

    plat_btns = f'<button class="filter-btn plat-btn active" onclick="setPlat(\'all\', this)">كل المنصات ({total_count})</button>\n'
    for plat, cnt in sorted(plat_counts.items(), key=lambda kv: -kv[1]):
        plat_btns += f'<button class="filter-btn plat-btn" onclick="setPlat(\'{plat}\', this)">{plat} ({cnt})</button>\n'

    cards_html = ""
    for idx, item in enumerate(sorted_items):
        url_esc = html.escape(item["url"], quote=True)
        title_esc = html.escape(item["title"])
        snip_esc = html.escape(item["snippet"][:180])
        date_esc = html.escape(item["published_at"])
        grp_label = TARGET_GROUPS.get(item["group"], {}).get("label", item["group"])
        dur_sec = item["duration_sec"]
        dur_txt = format_duration(dur_sec)
        dur_bkt = duration_bucket(dur_sec)
        embed_url = html.escape(extract_embed_url(item["url"], item["platform"]), quote=True)

        tier = item["tier"]
        if tier == 1:
            tier_badge = '<span class="tier-badge t1">🟢 يوم الدفن (5 أغسطس)</span>'
            card_cls = "card tier-1"
        elif tier == 2:
            tier_badge = '<span class="tier-badge t2">🟡 أيام المربع (4 و 6-8 أغسطس)</span>'
            card_cls = "card tier-2"
        else:
            tier_badge = '<span class="tier-badge t3">🔵 رفع متأخر (أغسطس–أكتوبر)</span>'
            card_cls = "card tier-3"

        dur_badge_cls = "dur-long" if dur_bkt == "long" else ("dur-med" if dur_bkt == "medium" else "dur-unk")
        dur_overlay = f'<span class="dur-overlay {dur_badge_cls}">⏱️ {dur_txt}</span>'

        if item["thumbnail"]:
            thumb_esc = html.escape(item["thumbnail"], quote=True)
            media_inner = f'<img src="{thumb_esc}" loading="lazy" alt="preview">{dur_overlay}'
        else:
            media_inner = f'<div class="no-thumb">{item["platform"]} — بدون صورة معاينة (المنصة تحجب الصور)</div>{dur_overlay}'

        play_btn = (
            f'<button class="play-btn" data-embed="{embed_url}" onclick="playInline(this)">▶️ معاينة هنا</button>'
            if embed_url else ""
        )

        search_blob = html.escape(f"{item['title']} {item['snippet']} {item['platform']} {grp_label} {item['published_at']}".lower(), quote=True)

        cards_html += f"""
        <div class="{card_cls}" id="card-{idx}" data-url="{url_esc}" data-tier="{tier}" data-group="{item['group']}" data-platform="{item['platform']}" data-durbucket="{dur_bkt}" data-search="{search_blob}">
            <div class="media-box">
                {media_inner}
            </div>
            <div class="card-body">
                <div class="tags">
                    <span class="badge plat">{item['platform']}</span>
                    <span class="badge grp">{grp_label}</span>
                    {tier_badge}
                </div>
                <div class="seen-stamp" style="display:none;"></div>
                <h3><a href="{url_esc}" target="_blank" rel="noopener" onclick="markSeenFromEl(this)">{title_esc}</a></h3>
                <p class="date">📅 {date_esc}</p>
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
    <title>التنقيب الجراحي النظيف — البقيع (أغسطس–أكتوبر 2025)</title>
    <style>
        body { font-family: system-ui, -apple-system, sans-serif; background: #0b1120; color: #f8fafc; margin: 0; padding: 18px; }
        .header { max-width: 1280px; margin: 0 auto 20px; background: #1e293b; padding: 20px; border-radius: 14px; border: 1px solid #334155; }
        h2 { margin: 0 0 10px; font-size: 20px; color: #f1f5f9; }
        .top-bar { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; background: #0f172a; padding: 12px 14px; border-radius: 10px; margin-bottom: 12px; font-size: 13.5px; }
        .file-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-right: auto; }
        .io-btn { background: #0284c7; color: #fff; border: none; padding: 7px 13px; border-radius: 8px; cursor: pointer; font-weight: bold; font-size: 12.5px; }
        .io-btn:hover { background: #0369a1; }
        .io-btn.secondary { background: #334155; border: 1px solid #64748b; }
        .io-btn.secondary:hover { background: #475569; }
        .search-box { width: 100%; padding: 11px 14px; border-radius: 8px; border: 1px solid #475569; background: #0f172a; color: #fff; font-size: 14.5px; box-sizing: border-box; margin-bottom: 10px; }
        .filter-title { font-size: 12px; color: #94a3b8; margin: 10px 0 5px; font-weight: bold; }
        .filters { display: flex; gap: 7px; flex-wrap: wrap; }
        .filter-btn { background: #334155; color: #f8fafc; border: 1px solid transparent; padding: 7px 12px; border-radius: 8px; cursor: pointer; font-weight: bold; font-size: 12.5px; transition: 0.15s; }
        .filter-btn.active, .filter-btn:hover { background: #2563eb; border-color: #60a5fa; }
        .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 18px; max-width: 1280px; margin: 0 auto; }
        .card { background: #1e293b; border-radius: 12px; overflow: hidden; border: 1px solid #334155; display: flex; flex-direction: column; transition: 0.2s; }
        .card.seen-card { opacity: 0.48; border-color: #475569 !important; box-shadow: none !important; }
        .card.starred-card { border: 2px solid #f59e0b !important; box-shadow: 0 0 18px rgba(245, 158, 11, 0.35) !important; opacity: 1 !important; }
        .tier-1 { border: 2px solid #22c55e; }
        .tier-2 { border: 2px solid #eab308; }
        .media-box { width: 100%; background: #000; position: relative; }
        .media-box img { width: 100%; height: 190px; object-fit: cover; display: block; }
        .media-box iframe { width: 100%; height: 260px; border: none; display: block; }
        .no-thumb { width: 100%; height: 120px; background: #090d16; display: flex; align-items: center; justify-content: center; color: #94a3b8; font-size: 13px; text-align: center; padding: 10px; box-sizing: border-box; }
        .dur-overlay { position: absolute; bottom: 8px; left: 8px; padding: 3px 8px; border-radius: 6px; font-size: 12px; font-weight: bold; color: #fff; }
        .dur-long { background: rgba(22, 163, 74, 0.92); }
        .dur-med { background: rgba(202, 138, 4, 0.92); }
        .dur-unk { background: rgba(15, 23, 42, 0.85); color: #cbd5e1; }
        .card-body { padding: 14px; flex: 1; display: flex; flex-direction: column; }
        .tags { display: flex; gap: 5px; flex-wrap: wrap; margin-bottom: 8px; }
        .badge { font-size: 11px; padding: 3px 7px; border-radius: 6px; color: #fff; font-weight: bold; }
        .plat { background: #475569; }
        .grp { background: #0369a1; }
        .tier-badge { font-size: 11px; padding: 3px 7px; border-radius: 6px; font-weight: bold; }
        .t1 { background: #16a34a; color: #fff; }
        .t2 { background: #ca8a04; color: #fff; }
        .t3 { background: #1d4ed8; color: #fff; }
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
        <h2>🎯 التنقيب الجراحي النظيف — المقاطع التوثيقية لعملية الدفن في البقيع (أغسطس–أكتوبر 2025)</h2>
        <div class="top-bar">
            <span>📦 الإجمالي النظيف: <strong>__TOTAL__</strong></span>
            <span>👁️ شاهدته: <strong id="seenCount">0</strong></span>
            <span>⭐ المفضلة: <strong id="starCount">0</strong></span>
            <span>🗑️ مستبعد: <strong id="trashCount">0</strong></span>
            <span>🔍 المعروض الآن: <strong id="visCount">__TOTAL__</strong></span>
            <div class="file-actions">
                <button class="io-btn" onclick="downloadBackupFile()">💾 تحميل ملف الحفظ (.json)</button>
                <button class="io-btn secondary" onclick="document.getElementById('backupInput').click()">📂 استعادة من ملف</button>
                <input type="file" id="backupInput" accept=".json" style="display:none" onchange="loadBackupFile(event)">
            </div>
        </div>

        <input type="text" id="searchInput" class="search-box" placeholder="🔍 ابحث داخل النتائج (مثلاً: باقي، دفن، enterrement، похороны، 2025)..." oninput="applyFilters()">

        <div class="filter-title">1️⃣ فلتر مدة الفيديو وحالة المشاهدة (التقدم يُحفظ تلقائياً مع تاريخ وساعة كل مشاهدة):</div>
        <div class="filters">
            <button class="filter-btn dur-btn active" onclick="setDur('all', this)">الكل (__TOTAL__)</button>
            <button class="filter-btn dur-btn" style="border-color:#22c55e" onclick="setDur('long', this)">🎬 توثيقي طويل +60 ثانية (__LONG__)</button>
            <button class="filter-btn dur-btn" style="border-color:#eab308" onclick="setDur('medium', this)">⏱️ متوسط 20–60 ثانية (__MED__)</button>
            <button class="filter-btn dur-btn" style="border-color:#38bdf8" onclick="setDur('unseen', this)">🙈 لم أشاهده بعد فقط</button>
            <button class="filter-btn dur-btn" style="border-color:#f59e0b" onclick="setDur('starred', this)">⭐ المفضلة والمشتبه به</button>
        </div>

        <div class="filter-title">2️⃣ فلتر المجموعة اللغوية المستهدفة:</div>
        <div class="filters">
            __GROUP_BTNS__
        </div>

        <div class="filter-title">3️⃣ فلتر التوقيت والمنصة:</div>
        <div class="filters">
            <button class="filter-btn tier-btn active" onclick="setTier('all', this)">كل التواريخ</button>
            <button class="filter-btn tier-btn" style="border-color:#22c55e" onclick="setTier('1', this)">🟢 يوم الدفن: 5 أغسطس (__T1__)</button>
            <button class="filter-btn tier-btn" style="border-color:#eab308" onclick="setTier('2', this)">🟡 أيام المربع: 4 و 6-8 أغسطس (__T2__)</button>
            <button class="filter-btn tier-btn" style="border-color:#3b82f6" onclick="setTier('3', this)">🔵 رفع متأخر (أغسطس–أكتوبر)</button>
        </div>
        <div class="filters" style="margin-top:7px;">
            __PLAT_BTNS__
        </div>
    </div>

    <div class="grid" id="cardsGrid">
        __CARDS__
    </div>

    <script>
        const STORAGE_KEY = 'baqi_focused_state_v1';
        let state = { seen: {}, starred: [], trashed: [] };
        let curDur = 'all';
        let curGroup = 'all';
        let curTier = 'all';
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
            document.getElementById('trashCount').textContent = state.trashed.length;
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
            if (curDur === 'unseen') applyFilters();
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
            a.download = `baqi_focused_backup_${d}.json`;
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
                    alert('تمت استعادة ملف الحفظ وتواريخ المشاهدة بنجاح!');
                } catch (err) {
                    alert('تعذر قراءة الملف؛ تأكد من اختيار ملف .json الصحيح.');
                }
            };
            reader.readAsText(file);
            event.target.value = '';
        }

        function setDur(val, btn) {
            curDur = val;
            document.querySelectorAll('.dur-btn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            applyFilters();
        }
        function setGroup(val, btn) {
            curGroup = val;
            document.querySelectorAll('.grp-btn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            applyFilters();
        }
        function setTier(val, btn) {
            curTier = val;
            document.querySelectorAll('.tier-btn').forEach(b => b.classList.remove('active'));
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
                if (state.trashed.includes(url) && curDur !== 'starred') {
                    card.style.display = 'none';
                    return;
                }
                const bkt = card.dataset.durbucket;
                const grp = card.dataset.group;
                const tier = card.dataset.tier;
                const plat = card.dataset.platform;
                const text = card.dataset.search || '';

                let okDur = true;
                if (curDur === 'long') okDur = (bkt === 'long');
                else if (curDur === 'medium') okDur = (bkt === 'medium');
                else if (curDur === 'unseen') okDur = !state.seen[url];
                else if (curDur === 'starred') okDur = state.starred.includes(url);

                const okGrp = (curGroup === 'all') || (grp === curGroup);
                const okTier = (curTier === 'all') || (tier === curTier);
                const okPlat = (curPlat === 'all') || (plat === curPlat);
                const okSearch = (!q) || text.includes(q);

                if (okDur && okGrp && okTier && okPlat && okSearch) {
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
        .replace("__TOTAL__", str(total_count))
        .replace("__LONG__", str(long_count))
        .replace("__MED__", str(med_count))
        .replace("__T1__", str(t1_count))
        .replace("__T2__", str(t2_count))
        .replace("__GROUP_BTNS__", group_btns)
        .replace("__PLAT_BTNS__", plat_btns)
        .replace("__CARDS__", cards_html)
    )

    with open("focused.html", "w", encoding="utf-8") as f:
        f.write(final_html)
    with open("focused.json", "w", encoding="utf-8") as f:
        json.dump(sorted_items, f, ensure_ascii=False, indent=2)
    print(f"[+] اكتمل التنقيب الجراحي النظيف! تم حفظ {total_count} نتيجة صافية في focused.html")


if __name__ == "__main__":
    search_youtube_focused()
    search_tiktok_focused()
    search_social_focused()
    enrich_missing_thumbnails()
    generate_focused_html()
