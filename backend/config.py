
import os
from pathlib import Path

from dotenv import load_dotenv

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(ENV_FILE)

VERIFY_TOKEN = os.getenv("INSTAGRAM_WEBHOOK_VERIFY_TOKEN")
INSTAGRAM_ACCESS_TOKEN = os.getenv("INSTAGRAM_ACCESS_TOKEN")
INSTAGRAM_ACCOUNT_ID = os.getenv("INSTAGRAM_ACCOUNT_ID")

# Payment QR images: one per shop, saved as uploads/payment/shop_<shop_id>.png
# (.jpg / .jpeg / .webp also work). They are served from this public base URL.
# Instagram must be able to open the URL, so it has to be https.
PAYMENT_QR_BASE_URL = os.getenv(
    "PAYMENT_QR_BASE_URL", "https://api.bghs.in/uploads/payment/"
)

LLM_MODEL = "gemma3:12b"