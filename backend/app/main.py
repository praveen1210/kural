"""Kural HTTP + WebSocket server (runs locally with uvicorn, and on Cloud Run)."""
from __future__ import annotations

import asyncio

import logging
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import events
from .config import settings
from .store import now_iso
from .live_bridge import deliver_reply, run_session
from .translate import translate_all
from .store import make_store
from .tools import Tools

logging.basicConfig(level=logging.INFO)
# FastAPI's built-in OpenTelemetry hooks are switched off: Cloud Run's image can carry an older
# opentelemetry-api, and the mismatch turned every request into a 500. We don't export telemetry anyway.
app = FastAPI(title="Kural", version="0.1.0", telemetry={"tracing": False, "metrics": False, "logs": False})
store = make_store()

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


def require_engineer(x_engineer_token: str = Header(default=""), x_engineer_name: str = Header(default="")) -> str:
    # Demo-grade check only. Replace with Google sign-in / IAP before any real pilot.
    if x_engineer_token != settings.engineer_token:
        raise HTTPException(status_code=401, detail="engineer token required")
    return x_engineer_name or "site engineer"


@app.get("/health")
def health() -> dict:
    return {"ok": True, "fake_live": settings.fake_live,
            "model": "scripted demo" if settings.fake_live else __import__("app.live_bridge", fromlist=["x"]).active_model,
            "site": settings.site_name, "store": type(store).__name__, "supervisors": list(settings.supervisors),
            "text_model": __import__("app.genai_text", fromlist=["x"]).active(),
            "transcription_hints": __import__("app.live_bridge", fromlist=["x"])._hints_supported}


@app.middleware("http")
async def no_stale_pages(request, call_next):
    # Always revalidate the app's own files so a code update never mixes old CSS with new HTML.
    response = await call_next(request)
    if request.url.path == "/" or request.url.path in ("/engineer", "/report", "/metrics") or request.url.path.startswith("/static"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/api/voices")
def voices() -> dict:
    from .live_bridge import VOICES

    return {"default": settings.voice_name, "voices": VOICES}


@app.websocket("/ws/voice")
async def voice(ws: WebSocket, user: str = "supervisor", voice: str = "", greet: int = 0, lang: str = "ta") -> None:
    client = None
    if settings.fake_live:
        from .fake_live import FakeClient

        client = FakeClient()
    await run_session(ws, Tools(store, actor=f"supervisor:{user}"), client=client, voice=voice or None,
                      greet=bool(greet), lang=lang if lang in ("ta", "en", "hi", "te") else "ta")


@app.websocket("/ws/engineer")
async def engineer_voice(ws: WebSocket, token: str = "", name: str = "site engineer", voice: str = "",
                         greet: int = 0) -> None:
    """Read-only voice agent for the engineer. It can explain and reply, never approve or reject."""
    if token != settings.engineer_token:
        await ws.close(code=4401)
        return
    client = None
    if settings.fake_live:
        from .fake_live import FakeClient

        client = FakeClient()
    await run_session(ws, Tools(store, actor=f"engineer:{name}"), client=client, voice=voice or None,
                      greet=bool(greet), role="engineer")


@app.get("/api/admin/live-check")
async def live_check(locations: str = "", engineer: str = Depends(require_engineer)) -> dict:
    """Measure, from this server, how fast each Gemini Live region/model answers a short question.
    Use it to choose GOOGLE_CLOUD_LOCATION and to try the next model before the old one is retired."""
    import asyncio
    import time

    from google import genai
    from google.genai import types

    locs = [x for x in (locations or f"{settings.location},europe-west4,europe-west1,us-east4").split(",") if x]
    models = list(dict.fromkeys([settings.live_model, settings.live_fallback]))
    cfg = types.LiveConnectConfig(response_modalities=["AUDIO"])
    results = []
    for loc in locs:
        client = genai.Client(vertexai=True, project=settings.project, location=loc)
        for model in models:
            row = {"location": loc, "model": model}
            t0 = time.perf_counter()
            try:
                async with asyncio.timeout(20):
                    async with client.aio.live.connect(model=model, config=cfg) as session:
                        row["connect_ms"] = round((time.perf_counter() - t0) * 1000)
                        t1 = time.perf_counter()
                        await session.send_realtime_input(text="Say OK.")
                        async for msg in session.receive():
                            sc = msg.server_content
                            if sc and sc.model_turn and any(p.inline_data for p in sc.model_turn.parts or []):
                                row["first_audio_ms"] = round((time.perf_counter() - t1) * 1000)
                                break
            except Exception as e:
                row["error"] = f"{type(e).__name__}: {str(e)[:160]}"
            results.append(row)
    ok = [r for r in results if "first_audio_ms" in r]
    best = min(ok, key=lambda r: r["connect_ms"] + r["first_audio_ms"]) if ok else None
    return {"current": {"location": settings.location, "model": settings.live_model}, "results": results,
            "fastest": best}


@app.get("/api/metrics")
def pilot_metrics(days: int = 7, engineer: str = Depends(require_engineer)) -> dict:
    from . import metrics

    return {**metrics.compute(store, days), "baseline": store.get("baseline", "site") or {},
            "baseline_fields": metrics.BASELINE_FIELDS}


@app.post("/api/metrics/baseline")
def save_baseline(body: dict, engineer: str = Depends(require_engineer)) -> dict:
    """The site's 'before Kural' numbers, collected by the team on a real site visit."""
    from . import metrics

    clean = {k: (str(v).strip()[:300] if k == "site_notes" else (float(v) if str(v).strip() else None))
             for k, v in body.items() if k in metrics.BASELINE_FIELDS}
    clean["saved_by"], clean["saved_at"] = engineer, now_iso()
    store.insert("baseline", clean, doc_id="site")
    return {"ok": True}


@app.get("/metrics")
def metrics_page() -> FileResponse:
    return FileResponse(FRONTEND / "metrics.html")


@app.get("/api/engineer/turns")
def engineer_turns(name: str = "", engineer: str = Depends(require_engineer)) -> list[dict]:
    """The engineer's recent conversation with Kural (today), so it survives a reload."""
    from datetime import date

    d = date.today().isoformat()
    me = f"engineer:{name or engineer}"
    return sorted([t for t in store.query("turns") if t.get("actor") == me and t["at"].startswith(d)],
                  key=lambda t: t["at"])[-20:]


@app.get("/api/report/eod")
async def end_of_day(day: str = "", engineer: str = Depends(require_engineer)) -> dict:
    from . import eod

    f = eod.facts(store, day)
    return {**f, "summary": await eod.summary(f)}


@app.get("/report")
def report_page() -> FileResponse:
    return FileResponse(FRONTEND / "report.html")


@app.get("/api/supervisor/log")
def supervisor_log(name: str, day: str = "", days: int = 7) -> dict:
    """Today's site log for one supervisor, as the same events the voice session sends, so a reload or a
    supervisor switch shows everything saved earlier (and the engineer's decisions and replies)."""
    from datetime import date

    from datetime import timedelta

    today = date.today().isoformat()
    d = day or (date.today() - timedelta(days=max(1, min(days, 31)) - 1)).isoformat()   # earliest day shown
    me = f"supervisor:{name}"
    flag_of = {"material_no_po": "no_po", "material_unknown_po": "unknown_po"}
    out: list[dict] = []

    def approvals_for(ref: str) -> list[dict]:
        return store.query("approvals", ref_id=ref)

    def add(at: str, ev: dict) -> None:
        out.append({"at": at, **ev})

    for r in store.query("receipts", reported_by=me):
        if r["received_at"] < d:
            continue
        aps = approvals_for(r["id"])
        flags = [{"type": flag_of.get(a["kind"], "po_excess")} for a in aps]
        add(r["received_at"], {"type": "tool", "name": "log_material", "args": {"unit": r.get("unit", "")},
                               "result": {"ok": True, "receipt_id": r["id"], "item": r["item"],
                                          "quantity": r["quantity"], "block": r["block"], "po_id": r.get("po_id"),
                                          "flags": [{**f, "approval_id": a["id"]} for f, a in zip(flags, aps)],
                                          "summary": aps[0]["summary"] if aps else None,
                                          "photo_id": r.get("photo_id")}})
    for p in store.query("progress", reported_by=me):
        if p["updated_at"] >= d:
            add(p["updated_at"], {"type": "tool", "name": "update_progress",
                                  "result": {"ok": True, "progress_id": p["id"], **{k: p.get(k) for k in (
                                      "block", "floor", "activity", "status", "percent_complete", "pending_work",
                                      "photo_id")}}})
    for i in store.query("incidents", reported_by=me):
        if i["reported_at"] >= d:
            aps = approvals_for(i["id"])
            add(i["reported_at"], {"type": "tool", "name": "raise_incident",
                                   "result": {"ok": True, "incident_id": i["id"], "photo_id": i.get("photo_id"),
                                              "approval_id": aps[0]["id"] if aps else None,
                                              "summary": aps[0]["summary"] if aps else i["description"]}})
    for q in store.query("resource_requests", requested_by=me):
        if q["requested_at"] >= d:
            aps = approvals_for(q["id"])
            add(q["requested_at"], {"type": "tool", "name": "request_resource",
                                    "result": {"ok": True, "request_id": q["id"],
                                               "approval_id": aps[0]["id"] if aps else None,
                                               "summary": aps[0]["summary"] if aps else q["resource"]}})
    for m in store.query("messages"):
        if m["sent_at"] < d:
            continue
        if m.get("from") == me and m.get("text"):
            add(m["sent_at"], {"type": "tool", "name": "send_to_engineer",
                               "result": {"ok": True, "message_id": m["id"], "kind": m["kind"], "text": m["text"]}})
        if m.get("status") == "closed" and m.get("from") == me:
            add(m.get("closed_at") or m["sent_at"], {"type": "message_closed", "message_id": m["id"],
                                                     "closed_by": m.get("closed_by", "")})
        if m.get("reply") and (m.get("from") == me or m.get("to") in ("all", me)):
            add(m.get("replied_at") or m["sent_at"], {"type": "engineer_reply", "message_id": m["id"],
                                                      "reply": m["reply"],
                                                      **{f"reply_{l}": m.get(f"reply_{l}", "") for l in ("ta", "hi", "te")},
                                                      "replied_by": m.get("replied_by", "")})
    for a in store.query("approvals"):
        if a.get("requested_by") == me and a["status"] != "pending" and (a.get("decided_at") or "") >= d:
            add(a["decided_at"], {"type": "approval_update", "approval_id": a["id"], "ref_id": a["ref_id"],
                                  "kind": a["kind"], "status": a["status"], "decided_by": a.get("decided_by", ""),
                                  "comment": a.get("comment", ""),
                                  **{f"comment_{l}": a.get(f"comment_{l}", "") for l in ("ta", "hi", "te")}})
    out.sort(key=lambda e: e["at"])
    turns = sorted([t for t in store.query("turns") if t.get("actor") == me and t["at"].startswith(today)],
                   key=lambda t: t["at"])[-30:]
    return {"supervisor": name, "since": d, "today": today, "events": out,
            "turns": [{"at": t["at"], "user": t.get("user", ""), "kural": t.get("kural", "")} for t in turns]}


class PhotoIn(BaseModel):
    image_b64: str
    mime: str = "image/jpeg"
    supervisor: str = "supervisor"


@app.post("/api/photos")
async def upload_photo(body: PhotoIn) -> dict:
    """A supervisor's site photo. Gemini reads it; Kural confirms the details by voice before saving."""
    import base64

    from . import photos

    try:
        data = base64.b64decode(body.image_b64.split(",")[-1], validate=True)
    except ValueError:
        raise HTTPException(status_code=400, detail="not an image")
    if len(data) > photos.MAX_BYTES:
        raise HTTPException(status_code=413, detail="photo too large; the app shrinks photos before sending")
    if body.mime not in {"image/jpeg", "image/png", "image/webp"}:
        raise HTTPException(status_code=400, detail="JPEG, PNG or WebP only")
    analysis = await photos.analyse(data, body.mime)
    pid = store.insert("photos", {"data": base64.b64encode(data).decode(), "mime": body.mime,
                                  "from": f"supervisor:{body.supervisor}", "taken_at": now_iso(),
                                  "analysis": analysis})
    return {"photo_id": pid, "analysis": analysis, "hint": photos.voice_hint(pid, analysis)}


@app.get("/api/photos/{photo_id}")
def get_photo(photo_id: str, token: str = "", x_engineer_token: str = Header(default="")) -> Response:
    if settings.engineer_token not in (token, x_engineer_token):
        raise HTTPException(status_code=401, detail="engineer token required")
    import base64

    p = store.get("photos", photo_id.upper())
    if p is None:
        raise HTTPException(status_code=404, detail="no such photo")
    return Response(base64.b64decode(p["data"]), media_type=p["mime"], headers={"Cache-Control": "private, max-age=86400"})


class Reply(BaseModel):
    text: str


@app.get("/api/messages")
def list_messages(status: str = "all", engineer: str = Depends(require_engineer)) -> list[dict]:
    items = store.query("messages") if status == "all" else store.query("messages", status=status)
    return sorted(items, key=lambda m: m.get("sent_at", ""), reverse=True)


@app.post("/api/messages/{message_id}/reply")
async def reply_message(message_id: str, body: Reply, engineer: str = Depends(require_engineer)) -> dict:
    result = Tools(store, actor=f"engineer:{engineer}").reply_to_supervisor(body.text, message_id)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["error"])
    asyncio.create_task(deliver_reply(store, dict(result)))   # translate + notify without making the engineer wait
    return result


@app.post("/api/messages/{message_id}/close")
async def close_message(message_id: str, engineer: str = Depends(require_engineer)) -> dict:
    result = Tools(store, actor=f"engineer:{engineer}").close_message(message_id)
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["error"])
    m = store.get("messages", result["message_id"]) or {}
    await events.publish({"type": "message_closed", "message_id": result["message_id"], "closed_by": engineer,
                          "to": m.get("from", "all")})
    return result


class Decision(BaseModel):
    decision: str  # "approved" | "rejected"
    comment: str = ""


@app.get("/api/approvals")
def list_approvals(status: str = "pending", engineer: str = Depends(require_engineer)) -> list[dict]:
    items = store.query("approvals", status=status) if status != "all" else store.query("approvals")
    return sorted(items, key=lambda a: a.get("requested_at", ""), reverse=True)


@app.post("/api/approvals/{approval_id}/decision")
async def decide(approval_id: str, body: Decision, engineer: str = Depends(require_engineer)) -> dict:
    result = Tools(store, actor=f"engineer:{engineer}").decide_approval(approval_id, body.decision, engineer,
                                                                         body.comment)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["error"])
    appr = store.get("approvals", approval_id) or {}
    ev = {"type": "approval_update", "approval_id": approval_id, "ref_id": appr.get("ref_id"),
          "kind": appr.get("kind"), "status": body.decision, "decided_by": engineer,
          "summary": appr.get("summary", ""), "comment": body.comment.strip(), "to": appr.get("requested_by", "all")}

    async def notify() -> None:   # translate the reason, then tell the supervisor; the engineer's tap returns at once
        try:
            tr = await translate_all(body.comment, "comment")
            if any(tr.values()):
                store.update("approvals", approval_id, tr)
            ev.update(tr)
        except Exception:
            pass
        await events.publish(ev)

    asyncio.create_task(notify())
    return result


@app.get("/api/report")
def report(day: str = "") -> dict:
    return Tools(store, actor="dashboard").daily_report(day)


@app.get("/api/usage/today")
def usage_today() -> dict:
    """Read-only usage summary for the header usage button (no record details, so no token needed)."""
    from datetime import date

    from . import usage

    days = store.query("usage")
    total = {f: sum(int(d.get(f, 0)) for d in days) for f in (*usage.FIELDS, "turns")}
    spent = usage.summary(total)["cost_inr"]
    return {"today": usage.summary(store.get("usage", date.today().isoformat()) or {}),
            "all_time": usage.summary(total), "credit_inr": 9244.13,
            "credit_left_inr": round(max(0.0, 9244.13 - spent), 2)}


@app.get("/api/usage")
def usage_report(engineer: str = Depends(require_engineer)) -> dict:
    from datetime import date

    from . import usage

    days = sorted(store.query("usage"), key=lambda d: d.get("day", ""))
    total = {f: sum(int(d.get(f, 0)) for d in days) for f in (*usage.FIELDS, "turns")}
    today = store.get("usage", date.today().isoformat()) or {}
    return {"today": usage.summary(today), "all_time": usage.summary(total),
            "days": [{"day": d["day"], **usage.summary(d)} for d in days],
            "credit_inr": 9244.13,
            "rates_usd_per_1m": {"in_text": settings.price_in_text, "in_audio": settings.price_in_audio,
                                 "out_text": settings.price_out_text, "out_audio": settings.price_out_audio},
            "note": "Estimate from Gemini usage metadata. Cloud Billing is the source of truth."}


@app.get("/api/state")
def state(engineer: str = Depends(require_engineer)) -> dict:
    return store.dump()


@app.post("/api/admin/reset")
def reset(engineer: str = Depends(require_engineer)) -> dict:
    if not settings.allow_reset:
        raise HTTPException(status_code=403, detail="reset disabled (set ALLOW_RESET=1 for local/eval runs)")
    store.reset()
    return {"ok": True}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(FRONTEND / "index.html")


@app.get("/engineer")
def engineer_page() -> FileResponse:
    return FileResponse(FRONTEND / "engineer.html")


app.mount("/static", StaticFiles(directory=FRONTEND), name="static")
