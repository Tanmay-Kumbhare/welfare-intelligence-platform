"""
Multilingual NLP & Legacy Indic Font Normalization Service (English / Hindi / Marathi).

Capabilities:
1. Legacy C-DAC ISM / DV-TTYogesh / DV-TTSurekh -> Unicode Devanagari transcoder:
   Many Maharashtra & Central government GR/circular PDFs embed Devanagari
   using 8-bit legacy glyph encodings (e.g. ``¨É½þÉ®úÉ¹]Åõ ¶ÉÉºÉxÉ`` instead of
   ``महाराष्ट्र शासन``). This module converts legacy glyph tokens back to clean
   UTF-8 Unicode Devanagari while leaving English text, numbers, URLs, and
   already-valid Unicode Devanagari untouched.
2. Multilingual normalization (Devanagari digits ०-९ -> 0-9, danda/bullet
   segmentation, script & language detection for ``en`` / ``hi`` / ``mr``).
3. Deterministic multilingual NLP rule extractor supporting English, Hindi, and
   Marathi eligibility clauses mapped to frozen ELIGIBILITY_RULE_PARAMETERS.
"""

from __future__ import annotations

import re
from typing import Any

# ---------------------------------------------------------------------------
# 1. Legacy C-DAC ISM / DV-TTYogesh -> Unicode Devanagari Transcoder
# ---------------------------------------------------------------------------

# Characteristic high-byte / ISM glyph sequences that never occur in normal
# English prose or standard UTF-8 Devanagari text.
_ISM_MARKER_CHARS = set("¡¤¦¨ª®¯±³´¶¹º½ÄÅÆÇÈÉÊËÌÎÒÓÔÖÚÞäåèìðòõö÷øùúûýþ")
_ISM_EXTRA_GLYPHS = set("{}`|")

# Multi-character ISM clusters matched longest-first inside legacy tokens.
# Note: Post-processing handles pre-base 'Ê'/'Ì' (ि / र्+ि) and post-base
# reph 'Ç'/'Ô' (र् / र्+ी).
_ISM_REPLACEMENTS: list[tuple[str, str]] = [
    # Special multi-glyph conjuncts / vowels
    ("<Ç", "ई"),
    ("|É", "प्र"),
    ("+Éä", "ओ"),
    ("+Éè", "औ"),
    ("+Éì", "ऑ"),
    ("+ÉÄ", "ऑ"),
    ("+É", "आ"),
    ("+ì", "ॲ"),
    (">ð", "ऊ"),
    ("Bä", "ऐ"),
    ("Eò", "क"),
    ("EÞò", "कृ"),
    ("Eåò", "कें"),
    ("Gò", "क्र"),
    ("¡ò", "फ"),
    ("nù", "द"),
    ("nÖù", "दु"),
    ("nÚù", "दू"),
    ("pù", "द्र"),
    ("b÷", "ड"),
    ("fø", "ढ"),
    ("¯û", "रु"),
    ("®ú", "र"),
    ("½þ", "ह"),
    ("³ý", "ळ"),
    ("C±", "क्ल"),
    ("]Åõ", "ट्र"),
    ("tÉ", "द्या"),
    ("kÉ", "त्त"),
    ("jÉ", "त्र"),
    ("JÉ", "ख"),
    ("MÉ", "ग"),
    ("PÉ", "घ"),
    ("SÉ", "च"),
    ("VÉ", "ज"),
    ("ZÉ", "झ"),
    ("hÉ", "ण"),
    ("iÉ", "त"),
    ("lÉ", "थ"),
    ("vÉ", "ध"),
    ("xÉ", "न"),
    ("{É", "प"),
    ("¤É", "ब"),
    ("¦É", "भ"),
    ("¨É", "म"),
    ("ªÉ", "य"),
    ("±É", "ल"),
    ("´É", "व"),
    ("¶É", "श"),
    ("¹É", "ष"),
    ("ºÉ", "स"),
    ("IÉ", "क्ष"),
    ("YÉ", "ज्ञ"),
    ("zÉ", "न्न"),
    # Single-char consonants with vertical bar removed (half forms before conjunct)
    ("E", "क्"),
    ("J", "ख्"),
    ("M", "ग्"),
    ("P", "घ्"),
    ("S", "च्"),
    ("V", "ज्"),
    ("Z", "झ्"),
    ("h", "ण्"),
    ("i", "त्"),
    ("l", "थ्"),
    ("v", "ध्"),
    ("x", "न्"),
    ("{", "प्"),
    ("¡", "फ्"),
    ("¤", "ब्"),
    ("¦", "भ्"),
    ("¨", "म्"),
    ("ª", "य्"),
    ("±", "ल्"),
    ("´", "व्"),
    ("¶", "श्"),
    ("¹", "ष्"),
    ("º", "स्"),
    ("I", "क्ष्"),
    ("Y", "ज्ञ्"),
    ("t", "द्"),
    ("k", "त्"),
    ("j", "त्र्"),
    ("z", "न्न्"),
    ("C", "क्"),
    ("G", "क्र्"),
    ("p", "द्र्"),
    ("n", "द्"),
    ("b", "ड्"),
    ("f", "ढ्"),
    ("®", "र्"),
    ("½", "ह्"),
    ("³", "ळ्"),
    ("]", "ट"),
    ("`", "ठ"),
    ("q", "ठ"),
    # Vowels & matras
    ("+", "अ"),
    ("<", "इ"),
    ("=", "उ"),
    ("B", "ए"),
    ("Éä", "ो"),
    ("Éè", "ौ"),
    ("Éì", "ॉ"),
    ("É", "ा"),
    ("Ê", "\uE001"),  # marker for pre-base short-i 'ि'
    ("Î", "\uE001"),  # pre-base short-i 'ि' before conjunct
    ("Ì", "\uE002"),  # marker for pre-base 'ि' + reph 'र्'
    ("Ò", "ी"),
    ("Ó", "ीं"),
    ("Ô", "\uE003"),  # marker for 'ी' + reph 'र्'
    ("Ö", "ु"),
    ("Ú", "ू"),
    ("Þ", "ृ"),
    ("ä", "े"),
    ("è", "ै"),
    ("å", "ें"),
    ("ì", "ॅ"),
    ("Ä", "ँ"),
    ("Æ", "ं"),
    ("È", "ं"),
    ("Ç", "\uE004"),  # marker for post-base reph 'र्'
    ("­", "\uE005"),  # ऱ्य / eyelash-ra-ya
    ("Å", "्र"),
    ("ò", ""),
    ("ù", ""),
    ("ú", ""),
    ("÷", ""),
    ("þ", ""),
    ("ý", ""),
    ("õ", ""),
    ("ø", ""),
    ("û", ""),
    ("ö", ""),
    ("|", "प्र"),
    ("~", "ः"),
]

# Pre-build ordered longest-first regex for one-pass deterministic replacement
_ISM_SORTED_KEYS = sorted((k for k, _ in _ISM_REPLACEMENTS), key=len, reverse=True)
_ISM_MAP = dict(_ISM_REPLACEMENTS)
_ISM_PATTERN = re.compile("|".join(re.escape(k) for k in _ISM_SORTED_KEYS))

_DEVA_CONSONANT = r"[\u0915-\u0939\u0958-\u095F]"
_DEVA_CLUSTER = rf"(?:{_DEVA_CONSONANT}\u094D)*{_DEVA_CONSONANT}"
_DEVA_MATRA_SEQ = r"[\u093E-\u094C\u0902\u0903\u0901]*"


def _token_looks_legacy_ism(token: str) -> bool:
    """Return True if an individual whitespace-delimited token is ISM-encoded."""
    if not token:
        return False
    # Skip URLs / emails / pure ASCII words
    if token.startswith(("http://", "https://", "www.")) or "@" in token:
        return False
    # Pure ASCII punctuation/numbers without ISM braces are not ISM
    marker_hits = sum(1 for ch in token if ch in _ISM_MARKER_CHARS)
    if marker_hits >= 1:
        return True
    # Curly brace / backtick / pipe mixed with ISM vowel/consonant markers like {ÉÖhÉä or |ÉÊiÉ
    if any(ch in _ISM_EXTRA_GLYPHS for ch in token) and any(
        ch in ("É", "Ê", "Ò", "Ö", "Ú", "ä", "è", "Æ", "Ç", "ù", "ú", "÷", "õ")
        for ch in token
    ):
        return True
    return False


def _decode_ism_segment(segment: str) -> str:
    """Convert a single legacy ISM/DV-TTYogesh token/chunk into Unicode Devanagari."""
    raw = _ISM_PATTERN.sub(lambda m: _ISM_MAP[m.group(0)], segment)

    # Fix 'इ' + reph / pre-markers
    # \uE005 = eyelash-ra + ya -> ऱ्य (or र्य)
    raw = raw.replace("\uE005", "ऱ्य")

    # Move pre-base \uE001 (ि) and \uE002 (ि + reph) AFTER the following consonant cluster
    raw = re.sub(
        rf"\uE001({_DEVA_CLUSTER})",
        "\\1\u093F",
        raw,
    )
    raw = re.sub(
        rf"\uE002({_DEVA_CLUSTER})",
        "\u0930\u094D\\1\u093F",
        raw,
    )

    # Fallback if \uE001/\uE002 wasn't followed by a Devanagari consonant
    raw = raw.replace("\uE001", "ि").replace("\uE002", "र्ि")

    # Move post-base \uE003 (ी + reph) and \uE004 (reph) BEFORE the preceding cluster
    raw = re.sub(
        rf"({_DEVA_CLUSTER}{_DEVA_MATRA_SEQ})\uE003",
        "र्\\1\u0940",
        raw,
    )
    raw = re.sub(
        rf"({_DEVA_CLUSTER}{_DEVA_MATRA_SEQ})\uE004",
        "र्\\1",
        raw,
    )
    raw = raw.replace("\uE003", "ी").replace("\uE004", "र्")

    # Clean common Devanagari orthography artifacts from ISM glyph overlap:
    # e.g., ा + े -> ो, ा + ै -> औ-matra ौ, अ + ा -> आ
    raw = raw.replace("अा", "आ").replace("ाे", "ो").replace("ाै", "ौ").replace("ाॅ", "ॉ")
    # Remove stray virama before matra or at word boundaries from half-form glyphs
    raw = re.sub(r"\u094D([\u093E-\u094C])", r"\1", raw)
    raw = re.sub(r"\u094D(?=$|[\s.,:;?!()/\-\"'0-9])", "", raw)
    # Fix प्र/क्र/त्र double halant
    raw = raw.replace("््र", "्र")
    return raw


def decode_legacy_ism_text(text: str) -> tuple[str, bool]:
    """Decode any legacy ISM / DV-TTYogesh tokens inside mixed English/Marathi/Hindi text.

    Leaves English prose, URLs, emails, ASCII numbers, and already-valid Unicode
    Devanagari tokens completely intact.
    Returns ``(decoded_text, was_decoded)``.
    """
    if not text:
        return text, False

    # Quick check before per-token pass
    has_any_marker = any(ch in _ISM_MARKER_CHARS for ch in text)
    if not has_any_marker:
        return text, False

    out_parts: list[str] = []
    changed = False
    # Split preserving exact whitespace
    for part in re.split(r"(\s+)", text):
        if not part or part.isspace():
            out_parts.append(part)
            continue
        if _token_looks_legacy_ism(part):
            decoded = _decode_ism_segment(part)
            if decoded != part:
                changed = True
            out_parts.append(decoded)
        else:
            out_parts.append(part)

    result = "".join(out_parts)
    # Clean specific mixed tokens like "कǾन" (Unicode + single ISM char Ǿ)
    if "Ǿ" in result:
        result = result.replace("Ǿ", "रू")
        changed = True
    return result, changed


# ---------------------------------------------------------------------------
# 2. Cross-Script Digit, Text Normalization & Language Detection
# ---------------------------------------------------------------------------

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

_MARATHI_LEXICAL_MARKERS = (
    "आहे", "आहेत", "असावे", "नसावे", "असावी", "नसावी", "राहणार", "रहिवासी",
    "विद्यार्थी", "विद्यार्थ्यांचे", "शाळा", "शाळेतील", "इयत्ता", "शिष्यवृत्ती",
    "उत्पन्न", "वार्षिक", "कुटुंबाचे", "टक्के", "शासन", "निर्णय", "पेक्षा",
    "जास्त", "किमान", "कमाल", "पात्र", "दारिद्र्यरेषेखालील", "शेतकरी",
    "महिला", "एकर", "हेक्टर", "दिव्यांग", "रुपये",
)
_HINDI_LEXICAL_MARKERS = (
    "है", "हैं", "होना", "चाहिए", "निवासी", "छात्र", "छात्रवृत्ति", "कक्षा",
    "आय", "परिवार", "वार्षिक", "प्रतिशत", "अधिकतम", "न्यूनतम", "पात्र",
    "आयु", "उम्र", "गरीबी", "किसान", "महिलाओं", "एकड़", "हेक्टेयर", "रुपये",
    "रुपए", "से अधिक", "से कम",
)


def normalize_indic_digits(text: str) -> str:
    """Convert Devanagari digits ०-९ to ASCII 0-9 cleanly."""
    return (text or "").translate(_DEVANAGARI_DIGITS)


def sanitize_extracted_text(text: str) -> str:
    """Strip NUL bytes and normalize legacy ISM glyphs to valid UTF-8 text."""
    if not text:
        return ""
    cleaned = text.replace("\x00", "")
    decoded, _ = decode_legacy_ism_text(cleaned)
    return decoded


def detect_document_language(text: str, fallback: str = "en") -> str:
    """Heuristically detect 'en', 'hi', or 'mr' from normalized document text."""
    if not text:
        return fallback
    deva_count = sum(1 for ch in text if "\u0900" <= ch <= "\u097F")
    latin_count = sum(1 for ch in text if ("A" <= ch <= "Z") or ("a" <= ch <= "z"))
    if deva_count < max(20, int(latin_count * 0.15)):
        return "en" if latin_count > 0 else fallback

    mr_score = sum(text.count(w) for w in _MARATHI_LEXICAL_MARKERS)
    hi_score = sum(text.count(w) for w in _HINDI_LEXICAL_MARKERS)
    if mr_score > hi_score:
        return "mr"
    if hi_score > mr_score:
        return "hi"
    return fallback if fallback in ("mr", "hi") else "hi"


# ---------------------------------------------------------------------------
# 3. Multilingual Amount / Number Parsing (EN / HI / MR)
# ---------------------------------------------------------------------------


def parse_multilingual_number(raw: str) -> str:
    """Normalize English/Hindi/Marathi numbers & Indian currency phrases.

    Examples:
      '₹3,50,000/-' -> '350000'
      '२.५ लाख'     -> '250000'
      '50 हजार'     -> '50000'
      '1.5 crore'   -> '15000000'
    """
    s = normalize_indic_digits(raw).lower().replace(",", "")
    for token in ("₹", "rs.", "rs", "inr", "रु.", "रु", "रुपये", "रुपए", "/-"):
        s = s.replace(token, " ")
    s = " ".join(s.split()).strip()

    multiplier = 1.0
    for kw, mult in (
        ("crore", 10_000_000.0),
        ("crores", 10_000_000.0),
        ("करोड़", 10_000_000.0),
        ("करोड", 10_000_000.0),
        ("कोटी", 10_000_000.0),
        ("lakh", 100_000.0),
        ("lakhs", 100_000.0),
        ("lac", 100_000.0),
        ("lacs", 100_000.0),
        ("लाख", 100_000.0),
        ("thousand", 1_000.0),
        ("हजार", 1_000.0),
        ("हज़ार", 1_000.0),
    ):
        if re.search(rf"\b{re.escape(kw)}\b", s) or kw in s:
            s = s.replace(kw, "").strip()
            multiplier = mult
            break

    m = re.search(r"(\d+(?:\.\d+)?)", s)
    if not m:
        return raw.strip()
    try:
        val = float(m.group(1)) * multiplier
        return str(int(val)) if val.is_integer() else str(round(val, 2))
    except ValueError:
        return raw.strip()


# ---------------------------------------------------------------------------
# 4. Multilingual State & Social Category Lexicons (EN / HI / MR)
# ---------------------------------------------------------------------------

MULTILINGUAL_STATES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("MAHARASHTRA", "Maharashtra", ("maharashtra", "महाराष्ट्र")),
    ("DELHI", "Delhi", ("delhi", "nct of delhi", "दिल्ली", "नई दिल्ली", "नवी दिल्ली")),
    ("KARNATAKA", "Karnataka", ("karnataka", "कर्नाटक")),
    ("GUJARAT", "Gujarat", ("gujarat", "गुजरात")),
    ("UTTAR PRADESH", "Uttar Pradesh", ("uttar pradesh", "उत्तर प्रदेश")),
    ("MADHYA PRADESH", "Madhya Pradesh", ("madhya pradesh", "मध्य प्रदेश")),
    ("RAJASTHAN", "Rajasthan", ("rajasthan", "राजस्थान")),
    ("BIHAR", "Bihar", ("bihar", "बिहार")),
    ("WEST BENGAL", "West Bengal", ("west bengal", "पश्चिम बंगाल")),
    ("TAMIL NADU", "Tamil Nadu", ("tamil nadu", "तमिलनाडु", "तामिळनाडू")),
    ("TELANGANA", "Telangana", ("telangana", "तेलंगाना", "तेलंगणा")),
    ("ANDHRA PRADESH", "Andhra Pradesh", ("andhra pradesh", "आंध्र प्रदेश")),
    ("KERALA", "Kerala", ("kerala", "केरल", "केरळ")),
    ("ODISHA", "Odisha", ("odisha", "orissa", "ओडिशा", "उड़ीसा")),
    ("PUNJAB", "Punjab", ("punjab", "पंजाब")),
    ("HARYANA", "Haryana", ("haryana", "हरियाणा", "हरयाणा")),
    ("ASSAM", "Assam", ("assam", "असम", "आसाम")),
    ("JHARKHAND", "Jharkhand", ("jharkhand", "झारखंड")),
    ("CHHATTISGARH", "Chhattisgarh", ("chhattisgarh", "छत्तीसगढ़", "छत्तीसगड")),
    ("UTTARAKHAND", "Uttarakhand", ("uttarakhand", "उत्तराखंड")),
    ("HIMACHAL PRADESH", "Himachal Pradesh", ("himachal pradesh", "हिमाचल प्रदेश")),
    ("GOA", "Goa", ("goa", "गोवा", "गोआ")),
    ("TRIPURA", "Tripura", ("tripura", "त्रिपुरा")),
    ("MEGHALAYA", "Meghalaya", ("meghalaya", "मेघालय")),
    ("MANIPUR", "Manipur", ("manipur", "मणिपुर")),
    ("NAGALAND", "Nagaland", ("nagaland", "नागालैंड", "नागालँड")),
    ("MIZORAM", "Mizoram", ("mizoram", "मिजोरम")),
    ("ARUNACHAL PRADESH", "Arunachal Pradesh", ("arunachal pradesh", "अरुणाचल प्रदेश")),
    ("SIKKIM", "Sikkim", ("sikkim", "सिक्किम")),
    ("JAMMU AND KASHMIR", "Jammu and Kashmir", ("jammu and kashmir", "जम्मू और कश्मीर", "जम्मू आणि काश्मीर")),
    ("LADAKH", "Ladakh", ("ladakh", "लद्दाख")),
    ("CHANDIGARH", "Chandigarh", ("chandigarh", "चंडीगढ़", "चंदीगड")),
    ("PUDUCHERRY", "Puducherry", ("puducherry", "pondicherry", "पुदुचेरी")),
)

SOCIAL_CATEGORY_PHRASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("SC", ("scheduled caste", "अनुसूचित जाति", "अनुसूचित जाती", "अ.जा.")),
    ("ST", ("scheduled tribe", "अनुसूचित जनजाति", "अनुसूचित जमाती", "अ.ज.")),
    ("OBC", ("other backward class", "अन्य पिछड़ा वर्ग", "इतर मागासवर्ग", "इतर मागास प्रवर्ग", "इ.मा.व.")),
    ("VJNT", ("vimukta jati", "विमुक्त जाती", "भटक्या जमाती", "विजाभज")),
    ("SBC", ("special backward class", "विशेष मागास प्रवर्ग")),
    ("EWS", ("economically weaker section", "आर्थिक दृष्ट्या दुर्बल", "आर्थिकदृष्ट्या दुर्बल", "ईडब्ल्यूएस", "आर्थिक रूप से कमजोर")),
)
