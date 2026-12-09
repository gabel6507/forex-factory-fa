"""
Forex Factory_Fa | تقویم اقتصادی روزانه فارسی

- دریافت رویدادهای امروز (به وقت تهران)
- ترجمه عنوان رویدادها با Gemini
- ساخت تصویر با طراحی روشن (مثل نمونه‌ی مرجع)
- ارسال به تلگرام

اجرای آزمایشی بدون تلگرام و بدون API:
    python forex_factory_fa.py --demo --preview out.png
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

import arabic_reshaper
import jdatetime
import requests
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# =========================================================
# تنظیمات
# =========================================================

TEHRAN = ZoneInfo("Asia/Tehran")

CALENDAR_URL = "https://showmytrades.com/api/public/calendar/v1"
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")

FONT_REGULAR_PATH = "fonts/Vazirmatn-Regular.ttf"
FONT_BOLD_PATH = "fonts/Vazirmatn-Bold.ttf"

# لوگوی اختیاری (PNG شفاف). اگر نبود، نام برند به صورت متن چاپ می‌شود.
LOGO_PATH = "assets/logo.png"

# پرچم‌ها یک‌بار دانلود و در این پوشه ذخیره می‌شوند
FLAGS_DIR = Path("flags")
FLAG_URL = "https://flagcdn.com/w160/{code}.png"

BRAND_TEXT = "FOREX FACTORY | FA"
DATA_SOURCE = "ShowMyTrades"

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
log = logging.getLogger("forex_fa")


# =========================================================
# ابعاد و رنگ‌ها (واحدها بر پایه‌ی عرض ۲۴۰۰ پیکسل)
# =========================================================

WIDTH = 2400
SCALE = 2  # رسم با کیفیت دو برابر و کوچک‌سازی نهایی => لبه‌های نرم (anti-alias)

MARGIN = 90
TOP_AREA = 330
HEAD_H = 112
ROW_H = 118
ROW_GAP = 12
LEGEND_H = 190
CANDLES_H = 300

WHITE = "#FFFFFF"
NAVY = "#0B1F6B"
BLUE = "#0A66C8"
ROW_A = "#CBDFF3"
ROW_B = "#DBE8F6"
MUTED = "#6B7A90"
CANDLE = "#A9D2F5"

IMPACT_COLORS = {
    "high": "#F01A1A",
    "medium": "#F59A1B",
    "low": "#F7E017",
    "holiday": "#BDBDBD",
}

IMPACT_FA = {
    "high": "زیاد",
    "medium": "متوسط",
    "low": "کم",
    "holiday": "تعطیلی",
}

# ترتیب ستون‌ها از چپ به راست (مثل تصویر مرجع). جمع عرض‌ها = عرض جدول
COLUMNS = [
    ("time", "زمان", 230),
    ("currency", "ارز", 230),
    ("country", "کشور", 230),
    ("event", "رویداد", 880),
    ("impact", "اهمیت", 250),
    ("forecast", "پیش‌بینی", 200),
    ("previous", "قبلی", 200),
]
TABLE_WIDTH = WIDTH - 2 * MARGIN
assert sum(c[2] for c in COLUMNS) == TABLE_WIDTH, "جمع عرض ستون‌ها باید برابر عرض جدول باشد"

CURRENCY_TO_FLAG = {
    "USD": "us", "EUR": "eu", "GBP": "gb", "JPY": "jp", "CHF": "ch",
    "CAD": "ca", "AUD": "au", "NZD": "nz", "CNY": "cn", "CNH": "cn",
    "SEK": "se", "NOK": "no", "SGD": "sg", "HKD": "hk", "MXN": "mx",
    "ZAR": "za", "TRY": "tr", "INR": "in", "KRW": "kr", "BRL": "br",
}

PERSIAN_WEEKDAYS = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"]
PERSIAN_MONTHS = [
    "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
    "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند",
]

GREGORIAN_MONTHS_FA = [
    "ژانویه", "فوریه", "مارس", "آوریل", "مه", "ژوئن",
    "ژوئیه", "اوت", "سپتامبر", "اکتبر", "نوامبر", "دسامبر",
]


# =========================================================
# متن فارسی و فونت
# =========================================================

PERSIAN_RE = re.compile(r"[\u0600-\u06FF]")


def rtl(value) -> str:
    """آماده‌سازی متن فارسی برای Pillow (اتصال حروف + ترتیب راست‌به‌چپ)."""
    return get_display(arabic_reshaper.reshape("" if value is None else str(value)))


def persian_digits(value) -> str:
    return str(value).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


@lru_cache(maxsize=None)
def font(bold: bool, size: int) -> ImageFont.FreeTypeFont:
    path = FONT_BOLD_PATH if bold else FONT_REGULAR_PATH
    if not os.path.isfile(path):
        raise FileNotFoundError(
            f"فونت پیدا نشد: {path} — مرحله‌ی دانلود Vazirmatn را در workflow بررسی کنید."
        )
    # BASIC: شکل‌دهی و راست‌به‌چپ را خودمان (reshaper + bidi) انجام می‌دهیم؛
    # با raqm حروف دوباره پردازش و وارونه می‌شوند.
    return ImageFont.truetype(path, size * SCALE, layout_engine=ImageFont.Layout.BASIC)


def wrap_text(value: str, fnt, max_width: float, max_lines: int = 2) -> list[str]:
    """شکستن متن به خط‌ها؛ اگر طولانی بود خط آخر با «…» کوتاه می‌شود."""
    words = str(value or "").split()
    if not words:
        return ["—"]

    limit = max_width * SCALE
    lines, current = [], ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if fnt.getlength(rtl(candidate)) <= limit:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)

    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and fnt.getlength(rtl(last + "…")) > limit:
            last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
        lines[-1] = (last or lines[-1]) + "…"
    return lines


# =========================================================
# بوم رسم (با مقیاس‌گذاری خودکار)
# =========================================================

class Canvas:
    """لایه‌ی نازک روی Pillow: همه‌ی مختصات بر پایه‌ی واحد پایه و مقیاس خودکار."""

    def __init__(self, width: int, height: int):
        self.width, self.height = width, height
        self.img = Image.new("RGB", (width * SCALE, height * SCALE), WHITE)
        self.d = ImageDraw.Draw(self.img)

    @staticmethod
    def _s(values):
        return [v * SCALE for v in values]

    def rect(self, box, fill):
        self.d.rectangle(self._s(box), fill=fill)

    def rrect(self, box, radius, fill=None, outline=None, width=0, corners=None):
        self.d.rounded_rectangle(
            self._s(box), radius=radius * SCALE, fill=fill,
            outline=outline, width=width * SCALE, corners=corners,
        )

    def line(self, box, fill, width=1):
        self.d.line(self._s(box), fill=fill, width=max(1, int(width * SCALE)))

    def circle(self, cx, cy, r, fill, outline=None, width=0):
        self.d.ellipse(
            self._s((cx - r, cy - r, cx + r, cy + r)),
            fill=fill, outline=outline, width=width * SCALE,
        )

    def text(self, xy, value, size, fill, bold=True, anchor="mm", persian=True):
        rendered = rtl(value) if persian else str(value)
        self.d.text(
            (xy[0] * SCALE, xy[1] * SCALE), rendered,
            font=font(bold, size), fill=fill, anchor=anchor,
        )

    def paste(self, image: Image.Image, xy, mask=None):
        self.img.paste(image, (int(xy[0] * SCALE), int(xy[1] * SCALE)), mask)

    def export(self) -> bytes:
        final = self.img.resize((self.width, self.height), Image.LANCZOS)
        buf = BytesIO()
        final.save(buf, format="PNG", optimize=True)
        return buf.getvalue()


# =========================================================
# HTTP با تلاش مجدد
# =========================================================

def make_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=3, backoff_factor=2,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=None,
    )
    session.mount("https://", HTTPAdapter(max_retries=retry))
    session.headers["User-Agent"] = "ForexFactoryFa/2.0"
    return session


SESSION = make_session()


# =========================================================
# داده‌ی تقویم
# =========================================================

def fetch_today_events() -> list[dict]:
    log.info("Downloading economic calendar data...")
    response = SESSION.get(
        CALENDAR_URL,
        params={"days": 2, "impact": "all", "format": "json"},
        timeout=40,
    )
    response.raise_for_status()
    payload = response.json()
    events = payload.get("events", []) if isinstance(payload, dict) else []

    today = datetime.now(TEHRAN).date()
    result = []
    for event in events:
        try:
            local_dt = datetime.fromtimestamp(int(event.get("ts")), timezone.utc).astimezone(TEHRAN)
        except (TypeError, ValueError, OSError):
            log.warning("Skipping event with invalid timestamp: %r", event.get("ts"))
            continue
        if local_dt.date() == today:
            result.append({**event, "local_dt": local_dt})

    result.sort(key=lambda e: e["local_dt"])
    log.info("Found %d events for Tehran date %s", len(result), today)
    return result


def demo_events() -> list[dict]:
    """داده‌ی نمونه برای تست ظاهر تصویر."""
    now = datetime.now(TEHRAN).replace(second=0, microsecond=0)
    rows = [
        ("JPY", "holiday", "Bank Holiday", "بانک تعطیل", "", "", True),
        ("NZD", "low", "ANZ Commodity Prices m/m", "قیمت کالاهای ANZ (ماهانه)", "", "-0.4%", False),
        ("CHF", "low", "Unemployment Rate", "نرخ بیکاری", "2.8%", "2.8%", False),
        ("EUR", "low", "French Industrial Production m/m", "تولید صنعتی فرانسه (ماهانه)", "0.4%", "0.7%", False),
        ("CHF", "medium", "SNB Chairman Schlegel Speaks", "سخنرانی شلگل، رئیس بانک ملی سوئیس", "", "", False),
        ("USD", "low", "Trade Balance", "تراز تجاری", "-124.7B", "-122.7B", False),
        ("CAD", "medium", "Ivey PMI", "شاخص PMI آیوی", "51.2", "51.3", False),
        ("NZD", "high", "Employment Change q/y", "تغییر اشتغال نیوزیلند و بررسی بازار کار فصلی", "0.1%", "-0.1%", False),
    ]
    hours = [0, 2, 6, 8, 9, 13, 15, 23]
    out = []
    for i, (cur, imp, title, fa, fc, pv, allday) in enumerate(rows):
        out.append({
            "currency": cur, "impact": imp, "title": title, "title_fa": fa,
            "forecast": fc, "previous": pv, "all_day": allday,
            "local_dt": now.replace(hour=hours[i], minute=(i * 15) % 60),
        })
    return out


# =========================================================
# ترجمه با Gemini
# =========================================================

def translate_events(events: list[dict]) -> None:
    """عنوان فارسی را در کلید title_fa هر رویداد می‌گذارد (در صورت خطا همان عنوان انگلیسی)."""
    for e in events:
        e["title_fa"] = str(e.get("title") or "")

    unique = list(dict.fromkeys(e["title_fa"] for e in events if e["title_fa"]))
    if not unique:
        return

    from google import genai
    from google.genai import types

    prompt = (
        "Translate each Forex/economic calendar event title from English to concise, "
        "accurate Persian. Translation only; no analysis or extra facts. "
        "Keep abbreviations (CPI, PMI, GDP, FOMC...) and proper names where appropriate. "
        'Return ONLY JSON: {"translations": ["..."]} with the same order and count.\n\n'
        "Titles:\n" + json.dumps(unique, ensure_ascii=False)
    )

    client = genai.Client(api_key=GEMINI_API_KEY)
    for attempt in range(1, 4):
        try:
            log.info("Gemini translation attempt %d/3", attempt)
            result = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", (result.text or "").strip(), flags=re.I)
            translations = json.loads(raw).get("translations", [])
            if not isinstance(translations, list) or len(translations) != len(unique):
                raise ValueError("تعداد ترجمه‌ها با تعداد عنوان‌ها برابر نیست")

            mapping = {src: (str(t or "").strip() or src) for src, t in zip(unique, translations)}
            for e in events:
                e["title_fa"] = mapping.get(e["title_fa"], e["title_fa"])
            log.info("Gemini translation completed")
            return
        except Exception as exc:  # noqa: BLE001 - هر خطایی باید به تلاش بعدی برسد
            log.warning("Gemini attempt %d failed: %s", attempt, exc)
            if attempt < 3:
                time.sleep(8 * attempt)

    log.error("Translation unavailable; using source titles for this run")


# =========================================================
# تاریخ
# =========================================================

def persian_date_texts() -> tuple[str, str]:
    now = datetime.now(TEHRAN)
    j = jdatetime.date.fromgregorian(date=now.date())
    jalali = (
        f"{PERSIAN_WEEKDAYS[now.weekday()]}  "
        f"{persian_digits(j.day)} {PERSIAN_MONTHS[j.month - 1]} {persian_digits(j.year)}"
    )
    gregorian = (
        f"{persian_digits(now.day)} {GREGORIAN_MONTHS_FA[now.month - 1]} "
        f"{persian_digits(now.year)}"
    )
    return jalali, gregorian


# =========================================================
# پرچم‌ها
# =========================================================

@lru_cache(maxsize=None)
def load_flag(currency: str) -> Image.Image | None:
    code = CURRENCY_TO_FLAG.get(currency)
    if not code:
        return None
    path = FLAGS_DIR / f"{code}.png"
    try:
        if not path.exists():
            FLAGS_DIR.mkdir(exist_ok=True)
            r = SESSION.get(FLAG_URL.format(code=code), timeout=10)
            r.raise_for_status()
            path.write_bytes(r.content)
        return Image.open(path).convert("RGBA")
    except Exception as exc:  # noqa: BLE001
        log.warning("Flag %s unavailable: %s", code, exc)
        return None


def draw_flag(cv: Canvas, currency: str, cx: float, cy: float, h: int = 62):
    flag = load_flag(currency)
    if flag is None:  # جایگزین: نشان خاکستری با کد ارز
        cv.rrect((cx - 56, cy - h / 2, cx + 56, cy + h / 2), 10, fill="#B8C7D9")
        cv.text((cx, cy), currency[:3], 28, NAVY, persian=False)
        return

    w = round(h * flag.width / flag.height)
    flag = flag.resize((w * SCALE, h * SCALE), Image.LANCZOS)
    mask = Image.new("L", flag.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, *flag.size), radius=8 * SCALE, fill=255)
    cv.paste(flag, (cx - w / 2, cy - h / 2), mask)


# =========================================================
# بخش‌های تصویر
# =========================================================

@dataclass
class Layout:
    table_top: int
    rows_top: int
    rows_end: int
    legend_top: int
    height: int


def compute_layout(row_count: int) -> Layout:
    table_top = TOP_AREA
    rows_top = table_top + HEAD_H + 16
    rows_end = rows_top + row_count * (ROW_H + ROW_GAP)
    legend_top = rows_end + 50
    height = legend_top + LEGEND_H + 80 + CANDLES_H
    return Layout(table_top, rows_top, rows_end, legend_top, height)


def draw_top_area(cv: Canvas, jalali: str, gregorian: str):
    # عنوان (چپ)
    cv.text((MARGIN, 130), "تقویم اقتصادی", 104, NAVY, anchor="lm")
    cv.text((MARGIN + 6, 225), "ECONOMIC CALENDAR", 34, MUTED, anchor="lm", persian=False)

    # لوگو یا نام برند (وسط)
    if os.path.isfile(LOGO_PATH):
        logo = Image.open(LOGO_PATH).convert("RGBA")
        h = 230
        logo = logo.resize((round(h * logo.width / logo.height) * SCALE, h * SCALE), Image.LANCZOS)
        cv.paste(logo, (WIDTH / 2 - logo.width / SCALE / 2, 50), logo)
    else:
        cv.text((WIDTH / 2, 150), BRAND_TEXT, 44, NAVY, persian=False)
        cv.line((WIDTH / 2 - 230, 200, WIDTH / 2 + 230, 200), BLUE, 4)

    # تاریخ (راست)
    cv.text((WIDTH - MARGIN, 120), jalali, 60, NAVY, anchor="rm")
    cv.text((WIDTH - MARGIN, 205), gregorian, 36, MUTED, anchor="rm", bold=False)


def column_spans() -> dict[str, tuple[int, int]]:
    spans, x = {}, MARGIN
    for key, _, width in COLUMNS:
        spans[key] = (x, x + width)
        x += width
    return spans


def draw_table_header(cv: Canvas, top: int, spans):
    cv.rrect((MARGIN, top, WIDTH - MARGIN, top + HEAD_H), 56, fill=BLUE,
             corners=(True, True, False, False))
    for key, label, _ in COLUMNS:
        x1, x2 = spans[key]
        cv.text(((x1 + x2) / 2, top + HEAD_H / 2), label, 38, WHITE)


def draw_row(cv: Canvas, index: int, top: int, event: dict, spans):
    cy = top + ROW_H / 2
    cv.rrect((MARGIN, top, WIDTH - MARGIN, top + ROW_H), 18,
             fill=ROW_A if index % 2 == 0 else ROW_B)

    def center(key):
        x1, x2 = spans[key]
        return (x1 + x2) / 2

    impact = str(event.get("impact") or "low").lower()
    currency = str(event.get("currency") or "").upper()

    # زمان
    time_text = "تمام روز" if (event.get("all_day") or impact == "holiday") \
        else event["local_dt"].strftime("%H:%M")
    cv.text((center("time"), cy), time_text, 40, NAVY, persian=time_text == "تمام روز")

    # ارز و پرچم
    cv.text((center("currency"), cy), currency or "—", 40, NAVY, persian=False)
    if currency:
        draw_flag(cv, currency, center("country"), cy)

    # عنوان رویداد (راست‌چین فارسی، چپ‌چین برای متن لاتین)
    x1, x2 = spans["event"]
    title = event.get("title_fa") or event.get("title") or "—"
    is_fa = bool(PERSIAN_RE.search(title))
    anchor, tx = ("rm", x2 - 30) if is_fa else ("lm", x1 + 30)
    lines = wrap_text(title, font(True, 38), x2 - x1 - 60)
    if len(lines) == 1:
        cv.text((tx, cy), lines[0], 38, NAVY, anchor=anchor)
    else:
        cv.text((tx, cy - 24), lines[0], 36, NAVY, anchor=anchor)
        cv.text((tx, cy + 24), lines[1], 36, NAVY, anchor=anchor)

    # نقطه‌ی اهمیت
    cv.circle(center("impact"), cy, 24, IMPACT_COLORS.get(impact, IMPACT_COLORS["low"]))

    # پیش‌بینی و قبلی
    for key in ("forecast", "previous"):
        value = event.get(key)
        cv.text((center(key), cy), "-" if value in (None, "") else str(value),
                40, NAVY, persian=False)


def draw_legend(cv: Canvas, top: int, event_count: int):
    cv.rrect((MARGIN, top, WIDTH - MARGIN, top + LEGEND_H), 34, fill=WHITE, outline="#1A1A1A", width=2)
    cy = top + LEGEND_H / 2

    # اهمیت رویداد
    cv.text((MARGIN + 380, cy), "اهمیت رویداد", 38, NAVY, anchor="rm")
    for i, key in enumerate(("high", "medium", "low", "holiday")):
        x = MARGIN + 450 + i * 220
        cv.circle(x, cy, 17, IMPACT_COLORS[key])
        cv.text((x + 34, cy), IMPACT_FA[key], 34, NAVY, anchor="lm", bold=False)

    # توضیح ساعت (حباب زرد)
    bx = WIDTH - MARGIN - 800
    cv.rrect((bx, cy - 38, bx + 90, cy + 32), 14, fill="#FFE91F", outline="#111", width=3)
    cv.d.polygon(
        [((bx + 30) * SCALE, (cy + 30) * SCALE), ((bx + 48) * SCALE, (cy + 56) * SCALE),
         ((bx + 62) * SCALE, (cy + 30) * SCALE)], fill="#FFE91F", outline="#111",
    )
    cv.text((bx + 45, cy - 3), "!", 48, "#111", persian=False)
    cv.text((bx + 120, cy), "ساعت‌ها به وقت تهران است", 36, NAVY, anchor="lm", bold=False)

    # تعداد رویدادها (راست) و منبع داده (چپ)، جدا از هم
    y = top + LEGEND_H + 42
    cv.text((WIDTH / 2 + 40, y), f"تعداد رویدادها: {persian_digits(event_count)}",
            26, MUTED, anchor="lm", bold=False)
    cv.text((WIDTH / 2, y), "|", 26, MUTED, persian=False, bold=False)
    cv.text((WIDTH / 2 - 40, y), f"منبع داده: {DATA_SOURCE}",
            26, MUTED, anchor="rm", bold=False)


def draw_candles(cv: Canvas, height: int, seed: str):
    """کندل‌های تزئینی پایین تصویر؛ seed ثابت در هر روز => خروجی تکرارپذیر."""
    rng = random.Random(seed)
    count = 72
    step = WIDTH / count
    base, price = height, CANDLES_H * 0.45
    for i in range(count):
        move = rng.uniform(-45, 45)
        o, c = price, max(30, min(CANDLES_H - 20, price + move))
        hi = max(o, c) + rng.uniform(15, 70)
        lo = max(5, min(o, c) - rng.uniform(15, 70))
        price = c
        x = i * step + step / 2
        cv.line((x, base - min(hi, CANDLES_H), x, base - lo), CANDLE, 3)
        cv.rect((x - step * 0.22, base - max(o, c), x + step * 0.22, base - min(o, c)), CANDLE)


# =========================================================
# ساخت تصویر
# =========================================================

def render_calendar(events: list[dict]) -> tuple[bytes, tuple[int, int]]:
    jalali, gregorian = persian_date_texts()
    layout = compute_layout(max(len(events), 1))
    cv = Canvas(WIDTH, layout.height)
    spans = column_spans()

    draw_top_area(cv, jalali, gregorian)
    draw_table_header(cv, layout.table_top, spans)

    if events:
        for i, event in enumerate(events):
            draw_row(cv, i, layout.rows_top + i * (ROW_H + ROW_GAP), event, spans)
    else:
        cv.rrect((MARGIN, layout.rows_top, WIDTH - MARGIN, layout.rows_top + ROW_H), 18, fill=ROW_A)
        cv.text((WIDTH / 2, layout.rows_top + ROW_H / 2),
                "برای امروز رویداد اقتصادی ثبت نشده است", 40, NAVY)

    draw_legend(cv, layout.legend_top, len(events))
    draw_candles(cv, layout.height, seed=datetime.now(TEHRAN).strftime("%Y%m%d"))
    return cv.export(), (WIDTH, layout.height)


# =========================================================
# تلگرام
# =========================================================

CAPTION = (
    "تقویم اقتصادی روزانه فارکس | Forex Factory_Fa\n"
    "ترجمه فارسی رویدادها | ساعت رسمی تهران"
)


def send_to_telegram(png: bytes, size: tuple[int, int]) -> None:
    log.info("Sending daily calendar to Telegram...")
    # محدودیت تلگرام برای عکس: مجموع طول و عرض حداکثر ۱۰۰۰۰ و حجم ۱۰ مگابایت
    as_photo = sum(size) <= 10000 and len(png) < 10 * 1024 * 1024
    method, field = ("sendPhoto", "photo") if as_photo else ("sendDocument", "document")

    response = SESSION.post(
        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{method}",
        data={"chat_id": TELEGRAM_CHAT_ID, "caption": CAPTION},
        files={field: ("forex_factory_fa.png", png, "image/png")},
        timeout=90,
    )
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(f"Telegram API error: {result}")
    log.info("Telegram message sent successfully (%s)", method)


# =========================================================
# اجرای اصلی
# =========================================================

def require_secrets():
    missing = [n for n, v in (
        ("GEMINI_API_KEY", GEMINI_API_KEY),
        ("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN),
        ("TELEGRAM_CHAT_ID", TELEGRAM_CHAT_ID),
    ) if not v]
    if missing:
        raise RuntimeError("Missing GitHub secret(s): " + ", ".join(missing))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo", action="store_true", help="استفاده از داده‌ی نمونه (بدون API)")
    parser.add_argument("--preview", metavar="FILE", help="ذخیره‌ی تصویر در فایل و عدم ارسال به تلگرام")
    args = parser.parse_args()

    if not args.preview:
        require_secrets()

    log.info("Forex Factory_Fa daily bot started")
    if args.demo:
        events = demo_events()
    else:
        events = fetch_today_events()
        if events:
            translate_events(events)

    png, size = render_calendar(events)

    if args.preview:
        Path(args.preview).write_bytes(png)
        log.info("Preview saved to %s", args.preview)
        return

    send_to_telegram(png, size)
    log.info("Forex Factory_Fa daily bot completed")


if __name__ == "__main__":
    main()
