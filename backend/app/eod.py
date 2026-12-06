"""End-of-day report: what happened on site today, in English and Tamil, for the engineer or project manager."""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date

from .config import settings
from .genai_text import generate

log = logging.getLogger("kural.eod")
_cache: dict[str, dict] = {}


def _who(actor: str | None) -> str:
    return (actor or "").split(":", 1)[-1]


def facts(store, day: str = "") -> dict:
    d = day or date.today().isoformat()
    on = lambda v: (v or "").startswith(d)  # noqa: E731
    approvals = store.query("approvals")
    by_ref: dict[str, dict] = {}
    for a in sorted(approvals, key=lambda a: a.get("requested_at", "")):
        by_ref[a["ref_id"]] = a

    def state(ref: str, default: str) -> dict:
        a = by_ref.get(ref)
        if not a:
            return {"status": default}
        return {"status": a["status"], "flag": a["summary"], "decided_by": a.get("decided_by"),
                "decision_reason": a.get("comment") or ""}

    deliveries = [{"id": r["id"], "time": r["received_at"], "item": r["item"], "quantity": r["quantity"],
                   "unit": r.get("unit", ""), "block": r["block"], "po": r.get("po_id") or "", "supplier":
                   r.get("supplier", ""), "by": _who(r.get("reported_by")), "photo": bool(r.get("photo_id")),
                   **state(r["id"], "ok")} for r in store.query("receipts") if on(r["received_at"])]
    incidents = [{"id": i["id"], "time": i["reported_at"], "severity": i["severity"], "block": i["block"],
                  "description": i["description"], "injured": i.get("injured_count", 0), "by": _who(i.get("reported_by")),
                  "photo": bool(i.get("photo_id")), **state(i["id"], i["status"])}
                 for i in store.query("incidents") if on(i["reported_at"])]
    requests = [{"id": r["id"], "time": r["requested_at"], "resource": r["resource"], "quantity": r.get("quantity", 1),
                 "block": r["block"], "reason": r.get("reason", ""), "urgency": r.get("urgency", "normal"),
                 "by": _who(r.get("requested_by")), **state(r["id"], r["status"])}
                for r in store.query("resource_requests") if on(r["requested_at"])]
    progress = [{"id": p["id"], "time": p["updated_at"], "block": p["block"], "floor": p.get("floor", ""),
                 "activity": p["activity"], "status": p["status"], "percent": p.get("percent_complete"),
                 "pending": p.get("pending_work", ""), "by": _who(p.get("reported_by"))}
                for p in store.query("progress") if on(p["updated_at"])]
    messages = [{"id": m["id"], "time": m["sent_at"], "from": _who(m.get("from")), "kind": m["kind"],
                 "text": m.get("text", ""), "reply": m.get("reply", ""), "replied_by": m.get("replied_by", "")}
                for m in store.query("messages") if on(m["sent_at"])]
    pending = [{"id": a["id"], "kind": a["kind"], "summary": a["summary"], "by": _who(a.get("requested_by")),
                "time": a.get("requested_at")} for a in approvals if a["status"] == "pending"]
    for rows in (deliveries, incidents, requests, progress, messages, pending):
        rows.sort(key=lambda r: r.get("time") or "")
    return {"day": d, "site": settings.site_name, "deliveries": deliveries, "incidents": incidents,
            "requests": requests, "progress": progress, "messages": messages, "pending": pending}


def _template(f: dict) -> dict:
    flagged = [x for x in f["deliveries"] if x["status"] != "ok"]
    serious = [x for x in f["incidents"] if x["severity"] in ("major", "critical")]
    en = (f"{len(f['deliveries'])} deliveries ({len(flagged)} with a PO issue), {len(f['progress'])} progress updates, "
          f"{len(f['incidents'])} safety incidents ({len(serious)} major or critical) and {len(f['requests'])} resource "
          f"requests were reported today. {len(f['pending'])} items still wait for the engineer's decision.")
    ta = (f"இன்னைக்கு {len(f['deliveries'])} டெலிவரி ({len(flagged)} PO பிரச்சனை), {len(f['progress'])} வேலை அப்டேட், "
          f"{len(f['incidents'])} சேஃப்டி இன்சிடென்ட் ({len(serious)} major/critical), {len(f['requests'])} தேவை கோரிக்கை "
          f"வந்துச்சு. இன்னும் {len(f['pending'])} விஷயம் இன்ஜினியர் முடிவுக்கு வெயிட்டிங்.")
    return {"en": en, "ta": ta, "by": "template"}


PROMPT = """You write the end-of-day site report for a construction site engineer in Chennai.
Below is today's data as JSON. Write two short summaries (4-6 sentences each) covering: what came in and any PO
problems, work progress and what is pending, safety incidents (severity, block, status, reasons), resource
requests, and what still needs the engineer's decision tomorrow morning. Use only the facts given; never invent.
Return JSON: {"en": "<simple English>", "ta": "<the same in simple spoken Tamil, Tamil script, site words like PO,
block, cement, JCB in English>"}.

DATA:
"""


async def summary(f: dict) -> dict:
    if settings.fake_live:
        return _template(f)
    key = hashlib.sha256(json.dumps(f, sort_keys=True, default=str).encode()).hexdigest()
    if key in _cache:
        return _cache[key]
    try:
        from google.genai import types

        resp = await generate(
            contents=PROMPT + json.dumps(f, default=str),
            config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.2))
        out = json.loads(resp.text)
        res = {"en": out["en"], "ta": out["ta"], "by": "gemini"}
    except Exception as e:
        log.warning("report summary failed: %s", e)
        return _template(f)
    _cache[key] = res
    return res
