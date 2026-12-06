"""Kural as an ADK agent — the 'second front door' for engineers and PMs in Gemini Enterprise.

It uses the same Tools (and the same Firestore data) as the voice session, plus
engineer-only actions. Deploy it to Vertex AI Agent Engine and register it in
Gemini Enterprise (see README, "Gemini Enterprise").

Local test:  adk web   (run from the backend/ folder, with GOOGLE_* env vars set)
"""
from __future__ import annotations

from google.adk.agents import Agent

from .config import settings
from .store import make_store
from .tools import Tools

_store = make_store()


def _tools(actor: str = "engineer") -> Tools:
    return Tools(_store, actor=actor)


def daily_report(day: str = "") -> dict:
    """Summarise a day's material receipts, progress, incidents and pending approvals. day is YYYY-MM-DD."""
    return _tools().daily_report(day)


def check_stock(item: str) -> dict:
    """Current stock of a material such as cement, steel, sand or bricks."""
    return _tools().check_stock(item)


def search_sop(query: str) -> dict:
    """Search site SOPs and safety rules. Cite the SOP ID in the answer."""
    return _tools().search_sop(query)


def list_pending_approvals() -> list[dict]:
    """List approvals waiting for a site engineer: safety incidents and PO variances."""
    return _store.query("approvals", status="pending")


def decide_approval(approval_id: str, decision: str, engineer_name: str, comment: str = "") -> dict:
    """Approve or reject a pending item. decision must be 'approved' or 'rejected'.
    Only call this after the engineer has explicitly confirmed the exact approval ID and decision."""
    return _tools(f"engineer:{engineer_name}").decide_approval(approval_id, decision, engineer_name, comment)


root_agent = Agent(
    name="kural",
    model=settings.agent_model,
    description="Kural: construction site assistant for materials, progress, safety incidents and approvals.",
    instruction=(
        "You help site engineers and project managers. Answer from tool results only; never invent numbers. "
        "For approvals, list the pending item, read back its summary, and ask the engineer to confirm before "
        "calling decide_approval. Safety incidents always need an explicit engineer decision. "
        "Reply in the user's language (English or Tamil)."
    ),
    tools=[daily_report, check_stock, search_sop, list_pending_approvals, decide_approval],
)
