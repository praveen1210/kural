"""Site photos: a delivery challan, a hazard, or work in progress.

Gemini (the text/vision model, GEMINI_AGENT_MODEL) reads the photo and returns the facts it can see. Kural then
confirms them with the supervisor by voice before anything is saved; the photo is linked to the record and shown
to the engineer on the approval card. In demo mode, or if the call fails, the photo is still kept, just unread.
"""
from __future__ import annotations

import json
import logging
import re

from .config import settings
from .genai_text import generate

log = logging.getLogger("kural.photos")
MAX_BYTES = 900_000   # keeps one photo inside a single Firestore document

PROMPT = """You are looking at a photo taken by a construction site supervisor in India.
Decide what it shows and read only what is clearly visible. Return JSON with these keys:
  "type": "challan" (delivery challan, invoice, way bill or material delivery), "hazard" (unsafe condition, injury,
          accident, missing safety gear), "progress" (work done), or "other"
  "item": material name in simple English (cement, steel, sand, bricks...) or ""
  "quantity": number or null
  "unit": bags, tonnes, nos... or ""
  "po_number": purchase order number exactly as printed, or ""
  "supplier": supplier or vendor name, or ""
  "block": block or tower name if written, or ""
  "description": one short English sentence describing what is in the photo
Never guess numbers that you cannot read. Use "" or null instead."""

EMPTY = {"type": "other", "item": "", "quantity": None, "unit": "", "po_number": "", "supplier": "", "block": "",
         "description": ""}


async def analyse(data: bytes, mime: str = "image/jpeg") -> dict:
    if settings.fake_live:
        return {**EMPTY, "description": "Photo received (demo mode: not read by Gemini)."}
    try:
        from google.genai import types

        resp = await generate(
            contents=[types.Part.from_bytes(data=data, mime_type=mime), PROMPT],
            config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0))
        out = json.loads(re.sub(r"^```(json)?|```$", "", (resp.text or "").strip()))
        return {**EMPTY, **{k: out.get(k, EMPTY[k]) for k in EMPTY}}
    except Exception as e:
        log.warning("photo analysis failed: %s", e)
        return {**EMPTY, "description": "Photo received, but Gemini could not read it."}


def voice_hint(photo_id: str, a: dict) -> str:
    """The message Kural gets after a photo: what was read, and what to do next."""
    facts = ", ".join(f"{k}: {a[k]}" for k in ("item", "quantity", "unit", "po_number", "supplier", "block")
                      if a.get(k) not in (None, ""))
    return (f"(PHOTO {photo_id} from the supervisor. Type: {a['type']}. {a['description']} "
            f"{'Read from the photo: ' + facts + '. ' if facts else ''}"
            "Tell the supervisor in one short sentence what you see, confirm the details or ask what is missing, "
            f"then save it with photo_id {photo_id}. If it belongs to something already saved, attach it with "
            "correct_record field photo_id.)")
