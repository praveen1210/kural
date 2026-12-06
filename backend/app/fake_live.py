"""Scripted stand-in for the Gemini Live API (KURAL_FAKE_LIVE=1).

Lets you rehearse the UI and run tests without credentials or credits. On the first
chunk of loud audio (or any typed text) it plays back the demo turn: a transcript,
three tool calls, a short tone as 'voice', and turn_complete.
"""
from __future__ import annotations

import asyncio
import math
import struct
from contextlib import asynccontextmanager

from google.genai import types

DEMO_USER = "Cement 40 bags vandhuchu, Block B 3rd floor slab casting mudinjiduchu, oru worker-ku chinna injury."
DEMO_REPLY = "சரி! மூன்றும் பதிவு செய்தேன். 5 மூட்டை கூடுதல், இன்ஜினியருக்கு அனுப்பினேன்."
DEMO_CALLS = [
    ("log_material", {"item": "cement", "quantity": 40, "block": "B", "unit": "bags", "po_id": "4512"}),
    ("update_progress", {"block": "B", "floor": "3", "activity": "slab casting", "status": "completed"}),
    ("raise_incident", {"description": "worker got a small injury", "block": "B", "floor": "3",
                        "severity": "minor", "injured_count": 1}),
]


def _tone(ms: int = 600, hz: int = 440) -> bytes:
    n = 24000 * ms // 1000
    return struct.pack(f"<{n}h", *(int(3000 * math.sin(2 * math.pi * hz * i / 24000)) for i in range(n)))


class FakeSession:
    def __init__(self, script_calls=None) -> None:
        self.calls = script_calls if script_calls is not None else DEMO_CALLS
        self.tool_responses: list = []
        self._trigger = asyncio.Event()
        self._speaking = False
        self._quiet_chunks = 0
        self._typed = False

    async def send_realtime_input(self, audio=None, text=None, audio_stream_end=None, **_):
        # Mimics server-side voice activity detection: respond once per utterance, after it ends.
        if text or (audio_stream_end and self._speaking):
            self._typed = bool(text)
            self._speaking = False
            self._trigger.set()
            return
        if audio is None:
            return
        data = audio.data if hasattr(audio, "data") else audio["data"]
        samples = struct.unpack(f"<{len(data) // 2}h", data[: len(data) // 2 * 2])
        loud = bool(samples) and (sum(s * s for s in samples) / len(samples)) ** 0.5 > 6000
        if loud:
            self._speaking, self._quiet_chunks = True, 0
        elif self._speaking:
            self._quiet_chunks += 1
            if self._quiet_chunks >= 8:  # ~320 ms of quiet ends the utterance
                self._speaking = False
                self._trigger.set()

    async def send_client_content(self, turns=None, turn_complete=True):
        self.client_turns = getattr(self, "client_turns", []) + [turns]

    async def send_tool_response(self, function_responses):
        self.tool_responses.extend(function_responses)

    async def receive(self):
        await self._trigger.wait()
        self._trigger.clear()
        await asyncio.sleep(0.15)  # simulated model thinking time
        if not self._typed:  # typed text is already on screen; only invent a transcript for speech
            yield types.LiveServerMessage(server_content=types.LiveServerContent(
                input_transcription=types.Transcription(text=f"[demo] {DEMO_USER}")))
        yield types.LiveServerMessage(tool_call=types.LiveServerToolCall(function_calls=[
            types.FunctionCall(id=f"c{i}", name=n, args=a) for i, (n, a) in enumerate(self.calls)]))
        yield types.LiveServerMessage(server_content=types.LiveServerContent(
            model_turn=types.Content(role="model", parts=[types.Part(inline_data=types.Blob(
                data=_tone(), mime_type="audio/pcm;rate=24000"))]),
            output_transcription=types.Transcription(text=DEMO_REPLY)))
        yield types.LiveServerMessage(server_content=types.LiveServerContent(turn_complete=True),
                                      usage_metadata=types.UsageMetadata(
            prompt_token_count=1200, response_token_count=300,
            prompt_tokens_details=[types.ModalityTokenCount(modality="AUDIO", token_count=900),
                                   types.ModalityTokenCount(modality="TEXT", token_count=300)],
            response_tokens_details=[types.ModalityTokenCount(modality="AUDIO", token_count=300)]))


class FakeClient:
    def __init__(self, session: FakeSession | None = None) -> None:
        sess = session

        @asynccontextmanager
        async def connect(model, config):
            assert config.tools and config.system_instruction
            yield sess or FakeSession()

        self.aio = type("aio", (), {"live": type("live", (), {"connect": staticmethod(connect)})()})()
