"""Find which size / colour a customer means, tolerating spelling variants."""

import json
import os
import re

from langchain_ollama import ChatOllama
from rapidfuzz import fuzz
from config import LLM_MODEL

SIZE_ALIASES = {
    "s": ["s", "small"],
    "small": ["s", "small"],
    "m": ["m", "medium", "med"],
    "medium": ["m", "medium", "med"],
    "l": ["l", "large"],
    "large": ["l", "large"],
    "xl": ["xl", "xlarge", "x-large", "extra large"],
    "xlarge": ["xl", "xlarge", "x-large", "extra large"],
    "extralarge": ["xl", "xlarge", "x-large", "extra large"],
    "xxl": ["xxl", "2xl", "2 xl", "double xl", "double extra large", "xx large", "xx-large"],
    "2xl": ["xxl", "2xl", "2 xl", "double xl", "double extra large", "xx large", "xx-large"],
    "xxxl": ["xxxl", "3xl", "3 xl", "triple xl", "triple extra large", "xxx large"],
    "3xl": ["xxxl", "3xl", "3 xl", "triple xl", "triple extra large", "xxx large"],
}

# Colours that people spell / say differently. Each set = the same colour.
# Add new names here; any member of a set matches any other member
# (customer writes "mahndi", shop has "Mehndi" -> match).
COLOR_GROUPS = [
    {"red", "lal", "laal", "lall", "laall", "lal rang", "crimson", "scarlet", "लाल"},
    {"maroon", "marun", "maron", "marune", "burgundy", "wine", "wine red", "मरून"},
    {"pink", "gulabi", "gulaabi", "gulabee", "gulaabee", "baby pink", "light pink",
     "hot pink", "rose pink", "rose", "गुलाबी"},
    {"rani", "rani pink", "rani color", "rani colour", "magenta", "fuchsia", "fuschia",
     "रानी"},
    {"onion pink", "onion", "pyaji", "pyazi"},
    {"peach", "peech", "aadu", "adu"},
    {"coral", "salmon"},
    {"orange", "narangi", "naarangi", "narangee", "नारंगी"},
    {"kesari", "kesariya", "saffron", "bhagwa", "केसरी"},
    {"yellow", "pila", "peela", "pela", "pilla", "peeli", "pili", "peli", "haldi",
     "haldi yellow", "lemon yellow", "lemon", "पीला", "पीली"},
    {"mustard", "mustard yellow", "sarson", "sarso"},
    {"green", "hara", "haara", "harra", "hari", "sabz", "dark green", "light green",
     "bottle green", "parrot green", "tota", "हरा", "हरी"},
    {"mehndi", "mehandi", "mahndi", "mahandi", "mehendi", "mahendi", "mehdi", "mendi",
     "mehndi green", "mehandi green", "henna", "मेहंदी", "मेहन्दी"},
    {"pista", "pista green", "pistachio", "pishta", "पिस्ता"},
    {"olive", "olive green", "army green", "military green"},
    {"mint", "mint green", "pudina", "sea green", "seagreen"},
    {"rama", "rama green", "ramagreen"},
    {"blue", "neela", "nila", "neeli", "nili", "royal blue", "नीला", "नीली"},
    {"sky blue", "skyblue", "asmani", "aasmani", "asmaani", "baby blue", "light blue",
     "आसमानी"},
    {"navy", "navy blue", "dark blue", "midnight blue", "nevy"},
    {"firozi", "ferozi", "feroza", "firoza", "turquoise", "teal", "फिरोजी"},
    {"morpankhi", "mor pankhi", "morpankh", "peacock", "peacock blue",
     "peacock green", "मोरपंखी"},
    {"purple", "jamuni", "jamni", "jamunee", "baingani", "baigani", "baigni",
     "bengani", "violet", "बैंगनी", "जामुनी"},
    {"lavender", "lilac", "lilak", "lavendar", "levender"},
    {"white", "safed", "safaid", "safeid", "सफेद", "सफ़ेद"},
    {"off white", "offwhite", "off-white", "ivory", "ivary"},
    {"cream", "creamy", "malai", "kareem"},
    {"beige", "biege", "skin", "skin color", "skin colour", "nude", "biscuit"},
    {"black", "kala", "kaala", "kali", "kaali", "blk", "काला", "काली"},
    {"grey", "gray", "gry", "slate", "charcoal", "ash", "grye", "ग्रे", "स्लेटी"},
    {"silver", "chandi", "silvar", "chaandi"},
    {"gold", "golden", "sona", "sunehri", "sunahri", "sunheri", "goldan", "सुनहरा"},
    {"brown", "bhura", "bhoora", "bhoori", "bhuri", "coffee", "chocolate", "choco",
     "भूरा"},
    {"khaki", "kaki", "khakhi"},
    {"rust", "rusty", "kattha", "brick", "brick red"},
    {"copper", "tamba", "taamba"},
    {"multi", "multicolor", "multicolour", "multi color", "multi colour", "rangeen",
     "rangin", "rang birangi"},
]


def _has_word(message: str, option: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(option.lower())}(?!\w)", message.lower()))


def find_size(message: str, sizes: list[str]) -> str | None:
    # Longest matching alias wins: "extra large" is XL, not L.
    best, best_len = None, 0
    for size in sizes:
        key = size.lower().replace(" ", "")
        aliases = SIZE_ALIASES.get(key, [size.lower()])
        for alias in aliases:
            if _has_word(message, alias) and len(alias) > best_len:
                best, best_len = size, len(alias)
    return best


def _color_aliases(color: str) -> set[str]:
    key = color.lower().strip()
    for group in COLOR_GROUPS:
        if key in group:
            return group | {key}
    return {key}


FUZZY_MIN_SCORE = 82   # "mahndi"->"mehndi", "pela"->"peela"; not "beach"->"peach"


def find_color(message: str, colors: list[str]) -> str | None:
    """Customer text -> one of the product's colours (as stored in the DB).

    1. the exact stored name (longest wins: "Rani Pink" before "Pink")
    2. any known spelling / Hindi name of that colour
    3. typos, by similarity
    """
    message = message.lower()

    # 1) literal
    literal = [c for c in colors if _has_word(message, c.lower().strip())]
    if literal:
        return max(literal, key=len)

    # 2) known variants (longest variant wins)
    best, best_len = None, 0
    for color in colors:
        for alias in _color_aliases(color):
            if _has_word(message, alias) and len(alias) > best_len:
                best, best_len = color, len(alias)
    if best:
        return best

    # 3) typos
    words = [w for w in re.findall(r"[a-z]+", message) if len(w) >= 4]
    best, best_score = None, 0
    for color in colors:
        for alias in _color_aliases(color):
            if " " in alias or len(alias) < 4 or not alias.isascii():
                continue
            for word in words:
                score = fuzz.ratio(word, alias)
                if score >= FUZZY_MIN_SCORE and score > best_score:
                    best, best_score = color, score
    return best


# ---------------------------------------------------------------------------
# LLM fallback: any colour / size wording the rules above do not know.
# The LLM only PICKS one of the product's real options (validated below),
# so it can never invent a colour or size.
# ---------------------------------------------------------------------------

_llm = None
_cache: dict = {}

FILLER_WORDS = {
    "size", "sizes", "number", "no", "wala", "wali", "wale", "chahiye", "chaiye",
    "please", "pls", "plz", "ka", "ki", "ke", "hai", "h", "hu", "ho", "do", "de",
    "dijiye", "dedo", "le", "lena", "lunga", "lungi", "kar", "karo", "ok", "okay",
    "haan", "yes", "colour", "color", "rang", "the", "a", "i", "want", "need",
    "and", "aur", "with", "in", "for", "me", "mujhe", "mereko", "bhi", "to", "ko",
    "se", "iska", "iski", "isme", "mera", "meri",
}

PROMPT = """You help an Instagram shop bot. The customer must choose one {kind} for a product.
Available {kind}s: {options}
Customer message: "{message}"

Decide which available {kind} the customer means.
Customers write Hindi, Hinglish or English, often with spelling mistakes and local names
(for example gray = grey, laal = red, peela = yellow, mehndi = henna green,
gulabi = pink, neela = blue, kala = black, safed = white, medium = M, double XL = XXL).

Rules:
- "match" must be exactly one of the available {kind}s, or null.
- Use null if the message does not choose a {kind}, or if the closest available one is a different {kind}.
- If the customer asks for a {kind} that is NOT available, put the word they used (copied from the message) in "unavailable", otherwise null.

Reply with JSON only: {{"match": <string or null>, "unavailable": <string or null>}}"""


def _get_llm():
    global _llm
    if _llm is None:
        _llm = ChatOllama(
            model=os.getenv("OLLAMA_MODEL", LLM_MODEL),
            temperature=0,
            format="json",
        )
    return _llm


def known_color_word(message: str) -> str | None:
    """A colour the customer named that we recognise, whatever the product has."""
    aliases = sorted({a for g in COLOR_GROUPS for a in g if a.isascii()}, key=len, reverse=True)
    for alias in aliases:
        if _has_word(message, alias):
            return alias
    return None


def resolve_option(message, kind, options, ignore_words=()):
    """Customer text -> (matching option | None, unavailable word | None).

    kind: "size" or "colour".  Rules first (find_size / find_color), LLM after.
    """
    rule = find_size if kind == "size" else find_color
    found = rule(message, options)
    if found:
        return found, None

    message = (message or "").strip()

    # A normal colour name that this product simply does not come in:
    # answer directly, no LLM needed.
    if kind == "colour":
        named = known_color_word(message)
        if named:
            return None, named

    words = [w for w in re.findall(r"[a-z\u0900-\u097f0-9]+", message.lower())]
    leftover = [w for w in words if w not in FILLER_WORDS and w not in set(ignore_words)]

    # Nothing left to interpret ("size M"), or not a short answer: skip the LLM.
    if not options or not leftover or len(message) > 160:
        return None, None

    key = (message.lower(), kind, tuple(options))
    if key in _cache:
        return _cache[key]

    result = (None, None)
    try:
        raw = _get_llm().invoke(
            PROMPT.format(kind=kind, options=", ".join(options), message=message.replace('"', "'"))
        ).content
        data = json.loads(raw)

        match = data.get("match")
        by_lower = {o.lower().strip(): o for o in options}
        match = by_lower.get(str(match).lower().strip()) if match else None

        wanted = data.get("unavailable")
        wanted = str(wanted).strip() if wanted else None
        # Only accept words the customer really wrote.
        if wanted and (len(wanted) > 30 or wanted.lower() not in message.lower()):
            wanted = None

        result = (match, None if match else wanted)
    except Exception as exc:
        print("Option LLM failed:", exc)

    print(f"Option LLM {kind}: {message!r} -> {result}")
    _cache[key] = result
    return result
