import os
import re
import json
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
