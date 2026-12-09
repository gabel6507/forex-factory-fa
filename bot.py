
import os
import io
import json
import requests
import jdatetime
import arabic_reshaper

from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont
from datetime import datetime
from zoneinfo import ZoneInfo
from functools import lru_cache


# ==================================================
# 1. PROJECT CONFIGURATION
# ==================================================

PROJECT_NAME = "Forex Factory_Fa"

IRAN_TZ = ZoneInfo("Asia/Tehran")

CALENDAR_API = (
    "https://showmytrades.com/api/public/calendar/v1"
)

GROQ_API = (
    "https://api.groq.com/openai/v1/chat/completions"
)

GROQ_MODEL = "openai/gpt-oss-20b"

# Image design
IMAGE_WIDTH = 2400
PADDING = 35

TITLE_HEIGHT = 210
HEADER_HEIGHT = 105
ROW_HEIGHT = 105
FOOTER_HEIGHT = 105

# Columns are defined in RIGHT-TO-LEFT order.
# Their widths add up to IMAGE_WIDTH minus padding.
COLUMN_WIDTHS = [
    250,  # Date
    150,  # Time
    150,  # Currency
    145,  # Impact
    850,  # Event
    250,  # Actual
    270,  # Forecast
    265   # Previous
]

HEADERS = [
    "تاریخ",
    "ساعت",
    "ارز",
    "اهمیت",
    "رویداد اقتصادی",
    "واقعی",
    "پیش‌بینی",
    "قبلی"
]

BACKGROUND = "#edf2f8"
NAVY = "#09264d"
HEADER_BLUE = "#164477"
GRID = "#c8d5e5"
WHITE = "#ffffff"
DARK = "#17263c"

IMPACTS = {
    "high": ("زیاد", "#e5242a"),
    "medium": ("متوسط", "#f39818"),
    "low": ("کم", "#f2cd28"),
    "holiday": ("تعطیلی", "#3987c8")
}

CURRENCY_NAMES = {
    "USD": "دلار آمریکا",
    "EUR": "یورو",
    "GBP": "پوند بریتانیا",
    "JPY": "ین ژاپن",
    "AUD": "دلار استرالیا",
    "NZD": "دلار نیوزیلند",
    "CAD": "دلار کانادا",
    "CHF": "فرانک سوئیس",
    "CNY": "یوان چین"
}

FA_MONTHS = [
    "فروردین", "اردیبهشت", "خرداد",
    "تیر", "مرداد", "شهریور",
    "مهر", "آبان", "آذر",
    "دی", "بهمن", "اسفند"
]


# ==================================================
# 2. ENVIRONMENT AND FONT
# ==================================================

def required_env(name):

    value = os.getenv(name)

    if not value:
        raise RuntimeError(
            f"Missing GitHub Secret: {name}"
        )

    return value


def find_font(bold=False):

    candidates = []

    if bold:
        candidates.extend([
            "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        ])
    else:
        candidates.extend([
            "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
            "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
        ])

    for path in candidates:
        if os.path.exists(path):
            return path

    raise FileNotFoundError(
        "Persian font not found. Install Noto Arabic fonts."
    )


FONT_REGULAR_PATH = find_font(False)
FONT_BOLD_PATH = find_font(True)


@lru_cache(maxsize=32)
def load_font(size, bold=False):

    path = (
        FONT_BOLD_PATH
        if bold
        else FONT_REGULAR_PATH
    )

    return ImageFont.truetype(path, size)


# ==================================================
# 3. PERSIAN TEXT UTILITIES
# ==================================================

def rtl(text):

    text = str(text)

    reshaped = arabic_reshaper.reshape(text)

    return get_display(reshaped)


def fa_digits(value):

    digits = "۰۱۲۳۴۵۶۷۸۹"

    return str(value).translate(
        str.maketrans("0123456789", digits)
    )


def jalali_date(date_value):

    converted = jdatetime.date.fromgregorian(
        date=date_value
    )

    month = FA_MONTHS[converted.month - 1]

    return (
        f"{fa_digits(converted.day)} "
        f"{month} "
        f"{fa_digits(converted.year)}"
    )


def gregorian_date(date_value):

    return date_value.strftime("%d %b %Y")


def fit_text(draw, text, font, max_width):

    text = str(text)

    if draw.textbbox((0, 0), text, font=font)[2] <= max_width:
        return text

    while text:
        text = text[:-1]

        candidate = text + "..."

        if draw.textbbox(
            (0, 0),
            candidate,
            font=font
        )[2] <= max_width:
            return candidate

    return "..."


def draw_centered(draw, box, text, font, fill):

    x1, y1, x2, y2 = box

    draw.text(
        (
            (x1 + x2) // 2,
            (y1 + y2) // 2
        ),
        text,
        font=font,
        fill=fill,
        anchor="mm"
    )


# ==================================================
# 4. ECONOMIC CALENDAR DATA
# ==================================================

def get_today_events():

    today = datetime.now(IRAN_TZ).date()

    response = requests.get(
        CALENDAR_API,
        params={
            "days": 1,
            "impact": "all",
            "format": "json"
        },
        timeout=45
    )

    response.raise_for_status()

    data = response.json()

    if not isinstance(data.get("events"), list):
        raise ValueError(
            "Calendar API returned an invalid response."
        )

    events = []

    for event in data["events"]:

        if not event.get("ts"):
            continue

        event_time = datetime.fromtimestamp(
            int(event["ts"]),
            tz=ZoneInfo("UTC")
        ).astimezone(IRAN_TZ)

        # Only the current Iranian calendar day.
        if event_time.date() != today:
            continue

        event["_iran_time"] = event_time

        events.append(event)

    return sorted(
        events,
        key=lambda item: int(item["ts"])
    )


# ==================================================
# 5. TRANSLATION - TITLES ONLY
# ==================================================

def translate_events(events):

    if not events:
        return []

    api_key = required_env("GROQ_API_KEY")

    titles = [
        event.get("title", "")
        for event in events
    ]

    all_translations = []

    for start in range(0, len(titles), 15):

        batch = titles[start:start + 15]

        prompt = """
Translate these economic event titles into
professional Persian.

Rules:
1. Translation only.
2. Never analyze or explain.
3. Do not summarize.
4. Do not remove any title.
5. Keep the original order.
6. Keep financial abbreviations when useful.
7. Return exactly the same number of titles.

Return valid JSON:
{"translations": ["...", "..."]}

Titles:
""" + json.dumps(
            batch,
            ensure_ascii=False
        )

        payload = {
            "model": GROQ_MODEL,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a professional financial translator. "
                        "Translate English financial event names into "
                        "Persian. Translation only, no analysis."
                    )
                },
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            "temperature": 0.1,
            "max_completion_tokens": 3000,
            "response_format": {
                "type": "json_object"
            }
        }

        response = requests.post(
            GROQ_API,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json"
            },
            json=payload,
            timeout=90
        )

        response.raise_for_status()

        result = response.json()

        content = result["choices"][0]["message"]["content"]

        parsed = json.loads(content)

        translations = parsed.get("translations")

        if (
            not isinstance(translations, list)
            or len(translations) != len(batch)
            or not all(
                isinstance(item, str) and item.strip()
                for item in translations
            )
        ):
            raise ValueError(
                "Translation response is incomplete or invalid."
            )

        all_translations.extend(translations)

    if len(all_translations) != len(events):
        raise ValueError("Final translation count mismatch.")

    return all_translations


# ==================================================
# 6. COUNTRY FLAGS
# ==================================================

def draw_flag(draw, currency, x, y, width=65, height=42):

    # Simple flag illustrations.
    # These are visual approximations for the table.

    draw.rectangle(
        (x, y, x + width, y + height),
        fill="white",
        outline="#aab7c8",
        width=2
    )

    def rect(color, box):
        draw.rectangle(box, fill=color)

    if currency == "USD":

        stripe_h = height // 7

        for i in range(7):
            if i % 2 == 0:
                rect(
                    "#c93643",
                    (
                        x, y + i * stripe_h,
                        x + width, y + (i + 1) * stripe_h
                    )
                )

        rect(
            "#214478",
            (x, y, x + width // 2, y + height // 2)
        )

    elif currency in ("EUR",):

        rect("#17479b", (x, y, x + width, y + height))

        for i in range(12):
            import math
            angle = i * 2 * math.pi / 12

            cx = x + width // 2 + int(12 * math.cos(angle))
            cy = y + height // 2 + int(12 * math.sin(angle))

            draw.ellipse(
                (cx - 2, cy - 2, cx + 2, cy + 2),
                fill="#ffda38"
            )

    elif currency == "JPY":

        rect("#ffffff", (x, y, x + width, y + height))

        draw.ellipse(
            (
                x + width // 2 - 11,
                y + height // 2 - 11,
                x + width // 2 + 11,
                y + height // 2 + 11
            ),
            fill="#c92737"
        )

    elif currency == "CHF":

        rect("#d52b35", (x, y, x + width, y + height))

        draw.rectangle(
            (
                x + 26, y + 9,
                x + 39, y + 33
            ),
            fill="white"
        )

        draw.rectangle(
            (
                x + 19, y + 16,
                x + 46, y + 26
            ),
            fill="white"
        )

    elif currency in ("GBP",):

        rect("#234578", (x, y, x + width, y + height))

        draw.line(
            (x, y, x + width, y + height),
            fill="white",
            width=9
        )

        draw.line(
            (x + width, y, x, y + height),
            fill="white",
            width=9
        )

        draw.line(
            (x, y + height // 2, x + width, y + height // 2),
            fill="#c92c3c",
            width=7
        )

        draw.line(
            (x + width // 2, y, x + width // 2, y + height),
            fill="#c92c3c",
            width=7
        )

    elif currency == "AUD" or currency == "NZD":

        rect("#183c78", (x, y, x + width, y + height))

        draw.ellipse(
            (
                x + width // 2 - 5,
                y + height // 2 - 5,
                x + width // 2 + 5,
                y + height // 2 + 5
            ),
            fill="white"
        )

    elif currency == "CAD":

        rect("#ffffff", (x, y, x + width, y + height))

        rect("#d52d3a", (x, y, x + 15, y + height))
        rect("#d52d3a", (x + width - 15, y, x + width, y + height))

        draw.polygon(
            [
                (x + 32, y + 8),
                (x + 38, y + 19),
                (x + 45, y + 17),
                (x + 40, y + 26),
                (x + 42, y + 32),
                (x + 32, y + 29),
                (x + 22, y + 32),
                (x + 24, y + 26),
                (x + 19, y + 17),
                (x + 26, y + 19)
            ],
            fill="#d52d3a"
        )

    elif currency == "CNY":

        rect("#d52d3a", (x, y, x + width, y + height))

        draw.ellipse(
            (x + 9, y + 8, x + 18, y + 17),
            fill="#ffdf4a"
        )

    else:

        draw.text(
            (x + width // 2, y + height // 2),
            currency,
            fill=NAVY,
            font=load_font(15, True),
            anchor="mm"
        )


# ==================================================
# 7. TABLE IMAGE GENERATOR
# ==================================================

def create_calendar_image(events, translations):

    today = datetime.now(IRAN_TZ).date()

    width = sum(COLUMN_WIDTHS)

    if width > IMAGE_WIDTH:
        raise ValueError(
            "Column widths exceed image width."
        )

    row_count = max(1, len(events))

    height = (
        TITLE_HEIGHT
        + HEADER_HEIGHT
        + row_count * ROW_HEIGHT
        + FOOTER_HEIGHT
    )

    image = Image.new(
        "RGB",
        (width, height),
        BACKGROUND
    )

    draw = ImageDraw.Draw(image)

    # Fonts
    font_small = load_font(23)
    font_regular = load_font(27)
    font_bold = load_font(29, True)
    font_header = load_font(31, True)
    font_title = load_font(55, True)
    font_subtitle = load_font(31, True)

    # RTL column boundaries
    # First column starts at the right edge.
    boundaries = [width]

    for column_width in COLUMN_WIDTHS:
        boundaries.append(
            boundaries[-1] - column_width
        )

    # ---------------- HEADER ----------------

    draw.rectangle(
        (0, 0, width, TITLE_HEIGHT),
        fill=NAVY
    )

    draw.text(
        (width // 2, 67),
        "Forex Factory_Fa",
        font=font_title,
        fill=WHITE,
        anchor="mm"
    )

    draw.text(
        (width // 2, 133),
        rtl("تقویم اقتصادی روزانه"),
        font=font_subtitle,
        fill="#dbe8f8",
        anchor="mm"
    )

    # Date panel
    date_x = width - 600

    draw.rounded_rectangle(
        (
            date_x,
            20,
            width - 25,
            TITLE_HEIGHT - 20
        ),
        radius=22,
        fill="#103766",
        outline="#4387c7",
        width=3
    )

    draw.text(
        (
            width - 310,
            67
        ),
        rtl(jalali_date(today)),
        font=font_header,
        fill="#ffce47",
        anchor="mm"
    )

    draw.text(
        (
            width - 310,
            127
        ),
        gregorian_date(today),
        font=font_small,
        fill=WHITE,
        anchor="mm"
    )

    # Tehran time
    draw.text(
        (
            date_x + 45,
            127
        ),
        rtl("زمان رسمی: تهران"),
        font=font_small,
        fill=WHITE,
        anchor="lm"
    )

    # ---------------- TABLE HEADER ----------------

    header_top = TITLE_HEIGHT

    draw.rectangle(
        (
            0,
            header_top,
            width,
            header_top + HEADER_HEIGHT
        ),
        fill=HEADER_BLUE
    )

    for index, title in enumerate(HEADERS):

        x_right = boundaries[index]
        x_left = boundaries[index + 1]

        draw_centered(
            draw,
            (
                x_left,
                header_top,
                x_right,
                header_top + HEADER_HEIGHT
            ),
            rtl(title),
            font_header,
            WHITE
        )

    # ---------------- TABLE ROWS ----------------

    if not events:

        y1 = TITLE_HEIGHT + HEADER_HEIGHT
        y2 = y1 + ROW_HEIGHT

        draw_centered(
            draw,
            (0, y1, width, y2),
            rtl("امروز رویداد اقتصادی ثبت‌شده‌ای وجود ندارد"),
            font_bold,
            DARK
        )

    for row_index, (event, translation) in enumerate(
        zip(events, translations)
    ):

        y1 = (
            TITLE_HEIGHT
            + HEADER_HEIGHT
            + row_index * ROW_HEIGHT
        )

        y2 = y1 + ROW_HEIGHT

        row_color = (
            WHITE
            if row_index % 2 == 0
            else "#e8eff8"
        )

        draw.rectangle(
            (0, y1, width, y2),
            fill=row_color
        )

        # Date column
        x_right = boundaries[0]
        x_left = boundaries[1]

        event_date = event["_iran_time"].date()

        draw.text(
            (
                (x_left + x_right) // 2,
                y1 + 37
            ),
            rtl(jalali_date(event_date)),
            font=font_bold,
            fill=DARK,
            anchor="mm"
        )

        draw.text(
            (
                (x_left + x_right) // 2,
                y1 + 73
            ),
            gregorian_date(event_date),
            font=font_small,
            fill="#53677f",
            anchor="mm"
        )

        # Time
        x_right = boundaries[1]
        x_left = boundaries[2]

        draw_centered(
            draw,
            (x_left, y1, x_right, y2),
            event["_iran_time"].strftime("%H:%M"),
            font_bold,
            DARK
        )

        # Currency and flag
        x_right = boundaries[2]
        x_left = boundaries[3]

        currency = event.get("currency", "")

        center_x = (x_left + x_right) // 2
        center_y = (y1 + y2) // 2

        draw.text(
            (center_x + 20, center_y),
            currency,
            font=font_bold,
            fill=DARK,
            anchor="mm"
        )

        draw_flag(
            draw,
            currency,
            center_x - 55,
            center_y - 21
        )

        # Impact
        x_right = boundaries[3]
        x_left = boundaries[4]

        impact_name, impact_color = IMPACTS.get(
            event.get("impact", ""),
            ("نامشخص", "#888888")
        )

        center_x = (x_left + x_right) // 2
        center_y = (y1 + y2) // 2

        draw.rounded_rectangle(
            (
                center_x - 19,
                center_y - 19,
                center_x + 19,
                center_y + 19
            ),
            radius=7,
            fill=impact_color
        )

        # Event title
        x_right = boundaries[4]
        x_left = boundaries[5]

        event_text = rtl(translation)

        event_text = fit_text(
            draw,
            event_text,
            font_regular,
            x_right - x_left - 45
        )

        draw.text(
            (
                x_right - 22,
                center_y
            ),
            event_text,
            font=font_regular,
            fill=DARK,
            anchor="rm"
        )

        # Actual, Forecast, Previous
        values = [
            event.get("actual") or "—",
            event.get("forecast") or "—",
            event.get("previous") or "—"
        ]

        for value_index, value in enumerate(values):

            column_index = 5 + value_index

            x_right = boundaries[column_index]
            x_left = boundaries[column_index + 1]

            draw_centered(
                draw,
                (x_left, y1, x_right, y2),
                str(value),
                font_bold,
                DARK
            )

        # Horizontal row border
        draw.line(
            (0, y2, width, y2),
            fill=GRID,
            width=2
        )

    # Vertical column borders
    table_bottom = (
        TITLE_HEIGHT
        + HEADER_HEIGHT
        + row_count * ROW_HEIGHT
    )

    for x in boundaries:
        draw.line(
            (
                x,
                TITLE_HEIGHT,
                x,
                table_bottom
            ),
            fill=GRID,
            width=2
        )

    # ---------------- FOOTER ----------------

    footer_y = height - FOOTER_HEIGHT

    draw.rectangle(
        (
            0,
            footer_y,
            width,
            height
        ),
        fill=NAVY
    )

    footer_text = (
        f"Forex Factory_Fa"
        f"   |   منبع داده: ShowMyTrades"
        f"   |   تعداد رویدادها: {len(events)}"
    )

    draw.text(
        (
            width // 2,
            footer_y + FOOTER_HEIGHT // 2
        ),
        rtl(footer_text),
        font=font_bold,
        fill=WHITE,
        anchor="mm"
    )

    output = io.BytesIO()

    image.save(
        output,
        format="JPEG",
        quality=94,
        optimize=True
    )

    output.seek(0)

    return output


# ==================================================
# 8. TELEGRAM PUBLISHER
# ==================================================

def publish_to_telegram(image_data, event_count):

    token = required_env("TELEGRAM_BOT_TOKEN")
    chat_id = required_env("TELEGRAM_CHAT_ID")

    today = datetime.now(IRAN_TZ).date()

    caption = (
        f"📅 تقویم اقتصادی روزانه\n"
        f"🗓 {jalali_date(today)}\n"
        f"🌐 {gregorian_date(today)}\n"
        f"📊 تعداد رویدادها: {event_count}\n"
        f"🕔 زمان انتشار: 05:00 تهران"
    )

    url = (
        f"https://api.telegram.org/"
        f"bot{token}/sendPhoto"
    )

    response = requests.post(
        url,
        data={
            "chat_id": chat_id,
            "caption": caption
        },
        files={
            "photo": (
                "forex_factory_fa.jpg",
                image_data,
                "image/jpeg"
            )
        },
        timeout=90
    )

    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(
            "Telegram returned an unsuccessful response."
        )

    print("Telegram publication successful.")


# ==================================================
# 9. MAIN
# ==================================================

def main():

    print("Forex Factory_Fa started.")

    now = datetime.now(IRAN_TZ)

    print(
        "Iran date:",
        jalali_date(now.date())
    )

    # 1. Download today's calendar
    events = get_today_events()

    print(
        "Events found:",
        len(events)
    )

    # 2. Translate event titles only
    translations = translate_events(events)

    # 3. Generate RTL image
    image_data = create_calendar_image(
        events,
        translations
    )

    # 4. Manual GitHub test does not publish by default.
    # Set PUBLISH_MANUAL=true to allow a manual post.
    is_manual = (
        os.getenv("GITHUB_EVENT_NAME")
        == "workflow_dispatch"
    )

    manual_publish = (
        os.getenv("PUBLISH_MANUAL", "false").lower()
        == "true"
    )

    if is_manual and not manual_publish:

        with open(
            "calendar_preview.jpg",
            "wb"
        ) as file:
            file.write(image_data.getvalue())

        print(
            "Preview generated. Telegram publication skipped."
        )

        return

    # 5. Publish daily calendar
    publish_to_telegram(
        image_data,
        len(events)
    )

    print("Forex Factory_Fa completed successfully.")


if __name__ == "__main__":
    main()

