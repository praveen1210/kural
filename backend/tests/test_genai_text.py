"""A retired text model must not break translation, photo reading or the report summary."""
import asyncio

from app import genai_text
from app.config import settings


class FakeModels:
    def __init__(self, model_ok, calls):
        self.model_ok, self.calls = model_ok, calls

    async def generate_content(self, model, contents, config=None):
        self.calls.append(model)
        if model != self.model_ok:
            raise RuntimeError(f"404 NOT_FOUND. Publisher model {model} was not found")
        return type("R", (), {"text": "ok"})()


def test_falls_back_past_a_retired_model(monkeypatch):
    calls = []
    fake = type("C", (), {"aio": type("A", (), {"models": FakeModels("gemini-3.8-flash", calls)})()})()
    monkeypatch.setattr(genai_text, "_client", lambda location: fake)
    monkeypatch.setattr(genai_text, "_working", None)
    import dataclasses
    monkeypatch.setattr(genai_text, "settings", dataclasses.replace(settings, agent_model="gemini-2.5-flash"))
    resp = asyncio.run(genai_text.generate("hello"))
    assert resp.text == "ok" and calls[0] == "gemini-2.5-flash" and calls[-1] == "gemini-3.8-flash"
    calls.clear()
    asyncio.run(genai_text.generate("again"))
    assert calls == ["gemini-3.8-flash"]          # remembers what worked
