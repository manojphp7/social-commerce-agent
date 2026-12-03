"""Payment screenshot checks (pure functions, no DB, no network).

Input is the list of text lines EasyOCR returned for the screenshot.

EasyOCR's English model has no "₹" glyph, so it often reads "₹1,299" as
"21,299", "71,299", "T1,299" or just "1,299". Because of that, a number that
starts with 2 or 7 and has no explicit currency marker is read BOTH ways
(with and without the first digit) and we only auto-accept when every reading
agrees. Anything doubtful becomes "unclear" (customer is asked to resend)
instead of a wrong "paid".
"""

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

FAILED_WORDS = re.compile(
    r"\b(fail(?:ed|ure)?|declined|rejected|cancell?ed|unsuccessful|"
    r"pending|processing|expired)\b",
    re.I,
)

PAYMENT_HINTS = re.compile(
    r"(upi|g\s?pay|google\s*pay|phone\s*pe|phonepe|paytm|bhim|amazon\s*pay|"
    r"payment|\bpaid\b|transaction|\btxn\b|\butr\b|debited|bank|transfer|₹)",
    re.I,
)

_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)

# Lines that carry numbers which are NOT the amount (dates, ids, phone, account).
SKIP_LINE = re.compile(
    r"(@|\butr\b|\bref\b|reference|transaction\s*id|\btxn\b|order\s*id|upi\s*id|"
    r"\bx{2,}\s*\d+|\*{2,}|a/c|account|mobile|phone|\+91|%|"
    r"\b\d{1,2}\s*:\s*\d{2}\b|\b\d{1,4}\s*[/-]\s*\d{1,2}\s*[/-]\s*\d{2,4}\b|"
    r"\b" + _MONTH + r"\b|\b(?:am|pm)\b)",
    re.I,
)

NUM = r"\d[\d,]*(?:\.\d{1,2})?"
EXPLICIT = re.compile(rf"(?:₹|\brs\.?|\binr\b)\s*({NUM})", re.I)
KEYWORD = re.compile(
    rf"\b(?:paid|amount|sent|pay|total|payable|debited)\b\s*:?\s*\D{{0,2}}?({NUM})",
    re.I,
)
STANDALONE = re.compile(rf"^\D{{0,3}}({NUM})\s*\D{{0,2}}$")

UTR = re.compile(r"(?<!\d)(\d{12})(?!\d)")
PHONEPE_TXN = re.compile(r"\bT\d{15,}\b")


@dataclass
class PaymentCheck:
    # ok | short | unclear | failed | not_payment
    status: str
    amount: float | None = None
    ref: str | None = None
    notes: list[str] = field(default_factory=list)


def looks_like_payment(ocr_lines: list[str]) -> bool:
    text = " ".join(str(x) for x in ocr_lines or [] if x)
    return bool(text) and bool(PAYMENT_HINTS.search(text))


def image_fingerprint(image_path: str | None) -> str | None:
    if not image_path:
        return None
    try:
        return "img:" + hashlib.sha256(Path(image_path).read_bytes()).hexdigest()
    except OSError:
        return None


def extract_ref(ocr_lines: list[str]) -> str | None:
    """UPI UTR (12 digits) or PhonePe style transaction id."""
    text = " ".join(str(x) for x in ocr_lines or [] if x)
    match = UTR.search(text) or PHONEPE_TXN.search(text)
    if not match:
        return None
    return match.group(1) if match.re is UTR else match.group(0)


def _to_value(token: str) -> tuple[float, str] | None:
    """'1,299.00' -> (1299.0, '1299.00') with sanity limits on length."""
    clean = token.replace(",", "")
    whole = clean.split(".")[0]
    if not whole or len(whole) > 7:
        return None
    try:
        value = float(clean)
    except ValueError:
        return None
    return (value, clean) if value > 0 else None


def _readings(token: str, explicit: bool) -> list[float]:
    """All plausible amounts for a token (see module docstring for why)."""
    parsed = _to_value(token)
    if not parsed:
        return []
    value, clean = parsed
    readings = [value]

    whole = clean.split(".")[0]
    if not explicit and len(whole) >= 2 and whole[0] in "27":
        rest = clean[1:]
        if rest and rest[0] != "0":
            alt = _to_value(rest)
            if alt:
                readings.append(alt[0])
    return readings


def extract_amount_candidates(ocr_lines: list[str]) -> list[dict]:
    """Candidates in reading order: {'readings': [..], 'tier': 1|2|3}."""
    lines = [
        " ".join(str(x).split())
        for x in (ocr_lines or [])
        if x and not SKIP_LINE.search(str(x))
    ]

    out: list[dict] = []

    # tier 1: explicit currency marker. "₹" may sit on its own line.
    for match in EXPLICIT.finditer("\n".join(lines)):
        readings = _readings(match.group(1), explicit=True)
        if readings:
            out.append({"readings": readings, "tier": 1})

    # tier 2: "Paid 1299", "Amount: 1,299"
    for line in lines:
        for match in KEYWORD.finditer(line):
            readings = _readings(match.group(1), explicit=False)
            if readings:
                out.append({"readings": readings, "tier": 2})

    # tier 3: a line that is only a number. Tiny bare numbers (battery,
    # page counters) are not trusted: need a comma, decimals or 3+ digits.
    for line in lines:
        match = STANDALONE.match(line)
        if not match:
            continue
        token = match.group(1)
        whole = token.replace(",", "").split(".")[0]
        if "," in token or "." in token or len(whole) >= 3:
            readings = _readings(token, explicit=False)
            if readings:
                out.append({"readings": readings, "tier": 3})

    return out


def verify_payment(ocr_lines: list[str], expected: float) -> PaymentCheck:
    """Compare the screenshot with the amount still due.

    ok      -> paid amount >= expected
    short   -> a clear amount, but smaller than expected
    unclear -> amount unreadable/ambiguous (never auto-accepted)
    failed  -> screenshot says failed / pending
    not_payment -> does not look like a payment screenshot at all
    """
    text = " ".join(str(x) for x in ocr_lines or [] if x)
    ref = extract_ref(ocr_lines)

    if not looks_like_payment(ocr_lines):
        return PaymentCheck("not_payment", ref=ref)

    if FAILED_WORDS.search(text):
        return PaymentCheck("failed", ref=ref)

    candidates = extract_amount_candidates(ocr_lines)
    if not candidates:
        return PaymentCheck("unclear", ref=ref)

    eps = 0.009

    # Exact hit on the amount due, under any reading (handles "₹" read as "2").
    for cand in candidates:
        if any(abs(r - expected) < eps for r in cand["readings"]):
            return PaymentCheck("ok", amount=expected, ref=ref)

    # Otherwise judge the first (top-most, best tier) candidate.
    best = sorted(
        enumerate(candidates), key=lambda ic: (ic[1]["tier"], ic[0])
    )[0][1]
    readings = best["readings"]

    if all(r > expected for r in readings):
        return PaymentCheck("ok", amount=min(readings), ref=ref)
    if all(r < expected for r in readings):
        return PaymentCheck("short", amount=max(readings), ref=ref)

    return PaymentCheck("unclear", ref=ref, notes=["ambiguous amount"])
