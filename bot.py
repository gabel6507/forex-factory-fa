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

# From right to left: time, currency, impact, event, actual, forecast, previous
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
        ) if not value
    ]
    if missing:
        raise RuntimeError("Missing GitHub secret(s): " + ", ".join(missing))


# ------------------------------ Fonts and RTL ------------------------------

def find_font_path(bold=False):
