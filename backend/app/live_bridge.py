"""Bridges one browser WebSocket to one Gemini Live API session.

Browser -> server
  * binary frames: 16-bit PCM, 16 kHz, mono (microphone)
  * text frames (JSON): {"type": "stop"} ends the session,
                         {"type": "end"} marks end of speech (push-to-talk release),
                         {"type": "text", "text": ...} typed fallback

Server -> browser
  * binary frames: 16-bit PCM, 24 kHz, mono (Kural's voice)
  * text frames (JSON events):
      {"type": "ready"}
      {"type": "transcript", "role": "user"|"kural", "text": ...}
      {"type": "tool", "name": ..., "args": {...}, "result": {...}, "ms": ...}
      {"type": "latency", "ms": ...}   # end of user speech -> first audio byte from Kural
      {"type": "usage", "turn": {...}, "session": {...}, "today": {...}}   # tokens + estimated cost
      {"type": "approval_update", "ref_id": ..., "status": "approved"|"rejected", "decided_by": ...}
      {"type": "interrupted"} / {"type": "turn_complete"} / {"type": "error", "message": ...}
"""
from __future__ import annotations

import asyncio
import array
import json
import math
import logging
import time

from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from . import events, usage
from .store import now_iso
from .config import settings
from .prompts import ENGINEER_SYSTEM_PROMPT, LANG_NAMES, supervisor_prompt
from .translate import translate_all
from .tools import (ENGINEER_DECLARATIONS, ENGINEER_TOOL_NAMES, FUNCTION_DECLARATIONS, VOICE_TOOL_NAMES, Tools,
                    dispatch, heard_blocks, normalise_block)

log = logging.getLogger("kural.live")

SPEECH_RMS_THRESHOLD = 500  # 16-bit PCM RMS; above this a chunk counts as speech for latency timing


# Voices offered in the app's voice picker.
VOICES = {"Kore": "female", "Aoede": "female", "Leda": "female", "Puck": "male", "Charon": "male", "Orus": "male"}

# Site words that speech-to-text often gets wrong; biases the transcript (not the model's understanding).
SITE_VOCABULARY = ["cement", "bags", "Block A", "Block B", "Block C", "slab", "casting", "PO", "JCB", "crane",
                   "kambi", "manal", "sengal", "vandhuchu", "mudinjiduchu", "venum", "injury", "engineer",
                   "approval", "floor", "brickwork", "shuttering", "curing"]
LANG_VOCABULARY = {
    "hi": ["aa gaya", "ho gaya", "chahiye", "chot", "sariya", "manzil", "mazdoor"],
    "te": ["vachindi", "aipoyindi", "kavali", "debba", "isuka", "itukalu", "antasthu"],
}
# Speech-to-text language hints: the chosen language first, English for the site words mixed in.
LANG_CODES = {"ta": ["ta-IN", "en-IN"], "en": ["en-IN", "ta-IN"], "hi": ["hi-IN", "en-IN"], "te": ["te-IN", "en-IN"]}


def live_config(voice: str | None = None, transcription_hints: bool = True,
                role: str = "supervisor", lang: str = "ta") -> types.LiveConnectConfig:
    voice = voice if voice in VOICES else settings.voice_name
    if transcription_hints:
        heard = types.AudioTranscriptionConfig(
            language_codes=LANG_CODES["ta"] if role == "engineer" else LANG_CODES.get(lang, LANG_CODES["ta"]),
            custom_vocabulary=SITE_VOCABULARY + LANG_VOCABULARY.get(lang, []))
    else:
        heard = types.AudioTranscriptionConfig()
    return types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        system_instruction=ENGINEER_SYSTEM_PROMPT if role == "engineer" else supervisor_prompt(lang),
        tools=[types.Tool(function_declarations=ENGINEER_DECLARATIONS if role == "engineer"
                          else FUNCTION_DECLARATIONS)],
        input_audio_transcription=heard,
        output_audio_transcription=types.AudioTranscriptionConfig(),
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice))),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                start_of_speech_sensitivity=getattr(types.StartSensitivity,
                                                    f"START_SENSITIVITY_{settings.vad_start_sensitivity}"),
                end_of_speech_sensitivity=getattr(types.EndSensitivity,
                                                  f"END_SENSITIVITY_{settings.vad_end_sensitivity}"),
                prefix_padding_ms=200,
                silence_duration_ms=settings.vad_silence_ms)),
    )


class AudioPacer:
    """Re-chunks mic audio into 40 ms frames and never sends faster than real time.

    Browsers can deliver audio in bursts (tab throttling, a slow network); Gemini Live rejects
    bursts with 1011 'client sending data too fast'.
    """

    FRAME = 1280  # 40 ms of 16 kHz 16-bit mono

    def __init__(self) -> None:
        self.buf = bytearray()
        self.t0: float | None = None
        self.sent = 0  # frames sent

    def push(self, pcm: bytes) -> list[bytes]:
        self.buf.extend(pcm)
        out = []
        while len(self.buf) >= self.FRAME:
            out.append(bytes(self.buf[:self.FRAME]))
            del self.buf[:self.FRAME]
        return out

    async def wait_turn(self) -> None:
        now = time.perf_counter()
        if self.t0 is None or now - (self.t0 + self.sent * 0.04) > 0.5:
            self.t0, self.sent = now, 0  # (re)start the clock after a pause
        due = self.t0 + self.sent * 0.04 - 0.12  # allow ~120 ms of burst
        if due > now:
            await asyncio.sleep(due - now)
        self.sent += 1


def make_client() -> genai.Client:
    return genai.Client(vertexai=True, project=settings.project, location=settings.location)


def pcm_rms(pcm: bytes) -> float:
    samples = array.array("h", pcm[: len(pcm) - len(pcm) % 2])
    if not samples:
        return 0.0
    return math.sqrt(sum(x * x for x in samples) / len(samples))


async def deliver_reply(store, result: dict) -> None:
    """Translate an engineer's reply for every supervisor language, save it, then tell the supervisor."""
    try:
        tr = await translate_all(result["reply"], "reply")
        if any(tr.values()):
            store.update("messages", result["message_id"], tr)
        result.update(tr)
    except Exception as e:  # never lose the reply because a translation failed
        log.warning("reply translation failed: %s", e)
    await events.publish({"type": "engineer_reply", **result})


class LatencyClock:
    """Measures 'end of user speech' -> 'first Kural audio', once per turn.

    Speech = a frame clearly louder than the room's own noise floor (tracked continuously), so steady
    site noise is not mistaken for talking. Only speech heard while Kural is NOT answering counts: between the
    audio chunks of one answer the phone can pick up Kural's own voice, which must not restart the clock.
    """

    def __init__(self) -> None:
        self.last_speech = 0.0
        self.waiting = False
        self.answering = False   # from Kural's first audio until the turn completes
        self.noise = 300.0       # running estimate of background RMS
        self.room = None         # the site's background level, reported by the phone
        self.room_raw = False    # True when the phone measured it on an unprocessed mic track

    def on_user_audio(self, pcm: bytes) -> None:
        if not pcm or self.answering:
            return
        rms = pcm_rms(pcm)
        # noise floor falls quickly to quiet frames, rises slowly with sustained noise
        self.noise = rms if rms < self.noise else self.noise * 0.995 + rms * 0.005
        if rms > max(SPEECH_RMS_THRESHOLD, self.noise * 3):
            self.last_speech = time.perf_counter()
            self.waiting = True

    def on_model_audio(self) -> float | None:
        first = not self.answering
        self.answering = True
        if first and self.waiting and self.last_speech:
            self.waiting = False
            return (time.perf_counter() - self.last_speech) * 1000
        return None

    def on_turn_end(self) -> None:
        self.answering = False
        self.waiting = False


_hints_supported = True  # flips to False if the model rejects the transcription hints
active_model = settings.live_model  # becomes the fallback model if the main one can't be opened


async def run_session(ws: WebSocket, tools: Tools, client: genai.Client | None = None, voice: str | None = None,
                      greet: bool = False, role: str = "supervisor", lang: str = "ta") -> None:
    global _hints_supported
    await ws.accept()
    client = client or make_client()
    clock = LatencyClock()
    pacer = AudioPacer()
    session_tokens = dict.fromkeys(usage.FIELDS, 0)

    async def send_json(obj: dict) -> None:
        await ws.send_text(json.dumps(obj, ensure_ascii=False, default=str))

    try:
        # Try the configured model (with, then without transcription hints), then the fallback model.
        global active_model
        attempts = [(active_model, _hints_supported), (active_model, False)]
        if settings.live_fallback and settings.live_fallback != active_model:
            attempts.append((settings.live_fallback, False))
        last_error: Exception | None = None
        for model, hints in dict.fromkeys(attempts):
            try:
                ctx = client.aio.live.connect(model=model, config=live_config(voice, hints, role, lang))
                session = await ctx.__aenter__()
            except Exception as e:  # noqa: PERF203
                log.warning("Live connect failed (model=%s, hints=%s): %s", model, hints, e)
                last_error = e
                continue
            if model != active_model:
                log.warning("Switched Live model %s -> %s", active_model, model)
                active_model = model
            _hints_supported = hints
            break
        else:
            raise last_error or RuntimeError("could not open a Gemini Live session")
        try:
            await send_json({"type": "ready", "voice": voice if voice in VOICES else settings.voice_name})

            async def upstream() -> None:
                while True:
                    msg = await ws.receive()
                    if msg.get("type") == "websocket.disconnect":
                        return
                    if msg.get("bytes"):
                        for frame in pacer.push(msg["bytes"]):
                            clock.on_user_audio(frame)
                            await pacer.wait_turn()
                            await session.send_realtime_input(
                                audio=types.Blob(data=frame, mime_type="audio/pcm;rate=16000"))
                    elif msg.get("text"):
                        data = json.loads(msg["text"])
                        if data.get("type") == "stop":
                            return
                        if data.get("type") == "noise":  # the phone's noise-gate floor, for the pilot metrics
                            clock.room = int(data.get("rms") or 0)
                            clock.room_raw = bool(data.get("raw"))
                        if data.get("type") == "end":  # push-to-talk released: speech is over
                            await session.send_realtime_input(audio_stream_end=True)
                        if data.get("type") == "text":  # typed fallback for very noisy sites
                            await session.send_realtime_input(text=data.get("text", ""))

            heard = {"text": ""}          # what the supervisor said in the current turn
            said = {"text": ""}           # what Kural said in the current turn (saved as conversation history)
            challenged: set[tuple] = set()  # block mismatches already questioned once

            def block_check(name: str, args: dict) -> dict | None:
                """If the transcript clearly says another block than the model used, ask once before saving."""
                if "block" not in args or name not in {"log_material", "update_progress", "raise_incident",
                                                       "request_resource"}:
                    return None
                said, used = heard_blocks(heard["text"]), normalise_block(str(args.get("block") or ""))
                key = (name, used, tuple(sorted(said)))
                if said and used and used not in said and key not in challenged:
                    challenged.add(key)
                    other = " or ".join(f"Block {b}" for b in sorted(said))
                    return {"ok": False, "saved": False, "error": "block unclear",
                            "ask_user": f"Confirm the block: {other}, or Block {used}?"}
                return None

            async def downstream() -> None:
                while True:
                    async for msg in session.receive():
                        if msg.usage_metadata:
                            turn = usage.split(msg.usage_metadata)
                            if any(turn.values()):
                                for f in usage.FIELDS:
                                    session_tokens[f] += turn[f]
                                today = usage.record(tools.store, turn)
                                await send_json({"type": "usage", "turn": usage.summary(turn),
                                                 "session": usage.summary(session_tokens), "today": today})
                        if msg.tool_call:
                            responses = []
                            for fc in msg.tool_call.function_calls:
                                t0 = time.perf_counter()
                                allowed = ENGINEER_TOOL_NAMES if role == "engineer" else VOICE_TOOL_NAMES
                                result = (None if role == "engineer" else block_check(fc.name, dict(fc.args or {}))) \
                                    or dispatch(tools, fc.name, dict(fc.args or {}), allowed)
                                if fc.name == "reply_to_supervisor" and result.get("ok"):
                                    # translating into 3 languages takes seconds: don't make the engineer wait
                                    asyncio.create_task(deliver_reply(tools.store, dict(result)))
                                ms = round((time.perf_counter() - t0) * 1000, 1)
                                await send_json({"type": "tool", "name": fc.name, "args": dict(fc.args or {}),
                                                 "result": result, "ms": ms})
                                responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=result))
                            await session.send_tool_response(function_responses=responses)
                            continue
                        sc = msg.server_content
                        if not sc:
                            continue
                        if sc.input_transcription and sc.input_transcription.text:
                            heard["text"] += " " + sc.input_transcription.text
                            await send_json({"type": "transcript", "role": "user",
                                             "text": sc.input_transcription.text})
                        if sc.output_transcription and sc.output_transcription.text:
                            said["text"] += sc.output_transcription.text
                            await send_json({"type": "transcript", "role": "kural",
                                             "text": sc.output_transcription.text})
                        if sc.model_turn:
                            for part in sc.model_turn.parts or []:
                                if part.inline_data and part.inline_data.data:
                                    ms = clock.on_model_audio()
                                    if ms is not None:
                                        await send_json({"type": "latency", "ms": round(ms),
                                                         "noise": clock.room, "raw": clock.room_raw})
                                        # kept for the pilot metrics: latency with the room's noise level
                                        tools.store.insert("latency", {
                                            "ms": round(ms), "role": role,
                                            "noise_rms": clock.room if clock.room is not None else round(clock.noise),
                                            "noise_raw": clock.room_raw,
                                            "model": active_model, "lang": lang, "at": now_iso()})
                                    await ws.send_bytes(part.inline_data.data)
                        if sc.interrupted:
                            clock.on_turn_end()
                            await send_json({"type": "interrupted"})
                        if sc.turn_complete:
                            you, kural = heard["text"].strip(), said["text"].strip()
                            if you or kural:   # conversation history, so a reload or a later visit can read it
                                tools.store.insert("turns", {"actor": tools.actor, "role": role, "lang": lang,
                                                             "user": you, "kural": kural, "at": now_iso()})
                            heard["text"] = said["text"] = ""
                            clock.on_turn_end()
                            await send_json({"type": "turn_complete"})

            async def notifier() -> None:
                # Engineer decisions reach the supervisor's screen and Kural's voice straight away.
                while True:
                    ev = await inbox.get()
                    if role == "engineer":
                        continue  # the engineer's screen refreshes itself; don't talk over the engineer
                    if ev.get("to") not in (None, "all", tools.actor):
                        continue  # meant for another supervisor
                    await send_json(ev)
                    if ev.get("type") == "message_closed":
                        continue  # shown on screen only; nothing for Kural to say
                    if ev.get("type") == "engineer_reply":
                        q = f' (about: "{ev["question"]}")' if ev.get("question") else ""
                        said = ev.get(f"reply_{lang}") or ev["reply"]
                        text = f"ENGINEER REPLY: {ev['replied_by']} says: {said}{q}"
                    else:
                        word = "approved" if ev["status"] == "approved" else "rejected"
                        why = ev.get(f"comment_{lang}") or ev.get("comment")
                        note = f" Reason: {why}" if why else ""
                        text = f"SYSTEM UPDATE: {ev['decided_by']} {word} this: {ev['summary']}.{note}"
                    await session.send_client_content(
                        turns=types.Content(role="user", parts=[types.Part(text=text)]), turn_complete=True)

            if greet and role == "engineer":
                name = tools.actor.split(":", 1)[-1]
                await session.send_client_content(
                    turns=types.Content(role="user", parts=[types.Part(
                        text=f"(Engineer page opened by {name}. Greet them briefly.)")]),
                    turn_complete=True)
            elif greet:
                name = tools.actor.split(":", 1)[-1]
                await session.send_client_content(
                    turns=types.Content(role="user", parts=[types.Part(
                        text=f"(Kural app opened by supervisor {name}. Greet {name} now"
                             f" in {LANG_NAMES.get(lang, 'spoken Tamil')}.)")]),
                    turn_complete=True)

            inbox = events.subscribe()
            up = asyncio.create_task(upstream())
            down = asyncio.create_task(downstream())
            note = asyncio.create_task(notifier())
            try:
                done, pending = await asyncio.wait({up, down, note}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                events.unsubscribe(inbox)
            for t in pending:
                t.cancel()
            for t in done:
                if t.exception():
                    raise t.exception()
        finally:
            await ctx.__aexit__(None, None, None)
    except WebSocketDisconnect:
        pass
    except Exception as e:  # surface errors to the UI instead of a silent drop
        log.exception("live session failed")
        try:
            await send_json({"type": "error", "message": f"{type(e).__name__}: {e}"})
        except Exception:
            pass
    finally:
        try:
            await ws.close()
        except Exception:
            pass
