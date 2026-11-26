"""Configuration loaded from environment; never store the Telegram token in source."""
import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
SUPER_ADMIN_ID_RAW = os.getenv("SUPER_ADMIN_ID", "6749949992").strip()
GROK_API_KEY = os.getenv("GROK_API_KEY", "").strip()
# Main group chat id for daily group leaderboard (optional)
try:
    MAIN_GROUP_ID = int(os.getenv("MAIN_GROUP_ID", "0") or 0)
except ValueError:
    MAIN_GROUP_ID = 0

# Mission channel/group IDs (used for auto-verifying reactions/comments)
try:
    DARKTOR_CHANNEL_ID = int(os.getenv("DARKTOR_CHANNEL_ID", "0") or 0)
except ValueError:
    DARKTOR_CHANNEL_ID = 0
try:
    MAFIOSO_CHANNEL_ID = int(os.getenv("MAFIOSO_CHANNEL_ID", "0") or 0)
except ValueError:
    MAFIOSO_CHANNEL_ID = 0
try:
    SPONSOR_GROUP_ID = int(os.getenv("SPONSOR_GROUP_ID", "0") or 0)
except ValueError:
    SPONSOR_GROUP_ID = 0

if not BOT_TOKEN or BOT_TOKEN == "PUT_YOUR_NEW_TOKEN_HERE":
    raise RuntimeError(
        "BOT_TOKEN تنظیم نشده است. فایل .env را بسازید و توکن جدید BotFather را در آن قرار دهید."
    )

try:
    SUPER_ADMIN_ID = int(SUPER_ADMIN_ID_RAW)
except (TypeError, ValueError) as exc:
    raise RuntimeError("SUPER_ADMIN_ID باید یک عدد صحیح باشد.") from exc

if SUPER_ADMIN_ID <= 0:
    raise RuntimeError("SUPER_ADMIN_ID باید عددی بزرگ‌تر از صفر باشد.")
