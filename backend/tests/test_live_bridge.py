"""Exercises the WebSocket <-> Gemini Live bridge with the scripted fake session (no network, no credits)."""
import json
import struct

from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient

from app.fake_live import FakeClient, FakeSession
from app.live_bridge import run_session
from app.store import MemoryStore
from app.tools import Tools


def test_bridge_runs_demo_turn():
    store = MemoryStore()
    session = FakeSession()
    app = FastAPI()

    @app.websocket("/ws")
    async def ws_route(ws: WebSocket):
        await run_session(ws, Tools(store, actor="supervisor:test"), client=FakeClient(session))

    loud = struct.pack("<320h", *([8000, -8000] * 160))  # loud chunk -> counts as speech
    events, audio_bytes = [], 0
    with TestClient(app).websocket_connect("/ws") as ws:
        assert json.loads(ws.receive_text())["type"] == "ready"
        for _ in range(5):
            ws.send_bytes(loud)
        for _ in range(10):  # ~400 ms of silence ends the utterance
            ws.send_bytes(b"\x00\x00" * 640)
        while True:
            msg = ws.receive()
            if msg.get("bytes"):
                audio_bytes += len(msg["bytes"])
                continue
            ev = json.loads(msg["text"])
            events.append(ev)
            if ev["type"] == "turn_complete":
                break
        ws.send_text(json.dumps({"type": "stop"}))

    tools_run = [e["name"] for e in events if e["type"] == "tool"]
    assert tools_run == ["log_material", "update_progress", "raise_incident"]
    assert any(e["type"] == "latency" for e in events)
    use = next(e for e in events if e["type"] == "usage")
    assert use["turn"]["tokens"] == 1500 and use["today"]["turns"] >= 1 and use["turn"]["cost_inr"] > 0
    assert audio_bytes > 0
    assert [r.name for r in session.tool_responses] == tools_run
    assert store.query("incidents")[0]["status"] == "pending_approval"
    assert {a["kind"] for a in store.query("approvals", status="pending")} == {"material_variance", "safety_incident"}


def test_engineer_decision_reaches_open_session():
    from app import events

    store = MemoryStore()
    session = FakeSession()
    app = FastAPI()

    @app.websocket("/ws")
    async def ws_route(ws: WebSocket):
        await run_session(ws, Tools(store, actor="supervisor:test"), client=FakeClient(session))

    @app.post("/notify")
    async def notify():
        await events.publish({"type": "approval_update", "approval_id": "APP-1", "ref_id": "INC-1",
                              "kind": "safety_incident", "status": "approved", "decided_by": "Er. Lakshmi",
                              "summary": "Major incident at Block C", "comment": ""})
        return {"ok": True}

    client = TestClient(app)
    with client.websocket_connect("/ws") as ws:
        assert json.loads(ws.receive_text())["type"] == "ready"
        client.post("/notify")
        ev = json.loads(ws.receive_text())
        ws.send_text(json.dumps({"type": "stop"}))
    assert ev["type"] == "approval_update" and ev["ref_id"] == "INC-1" and ev["status"] == "approved"
    sent = session.client_turns[0].parts[0].text
    assert sent.startswith("SYSTEM UPDATE:") and "approved" in sent


def test_audio_pacer_never_sends_faster_than_real_time():
    import asyncio
    import time

    from app.live_bridge import AudioPacer, live_config

    async def run():
        p = AudioPacer()
        frames = p.push(b"\x00" * 1280 * 25 + b"\x00" * 100)  # a 1 s burst plus a partial frame
        assert len(frames) == 25 and len(p.buf) == 100
        t0 = time.perf_counter()
        for _ in frames:
            await p.wait_turn()
        return time.perf_counter() - t0

    elapsed = asyncio.run(run())
    assert 0.8 < elapsed < 1.3  # ~1 s of audio takes ~1 s to forward, minus the 120 ms burst allowance
    cfg = live_config()
    assert cfg.realtime_input_config.automatic_activity_detection.silence_duration_ms > 0


def test_engineer_reply_and_reject_reason_are_spoken_to_supervisor():
    from app import events

    session = FakeSession()
    app = FastAPI()

    @app.websocket("/ws")
    async def ws_route(ws: WebSocket):
        await run_session(ws, Tools(MemoryStore(), actor="supervisor:test"), client=FakeClient(session))

    @app.post("/notify")
    async def notify():
        await events.publish({"type": "engineer_reply", "message_id": "MES-1", "question": "Which cement brand?",
                              "reply": "Use ACC", "replied_by": "Er. Lakshmi"})
        await events.publish({"type": "approval_update", "approval_id": "APP-2", "ref_id": "INC-2",
                              "kind": "safety_incident", "status": "rejected", "decided_by": "Er. Lakshmi",
                              "summary": "Minor incident at Block B", "comment": "Wrong block, it was D"})
        return {"ok": True}

    client = TestClient(app)
    with client.websocket_connect("/ws") as ws:
        assert json.loads(ws.receive_text())["type"] == "ready"
        client.post("/notify")
        first, second = json.loads(ws.receive_text()), json.loads(ws.receive_text())
        ws.send_text(json.dumps({"type": "stop"}))
    assert first["type"] == "engineer_reply" and second["comment"] == "Wrong block, it was D"
    said = [t.parts[0].text for t in session.client_turns]
    assert said[0].startswith("ENGINEER REPLY: Er. Lakshmi says: Use ACC")
    assert "Reason: Wrong block, it was D" in said[1]


def test_engineer_session_uses_read_only_tools():
    from app.live_bridge import live_config
    names = {d.name for d in live_config(role="engineer").tools[0].function_declarations}
    assert "decide_approval" not in names and "log_material" not in names and "list_pending" in names


def test_events_for_another_supervisor_are_ignored_and_tamil_is_spoken():
    from app import events

    session = FakeSession()
    app = FastAPI()

    @app.websocket("/ws")
    async def ws_route(ws: WebSocket):
        await run_session(ws, Tools(MemoryStore(), actor="supervisor:Raja"), client=FakeClient(session))

    @app.post("/notify")
    async def notify():
        await events.publish({"type": "engineer_reply", "message_id": "MES-1", "question": "", "reply": "For Murugan",
                              "replied_by": "Er. Lakshmi", "to": "supervisor:Murugan"})
        await events.publish({"type": "approval_update", "approval_id": "APP-3", "ref_id": "INC-3",
                              "kind": "safety_incident", "status": "rejected", "decided_by": "Er. Lakshmi",
                              "summary": "Minor incident", "comment": "Wrong block",
                              "comment_ta": "பிளாக் தப்பு", "to": "supervisor:Raja"})
        return {"ok": True}

    client = TestClient(app)
    with client.websocket_connect("/ws") as ws:
        assert json.loads(ws.receive_text())["type"] == "ready"
        client.post("/notify")
        ev = json.loads(ws.receive_text())
        ws.send_text(json.dumps({"type": "stop"}))
    assert ev["type"] == "approval_update"                     # Murugan's reply never reached Raja
    assert len(session.client_turns) == 1 and "Reason: பிளாக் தப்பு" in session.client_turns[0].parts[0].text


def test_english_supervisor_prompt():
    from app.prompts import supervisor_prompt
    assert "chose ENGLISH" in supervisor_prompt("en") and "chose ENGLISH" not in supervisor_prompt("ta")
    assert "You are Kural" in supervisor_prompt("en")


def test_falls_back_to_the_next_live_model_when_the_first_cannot_open():
    from app import live_bridge
    from app.config import settings

    class Picky(FakeClient):
        def __init__(self, session):
            super().__init__(session)
            self.tried = []
            real = self.aio.live.connect

            def connect(model, config):
                self.tried.append(model)
                if model == settings.live_model:
                    raise RuntimeError("model retired")
                return real(model=model, config=config)
            self.aio.live.connect = connect

    session = FakeSession()
    client = Picky(session)
    app = FastAPI()

    @app.websocket("/ws")
    async def ws_route(ws: WebSocket):
        await run_session(ws, Tools(MemoryStore()), client=client)

    old = live_bridge.active_model
    try:
        with TestClient(app).websocket_connect("/ws") as ws:
            assert json.loads(ws.receive_text())["type"] == "ready"
            ws.send_text(json.dumps({"type": "stop"}))
        assert client.tried[-1] == settings.live_fallback and live_bridge.active_model == settings.live_fallback
    finally:
        live_bridge.active_model = old


def test_hindi_and_telugu_sessions():
    from app.live_bridge import live_config
    from app.prompts import supervisor_prompt
    for lang, code, word in (("hi", "hi-IN", "chose HINDI"), ("te", "te-IN", "chose TELUGU")):
        cfg = live_config(lang=lang)
        assert cfg.input_audio_transcription.language_codes[0] == code
        p = supervisor_prompt(lang)
        assert word in p and "Speak Tamil by default" not in p and "PO number" in p
    assert live_config(lang="ta").input_audio_transcription.language_codes[0] == "ta-IN"


def test_engineer_reply_is_spoken_in_the_supervisors_language():
    from app import events

    session = FakeSession()
    app = FastAPI()

    @app.websocket("/ws")
    async def ws_route(ws: WebSocket):
        await run_session(ws, Tools(MemoryStore(), actor="supervisor:Ravi"), client=FakeClient(session), lang="hi")

    @app.post("/notify")
    async def notify():
        await events.publish({"type": "engineer_reply", "message_id": "MES-9", "question": "", "reply": "Use ACC",
                              "reply_ta": "ACC வாங்குங்க", "reply_hi": "ACC लीजिए", "reply_te": "ACC తీసుకోండి",
                              "replied_by": "Er. Lakshmi", "to": "all"})
        return {"ok": True}

    client = TestClient(app)
    with client.websocket_connect("/ws") as ws:
        assert json.loads(ws.receive_text())["type"] == "ready"
        client.post("/notify")
        ws.receive_text()
        ws.send_text(json.dumps({"type": "stop"}))
    assert "ACC लीजिए" in session.client_turns[0].parts[0].text


def test_latency_counts_once_per_turn_and_ignores_kurals_own_voice():
    import struct
    from app.live_bridge import LatencyClock
    loud = struct.pack("<640h", *([8000, -8000] * 320))
    c = LatencyClock()
    c.on_user_audio(loud)                     # the supervisor speaks
    assert c.on_model_audio() is not None     # first audio of the answer: measured
    c.on_user_audio(loud)                     # echo of Kural's voice between chunks
    assert c.on_model_audio() is None         # same answer: not measured again
    c.on_turn_end()
    assert c.on_model_audio() is None         # Kural talking without a question (greeting): not measured
