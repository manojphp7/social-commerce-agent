"""Hinglish "sounds like" matching: the single place for all of it.

Hinglish has no fixed spelling: soot / sut / suit, blejar / blazer, peela /
peyla, jeens / jeans are the same word to the ear. Every word is reduced to a
rough pronunciation key and the keys are compared, so no list of spellings has
to be kept by hand. product.py (product names) and options.py (colours) both
use this module; tune the rules and thresholds here and both follow.
"""

import re

from rapidfuzz import fuzz


# Score thresholds (0-100) for sound_score().
SOUND_MIN = 84      # sounds alike enough to treat as the same word
SOUND_NAME = 90     # sounds alike enough to be sure (whole product name)
CLOSEST_MIN = 70    # weak match: only fit for "closest" suggestions

# Applied in order, so "x" -> "ks" runs before "ch" -> "x".
_SOUND_RULES = (
    ("x", "ks"), ("ph", "f"), ("ck", "k"), ("ch", "x"), ("sh", "s"),
    ("kh", "k"), ("gh", "g"), ("bh", "b"), ("dh", "d"), ("th", "t"), ("jh", "j"),
    ("q", "k"), ("c", "k"), ("w", "v"), ("z", "j"),   # Hindi z is written j: zindagi/jindagi
    ("aa", "a"), ("ee", "i"), ("ii", "i"), ("oo", "u"), ("uu", "u"), ("ea", "i"),
    ("oa", "o"), ("ai", "e"), ("ay", "e"), ("ei", "e"), ("ey", "e"), ("au", "o"),
    ("ow", "o"), ("y", "i"),
)
_VOWELS = "aeiou"


def sound_key(word: str) -> str:
    """Rough pronunciation of a Roman-script word: 'jeens' and 'jins' -> 'jin'."""
    key = re.sub(r"[^a-z]", "", word.lower())
    for src, dst in _SOUND_RULES:
        key = key.replace(src, dst)
    return re.sub(r"(.)\1+", r"\1", key)


def sound_score(a: str, b: str) -> float:
    """0-100: how alike two words sound (100 = same pronunciation)."""
    ka, kb = sound_key(a), sound_key(b)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 100.0
    # Spelling drifts inside a word, rarely at its first letter.
    if ka[0] != kb[0] and not (ka[0] in _VOWELS and kb[0] in _VOWELS):
        return 0.0
    if abs(len(ka) - len(kb)) > 2:
        return 0.0
    # Very short words: a guess is only safe when they are nearly identical.
    if min(len(ka), len(kb)) <= 3 and fuzz.ratio(ka, kb) < 85:
        return 0.0
    # Vowels (and s/j, as in blaser/blejar) are where Hinglish spelling varies
    # most, so the consonant skeleton counts more than the exact letters:
    # blejar ~ blazer (same skeleton) but suit !~ shirt (extra consonant).
    sa, sb = (re.sub(r"[aeiou]", "", re.sub(r"[js]", "s", k)) for k in (ka, kb))
    if not sa or not sb:
        return float(fuzz.ratio(ka, kb))
    return 0.4 * fuzz.ratio(ka, kb) + 0.6 * fuzz.ratio(sa, sb)


def best_sound_match(word: str, candidates, minimum: float = SOUND_MIN):
    """The candidate that sounds most like `word`: (candidate, score), or (None, 0)."""
    best, best_score = None, 0.0
    for candidate in candidates:
        score = sound_score(word, candidate)
        if score >= minimum and score > best_score:
            best, best_score = candidate, score
    return best, best_score