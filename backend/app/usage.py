"""Gemini token usage: per turn, per session and per day, with an estimated cost.

Gemini Live sends usage_metadata with each response. The Live API re-reads the conversation
on every turn, so long sessions cost more per turn; that is why usage is tracked per turn.
"""
from __future__ import annotations

from datetime import date

from .config import settings

FIELDS = ("in_text", "in_audio", "out_text", "out_audio")


def split(usage) -> dict:
    """Break a google.genai UsageMetadata into input/output x text/audio token counts."""
    out = dict.fromkeys(FIELDS, 0)

    def add(details, prefix, total):
        counted = 0
        for d in details or []:
            mod = str(getattr(d, "modality", "") or "").upper()
            n = int(getattr(d, "token_count", 0) or 0)
            counted += n
            out[f"{prefix}_audio" if "AUDIO" in mod else f"{prefix}_text"] += n
        if total and counted < total:          # tokens with no modality breakdown count as text
            out[f"{prefix}_text"] += total - counted

    add(getattr(usage, "prompt_tokens_details", None), "in", int(getattr(usage, "prompt_token_count", 0) or 0))
    add(getattr(usage, "response_tokens_details", None), "out", int(getattr(usage, "response_token_count", 0) or 0))
    return out


def cost_usd(t: dict) -> float:
    return (t.get("in_text", 0) * settings.price_in_text + t.get("in_audio", 0) * settings.price_in_audio
            + t.get("out_text", 0) * settings.price_out_text + t.get("out_audio", 0) * settings.price_out_audio) / 1e6


def summary(t: dict) -> dict:
    usd = cost_usd(t)
    total = sum(int(t.get(f, 0)) for f in FIELDS)
    return {**{f: int(t.get(f, 0)) for f in FIELDS}, "tokens": total, "turns": int(t.get("turns", 0)),
            "cost_usd": round(usd, 4), "cost_inr": round(usd * settings.usd_inr, 2)}


def record(store, t: dict) -> dict:
    """Add one turn's tokens to today's total in the store; returns today's summary."""
    day = date.today().isoformat()
    cur = store.get("usage", day) or {"day": day, **dict.fromkeys(FIELDS, 0), "turns": 0}
    for f in FIELDS:
        cur[f] = int(cur.get(f, 0)) + int(t.get(f, 0))
    cur["turns"] = int(cur.get("turns", 0)) + 1
    if store.get("usage", day) is None:
        store.insert("usage", cur, day)
    else:
        store.update("usage", day, {k: v for k, v in cur.items() if k != "id"})
    return summary(cur)
