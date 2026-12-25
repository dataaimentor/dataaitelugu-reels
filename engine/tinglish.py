"""Tinglish: the channel's language rules, shared by the writers, the voice and QA.

Every spoken line exists twice:

  narration  Tinglish in Roman letters, the way Telugu engineers text each other
             ("Pipeline ante data ni oka chota nunchi inko chotaki teesukelle road").
             Shown as the burned-in captions and used by the voices that cannot
             read Telugu script (Chatterbox).
  say        The same sentence in Telugu script, with every English term written
             in Telugu letters ("పైప్‌లైన్ అంటే డేటా ని ఒక చోట నుంచి ఇంకో చోటకి
             తీసుకెళ్ళే రోడ్డు"). IndicF5 and Kokoro (espeak Telugu) speak this one.
             IndicF5 was trained on Indian scripts only, so Latin letters and digits
             in `say` would be skipped or mangled.

Topic names, technical terms and everything drawn on screen stay in English.
"""

from __future__ import annotations

import re

TELUGU = re.compile(r"[\u0C00-\u0C7F]")
LATIN_OR_DIGIT = re.compile(r"[A-Za-z0-9]")
ZW = re.compile(r"[\u200B-\u200D\uFEFF]")

# Common Telugu words as they are typed in Roman letters. A Tinglish line has a
# few of these; a pure-English line has none. Kept generous on purpose: this
# only catches a model that forgot to write Telugu at all.
MARKERS = {
    "ante", "antey", "enti", "ela", "elaa", "ekkada", "eppudu", "enduku", "endukante",
    "idi", "adi", "ivi", "avi", "ee", "aa", "oka", "okka", "rendu", "moodu",
    "lo", "ki", "ni", "nu", "tho", "valla", "kosam", "nunchi", "varaku", "meeda", "kinda",
    "undi", "untundi", "untayi", "unnayi", "ledu", "kaadu", "kadu", "kada", "kani", "kuda", "kooda",
    "cheyyali", "cheyyandi", "chestham", "chestundi", "chesthe", "chesi", "cheddam", "chestaru",
    "chuddam", "chudandi", "choodandi", "chusthe", "chusi", "cheptha", "chepta", "cheppali",
    "avutundi", "avuthundi", "avvandi", "ayithe", "aithe", "ayindi", "avvali",
    "manam", "mana", "meeru", "mee", "nenu", "naa", "vallu", "vadu",
    "chala", "chaala", "konchem", "inka", "inkaa", "malli", "ippudu", "tarvata", "taruvatha",
    "simple", "ga", "gaa", "kavali", "kavalante", "teesukoni", "teesukondi", "vasthundi",
    "vastundi", "pampistha", "pampistanu", "anukondi", "anukundam", "ardham", "artham",
    "telusa", "telusukundam", "nerchukundam", "nerchukondi", "rojulu", "roju",
    "pani", "panulu", "dabbulu", "intlo", "bandi", "dukanam", "kirana", "biryani", "cricket",
}

# Letter names in Telugu script, so a comment keyword (SQL, ETL) is spelled out
# by voices that only read `say`.
LETTERS = {
    "A": "ఏ", "B": "బీ", "C": "సీ", "D": "డీ", "E": "ఈ", "F": "ఎఫ్", "G": "జీ", "H": "హెచ్",
    "I": "ఐ", "J": "జే", "K": "కే", "L": "ఎల్", "M": "ఎం", "N": "ఎన్", "O": "ఓ", "P": "పీ",
    "Q": "క్యూ", "R": "ఆర్", "S": "ఎస్", "T": "టీ", "U": "యూ", "V": "వీ", "W": "డబ్ల్యూ",
    "X": "ఎక్స్", "Y": "వై", "Z": "జెడ్",
}
DIGITS = {"0": "జీరో", "1": "వన్", "2": "టూ", "3": "త్రీ", "4": "ఫోర్", "5": "ఫైవ్", "6": "సిక్స్",
          "7": "సెవెన్", "8": "ఎయిట్", "9": "నైన్"}


def spell(word: str) -> str:
    """'SQL' -> 'ఎస్ క్యూ ఎల్': letter by letter, the way a keyword is typed."""
    return " ".join(LETTERS.get(ch, DIGITS.get(ch, "")) for ch in str(word).upper() if ch.isalnum()).strip()


def telugu_share(text: str) -> float:
    """Share of letters in `text` that are Telugu script (spaces and punctuation ignored)."""
    letters = [ch for ch in ZW.sub("", str(text or "")) if ch.isalpha() or TELUGU.match(ch)]
    if not letters:
        return 0.0
    return sum(1 for ch in letters if TELUGU.match(ch)) / len(letters)


def marker_count(text: str) -> int:
    return sum(1 for w in re.findall(r"[a-z]+", str(text or "").lower()) if w in MARKERS)


def check_say(say: object, where: str) -> None:
    """`say` must be Telugu script only: English terms in Telugu letters, numbers in words."""
    if not isinstance(say, str) or len(say.strip()) < 6:
        raise ValueError(f"{where}.say: missing - write the same line in Telugu script")
    bad = sorted(set(LATIN_OR_DIGIT.findall(say)))
    if bad:
        raise ValueError(f"{where}.say: has Latin letters or digits ({''.join(bad)[:20]}); write English terms in "
                         "Telugu letters (pipeline -> పైప్‌లైన్, SQL -> ఎస్ క్యూ ఎల్) and numbers as words")
    if telugu_share(say) < 0.9:
        raise ValueError(f"{where}.say: must be written in Telugu script")


def check_tinglish(narration: str, where: str) -> None:
    """A Roman-script line that is plainly English with no Telugu at all fails."""
    words = re.findall(r"[A-Za-z']+", narration or "")
    if len(words) >= 6 and marker_count(narration) == 0:
        raise ValueError(f"{where}.narration: this is plain English; write Tinglish - Telugu sentence with "
                         "English technical terms, in Roman letters (e.g. 'Pipeline ante data ni oka chota nunchi "
                         "inko chotaki teesukelle road')")


def check_reel_mix(scenes: list[dict], min_share: float = 0.08) -> None:
    """Across the reel at least min_share of the Roman words are Telugu words."""
    words = [w for s in scenes for w in re.findall(r"[a-z]+", str(s.get("narration", "")).lower())]
    if words and sum(1 for w in words if w in MARKERS) / len(words) < min_share:
        raise ValueError("the narration is mostly English; explanations and small examples must be in Telugu "
                         "(Tinglish), only terms and topic names in English")


def chars(text: str) -> str:
    """Telugu letters only, for comparing a transcript with `say`."""
    return "".join(TELUGU.findall(ZW.sub("", str(text or ""))))


def cer(ref: str, hyp: str) -> float:
    """Character error rate on Telugu letters (Levenshtein / reference length)."""
    r, h = chars(ref), chars(hyp)
    if not r:
        return 1.0
    d = list(range(len(h) + 1))
    for i, rc in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, hc in enumerate(h, 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (rc != hc))
            prev, d[j] = d[j], cur
    return d[len(h)] / len(r)


_ONES = ["", "వన్", "టూ", "త్రీ", "ఫోర్", "ఫైవ్", "సిక్స్", "సెవెన్", "ఎయిట్", "నైన్", "టెన్", "ఎలెవెన్",
         "ట్వెల్వ్", "థర్టీన్", "ఫోర్టీన్", "ఫిఫ్టీన్", "సిక్స్టీన్", "సెవెంటీన్", "ఎయిటీన్", "నైంటీన్"]
_TENS = ["", "", "ట్వెంటీ", "థర్టీ", "ఫార్టీ", "ఫిఫ్టీ", "సిక్స్టీ", "సెవెంటీ", "ఎయిటీ", "నైంటీ"]


def number_te(n: int) -> str:
    """1-999 as English number words in Telugu letters (Telugu engineers say 'Day 7' in English)."""
    n = int(n)
    if not 0 < n < 1000:
        return spell(str(n))
    out = []
    if n >= 100:
        out += [_ONES[n // 100], "హండ్రెడ్"]
        n %= 100
    if n >= 20:
        out.append(_TENS[n // 10])
        n %= 10
    if n:
        out.append(_ONES[n])
    return " ".join(out)
