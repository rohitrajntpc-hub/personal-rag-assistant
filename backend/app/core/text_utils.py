"""Deterministic NLP helpers shared by verification, graph, study and productivity engines."""

import re
from datetime import UTC, datetime

STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "are", "was", "were", "have", "has",
    "had", "not", "but", "can", "will", "your", "you", "our", "all", "any", "into", "about",
    "their", "there", "which", "when", "what", "how", "who", "why", "its", "they", "them",
    "also", "is", "in", "on", "to", "of", "a", "an", "i", "am", "my", "me", "be", "by", "or",
    "as", "at", "it", "we", "he", "she", "his", "her", "if", "than", "then", "so", "such",
    "है", "हैं", "था", "थी", "थे", "और", "या", "में", "से", "को", "का", "की", "के", "पर",
    "एक", "यह", "वह", "ये", "वे", "हम", "मैं", "आप", "नहीं", "हो", "कर", "गया",
}

_TERM_GROUPS = (
    ("chat", "चैट"), ("network", "नेटवर्क"), ("local", "स्थानीय", "लोकल"),
    ("embedding", "एम्बेडिंग", "एंबेडिंग"), ("cache", "कैश"), ("model", "मॉडल"),
    ("load", "लोड"), ("stream", "स्ट्रीम"), ("server", "सर्वर"), ("protocol", "प्रोटोकॉल"),
    ("frontend", "फ्रंटएंड"), ("backend", "बैकएंड"), ("database", "डेटाबेस"),
    ("port", "पोर्ट"), ("page", "पृष्ठ", "पेज"), ("pdf", "पीडीएफ"), ("redis", "रेडिस"),
    ("token", "टोकन"), ("password", "पासवर्ड"), ("reset", "रीसेट"),
    ("account", "खाता"), ("voice", "आवाज़"), ("document", "दस्तावेज़", "दस्तावेज"),
)
TERM_ALIASES = {term: group for group in _TERM_GROUPS for term in group}


_SENTENCE_RE = re.compile(r"(?<=[.!?।])\s+|\n+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9\u0900-\u097F_]+")
_NUMBER_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*(?:%|percent|days?|weeks?|months?|years?|hours?|minutes?|rs\.?|inr|usd|\$|₹)?\b",
    re.I,
)
_DATE_RE = re.compile(
    r"\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}(?:,?\s+\d{4})?|"
    r"\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?:\s+\d{4})?|"
    r"\d{4}-\d{2}-\d{2})\b",
    re.I,
)
_ACTION_RE = re.compile(
    r"\b(?:need(?:s)? to|must|should|action item|todo|to-do|follow up|follow-up|deadline|"
    r"submit|prepare|review|complete|send|schedule|approve|verify|update|finish|deliver|"
    r"buy|call|email|book|pay|pick up|fix|clean|order|remind|organize|meet|"
    r"करना है|करें|जमा करें|समीक्षा करें)\b",
    re.I,
)


def tokenize(text: str, keep_stopwords: bool = False) -> set[str]:
    tokens = {t.lower() for t in _TOKEN_RE.findall(text) if len(t) > 1}
    return tokens if keep_stopwords else {t for t in tokens if t not in STOPWORDS}


def sentences(text: str, min_len: int = 20, max_len: int = 500) -> list[str]:
    out: list[str] = []
    for raw in _SENTENCE_RE.split(text or ""):
        s = " ".join(raw.split()).strip()
        if min_len <= len(s) <= max_len:
            out.append(s)
    return out


def keyword_overlap(a: str, b: str) -> float:
    ta, tb = tokenize(a), tokenize(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def numeric_facts(text: str) -> list[str]:
    return list(dict.fromkeys(m.group(0).strip() for m in _NUMBER_RE.finditer(text or "")))


def date_facts(text: str) -> list[str]:
    return list(dict.fromkeys(m.group(0).strip() for m in _DATE_RE.finditer(text or "")))


def has_action_cue(text: str) -> bool:
    return bool(_ACTION_RE.search(text or ""))


def extract_claim_sentences(text: str, limit: int = 12) -> list[str]:
    """Select substantive, non-markdown, non-boilerplate sentences as verifiable claims."""
    cleaned = re.sub(r"^[\s>*#\-]+", "", text or "", flags=re.M)
    cleaned = re.sub(r"\[(\d+)\]", " ", cleaned)
    cleaned = re.sub(r"\*+", "", cleaned)
    scored: list[tuple[float, str]] = []
    for s in sentences(cleaned):
        if s.startswith("http") or s.lower().startswith("no llm api key"):
            continue
        score = len(tokenize(s)) + 2 * len(numeric_facts(s)) + 2 * len(date_facts(s))
        if score >= 4:
            scored.append((score, s))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [s for _, s in scored[:limit]]


def contradiction_score(a: str, b: str) -> float:
    """Detect same-topic statements with conflicting numeric/date or negation polarity."""
    ta, tb = tokenize(a), tokenize(b)
    if not ta or not tb:
        return 0.0
    topic_overlap = len(ta & tb) / max(1, min(len(ta), len(tb)))
    if topic_overlap < 0.45:
        return 0.0
    na, nb = set(numeric_facts(a)), set(numeric_facts(b))
    dates_a, dates_b = set(date_facts(a)), set(date_facts(b))
    neg_a = bool(re.search(r"\b(not|no|never|none|cannot|isn't|aren't|नहीं)\b", a, re.I))
    neg_b = bool(re.search(r"\b(not|no|never|none|cannot|isn't|aren't|नहीं)\b", b, re.I))
    signals = 0.0
    if na and nb and na.isdisjoint(nb):
        signals += 0.55
    if dates_a and dates_b and dates_a.isdisjoint(dates_b):
        signals += 0.55
    if neg_a != neg_b:
        signals += 0.55
    antonyms = (("always", "never"), ("like", "dislike"), ("enable", "disable"))
    if any((x in ta and y in tb) or (y in ta and x in tb) for x, y in antonyms):
        signals += 0.35
    return round(min(1.0, signals * topic_overlap), 3)


def utc_now() -> datetime:
    return datetime.now(UTC)
