"""Runtime configuration, read from environment variables (see .env.example)."""
import os
import re
from dataclasses import dataclass
from pathlib import Path

try:  # load the project-root .env for local runs; Cloud Run uses real env vars
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
except ImportError:
    pass


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    project: str = os.getenv("GOOGLE_CLOUD_PROJECT", "")
    location: str = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    # Live API model. GA model is scheduled for discontinuation on 13 Dec 2026 —
    # check the Vertex AI model list and update this before the finale.
    # gemini-3.8-live: Google's replacement for the 2.5 native-audio model (retired 13 Dec 2026). Tested from
    # Cloud Run on 5 Dec: first spoken answer 720 ms vs 920 ms; only available in us-central1 for this project.
    live_model: str = os.getenv("GEMINI_LIVE_MODEL", "gemini-3.8-live")
    # Used automatically if the main Live model can't be opened (e.g. after Google retires it on 13 Dec 2026).
    live_fallback: str = os.getenv("GEMINI_LIVE_FALLBACK", "gemini-live-2.5-flash-native-audio")
    # Text model used by the ADK agent (Gemini Enterprise front door).
    agent_model: str = os.getenv("GEMINI_AGENT_MODEL", "gemini-3.8-flash")
    voice_name: str = os.getenv("GEMINI_VOICE", "Kore")
    # Voice activity detection tuned for noisy sites: LOW start sensitivity ignores background
    # machinery; a short silence ends the turn quickly so Kural answers fast.
    vad_start_sensitivity: str = os.getenv("VAD_START_SENSITIVITY", "LOW")
    vad_end_sensitivity: str = os.getenv("VAD_END_SENSITIVITY", "HIGH")
    vad_silence_ms: int = int(os.getenv("VAD_SILENCE_MS", "600"))
    # Token prices (USD per 1M tokens) for the usage estimate. Defaults: Gemini 3.8 Live on Vertex AI
    # (text in 0.75, audio in 3.00, text out 4.50; audio out is our estimate, Google's page doesn't list it).
    # Your Cloud Billing report is the source of truth; adjust these if Google's price page differs.
    price_in_text: float = float(os.getenv("PRICE_IN_TEXT", "0.75"))
    price_in_audio: float = float(os.getenv("PRICE_IN_AUDIO", "3"))
    price_out_text: float = float(os.getenv("PRICE_OUT_TEXT", "4.5"))
    price_out_audio: float = float(os.getenv("PRICE_OUT_AUDIO", "12"))
    usd_inr: float = float(os.getenv("USD_INR", "92.44"))   # from the credit: $100 = Rs 9,244.13
    use_firestore: bool = _bool("USE_FIRESTORE", False)
    allow_reset: bool = _bool("ALLOW_RESET", False)
    # Demo-only shared secret for the engineer approval endpoints.
    # Replace with real identity (IAP / Google sign-in) before any real pilot.
    engineer_token: str = os.getenv("ENGINEER_TOKEN", "change-me")
    site_name: str = os.getenv("SITE_NAME", "Tower Site")
    # Supervisors who can pick their name on the supervisor page.
    supervisors: tuple = tuple(n.strip() for n in re.split(r"[,;]", os.getenv("SUPERVISORS", "Murugan,Raja,Suresh"))
                               if n.strip())
    # Scripted stand-in for Gemini Live: rehearse the UI with no credentials or credits.
    fake_live: bool = _bool("KURAL_FAKE_LIVE", False)


settings = Settings()
