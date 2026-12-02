"""Persian text helpers: normalisation, ZWNJ fixing, RTL handling for subtitles."""
from __future__ import annotations

import re
import unicodedata

ZWNJ = "\u200c"
RLM = "\u200f"
LRM = "\u200e"
RLE, PDF = "\u202b", "\u202c"

_AR2FA = str.maketrans({"ي": "ی", "ى": "ی", "ك": "ک", "ة": "ه", "ۀ": "هٔ"})
_DIACRITICS = re.compile(r"[\u064B-\u0652\u0670]")
_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_EN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

FA_CHARS = re.compile(r"[\u0600-\u06FF]")

_PREFIX = re.compile(r"(^|\s)(ن?می)\s+(?=[\u0600-\u06FF])")
_SUFFIX = re.compile(r"([\u0600-\u06FF]{2,})\s+(ها|های|هایی|هایم|هایت|هایش|هایمان|هایتان|هایشان|تر|ترین|ای|اید|ایم|اند)(?=\s|$|[.,!?،؛:])")


def is_persian(text: str) -> bool:
    """True when the text should be laid out right-to-left (first strong letter is Persian or >25% Persian)."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return False
    if FA_CHARS.match(letters[0]):
        return True
    return sum(1 for c in letters if FA_CHARS.match(c)) / len(letters) > 0.25


def normalize(text: str, fix_zwnj: bool = True) -> str:
    t = unicodedata.normalize("NFC", text or "").translate(_AR2FA)
    t = re.sub(ZWNJ + "+", ZWNJ, t)
    t = re.sub(r"[ \t]+", " ", t).strip()
    if fix_zwnj and is_persian(t):
        t = _PREFIX.sub(lambda m: f"{m.group(1)}{m.group(2)}{ZWNJ}", t)
        t = _SUFFIX.sub(lambda m: f"{m.group(1)}{ZWNJ}{m.group(2)}", t)
        t = t.replace(" ,", "،").replace(",", "،") if is_persian(t) else t
        t = t.replace("?", "؟").replace(";", "؛")
        t = re.sub(r"\s+([،؛؟!.:])", r"\1", t)
    return t


def compare_key(text: str) -> str:
    """Aggressive normalisation for similarity comparisons."""
    t = unicodedata.normalize("NFKC", text or "").translate(_AR2FA).translate(_EN_DIGITS).lower()
    t = _DIACRITICS.sub("", t).replace(ZWNJ, "")
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def to_fa_digits(text: str) -> str:
    return text.translate(_FA_DIGITS)


def rtl_line(text: str) -> str:
    """Wrap a subtitle line so mixed Persian/Latin text renders in the right order in libass."""
    if not is_persian(text):
        return text
    # RLM at both ends keeps punctuation and Latin runs at the correct side
    return RLM + text + RLM


FILLERS = {
    "fa": {"اِ", "ا", "اه", "اِه", "اوم", "ام", "امم", "اممم", "آم", "هوم", "هوممم", "مم", "ممم", "اِم", "آ", "اوه", "ه", "اِاِ"},
    "en": {"um", "uh", "erm", "hmm", "uhm", "ah", "er", "mm", "mhm", "umm", "uhh"},
}
SOFT_FILLERS = {"fa": {"خب", "یعنی", "مثلاً", "مثلا", "دیگه"}, "en": {"like", "so", "basically", "actually"}}


def is_filler(word: str, lang: str = "fa") -> bool:
    w = compare_key(word)
    if not w:
        return False
    return w in FILLERS.get(lang, set()) or w in FILLERS["en"] or w in FILLERS["fa"]
