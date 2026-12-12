"""Hindi for the gate and the read-back: number words, and Devanagari written as Latin letters.

Transcription returns Hindi and Hinglish in either script, so the gate turns known Devanagari words
into one Latin spelling before it classifies a reply. Words it does not know stay as they are, and
an unknown word next to "confirm" means it is not a confirm.
"""

from __future__ import annotations

import unicodedata

# 0 to 99: Latin spelling, Devanagari.
_NUMBERS = """
shoonya शून्य|ek एक|do दो|teen तीन|chaar चार|paanch पाँच|chhah छह|saat सात|aath आठ|nau नौ
das दस|gyaarah ग्यारह|baarah बारह|terah तेरह|chaudah चौदह|pandrah पंद्रह|solah सोलह|satrah सत्रह|athaarah अठारह|unnees उन्नीस
bees बीस|ikkees इक्कीस|baaees बाईस|teis तेईस|chaubees चौबीस|pachchees पच्चीस|chhabbees छब्बीस|sattaees सत्ताईस|atthaees अट्ठाईस|unatees उनतीस
tees तीस|ikatees इकतीस|battees बत्तीस|taintees तैंतीस|chauntees चौंतीस|paintees पैंतीस|chhattees छत्तीस|saintees सैंतीस|adtees अड़तीस|untaalees उनतालीस
chaalees चालीस|iktaalees इकतालीस|bayaalees बयालीस|taintaalees तैंतालीस|chavaalees चवालीस|paintaalees पैंतालीस|chhiyaalees छियालीस|saintaalees सैंतालीस|adtaalees अड़तालीस|unchaas उनचास
pachaas पचास|ikyaavan इक्यावन|baavan बावन|tirpan तिरपन|chauvan चौवन|pachpan पचपन|chhappan छप्पन|sattaavan सत्तावन|atthaavan अट्ठावन|unsath उनसठ
saath साठ|iksath इकसठ|baasath बासठ|tirsath तिरसठ|chaunsath चौंसठ|painsath पैंसठ|chhiyaasath छियासठ|sadsath सड़सठ|adsath अड़सठ|unhattar उनहत्तर
sattar सत्तर|ikhattar इकहत्तर|bahattar बहत्तर|tihattar तिहत्तर|chauhattar चौहत्तर|pachhattar पचहत्तर|chhihattar छिहत्तर|sathattar सतहत्तर|athhattar अठहत्तर|unaasee उनासी
assee अस्सी|ikyaasee इक्यासी|bayaasee बयासी|tiraasee तिरासी|chauraasee चौरासी|pachaasee पचासी|chhiyaasee छियासी|sataasee सतासी|athaasee अठासी|navaasee नवासी
nabbe नब्बे|ikyaanave इक्यानवे|baanave बानवे|tiraanave तिरानवे|chauraanave चौरानवे|pachaanave पचानवे|chhiyaanave छियानवे|sattaanave सत्तानवे|atthaanave अट्ठानवे|ninyaanave निन्यानवे
"""  # noqa: E501
_PAIRS = [tuple(p.split()) for line in _NUMBERS.strip().splitlines() for p in line.split("|")]
assert len(_PAIRS) == 100
_ROMAN = [p[0] for p in _PAIRS]
_DEVA = [p[1] for p in _PAIRS]
_SCALE = {
    "roman": {"crore": "karod", "lakh": "lakh", "thousand": "hazaar", "hundred": "sau"},
    "deva": {"crore": "करोड़", "lakh": "लाख", "thousand": "हज़ार", "hundred": "सौ"},
}


def rupees_in_hindi(n: int, script: str = "roman") -> str:
    """240000 -> "do lakh chaalees hazaar rupaye" / "दो लाख चालीस हज़ार रुपये"."""
    words, scale = (_ROMAN if script == "roman" else _DEVA), _SCALE[script]

    def count(k: int) -> str:
        return words[k] if k < 100 else whole(k)

    def whole(k: int) -> str:
        parts = []
        for size, label in (
            (10**7, "crore"),
            (10**5, "lakh"),
            (10**3, "thousand"),
            (100, "hundred"),
        ):
            c, k = divmod(k, size)
            if c:
                parts.append(f"{count(c)} {scale[label]}")
        if k:
            parts.append(words[k])
        return " ".join(parts)

    if n < 1:
        raise ValueError("only positive amounts are read back")
    return f"{whole(n)} {'rupaye' if script == 'roman' else 'रुपये'}"


def plain(text: str) -> str:
    """Lower case, one form for composed letters, and without the nukta dot (फ़ -> फ)."""
    return unicodedata.normalize("NFKC", text).lower().replace("़", "").replace("’", "'")


# Devanagari words the gate's rules know, in the Latin spelling the rules use. Keys go through
# plain(), so a missing nukta does not matter.
_WORDS = {
    "confirm": "कन्फर्म कंफर्म कनफर्म कॉन्फर्म कॉन्फर्म कन्फ़र्म कंफ़र्म कनफ़र्म कन्फर्म्ड",
    "haan": "हाँ हां हा हांजी",
    "ji": "जी",
    "theek": "ठीक",
    "sahi": "सही",
    "bilkul": "बिल्कुल बिलकुल",
    "hai": "है",
    "main": "मैं",
    "kar": "कर",
    "karo": "करो करिए करिये कीजिए कीजिये",
    "do": "दो दें दे",
    "dijiye": "दीजिए दीजिये",
    "karta": "करता करती",
    "hoon": "हूँ हूं",
    "ok": "ओके",
    "yes": "यस येस",
    "please": "प्लीज प्लीज़",
    "nahi": "नहीं नही नहि ना",
    "mat": "मत",
    "galat": "गलत ग़लत",
    "radd": "रद्द",
    "cancel": "कैंसल कैंसिल केंसल कैन्सल",
    "no": "नो",
    "stop": "स्टॉप",
    "wait": "वेट",
    "ruko": "रुको रूको रुकिए रुकिये रूकिए रुक ठहरो ठहरिए",
    "abhi": "अभी",
    "ek": "एक",
    "minute": "मिनट मिनिट",
    "second": "सेकंड सेकेंड",
    "badlo": "बदलो बदलना बदल बदलिए",
    "number": "नंबर नम्बर",
    "aur": "और",
}
TO_LATIN = {plain(w): latin for latin, words in _WORDS.items() for w in words.split()}

# Digits 1 to 9 as people say or transcription writes them. Not "do"/"दो" after "kar" (see
# utterance.py), and never "no" for nine: that is a negation.
DIGITS = {
    "ek": "1", "do": "2", "teen": "3", "tin": "3", "chaar": "4", "char": "4", "paanch": "5",
    "panch": "5", "chhah": "6", "chhe": "6", "chah": "6", "cheh": "6", "che": "6",
    "chhai": "6", "saat": "7", "sat": "7", "aath": "8", "aat": "8", "ath": "8", "nau": "9",
    "nou": "9", "एक": "1", "दो": "2", "तीन": "3", "चार": "4", "पांच": "5", "पाँच": "5", "छह": "6",
    "छः": "6", "छ": "6", "छे": "6", "छै": "6", "छ:": "6", "सात": "7", "आठ": "8", "नौ": "9",
}  # fmt: skip
DIGITS = {plain(k): v for k, v in DIGITS.items()}
# Whole numbers from 20 to 99 ("saintaalees", "सैंतालीस"): two digits in one word.
WHOLE = {plain(w): str(n) for names in (_ROMAN, _DEVA) for n, w in enumerate(names) if n >= 20}

# ------------------------------------------------------------------ comparing across scripts

_CONSONANTS = dict(
    zip(
        "कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसहळ",
        "kkggnccjjnttddnttddnpfbbm_rlvssshl",
        strict=True,
    )
)
_LATIN = [
    ("tion", "sn"), ("ght", "t"), ("xc", "ks"), ("sh", "s"), ("ch", "C"), ("ph", "f"),
    ("ck", "k"), ("qu", "kv"), ("x", "ks"),
    ("w", "v"), ("z", "j"), ("q", "k"), ("c", "k"), ("C", "c"),
]  # fmt: skip


def sound(token: str) -> str:
    """A rough consonant key, the same for a word in either script: लाख and lakh -> "lk"."""
    token = plain(token)
    if token.isdigit():
        return token
    out = ""
    if any(c in _CONSONANTS for c in token):
        for c in token:
            if c == "ं" or c == "ँ":
                out += "n"
            else:
                out += _CONSONANTS.get(c, "").replace("_", "")
    else:
        t = token
        for a, b in _LATIN:
            t = t.replace(a, b)
        out = "".join(c for c in t if c.isalpha() and c not in "aeiouy'")
    key = ""
    for i, c in enumerate(out):
        if c == "h" and i:  # aspiration: lakh, bh, dh
            continue
        if key and key[-1] == c:
            continue
        key += c
    return key or "~"  # only vowels: "ya", "या", "aur"
