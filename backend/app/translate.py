"""Engineer -> supervisor translation: the engineer writes or speaks English/Tanglish; each supervisor reads it in
their own language (Tamil, Hindi or Telugu).

Uses the text model (GEMINI_AGENT_MODEL). Never blocks a decision: on any failure, or in demo mode, a language comes
back "" and the supervisor sees the original text (Kural still speaks it in their language).
"""
from __future__ import annotations

import asyncio
import logging

from .config import settings
from .genai_text import generate

log = logging.getLogger("kural.translate")
_cache: dict[tuple[str, str], str] = {}

TARGETS = {
    "ta": ("Tamil, in Tamil script, the way people talk on a Chennai site", (0x0B80, 0x0BFF)),
    "hi": ("Hindi, in Devanagari script, the way people talk on a North Indian site", (0x0900, 0x097F)),
    "te": ("Telugu, in Telugu script, the way people talk on an Andhra or Telangana site", (0x0C00, 0x0C7F)),
}


def _prompt(lang: str) -> str:
    return (f"Translate this message from a site engineer to a construction site supervisor into simple spoken "
            f"{TARGETS[lang][0]} (not formal written language). Keep site words such as PO, block, floor, cement, "
            "JCB, helmet, and names and numbers, in English. Output only the translation.\n\nMessage: ")


async def to_lang(text: str, lang: str) -> str:
    text = (text or "").strip()
    if not text or settings.fake_live or lang not in TARGETS:
        return ""
    lo, hi = TARGETS[lang][1]
    if any(lo <= ord(ch) <= hi for ch in text):   # already in that language
        return text
    if (lang, text) in _cache:
        return _cache[(lang, text)]
    try:
        resp = await generate(_prompt(lang) + text)
        out = (resp.text or "").strip()
    except Exception as e:  # translation is a nicety; the decision must still go through
        log.warning("translation to %s failed: %s", lang, e)
        return ""
    _cache[(lang, text)] = out
    return out


async def translate_all(text: str, prefix: str) -> dict:
    """{'<prefix>_ta': ..., '<prefix>_hi': ..., '<prefix>_te': ...} in parallel."""
    langs = list(TARGETS)
    outs = await asyncio.gather(*(to_lang(text, lang) for lang in langs))
    return {f"{prefix}_{lang}": out for lang, out in zip(langs, outs)}


async def to_tamil(text: str) -> str:  # kept for older callers
    return await to_lang(text, "ta")
