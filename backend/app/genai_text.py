"""One place for Kural's text/vision calls to Gemini (translation, photo reading, end-of-day summary).

Models get retired (gemini-2.5-flash returned 404 after 20 Oct 2026), so we try the configured model first, then
the recommended replacements, in the configured region and then the 'global' endpoint, and remember whichever
combination answered. One retirement no longer silently breaks three features.
"""
from __future__ import annotations

import logging

from .config import settings

log = logging.getLogger("kural.genai")
FALLBACK_MODELS = ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite"]
_clients: dict[str, object] = {}
_working: tuple[str, str] | None = None   # (model, location) that last answered


def _client(location: str):
    if location not in _clients:
        from google import genai

        _clients[location] = genai.Client(vertexai=True, project=settings.project, location=location)
    return _clients[location]


def _candidates() -> list[tuple[str, str]]:
    models = list(dict.fromkeys([settings.agent_model, *FALLBACK_MODELS]))
    locations = list(dict.fromkeys([settings.location, "global"]))
    combos = [(m, loc) for m in models for loc in locations]
    return ([_working] + [c for c in combos if c != _working]) if _working else combos


def _missing(e: Exception) -> bool:
    text = str(e)
    return "404" in text or "NOT_FOUND" in text or "not found" in text.lower()


async def generate(contents, config=None):
    """Like client.aio.models.generate_content, but survives a retired model or a region without it."""
    global _working
    last: Exception | None = None
    for model, location in _candidates():
        try:
            resp = await _client(location).aio.models.generate_content(model=model, contents=contents, config=config)
        except Exception as e:  # noqa: PERF203
            last = e
            if _missing(e):
                log.warning("text model %s in %s not available, trying the next one", model, location)
                continue
            raise
        if _working != (model, location):
            log.warning("text model in use: %s (%s)", model, location)
            _working = (model, location)
        return resp
    raise last or RuntimeError("no Gemini text model available")


def active() -> str:
    return f"{_working[0]} ({_working[1]})" if _working else settings.agent_model
