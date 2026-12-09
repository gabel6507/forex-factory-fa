import os
import re
import json
import time
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from io import BytesIO

import requests
import jdatetime
import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont
from google import genai


# --------------------------------------------------
# SETTINGS
# --------------------------------------------------

TEHRAN = ZoneInfo("Asia/Tehran")

CALENDAR_URL = (
    "https://showmytrades.com/api/public/calendar/v1"
)

GEMINI_MODEL = "gemini-3.8-flash"

IMAGE_WIDTH = 2200
BACKGROUND = "#101923"
HEADER_BG = "#1C2A38"
ROW_BG_1 = "#182532"
ROW_BG_2 = "#202F3D"
WHITE = "#F2F5F8"
MUTED = "#AAB8C5"
GOLD = "#E7B94F"
LINE = "#344555"

IMPACT_COLORS = {
    "high": "#E34B50",
    "medium": "#E99A3B",
    "low": "#D6B943",
    "holiday": "#647D91",
}

IMPACT_FA = {
    "high": "زیاد",
    "medium": "متوسط",
    "low": "کم",
    "holiday": "تعطیلی",
}

COLUMNS = [
    ("time", "زمان ایران", 220),
    ("currency", "ارز", 170),
    ("impact", "اهمیت", 160),
    ("title", "رویداد اقتصادی", 800),
    ("actual", "واقعی", 240),
    ("forecast", "پیش‌بینی", 240),
    ("previous", "قبلی", 240),
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)


# --------------------------------------------------
# ENVIRONMENT
# --------------------------------------------------

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

if not GEMINI_API_KEY:
    raise RuntimeError("GEMINI_API_KEY is missing")

if not TELEGRAM_BOT_TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN is missing")

if not TELEGRAM_CHAT_ID:
    raise RuntimeError("TELEGRAM_CHAT_ID is missing")


# --------------------------------------------------
# FONT
# --------------------------------------------------

def load_font(size):
    candidates = [
        "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoNaskhArabicUI-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]

    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass

    return ImageFont.load_default()


FONT_TITLE = load_font(58)
FONT_SUBTITLE = load_font(27)
FONT_HEADER = load_font(30)
FONT_TEXT = load_font(29)
FONT_SMALL = load_font(23)


# --------------------------------------------------
# PERSIAN TEXT
# --------------------------------------------------

def rtl(text):
    text = str(text or "")
    reshaped = arabic_reshaper.reshape(text)
    return get_display(reshaped)


def draw_centered(draw, xy, text, font, fill):
    text = rtl(text)
    bbox = draw.textbbox((0, 0), text, font=font)

    text_width = bbox[2] - bbox[0]
    text_height = bbox[3] - bbox[1]

    x = xy[0] - text_width / 2
    y = xy[1] - text_height / 2 - bbox[1]

    draw.text((x, y), text, font=font, fill=fill)


def wrap_text(text, font, max_width):
    words = str(text).split()
    lines = []
    current = ""

    for word in words:
        candidate = f"{current} {word}".strip()
        shaped = rtl(candidate)

        if font.getlength(shaped) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word

    if current:
        lines.append(current)

    return lines


# --------------------------------------------------
# GET ECONOMIC CALENDAR
# --------------------------------------------------

def get_today_events():
    logging.info("Downloading economic calendar...")

    response = requests.get(
        CALENDAR_URL,
        params={
            "days": 2,
            "impact": "all",
            "format": "json",
        },
        timeout=30,
    )

    response.raise_for_status()
    data = response.json()

    events = data.get("events", [])

    today = datetime.now(TEHRAN).date()
    today_events = []

    for event in events:
        timestamp = event.get("ts")

        if not timestamp:
            continue

        event_time = datetime.fromtimestamp(
            int(timestamp),
            timezone.utc
        ).astimezone(TEHRAN)

        if event_time.date() != today:
            continue

        event["local_time"] = event_time.strftime("%H:%M")
        event["local_datetime"] = event_time

        today_events.append(event)

    today_events.sort(
        key=lambda item: item["local_datetime"]
    )

    logging.info(
        "Found %s events for Iran date %s",
        len(today_events),
        today
    )

    return today_events


# --------------------------------------------------
# GEMINI TRANSLATION
# --------------------------------------------------

def translate_events(events):
    if not events:
        return events

    logging.info("Translating event titles with Gemini...")

    original_titles = [
        event.get("title", "")
        for event in events
    ]

    prompt = """
You are a professional financial translator.

Translate the following economic calendar event titles
from English into clear, accurate Persian.

Rules:
- Translation only.
- Do not analyze or explain.
- Do not add information.
- Keep financial and economic terminology accurate.
- Preserve abbreviations and proper names when appropriate.
- Return only a valid JSON object.
- The JSON format must be:
{"translations": ["translation 1", "translation 2"]}

Titles:
""" + json.dumps(original_titles, ensure_ascii=False)

    for attempt in range(1, 4):
        try:
            logging.info(
                "Gemini translation attempt %s of 3",
                attempt
            )

            client = genai.Client(api_key=GEMINI_API_KEY)

            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
            )

            result_text = response.text or ""

            result_text = re.sub(
                r"^```(?:json)?\s*|\s*```$",
                "",
                result_text.strip(),
                flags=re.IGNORECASE
            )

            result = json.loads(result_text)
            translations = result.get("translations", [])

            if len(translations) != len(events):
                raise ValueError(
                    "Gemini returned an incorrect number of translations"
                )

            for event, translated in zip(events, translations):
                if translated and str(translated).strip():
                    event["title_fa"] = str(translated).strip()
                else:
                    event["title_fa"] = event.get("title", "")

            logging.info(
                "Gemini translation completed successfully."
            )

            return events

        except Exception as error:
            logging.warning(
                "Gemini translation attempt %s failed: %s",
                attempt,
                error
            )

            if attempt < 3:
                logging.info(
                    "Waiting 10 seconds before retrying Gemini..."
                )
                time.sleep(10)

    logging.error(
        "Gemini could not translate after 3 attempts. "
        "Using original English titles."
    )

    for event in events:
        event["title_fa"] = event.get("title", "")

    return events


# --------------------------------------------------
# DATE
# --------------------------------------------------

def get_persian_date():
    now = datetime.now(TEHRAN)

    jalali = jdatetime.date.fromgregorian(
        date=now.date()
    )

    return (
        jalali.strftime("%A %d %B %Y"),
        now.strftime("%Y-%m-%d")
    )


# --------------------------------------------------
# DRAW CALENDAR IMAGE
# --------------------------------------------------

def create_calendar_image(events):
    persian_date, gregorian_date = get_persian_date()

    image_height = 470 + max(len(events), 1) * 112 + 100

    image = Image.new(
        "RGB",
        (IMAGE_WIDTH, image_height),
        BACKGROUND
    )

    draw = ImageDraw.Draw(image)

    # Main title
    draw_centered(
        draw,
        (IMAGE_WIDTH // 2, 70),
        "تقویم اقتصادی فارکس",
        FONT_TITLE,
        GOLD
    )

    draw_centered(
        draw,
        (IMAGE_WIDTH // 2, 135),
        "Forex Factory_Fa",
        FONT_SUBTITLE,
        WHITE
    )

    draw_centered(
        draw,
        (IMAGE_WIDTH // 2, 205),
        persian_date,
        FONT_TITLE,
        WHITE
    )

    draw_centered(
        draw,
        (IMAGE_WIDTH // 2, 258),
        gregorian_date,
        FONT_SUBTITLE,
        MUTED
    )

    # Table header
    table_top = 330
    table_left = 65
    table_right = IMAGE_WIDTH - 65
    header_height = 75

    draw.rounded_rectangle(
        (
            table_left,
            table_top,
            table_right,
            table_top + header_height
        ),
        radius=15,
        fill=HEADER_BG
    )

    x_right = table_right
    column_positions = {}

    for key, label, width in COLUMNS:
        x_left = x_right - width

        column_positions[key] = (x_left, x_right)

        draw_centered(
            draw,
            (
                (x_left + x_right) // 2,
                table_top + header_height // 2
            ),
            label,
            FONT_HEADER,
            GOLD
        )

        x_right = x_left

    # Table rows
    row_top = table_top + header_height

    if not events:
        draw_centered(
            draw,
            (IMAGE_WIDTH // 2, row_top + 70),
            "برای امروز رویداد اقتصادی ثبت نشده است",
            FONT_TEXT,
            WHITE
        )

    for index, event in enumerate(events):
        row_height = 112
        row_bottom = row_top + row_height

        row_color = (
            ROW_BG_1 if index % 2 == 0 else ROW_BG_2
        )

        draw.rectangle(
            (table_left, row_top, table_right, row_bottom),
            fill=row_color
        )

        # Time
        x1, x2 = column_positions["time"]

        draw_centered(
            draw,
            ((x1 + x2) // 2, row_top + 55),
            event.get("local_time", "--:--"),
            FONT_TEXT,
            WHITE
        )

        # Currency
        x1, x2 = column_positions["currency"]
        currency = event.get("currency", "")

        draw.rounded_rectangle(
            (
                x1 + 35,
                row_top + 32,
                x2 - 35,
                row_top + 78
            ),
            radius=10,
            fill="#34495B"
        )

        draw_centered(
            draw,
            ((x1 + x2) // 2, row_top + 55),
            currency,
            FONT_TEXT,
            WHITE
        )

        # Impact
        x1, x2 = column_positions["impact"]
        impact = str(event.get("impact", "low")).lower()

        impact_color = IMPACT_COLORS.get(
            impact,
            IMPACT_COLORS["low"]
        )

        draw.rounded_rectangle(
            (
                x1 + 18,
                row_top + 32,
                x2 - 18,
                row_top + 78
            ),
            radius=10,
            fill=impact_color
        )

        draw_centered(
            draw,
            ((x1 + x2) // 2, row_top + 55),
            IMPACT_FA.get(impact, "کم"),
            FONT_TEXT,
            "#FFFFFF"
        )

        # Event title
        x1, x2 = column_positions["title"]

        title = event.get(
            "title_fa",
            event.get("title", "")
        )

        lines = wrap_text(
            title,
            FONT_TEXT,
            x2 - x1 - 45
        )

        lines = lines[:2]

        if len(lines) == 1:
            draw_centered(
                draw,
                ((x1 + x2) // 2, row_top + 55),
                lines[0],
                FONT_TEXT,
                WHITE
            )

        elif len(lines) >= 2:
            draw_centered(
                draw,
                ((x1 + x2) // 2, row_top + 40),
                lines[0],
                FONT_TEXT,
                WHITE
            )

            draw_centered(
                draw,
                ((x1 + x2) // 2, row_top + 75),
                lines[1],
                FONT_TEXT,
                WHITE
            )

        # Actual, Forecast, Previous
        for key in ("actual", "forecast", "previous"):
            x1, x2 = column_positions[key]

            value = event.get(key) or "—"

            draw_centered(
                draw,
                ((x1 + x2) // 2, row_top + 55),
                value,
                FONT_TEXT,
                WHITE
            )

        draw.line(
            (table_left, row_bottom, table_right, row_bottom),
            fill=LINE,
            width=1
        )

        row_top = row_bottom

    # Footer
    footer_y = image_height - 45

    draw_centered(
        draw,
        (IMAGE_WIDTH // 2, footer_y),
        "Economic calendar by ShowMyTrades",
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


# --------------------------------------------------
# SEND TO TELEGRAM
# --------------------------------------------------

def send_to_telegram(image_file):
    logging.info("Sending calendar to Telegram...")

    url = (
        f"https://api.telegram.org/"
        f"bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
    )

    caption = (
        "تقویم اقتصادی روزانه Forex Factory_Fa\n"
        "منبع داده: ShowMyTrades"
    )

    response = requests.post(
        url,
        data={
            "chat_id": TELEGRAM_CHAT_ID,
            "caption": caption,
        },
        files={
            "photo": (
                "forex_factory_fa.png",
                image_file,
                "image/png"
            )
        },
        timeout=60,
    )

    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram error: {result}"
        )

    logging.info("Telegram message sent successfully.")


# --------------------------------------------------
# MAIN
# --------------------------------------------------

def main():
    logging.info("Forex Factory_Fa started.")

    events = get_today_events()

    if events:
        events = translate_events(events)

    image_file = create_calendar_image(events)

    send_to_telegram(image_file)

    logging.info("Forex Factory_Fa finished successfully.")


if __name__ == "__main__":
    main()
