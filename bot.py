import os
import re
import json
import time
import logging
import subprocess
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from io import BytesIO

import requests
import jdatetime
import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont
from fontTools.ttLib import TTFont
from google import genai

# =========================================================
# Forex Factory_Fa | Persian Daily Economic Calendar
# =========================================================

TEHRAN = ZoneInfo("Asia/Tehran")
CALENDAR_URL = "https://showmytrades.com/api/public/calendar/v1"
GEMINI_MODEL = "gemini-3.8-flash"

IMAGE_WIDTH = 2400
MARGIN_X = 70
TABLE_WIDTH = IMAGE_WIDTH - 2 * MARGIN_X
HEADER_HEIGHT = 440
TABLE_HEADER_HEIGHT = 86
ROW_HEIGHT = 112
FOOTER_HEIGHT = 105

# Premium navy / slate / gold palette
BG_TOP = "#071525"
BG_BOTTOM = "#101F30"
PANEL = "#14283B"
PANEL_ALT = "#1A3045"
TABLE_HEAD = "#203B55"
ROW_A = "#15293C"
ROW_B = "#1B3247"
WHITE = "#F4F7FA"
MUTED = "#AFC0CE"
GOLD = "#E8BD62"
GOLD_DARK = "#9B7430"
GRID = "#38536A"

IMPACT_COLORS = {
    "high": "#D94D55",
    "medium": "#D98B3D",
    "low": "#B99A43",
    "holiday": "#637D91",
}

IMPACT_FA = {
    "high": "زیاد",
    "medium": "متوسط",
    "low": "کم",
    "holiday": "تعطیلی",
}

# From right to left:
# time, currency, impact, event, actual, forecast, previous
COLUMNS = [
    ("time", "زمان ایران", 220),
    ("currency", "ارز", 180),
    ("impact", "اهمیت", 190),
    ("title", "رویداد اقتصادی", 1040),
    ("actual", "واقعی", 210),
    ("forecast", "پیش‌بینی", 210),
    ("previous", "قبلی", 210),
]

assert sum(width for _, _, width in COLUMNS) == TABLE_WIDTH

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")


def require_secrets():
    missing = [
        name for name, value in (
            ("GEMINI_API_KEY", GEMINI_API_KEY),
            ("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN),
            ("TELEGRAM_CHAT_ID", TELEGRAM_CHAT_ID),
        )
        if not value
    ]

    if missing:
        raise RuntimeError(
            "Missing GitHub secret(s): " + ", ".join(missing)
        )


# ------------------------------ Fonts and RTL ------------------------------

def font_has_persian_glyphs(path):
    """Check that the font contains Persian-specific characters."""
    required = set("پچژگکی")

    try:
        tt = TTFont(path, lazy=True)
        cmap = {}

        for table in tt["cmap"].tables:
            cmap.update(table.cmap)

        tt.close()

        return all(ord(char) in cmap for char in required)

    except Exception as exc:
        logging.warning(
            "Could not inspect font %s: %s",
            path,
            exc
        )
        return False


def find_font_path(bold=False):
    """
    Find a font with real Persian glyphs.
    Never silently fall back to a broken font.
    """

    candidates = []

    if bold:
        candidates.extend([
            "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ])
    else:
        candidates.extend([
            "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
            "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ])

    # Find fonts supporting Persian through fontconfig.
    try:
        result = subprocess.run(
            [
                "fc-list",
                "--format",
                "%{file}\n",
                ":lang=fa"
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )

        candidates.extend(
            line.strip()
            for line in result.stdout.splitlines()
            if line.strip()
        )

    except Exception as exc:
        logging.warning(
            "fontconfig lookup failed: %s",
            exc
        )

    seen = set()

    for path in candidates:

        if path in seen or not os.path.isfile(path):
            continue

        seen.add(path)

        if not font_has_persian_glyphs(path):
            continue

        try:
            ImageFont.truetype(path, 24)
            logging.info("Using Persian font: %s", path)
            return path

        except Exception as exc:
            logging.warning(
                "Cannot load font %s: %s",
                path,
                exc
            )

    raise RuntimeError(
        "No installed font contains all Persian letters "
        "پ چ ژ گ ک ی. Check GitHub Actions font installation."
    )


FONT_REGULAR = find_font_path(False)
FONT_BOLD = find_font_path(True)


def font(size, bold=False):
    return ImageFont.truetype(
        FONT_BOLD if bold else FONT_REGULAR,
        size
    )


FONT_TITLE = font(68, True)
FONT_BRAND = font(29, True)
FONT_DATE = font(42, True)
FONT_GREGORIAN = font(25)
FONT_HEAD = font(30, True)
FONT_CELL = font(29, True)
FONT_SMALL = font(22)


def rtl(value):
    text = str(value if value is not None else "")
    return get_display(arabic_reshaper.reshape(text))


def persian_digits(value):
    return str(value).translate(
        str.maketrans(
            "0123456789",
            "۰۱۲۳۴۵۶۷۸۹"
        )
    )


def draw_centered(
    draw,
    center,
    value,
    font_obj,
    fill,
    direction="rtl"
):
    rendered = (
        rtl(value)
        if direction == "rtl"
        else str(value)
    )

    box = draw.textbbox(
        (0, 0),
        rendered,
        font=font_obj
    )

    width = box[2] - box[0]
    height = box[3] - box[1]

    x = center[0] - width / 2
    y = center[1] - height / 2 - box[1]

    draw.text(
        (x, y),
        rendered,
        font=font_obj,
        fill=fill
    )


def wrap_text(value, font_obj, max_width, max_lines=2):

    words = str(value or "").split()

    if not words:
        return ["—"]

    lines = []
    current = ""

    for word in words:

        candidate = f"{current} {word}".strip()

        if font_obj.getlength(rtl(candidate)) <= max_width:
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

        while (
            last
            and font_obj.getlength(rtl(last + "…")) > max_width
        ):
            last = (
                last.rsplit(" ", 1)[0]
                if " " in last
                else last[:-1]
            )

        lines[-1] = (last or lines[-1]) + "…"

    return lines


# ------------------------------ Calendar data ------------------------------

def get_today_events():

    logging.info("Downloading economic calendar data...")

    response = requests.get(
        CALENDAR_URL,
        params={
            "days": 2,
            "impact": "all",
            "format": "json"
        },
        timeout=40,
        headers={
            "User-Agent": "ForexFactoryFa/1.0"
        },
    )

    response.raise_for_status()

    payload = response.json()

    events = (
        payload.get("events", [])
        if isinstance(payload, dict)
        else []
    )

    today = datetime.now(TEHRAN).date()

    todays_events = []

    for event in events:

        timestamp = event.get("ts")

        if timestamp in (None, ""):
            continue

        try:
            local_dt = (
                datetime.fromtimestamp(
                    int(timestamp),
                    timezone.utc
                ).astimezone(TEHRAN)
            )

        except (TypeError, ValueError, OSError):

            logging.warning(
                "Skipping event with invalid timestamp: %r",
                timestamp
            )

            continue

        if local_dt.date() == today:

            item = dict(event)

            item["local_time"] = local_dt.strftime("%H:%M")
            item["local_datetime"] = local_dt

            todays_events.append(item)

    todays_events.sort(
        key=lambda item: item["local_datetime"]
    )

    logging.info(
        "Found %d events for Tehran date %s",
        len(todays_events),
        today
    )

    return todays_events


# ------------------------------ Gemini translation ------------------------------

def translate_events(events):

    if not events:
        return events

    titles = [
        str(event.get("title") or "")
        for event in events
    ]

    prompt = (
        "Translate each Forex/economic calendar event title "
        "from English to concise, accurate Persian. "
        "Translation only; no analysis, explanation, or extra facts. "
        "Keep abbreviations and proper names where appropriate. "
        "Return ONLY valid JSON with this exact structure: "
        '{"translations": ["..."]}.\n\nTitles:\n'
        + json.dumps(titles, ensure_ascii=False)
    )

    for attempt in range(1, 4):

        try:

            logging.info(
                "Gemini translation attempt %d/3",
                attempt
            )

            client = genai.Client(
                api_key=GEMINI_API_KEY
            )

            result = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt
            )

            raw = (result.text or "").strip()

            raw = re.sub(
                r"^```(?:json)?\s*|\s*```$",
                "",
                raw,
                flags=re.I
            )

            parsed = json.loads(raw)

            translations = parsed.get(
                "translations",
                []
            )

            if (
                not isinstance(translations, list)
                or len(translations) != len(events)
            ):
                raise ValueError(
                    "Gemini returned a different number of translations"
                )

            for event, translated in zip(
                events,
                translations
            ):

                translated = str(
                    translated or ""
                ).strip()

                event["title_fa"] = (
                    translated
                    or str(event.get("title") or "")
                )

            logging.info(
                "Gemini translation completed"
            )

            return events

        except Exception as exc:

            logging.warning(
                "Gemini attempt %d failed: %s",
                attempt,
                exc
            )

            if attempt < 3:
                time.sleep(8 * attempt)

    logging.error(
        "Translation unavailable; using source titles for this run"
    )

    for event in events:
        event["title_fa"] = str(
            event.get("title") or ""
        )

    return events


# ------------------------------ Persian date ------------------------------

PERSIAN_WEEKDAYS = [
    "دوشنبه",
    "سه‌شنبه",
    "چهارشنبه",
    "پنجشنبه",
    "جمعه",
    "شنبه",
    "یکشنبه"
]

PERSIAN_MONTHS = [
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند"
]


def get_persian_date():

    now = datetime.now(TEHRAN)

    jalali = jdatetime.date.fromgregorian(
        date=now.date()
    )

    weekday = PERSIAN_WEEKDAYS[
        jalali.togregorian().weekday()
    ]

    jalali_text = (
        f"{weekday}  "
        f"{persian_digits(jalali.day)} "
        f"{PERSIAN_MONTHS[jalali.month - 1]} "
        f"{persian_digits(jalali.year)}"
    )

    gregorian_text = now.strftime("%d %B %Y")

    return jalali_text, gregorian_text


# ------------------------------ Drawing helpers ------------------------------

def draw_gradient_background(image):

    draw = ImageDraw.Draw(image)

    top = (7, 21, 37)
    bottom = (16, 31, 48)

    for y in range(image.height):

        t = y / max(image.height - 1, 1)

        color = tuple(
            int(
                top[i] * (1 - t)
                + bottom[i] * t
            )
            for i in range(3)
        )

        draw.line(
            (0, y, image.width, y),
            fill=color
        )


def draw_calendar_image(events):

    jalali_date, gregorian_date = get_persian_date()

    row_count = max(len(events), 1)

    image_height = (
        HEADER_HEIGHT
        + TABLE_HEADER_HEIGHT
        + row_count * ROW_HEIGHT
        + FOOTER_HEIGHT
    )

    image = Image.new(
        "RGB",
        (IMAGE_WIDTH, image_height),
        BG_TOP
    )

    draw_gradient_background(image)

    draw = ImageDraw.Draw(image)

    # Top identity panel
    draw.rounded_rectangle(
        (
            MARGIN_X,
            28,
            IMAGE_WIDTH - MARGIN_X,
            405
        ),
        radius=30,
        fill=PANEL,
        outline=GOLD_DARK,
        width=3
    )

    draw.rounded_rectangle(
        (
            MARGIN_X + 18,
            46,
            MARGIN_X + 34,
            385
        ),
        radius=8,
        fill=GOLD
    )

    draw_centered(
        draw,
        (IMAGE_WIDTH // 2, 112),
        "تقویم اقتصادی روزانه فارکس",
        FONT_TITLE,
        GOLD
    )

    draw_centered(
        draw,
        (IMAGE_WIDTH // 2, 185),
        "FOREX FACTORY  |  FA",
        FONT_BRAND,
        WHITE,
        direction="ltr"
    )

    draw.line(
        (
            IMAGE_WIDTH // 2 - 280,
            225,
            IMAGE_WIDTH // 2 + 280,
            225
        ),
        fill=GOLD_DARK,
        width=2
    )

    draw_centered(
        draw,
        (IMAGE_WIDTH // 2, 282),
        jalali_date,
        FONT_DATE,
        WHITE
    )

    draw_centered(
        draw,
        (IMAGE_WIDTH // 2, 342),
        f"{gregorian_date}  |  Tehran Time",
        FONT_GREGORIAN,
        MUTED,
        direction="ltr"
    )

    # Table frame and header
    table_left = MARGIN_X
    table_right = IMAGE_WIDTH - MARGIN_X
    table_top = HEADER_HEIGHT

    table_bottom = (
        table_top
        + TABLE_HEADER_HEIGHT
        + row_count * ROW_HEIGHT
    )

    draw.rounded_rectangle(
        (
            table_left,
            table_top,
            table_right,
            table_bottom
        ),
        radius=22,
        fill=ROW_A,
        outline=GRID,
        width=2
    )

    draw.rounded_rectangle(
        (
            table_left,
            table_top,
            table_right,
            table_top + TABLE_HEADER_HEIGHT
        ),
        radius=20,
        fill=TABLE_HEAD
    )

    draw.rectangle(
        (
            table_left,
            table_top + TABLE_HEADER_HEIGHT - 20,
            table_right,
            table_top + TABLE_HEADER_HEIGHT
        ),
        fill=TABLE_HEAD
    )

    positions = {}

    x_right = table_right

    for key, label, width in COLUMNS:

        x_left = x_right - width

        positions[key] = (
            x_left,
            x_right
        )

        draw_centered(
            draw,
            (
                (x_left + x_right) // 2,
                table_top + TABLE_HEADER_HEIGHT // 2
            ),
            label,
            FONT_HEAD,
            GOLD
        )

        if x_left > table_left:

            draw.line(
                (
                    x_left,
                    table_top + 12,
                    x_left,
                    table_bottom - 8
                ),
                fill=GRID,
                width=1
            )

        x_right = x_left

    row_top = table_top + TABLE_HEADER_HEIGHT

    if not events:

        draw_centered(
            draw,
            (
                IMAGE_WIDTH // 2,
                row_top + ROW_HEIGHT // 2
            ),
            "برای امروز رویداد اقتصادی ثبت نشده است",
            FONT_CELL,
            WHITE
        )

    for index, event in enumerate(events):

        row_bottom = row_top + ROW_HEIGHT

        row_color = (
            ROW_A
            if index % 2 == 0
            else ROW_B
        )

        draw.rectangle(
            (
                table_left + 2,
                row_top,
                table_right - 2,
                row_bottom
            ),
            fill=row_color
        )

        draw.line(
            (
                table_left + 8,
                row_bottom,
                table_right - 8,
                row_bottom
            ),
            fill=GRID,
            width=1
        )

        # Time
        x1, x2 = positions["time"]

        draw_centered(
            draw,
            (
                (x1 + x2) // 2,
                row_top + ROW_HEIGHT // 2
            ),
            event.get("local_time", "--:--"),
            FONT_CELL,
            WHITE,
            direction="ltr"
        )

        # Currency chip
        x1, x2 = positions["currency"]

        currency = str(
            event.get("currency") or "—"
        ).upper()

        draw.rounded_rectangle(
            (
                x1 + 28,
                row_top + 31,
                x2 - 28,
                row_top + 81
            ),
            radius=12,
            fill="#304B63",
            outline="#58748B",
            width=1
        )

        draw_centered(
            draw,
            (
                (x1 + x2) // 2,
                row_top + ROW_HEIGHT // 2
            ),
            currency,
            FONT_CELL,
            WHITE,
            direction="ltr"
        )

        # Impact pill
        x1, x2 = positions["impact"]

        impact = str(
            event.get("impact") or "low"
        ).lower()

        impact_color = IMPACT_COLORS.get(
            impact,
            IMPACT_COLORS["low"]
        )

        draw.rounded_rectangle(
            (
                x1 + 24,
                row_top + 31,
                x2 - 24,
                row_top + 81
            ),
            radius=12,
            fill=impact_color
        )

        draw_centered(
            draw,
            (
                (x1 + x2) // 2,
                row_top + ROW_HEIGHT // 2
            ),
            IMPACT_FA.get(impact, "کم"),
            FONT_CELL,
            WHITE
        )

        # Event title
        x1, x2 = positions["title"]

        title = (
            event.get("title_fa")
            or event.get("title")
            or "—"
        )

        lines = wrap_text(
            title,
            FONT_CELL,
            x2 - x1 - 52,
            max_lines=2
        )

        if len(lines) == 1:

            draw_centered(
                draw,
                (
                    (x1 + x2) // 2,
                    row_top + ROW_HEIGHT // 2
                ),
                lines[0],
                FONT_CELL,
                WHITE
            )

        else:

            draw_centered(
                draw,
                (
                    (x1 + x2) // 2,
                    row_top + 39
                ),
                lines[0],
                FONT_CELL,
                WHITE
            )

            draw_centered(
                draw,
                (
                    (x1 + x2) // 2,
                    row_top + 78
                ),
                lines[1],
                FONT_CELL,
                WHITE
            )

        # Actual / forecast / previous values
        for key in (
            "actual",
            "forecast",
            "previous"
        ):

            x1, x2 = positions[key]

            value = event.get(key)

            value = (
                "—"
                if value in (None, "")
                else str(value)
            )

            draw_centered(
                draw,
                (
                    (x1 + x2) // 2,
                    row_top + ROW_HEIGHT // 2
                ),
                value,
                FONT_CELL,
                WHITE,
                direction="ltr"
            )

        row_top = row_bottom

    # Footer
    footer_y = (
        table_bottom
        + FOOTER_HEIGHT // 2
    )

    draw.line(
        (
            MARGIN_X + 20,
            table_bottom + 25,
            IMAGE_WIDTH - MARGIN_X - 20,
            table_bottom + 25
        ),
        fill=GOLD_DARK,
        width=2
    )

    draw_centered(
        draw,
        (IMAGE_WIDTH // 2, footer_y),
        (
            f"تعداد رویدادها: "
            f"{persian_digits(len(events))}   "
            f"|   منبع داده: ShowMyTrades"
        ),
        FONT_SMALL,
        MUTED
    )

    output = BytesIO()

    image.save(
        output,
        format="PNG",
        optimize=True
    )

    output.seek(0)

    return output


# ------------------------------ Telegram ------------------------------

def send_to_telegram(image_file):

    logging.info(
        "Sending daily calendar to Telegram..."
    )

    url = (
        f"https://api.telegram.org/"
        f"bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
    )

    caption = (
        "تقویم اقتصادی روزانه فارکس | Forex Factory_Fa\n"
        "ترجمه فارسی رویدادها | ساعت رسمی تهران"
    )

    response = requests.post(
        url,
        data={
            "chat_id": TELEGRAM_CHAT_ID,
            "caption": caption
        },
        files={
            "photo": (
                "forex_factory_fa.png",
                image_file,
                "image/png"
            )
        },
        timeout=90,
    )

    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram API error: {result}"
        )

    logging.info(
        "Telegram message sent successfully"
    )


# ------------------------------ Main ------------------------------

def main():

    require_secrets()

    logging.info(
        "Forex Factory_Fa daily bot started"
    )

    events = get_today_events()

    if events:
        events = translate_events(events)

    image_file = draw_calendar_image(events)

    send_to_telegram(image_file)

    logging.info(
        "Forex Factory_Fa daily bot completed"
    )


if __name__ == "__main__":
    main()
