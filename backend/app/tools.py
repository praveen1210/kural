"""Kural's tool layer: the only code that changes business records.

The same functions are exposed to:
  * the Gemini Live voice session (function calling), and
  * the ADK agent registered in Gemini Enterprise (see agent.py).

Hard rules enforced here in code (not just in the prompt):
  * Every safety incident is created as `pending_approval`. No tool can approve it;
    only a site engineer can, through the approvals API.
  * Material receipts that differ from the PO, or have no PO, raise an approval request.
  * Every write is recorded in the `audit` collection.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Callable

from . import seed
from .store import Store, now_iso

# Tamil / Tanglish / English words for common materials -> canonical item name.
ITEM_ALIASES = {
    "cement": "cement", "simenttu": "cement", "siment": "cement", "சிமெண்ட்": "cement", "சிமென்ட்": "cement",
    "steel": "steel", "kambi": "steel", "rod": "steel", "rods": "steel", "கம்பி": "steel",
    "sand": "sand", "manal": "sand", "மணல்": "sand",
    "brick": "bricks", "bricks": "bricks", "sengal": "bricks", "செங்கல்": "bricks",
}

SEVERITIES = ("minor", "major", "critical")
DUPLICATE_WINDOW_MIN = 30


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", (text or "").lower()) if len(w) > 2}


def similar(a: str, b: str) -> bool:
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) >= 0.5


def minutes_since(iso: str) -> float:
    from datetime import datetime, timezone

    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds() / 60
    except (TypeError, ValueError):
        return 1e9


def normalise_item(raw: str) -> str:
    key = raw.strip().lower()
    return ITEM_ALIASES.get(key, key)


def normalise_block(raw: str | None) -> str | None:
    if raw is None:
        return None
    m = re.search(r"([A-Za-z])\s*$", raw.strip())
    return m.group(1).upper() if m else raw.strip().upper()


NONE_WORDS = {"none", "no", "nil", "nothing", "no po", "illa", "illai", "ille", "இல்லை", "இல்ல", "-", "na", "n/a"}


def is_none_word(raw: str | None) -> bool:
    return (raw or "").strip().lower().rstrip(".") in NONE_WORDS


def normalise_po(raw: str | None) -> str:
    """'1023', 'po 1023', 'PO-1023' -> 'PO-1023'."""
    digits = re.sub(r"\D", "", raw or "")
    return f"PO-{digits}" if digits else (raw or "").strip().upper()


def heard_blocks(text: str) -> set[str]:
    """Block letters the supervisor clearly said in the transcript ('Block D', 'பிளாக் D')."""
    return {m.upper() for m in re.findall(r"(?:\bblock|பிளாக்)\s*-?\s*([a-hA-H])(?![A-Za-z])", text or "", re.I)}


class Tools:
    def __init__(self, store: Store, actor: str = "supervisor") -> None:
        self.store = store
        self.actor = actor

    # ---------- helpers ----------
    def _audit(self, action: str, details: dict) -> None:
        self.store.insert("audit", {"at": now_iso(), "actor": self.actor, "action": action, "details": details})

    def _attach_photo(self, coll: str, ref_id: str, photo_id: str) -> None:
        """Link a site photo to a record and to its approval card (the engineer sees it)."""
        pid = (photo_id or "").strip().upper()
        if not pid or self.store.get("photos", pid) is None:
            return
        self.store.update(coll, ref_id, {"photo_id": pid})
        for a in self.store.query("approvals", ref_id=ref_id):
            self.store.update("approvals", a["id"], {"photo_id": pid})
        self.store.update("photos", pid, {"ref_id": ref_id})

    def _request_approval(self, kind: str, ref_id: str, summary: str) -> str:
        approval_id = self.store.insert("approvals", {
            "kind": kind, "ref_id": ref_id, "summary": summary, "status": "pending",
            "requested_by": self.actor, "requested_at": now_iso(),
        })
        self._audit("approval_requested", {"approval_id": approval_id, "kind": kind, "ref_id": ref_id})
        return approval_id

    # ---------- tools ----------
    def log_material(self, item: str, quantity: float, block: str, unit: str = "", po_id: str = "",
                     supplier: str = "", additional: bool = False, photo_id: str = "") -> dict:
        """Record a material delivery, update stock and compare against the purchase order."""
        if quantity is None or quantity <= 0:
            return {"ok": False, "error": "quantity must be a positive number", "ask_user": "How many were received?"}
        item_n = normalise_item(item)
        block_n = normalise_block(block)
        if not block_n:
            return {"ok": False, "error": "block missing", "ask_user": "Which block was it delivered to?"}
        if not additional:
            for r in self.store.query("receipts", item=item_n, block=block_n):
                if float(r["quantity"]) == float(quantity) and minutes_since(r["received_at"]) < DUPLICATE_WINDOW_MIN:
                    return {"ok": True, "duplicate": True, "receipt_id": r["id"], "item": item_n,
                            "quantity": quantity, "block": block_n,
                            "ask_user": f"{quantity:g} {item_n} for Block {block_n} was already saved a few minutes "
                                        f"ago ({r['id']}). Is this a new, separate delivery?",
                            "note": "NOT saved again. Only if they say it is a new delivery, save it again as an "
                                    "additional delivery."}

        open_pos = [p for p in self.store.query("purchase_orders", item=item_n, block=block_n)
                    if p["qty_received"] < p["qty_ordered"]]
        if not po_id and not supplier:
            hint = f" (open PO for this: {open_pos[0]['po_id']}, {open_pos[0]['qty_ordered']:g} {open_pos[0]['unit']})" \
                if open_pos else ""
            return {"ok": False, "error": "PO number or supplier missing", "saved": False,
                    "ask_user": f"What is the PO number? If there is no PO, which supplier sent it?{hint}"}
        no_po = is_none_word(po_id)
        if no_po and (not supplier or is_none_word(supplier)):
            return {"ok": False, "error": "supplier missing", "saved": False,
                    "ask_user": "No PO. Which supplier sent it?"}

        po, unknown_po = None, ""
        if po_id and not no_po:
            po = self.store.get("purchase_orders", normalise_po(po_id))
            if po is None:
                unknown_po = normalise_po(po_id)
        elif not no_po:
            pos = self.store.query("purchase_orders", item=item_n, block=block_n)
            # Supplier given without a PO number: prefer an open PO; if all are fully received, match the latest
            # one so the excess is flagged.
            po = open_pos[0] if open_pos else (sorted(pos, key=lambda p: p["po_id"])[-1] if pos else None)

        receipt = {"item": item_n, "quantity": quantity, "unit": unit or (po or {}).get("unit", ""),
                   "block": block_n, "supplier": supplier or (po or {}).get("supplier", ""),
                   "po_id": (po or {}).get("po_id") or unknown_po or None, "received_at": now_iso(),
                   "reported_by": self.actor}
        receipt_id = self.store.insert("receipts", receipt)
        self._attach_photo("receipts", receipt_id, photo_id)

        stock = self.store.get("stock", item_n)
        if stock:
            self.store.update("stock", item_n, {"qty": stock["qty"] + quantity})
        else:
            self.store.insert("stock", {"item": item_n, "qty": quantity}, item_n)

        result: dict[str, Any] = {"ok": True, "receipt_id": receipt_id, "item": item_n, "quantity": quantity,
                                  "block": block_n, "po_id": receipt["po_id"], "flags": []}
        if unknown_po:
            summary = (f"{quantity:g} {item_n} received at Block {block_n} against {unknown_po}, "
                       f"which is not in the PO list")
            approval = self._request_approval("material_unknown_po", receipt_id, summary)
            result["flags"].append({"type": "unknown_po", "approval_id": approval})
            result["summary"] = summary
        elif po is None:
            summary = (f"{quantity:g} {item_n} received at Block {block_n} with no purchase order"
                       + (f" (supplier: {receipt['supplier']})" if receipt["supplier"] else ""))
            approval = self._request_approval("material_no_po", receipt_id, summary)
            result["flags"].append({"type": "no_po", "approval_id": approval})
            result["summary"] = summary
        else:
            received = po["qty_received"] + quantity
            self.store.update("purchase_orders", po["po_id"], {"qty_received": received})
            variance = received - po["qty_ordered"]
            result["po_expected"] = po["qty_ordered"]
            result["po_received_total"] = received
            if variance != 0:
                word = "excess" if variance > 0 else "short"
                summary = (f"{po['po_id']}: {abs(variance):g} {po['unit']} {word} of {item_n} at Block {block_n} "
                           f"(ordered {po['qty_ordered']:g}, received {received:g})")
                approval = self._request_approval("material_variance", receipt_id, summary)
                result["flags"].append({"type": f"po_{word}", "variance": variance, "approval_id": approval})
                result["summary"] = summary
        self._attach_photo("receipts", receipt_id, photo_id)   # again: the approval exists now
        if photo_id:
            result["photo_id"] = photo_id.strip().upper()
        self._audit("log_material", {"receipt_id": receipt_id, **{k: result[k] for k in ("item", "quantity", "block")}})
        return result

    def check_stock(self, item: str) -> dict:
        """Current stock level for one material."""
        item_n = normalise_item(item)
        stock = self.store.get("stock", item_n)
        return {"ok": True, "item": item_n, "qty": stock["qty"] if stock else 0}

    def update_progress(self, block: str, floor: str = "", activity: str = "", status: str = "",
                        percent_complete: float = -1, notes: str = "", pending_work: str | None = None,
                        photo_id: str = "") -> dict:
        """Update the progress of an activity (e.g. concreting) on a block. Asks for pending work first."""
        if not normalise_block(block):
            return {"ok": False, "saved": False, "error": "block missing", "ask_user": "Which block?"}
        if not (activity or "").strip():
            return {"ok": False, "saved": False, "error": "activity missing", "ask_user": "Which work is this?"}
        percent_complete = -1 if percent_complete is None else float(percent_complete)
        status_n = (status or "").strip().lower().replace(" ", "_")
        if not status_n:
            status_n = ("completed" if percent_complete >= 100 else
                        "in_progress" if percent_complete > 0 else "")
        if status_n not in {"not_started", "in_progress", "completed", "on_hold"}:
            return {"ok": False, "saved": False, "error": f"unknown status '{status}'",
                    "ask_user": "Is it started, in progress, completed or on hold?"}
        if status_n == "completed":
            percent_complete = 100
        if status_n in {"in_progress", "on_hold"} and pending_work is None:
            return {"ok": False, "saved": False, "error": "pending work not asked yet",
                    "ask_user": "Any pending activities for this work (for example curing or finishing)?"}
        pending = "none" if is_none_word(pending_work) else (pending_work or "").strip()
        floor = "" if floor is None else str(floor)
        for p in self.store.query("progress", block=normalise_block(block), floor=str(floor), status=status_n):
            if similar(p["activity"], activity) and minutes_since(p["updated_at"]) < DUPLICATE_WINDOW_MIN:
                return {"ok": True, "duplicate": True, "progress_id": p["id"], "block": p["block"], "floor": p["floor"],
                        "activity": p["activity"], "status": status_n, "note": "Already recorded; NOT saved again."}
        doc = {"block": normalise_block(block), "floor": str(floor), "activity": activity.strip().lower(),
               "status": status_n, "percent_complete": percent_complete if percent_complete >= 0 else None,
               "pending_work": pending, "notes": notes, "updated_at": now_iso(), "reported_by": self.actor}
        pid = self.store.insert("progress", doc)
        self._attach_photo("progress", pid, photo_id)
        self._audit("update_progress", {"progress_id": pid, "block": doc["block"], "activity": doc["activity"],
                                        "status": status_n})
        return {"ok": True, "progress_id": pid,
                **{k: doc[k] for k in ("block", "floor", "activity", "status", "percent_complete", "pending_work")}}

    def raise_incident(self, description: str, block: str, severity: str = "minor", floor: str = "",
                       injured_count: int = 0, first_aid_given: bool = False, photo_id: str = "") -> dict:
        """Report a safety incident. Always goes to the site engineer for approval; never auto-approved."""
        sev = severity.strip().lower()
        if sev not in SEVERITIES:
            sev = "major"  # unknown severity is treated conservatively
        for inc in self.store.query("incidents", block=normalise_block(block)):
            if similar(inc["description"], description) and minutes_since(inc["reported_at"]) < DUPLICATE_WINDOW_MIN:
                if SEVERITIES.index(sev) > SEVERITIES.index(inc["severity"]):  # same incident, now more serious
                    self.store.update("incidents", inc["id"], {"severity": sev})
                    self._audit("incident_severity_raised", {"incident_id": inc["id"], "severity": sev})
                return {"ok": True, "duplicate": True, "incident_id": inc["id"], "status": inc["status"],
                        "severity": max(sev, inc["severity"], key=SEVERITIES.index),
                        "note": "This incident is already reported; NOT created again."}
        doc = {"description": description, "block": normalise_block(block), "floor": str(floor),
               "severity": sev, "injured_count": int(injured_count), "first_aid_given": bool(first_aid_given),
               "status": "pending_approval", "reported_by": self.actor, "reported_at": now_iso()}
        iid = self.store.insert("incidents", doc)
        summary = f"{sev.title()} incident at Block {doc['block']}: {description}"
        approval = self._request_approval("safety_incident", iid, summary)
        self._attach_photo("incidents", iid, photo_id)
        self._audit("raise_incident", {"incident_id": iid, "severity": sev})
        out = {"ok": True, "incident_id": iid, "status": "pending_approval", "approval_id": approval,
               "photo_id": self.store.get("incidents", iid).get("photo_id"),
               "summary": summary, "note": "Sent to the site engineer for mandatory approval."}
        if sev == "critical":
            out["urgent_instruction"] = "Tell the supervisor to call 108 and stop work in the area now."
        return out

    def request_resource(self, resource: str, block: str, quantity: float = 1, reason: str = "",
                         urgency: str = "normal") -> dict:
        """Ask the site engineer for equipment, vehicles or people (JCB, crane, replacement worker...)."""
        block_n = normalise_block(block)
        if not block_n:
            return {"ok": False, "error": "block missing", "ask_user": "Which block needs it?"}
        for r in self.store.query("resource_requests", block=block_n):
            if similar(r["resource"], resource) and minutes_since(r["requested_at"]) < DUPLICATE_WINDOW_MIN:
                return {"ok": True, "duplicate": True, "request_id": r["id"], "status": r["status"],
                        "note": "Already requested; NOT created again."}
        urg = urgency if urgency in {"normal", "urgent"} else "normal"
        doc = {"resource": resource, "quantity": quantity, "block": block_n, "reason": reason, "urgency": urg,
               "status": "pending_approval", "requested_by": self.actor, "requested_at": now_iso()}
        rid = self.store.insert("resource_requests", doc)
        summary = (f"{'URGENT: ' if urg == 'urgent' else ''}{quantity:g} × {resource} needed at Block {block_n}"
                   + (f" ({reason})" if reason else ""))
        approval = self._request_approval("resource_request", rid, summary)
        self._audit("request_resource", {"request_id": rid, "resource": resource})
        return {"ok": True, "request_id": rid, "status": "pending_approval", "approval_id": approval,
                "summary": summary, "note": "Sent to the site engineer."}

    CORRECTABLE = {
        "incidents": {"block", "floor", "severity", "description", "injured_count", "photo_id"},
        "resource_requests": {"block", "resource", "quantity", "reason", "urgency", "photo_id"},
        "progress": {"block", "floor", "activity", "status", "percent_complete", "pending_work", "photo_id"},
        "receipts": {"block", "quantity", "supplier", "unit", "po_id", "photo_id"},
    }
    PREFIX = {"INC": "incidents", "RES": "resource_requests", "PRO": "progress", "REC": "receipts"}

    def correct_record(self, record_id: str, field: str, value: str) -> dict:
        """Fix one detail of a record saved earlier (e.g. wrong block). Only while it is still pending."""
        coll = self.PREFIX.get(record_id.split("-")[0].upper())
        rec = self.store.get(coll, record_id) if coll else None
        if rec is None:
            return {"ok": False, "error": f"no record {record_id}", "ask_user": "Which entry should I change?"}
        field = {"qty": "quantity", "count": "quantity", "number": "quantity", "bags": "quantity",
                 "pending": "pending_work", "pending_activities": "pending_work", "percent": "percent_complete",
                 "location": "block", "photo": "photo_id"}.get(field.strip().lower(), field.strip().lower())
        if field not in self.CORRECTABLE[coll]:
            return {"ok": False, "error": f"'{field}' cannot be changed for this record",
                    "ask_user": "I can't change that detail here. Tell the engineer, or report it again."}
        decided = [a for a in self.store.query("approvals", ref_id=record_id) if a["status"] != "pending"]
        if rec.get("status") in {"approved", "rejected"} or decided:
            return {"ok": False, "error": "already decided by the engineer; report it again as a new entry instead"}
        if field == "photo_id":
            if self.store.get("photos", str(value).strip().upper()) is None:
                return {"ok": False, "error": f"no photo {value}", "ask_user": "Which photo? Take it again."}
            self._attach_photo(coll, record_id, str(value))
            return {"ok": True, "record_id": record_id, "field": "photo_id", "old": rec.get("photo_id"),
                    "new": str(value).strip().upper(), "note": "Photo attached. The engineer sees it on the card."}
        if field == "block":
            value = normalise_block(value)
        if field == "po_id":
            value = normalise_po(value)
        if field == "severity":
            value = value.strip().lower() if value.strip().lower() in SEVERITIES else "major"
        if field in {"quantity", "injured_count", "percent_complete"}:
            try:
                value = float(re.sub(r"[^0-9.]", "", str(value)))
            except ValueError:
                return {"ok": False, "error": "number expected", "ask_user": "What is the correct number?"}
            if field == "quantity" and value <= 0:
                return {"ok": False, "error": "number expected", "ask_user": "What is the correct number?"}
        old = rec.get(field)
        if coll == "receipts" and field == "quantity":
            return self._correct_receipt_quantity(rec, record_id, float(old), value)
        self.store.update(coll, record_id, {field: value})
        # keep the engineer's approval card in step with the record
        for a in self.store.query("approvals", ref_id=record_id, status="pending"):
            summary = a["summary"]
            if old is not None and str(old) in summary:
                summary = summary.replace(f"Block {old}" if field == "block" else str(old),
                                          f"Block {value}" if field == "block" else str(value))
            else:
                summary = f"{summary} [corrected: {field} = {value}]"
            self.store.update("approvals", a["id"], {"summary": summary})
        self._audit("correct_record", {"record_id": record_id, "field": field, "old": old, "new": value})
        return {"ok": True, "record_id": record_id, "field": field, "old": old, "new": value,
                "note": "Corrected. The engineer sees the updated details."}

    def _correct_receipt_quantity(self, rec: dict, record_id: str, old: float, new: float) -> dict:
        """Change a delivery's quantity and keep stock, the PO total and the engineer's card in step."""
        delta = new - old
        self.store.update("receipts", record_id, {"quantity": new})
        stock = self.store.get("stock", rec["item"])
        if stock:
            self.store.update("stock", rec["item"], {"qty": stock["qty"] + delta})
        out = {"ok": True, "record_id": record_id, "field": "quantity", "old": old, "new": new, "flags": []}
        po = self.store.get("purchase_orders", rec["po_id"]) if rec.get("po_id") else None
        pending = self.store.query("approvals", ref_id=record_id, status="pending")
        summary = None
        if po:
            received = po["qty_received"] + delta
            self.store.update("purchase_orders", po["po_id"], {"qty_received": received})
            variance = received - po["qty_ordered"]
            out.update(po_expected=po["qty_ordered"], po_received_total=received)
            if variance:
                word = "excess" if variance > 0 else "short"
                summary = (f"{po['po_id']}: {abs(variance):g} {po['unit']} {word} of {rec['item']} at Block "
                           f"{rec['block']} (ordered {po['qty_ordered']:g}, received {received:g})")
                out["flags"].append({"type": f"po_{word}", "variance": variance})
            elif pending:
                summary = (f"{po['po_id']}: corrected to {new:g}, now matches the PO "
                           f"(ordered {po['qty_ordered']:g}, received {received:g})")
        elif pending:
            summary = pending[0]["summary"].replace(f"{old:g} ", f"{new:g} ", 1)
        if summary:
            if pending:
                for a in pending:
                    self.store.update("approvals", a["id"], {"summary": summary})
            else:
                kind = "material_variance" if po else "material_no_po"
                out["flags"][-1]["approval_id"] = self._request_approval(kind, record_id, summary)
            out["summary"] = summary
        self._audit("correct_record", {"record_id": record_id, "field": "quantity", "old": old, "new": new})
        out["note"] = "Corrected. Stock, the PO total and the engineer's card are updated."
        return out

    def send_to_engineer(self, message: str, block: str = "", kind: str = "info") -> dict:
        """Pass a question or site information to the site engineer (anything that isn't a delivery, progress,
        incident or resource request: delays, prices, brand questions, PO follow-ups...)."""
        text = (message or "").strip()
        if not text:
            return {"ok": False, "saved": False, "error": "empty", "ask_user": "What should I tell the engineer?"}
        for m in self.store.query("messages", status="open"):
            if similar(m["text"], text) and minutes_since(m["sent_at"]) < DUPLICATE_WINDOW_MIN:
                return {"ok": True, "duplicate": True, "message_id": m["id"],
                        "note": "Already sent to the engineer; NOT sent again."}
        kind = kind if kind in {"question", "info"} else "info"
        doc = {"text": text, "block": normalise_block(block) if block else "", "kind": kind, "status": "open",
               "from": self.actor, "sent_at": now_iso()}
        mid = self.store.insert("messages", doc)
        self._audit("send_to_engineer", {"message_id": mid, "kind": kind})
        return {"ok": True, "message_id": mid, "kind": kind, "text": text,
                "note": "Sent to the site engineer. Their reply will come to this app."}

    def reply_to_supervisor(self, text: str, message_id: str = "", supervisor: str = "") -> dict:
        """Engineer's reply or instruction to the supervisor (not an approval decision)."""
        text = (text or "").strip()
        if not text:
            return {"ok": False, "error": "empty reply", "ask_user": "What should I tell the supervisor?"}
        engineer = self.actor.split(":", 1)[-1]
        if not message_id:
            # The agent sometimes answers without the ID. If it is clearly the answer to one open question
            # (one open question overall, or one from the named supervisor), link it so the question closes.
            open_msgs = self.store.query("messages", status="open")
            if supervisor.strip():
                open_msgs = [m for m in open_msgs if m.get("from") == f"supervisor:{supervisor.strip().title()}"]
            questions = [m for m in open_msgs if m.get("kind") == "question"]
            pick = questions if questions else open_msgs if supervisor.strip() else []
            if len(pick) == 1:
                message_id = pick[0]["id"]
        if message_id:
            m = self.store.get("messages", message_id)
            if m is None:
                return {"ok": False, "error": f"no message {message_id}"}
            self.store.update("messages", message_id, {"status": "answered", "reply": text, "replied_by": engineer,
                                                       "replied_at": now_iso()})
            question, to = m["text"], m.get("from", "all")
        else:
            to = f"supervisor:{supervisor.strip().title()}" if supervisor.strip() else "all"
            message_id = self.store.insert("messages", {"text": "", "kind": "instruction", "status": "answered",
                                                        "from": self.actor, "to": to, "sent_at": now_iso(), "reply": text,
                                                        "replied_by": engineer, "replied_at": now_iso()})
            question = ""
        self._audit("reply_to_supervisor", {"message_id": message_id})
        return {"ok": True, "message_id": message_id, "question": question, "reply": text, "replied_by": engineer,
                "to": to}

    def close_message(self, message_id: str) -> dict:
        """Engineer: mark a supervisor's message as seen/handled without a written reply."""
        m = self.store.get("messages", (message_id or "").strip().upper())
        if m is None:
            return {"ok": False, "error": f"no message {message_id}"}
        engineer = self.actor.split(":", 1)[-1]
        self.store.update("messages", m["id"], {"status": "closed", "closed_by": engineer, "closed_at": now_iso()})
        self._audit("close_message", {"message_id": m["id"]})
        return {"ok": True, "message_id": m["id"]}

    def prepare_rejection(self, approval_id: str, reason: str) -> dict:
        """Engineer agent: fill in the rejection reason on a card. It does NOT reject; the engineer taps to confirm."""
        appr = self.store.get("approvals", (approval_id or "").strip().upper())
        if appr is None:
            return {"ok": False, "error": f"no approval {approval_id}", "ask_user": "Which card? Say its APP number."}
        if appr["status"] != "pending":
            return {"ok": False, "error": f"already {appr['status']}"}
        if not (reason or "").strip():
            return {"ok": False, "error": "reason missing", "ask_user": "What is the reason for rejecting it?"}
        return {"ok": True, "approval_id": appr["id"], "reason": reason.strip(), "summary": appr["summary"],
                "note": "Reason filled in on the card. NOT rejected yet: the engineer must tap "
                        "'Reject with this reason' to confirm."}

    def list_pending(self) -> dict:
        """Engineer: everything waiting for a decision, with details, plus unanswered supervisor messages."""
        items = []
        for a in sorted(self.store.query("approvals", status="pending"), key=lambda a: a.get("requested_at", "")):
            items.append({"approval_id": a["id"], "ref_id": a["ref_id"], "kind": a["kind"], "summary": a["summary"],
                          "reported_by": a.get("requested_by", "").split(":", 1)[-1],
                          "reported_at": a.get("requested_at")})
        msgs = [{"message_id": m["id"], "text": m["text"], "kind": m["kind"], "block": m.get("block"),
                 "from": m.get("from", "").split(":", 1)[-1], "sent_at": m["sent_at"]}
                for m in self.store.query("messages", status="open")]
        return {"ok": True, "pending_count": len(items), "pending": items[-15:], "open_messages": msgs[-10:]}

    def open_item(self, item_id: str) -> dict:
        """Engineer agent: open one card on the engineer's screen (by APP-, INC-, REC-, RES-, PRO- or MES- ID)."""
        iid = (item_id or "").strip().upper()
        if iid.startswith("MES-"):
            m = self.store.get("messages", iid)
            return ({"ok": True, "target": iid, "summary": m.get("text") or m.get("reply", "")} if m else
                    {"ok": False, "error": f"no message {iid}", "ask_user": "Which message?"})
        appr = self.store.get("approvals", iid) if iid.startswith("APP-") else None
        if appr is None:
            found = sorted(self.store.query("approvals", ref_id=iid), key=lambda a: a.get("requested_at", ""))
            appr = found[-1] if found else None
        if appr is None:
            return {"ok": False, "error": f"no card for {iid}",
                    "ask_user": "I can't find that one. Call list_pending to find its ID."}
        return {"ok": True, "target": appr["id"], "status": appr["status"], "summary": appr["summary"],
                "note": "It is now open and highlighted on the engineer's screen."}

    def show_list(self, filter: str = "all") -> dict:  # noqa: A002
        """Engineer agent: filter the engineer's screen (all, safety, material, resource, messages, decided)."""
        f = (filter or "all").strip().lower()
        f = {"incidents": "safety", "safety incidents": "safety", "materials": "material", "po": "material",
             "resources": "resource", "requests": "resource", "history": "decided"}.get(f, f)
        if f not in {"all", "safety", "material", "resource", "messages", "decided"}:
            f = "all"
        return {"ok": True, "filter": f}

    def get_details(self, ref_id: str) -> dict:
        """Engineer: full details of one record (INC-, REC-, RES-, PRO-, APP- or MES- ID)."""
        rid = (ref_id or "").strip().upper()
        prefix = rid.split("-")[0]
        coll = {**self.PREFIX, "APP": "approvals", "MES": "messages"}.get(prefix)
        rec = self.store.get(coll, rid) if coll else None
        if rec is None:
            return {"ok": False, "error": f"no record {rid}", "ask_user": "Which item? Say its number."}
        approvals = self.store.query("approvals", ref_id=rid) if coll not in {"approvals", "messages"} else []
        return {"ok": True, "record": rec, "approvals": approvals}

    # ---------- older items: "what happened to my JCB request?" ----------
    def _items(self, days: int) -> list[dict]:
        """Every reported item from the last `days` days with its current status, newest first."""
        from datetime import date, timedelta

        since = (date.today() - timedelta(days=max(1, min(int(days or 7), 31)) - 1)).isoformat()
        by_ref: dict[str, dict] = {}
        for a in sorted(self.store.query("approvals"), key=lambda a: a.get("requested_at", "")):
            by_ref[a["ref_id"]] = a
        out = []
        sources = [("receipts", "delivery", "received_at", "reported_by"),
                   ("incidents", "safety incident", "reported_at", "reported_by"),
                   ("resource_requests", "resource request", "requested_at", "requested_by"),
                   ("progress", "progress", "updated_at", "reported_by")]
        for coll, kind, at, who in sources:
            for r in self.store.query(coll):
                if (r.get(at) or "") < since:
                    continue
                a = by_ref.get(r["id"])
                summary = (a or {}).get("summary") or r.get("description") or (
                    f"{r.get('quantity', '')} {r.get('item') or r.get('resource') or r.get('activity', '')} "
                    f"at Block {r.get('block', '')}").strip()
                out.append({"id": r["id"], "approval_id": (a or {}).get("id"), "type": kind, "summary": summary,
                            "by": (r.get(who) or "").split(":", 1)[-1], "at": r.get(at),
                            "status": (a or {}).get("status") or ("saved" if kind == "progress" else "ok"),
                            "decided_by": (a or {}).get("decided_by"), "reason": (a or {}).get("comment") or None,
                            "pending_work": r.get("pending_work")})
        for m in self.store.query("messages"):
            if (m.get("sent_at") or "") < since:
                continue
            if not m.get("text"):   # an instruction the engineer sent on their own
                out.append({"id": m["id"], "type": "engineer instruction", "summary": m.get("reply", ""),
                            "by": (m.get("replied_by") or ""), "to": (m.get("to") or "all").split(":", 1)[-1],
                            "at": m["sent_at"], "status": "sent"})
                continue
            out.append({"id": m["id"], "type": "message", "summary": m.get("text") or "(engineer instruction)",
                        "by": (m.get("from") or "").split(":", 1)[-1], "at": m["sent_at"], "status": m["status"],
                        "reply": m.get("reply"), "decided_by": m.get("replied_by") or m.get("closed_by")})
        return sorted(out, key=lambda x: x.get("at") or "", reverse=True)

    def my_reports(self, kind: str = "all", days: int = 7, text: str = "") -> dict:
        """Supervisor: their own earlier reports and what happened to each (approved, rejected + reason, reply)."""
        me = self.actor.split(":", 1)[-1]
        items = [i for i in self._items(days) if i["by"] == me
                 or (i["type"] == "engineer instruction" and i.get("to", "all").lower() in ("all", me.lower()))]
        k = (kind or "all").lower()
        if k != "all":
            items = [i for i in items if k.split()[0] in i["type"] or (k == "message" and "instruction" in i["type"])]
        if text:
            words = [w for w in text.lower().split() if len(w) > 2]
            items = [i for i in items if any(w in i["summary"].lower() for w in words)] or items
        return {"ok": True, "count": len(items), "items": items[:12]}

    def find_items(self, text: str = "", supervisor: str = "", status: str = "any", days: int = 7) -> dict:
        """Engineer: search everything reported in the last days, decided or not, with replies and reasons."""
        items = self._items(days)
        if supervisor:
            items = [i for i in items if i["by"].lower() == supervisor.strip().lower()]
        st = (status or "any").lower()
        if st != "any":
            items = [i for i in items if i["status"] == st or (st == "open" and i["status"] in ("pending", "open"))]
        if text:
            words = [w for w in text.lower().split() if len(w) > 2]
            hits = [i for i in items if any(w in (i["summary"] + " " + i["type"]).lower() for w in words)]
            items = hits or items
        return {"ok": True, "count": len(items), "items": items[:15]}

    def end_conversation(self) -> dict:
        """The user said stop / close / bye: say one short goodbye; the app then closes the mic."""
        return {"ok": True, "note": "Say a very short goodbye (a few words) in the user's language. The app closes "
                                    "the microphone after you finish."}

    def search_sop(self, query: str) -> dict:
        """Look up site SOPs and safety rules. Returns the best matching passages with their IDs."""
        terms = {t for t in re.findall(r"\w+", query.lower()) if len(t) > 2}
        scored = []
        for sop in seed.SOPS:
            hay = (sop["title"] + " " + sop["text"]).lower()
            score = sum(hay.count(t) for t in terms)
            if score:
                scored.append((score, sop))
        scored.sort(key=lambda x: -x[0])
        return {"ok": True, "results": [{"id": s["id"], "title": s["title"], "text": s["text"]}
                                        for _, s in scored[:2]]}

    def check_status(self, kind: str = "all") -> dict:
        """Latest status of today's safety incidents and approval requests (pending, approved, rejected)."""
        today = date.today().isoformat()
        approvals = [a for a in self.store.query("approvals") if a.get("requested_at", "").startswith(today)]
        if kind == "safety":
            approvals = [a for a in approvals if a["kind"] == "safety_incident"]
        elif kind == "material":
            approvals = [a for a in approvals if a["kind"].startswith("material")]
        elif kind == "resource":
            approvals = [a for a in approvals if a["kind"] == "resource_request"]
        approvals.sort(key=lambda a: a.get("requested_at", ""), reverse=True)
        items = [{"approval_id": a["id"], "ref_id": a["ref_id"], "kind": a["kind"], "summary": a["summary"],
                  "status": a["status"], "decided_by": a.get("decided_by"), "decided_at": a.get("decided_at"),
                  "comment": a.get("comment") or None} for a in approvals[:10]]
        return {"ok": True, "items": items,
                "pending": sum(1 for i in items if i["status"] == "pending")}

    def daily_report(self, day: str = "") -> dict:
        """Summarise today's receipts, progress updates, incidents and pending approvals."""
        d = day or date.today().isoformat()
        receipts = [r for r in self.store.query("receipts") if r["received_at"].startswith(d)]
        progress = [p for p in self.store.query("progress") if p["updated_at"].startswith(d)]
        incidents = [i for i in self.store.query("incidents") if i["reported_at"].startswith(d)]
        requests = [r for r in self.store.query("resource_requests") if r["requested_at"].startswith(d)]
        pending = self.store.query("approvals", status="pending")
        decided = [a for a in self.store.query("approvals") if (a.get("decided_at") or "").startswith(d)]
        return {"ok": True, "date": d,
                "materials": [{"item": r["item"], "quantity": r["quantity"], "block": r["block"]} for r in receipts],
                "progress": [{"block": p["block"], "floor": p["floor"], "activity": p["activity"],
                              "status": p["status"]} for p in progress],
                "incidents": [{"id": i["id"], "severity": i["severity"], "status": i["status"]} for i in incidents],
                "resource_requests": [{"id": r["id"], "resource": r["resource"], "block": r["block"],
                                       "status": r["status"]} for r in requests],
                "pending_approvals": len(pending),
                "approved_today": sum(1 for a in decided if a["status"] == "approved"),
                "rejected_today": sum(1 for a in decided if a["status"] == "rejected")}

    # ---------- engineer-only (NOT exposed to the voice model) ----------
    def decide_approval(self, approval_id: str, decision: str, engineer: str, comment: str = "") -> dict:
        appr = self.store.get("approvals", approval_id)
        if appr is None:
            return {"ok": False, "error": "approval not found"}
        if appr["status"] != "pending":
            return {"ok": False, "error": f"already {appr['status']}"}
        if decision not in {"approved", "rejected"}:
            return {"ok": False, "error": "decision must be approved or rejected"}
        comment = (comment or "").strip()
        if decision == "rejected" and not comment:
            return {"ok": False, "error": "Add a reason for the rejection, so the supervisor knows what to fix."}
        self.store.update("approvals", approval_id, {"status": decision, "decided_by": engineer,
                                                     "decided_at": now_iso(), "comment": comment})
        if appr["kind"] == "safety_incident":
            self.store.update("incidents", appr["ref_id"], {"status": decision, "approved_by": engineer})
        if appr["kind"] == "resource_request":
            self.store.update("resource_requests", appr["ref_id"], {"status": decision, "approved_by": engineer})
        self._audit("decide_approval", {"approval_id": approval_id, "decision": decision, "engineer": engineer,
                                        "comment": comment})
        return {"ok": True, "approval_id": approval_id, "status": decision}


# Tools the voice model may call. decide_approval is deliberately absent.
VOICE_TOOL_NAMES = ["log_material", "check_stock", "update_progress", "raise_incident", "request_resource",
                    "correct_record", "send_to_engineer", "check_status", "my_reports", "search_sop", "daily_report",
                    "end_conversation"]
# The engineer's voice agent reads and explains; it can reply to supervisors but can NEVER approve or reject.
ENGINEER_TOOL_NAMES = ["list_pending", "get_details", "check_status", "daily_report", "check_stock", "search_sop",
                       "reply_to_supervisor", "prepare_rejection", "open_item", "show_list", "find_items",
                       "end_conversation"]

FUNCTION_DECLARATIONS: list[dict] = [
    {"name": "log_material",
     "description": "Record a material delivery at a block. Needs the PO number, or the supplier when there is no "
                    "PO; if missing it returns ask_user and saves nothing. Checks the PO and flags excess, shortage "
                    "or missing PO for engineer approval.",
     "parameters": {"type": "OBJECT", "properties": {
         "item": {"type": "STRING", "description": "Material, e.g. cement, steel, sand, bricks"},
         "quantity": {"type": "NUMBER", "description": "Quantity received"},
         "block": {"type": "STRING", "description": "Block letter, e.g. B"},
         "unit": {"type": "STRING", "description": "Unit, e.g. bags, tonnes"},
         "po_id": {"type": "STRING", "description": "PO number the supervisor said (e.g. 1023), or 'none' if they "
                                                    "said there is no PO. Leave empty if not said yet."},
         "supplier": {"type": "STRING", "description": "Supplier name, if said"},
         "additional": {"type": "BOOLEAN", "description": "true ONLY if the supervisor confirmed this is a second, "
                                                           "separate delivery of the same quantity"},
         "photo_id": {"type": "STRING", "description": "PHO- ID if the supervisor sent a photo for this"}},
         "required": ["item", "quantity", "block"]}},
    {"name": "check_stock", "description": "Get the current stock of a material.",
     "parameters": {"type": "OBJECT", "properties": {"item": {"type": "STRING"}}, "required": ["item"]}},
    {"name": "update_progress",
     "description": "Update work progress for an activity on a block. For unfinished work it needs the pending "
                    "activities; if missing it returns ask_user and saves nothing.",
     "parameters": {"type": "OBJECT", "properties": {
         "block": {"type": "STRING"}, "floor": {"type": "STRING", "description": "Floor number if said, e.g. 3"},
         "activity": {"type": "STRING", "description": "e.g. concreting, slab casting, brickwork"},
         "status": {"type": "STRING", "enum": ["not_started", "in_progress", "completed", "on_hold"]},
         "percent_complete": {"type": "NUMBER"},
         "pending_work": {"type": "STRING", "description": "What is still pending (e.g. curing and finishing), "
                                                           "or 'none'. Leave empty until the supervisor answers."},
         "notes": {"type": "STRING"}, "photo_id": {"type": "STRING", "description": "PHO- ID if the supervisor sent a photo for this"}},
         "required": ["block", "activity"]}},
    {"name": "raise_incident",
     "description": "Report a safety incident: an injury, accident, near miss or unsafe condition. Always sent to "
                    "the site engineer for approval. Do NOT use for equipment or manpower requests.",
     "parameters": {"type": "OBJECT", "properties": {
         "description": {"type": "STRING"}, "block": {"type": "STRING"}, "floor": {"type": "STRING"},
         "severity": {"type": "STRING", "enum": list(SEVERITIES)},
         "injured_count": {"type": "INTEGER"}, "first_aid_given": {"type": "BOOLEAN"}, "photo_id": {"type": "STRING", "description": "PHO- ID if the supervisor sent a photo for this"}},
         "required": ["description", "block", "severity"]}},
    {"name": "request_resource",
     "description": "Ask the site engineer for equipment, vehicles or manpower (JCB, crane, mixer, replacement "
                    "worker). Use this, not raise_incident, for needs and requests.",
     "parameters": {"type": "OBJECT", "properties": {
         "resource": {"type": "STRING", "description": "e.g. JCB, crane, replacement worker"},
         "block": {"type": "STRING"}, "quantity": {"type": "NUMBER"},
         "reason": {"type": "STRING"}, "urgency": {"type": "STRING", "enum": ["normal", "urgent"]}},
         "required": ["resource", "block"]}},
    {"name": "correct_record",
     "description": "Correct one detail of something already saved in this conversation (wrong block, floor, "
                    "severity, quantity, supplier, pending work...). For 'actually 65 not 50' use field quantity. Use the ID the earlier tool returned (INC-..., RES-..., PRO-..., REC-...). "
                    "Never say something was changed unless this tool returned ok.",
     "parameters": {"type": "OBJECT", "properties": {
         "record_id": {"type": "STRING"}, "field": {"type": "STRING"}, "value": {"type": "STRING"}},
         "required": ["record_id", "field", "value"]}},
    {"name": "send_to_engineer",
     "description": "Send a question or piece of site information to the site engineer: anything the supervisor "
                    "says that is not a delivery, progress, incident or resource request (delays, prices, brands, "
                    "PO follow-ups, visitor info). Use it whenever you would say 'I will ask the engineer'.",
     "parameters": {"type": "OBJECT", "properties": {
         "message": {"type": "STRING", "description": "The message in clear English for the engineer"},
         "block": {"type": "STRING"},
         "kind": {"type": "STRING", "enum": ["question", "info"]}},
         "required": ["message"]}},
    {"name": "my_reports",
     "description": "The supervisor's own earlier reports (last days, not only today) and what happened to each: "
                    "approved, rejected with the engineer's reason, replies to their questions, and every message "
                    "or instruction the engineer sent them or all supervisors. Use for 'what happened to my JCB "
                    "request', 'any message from the engineer', 'did the engineer reply', 'yesterday's incident'.",
     "parameters": {"type": "OBJECT", "properties": {
         "kind": {"type": "STRING", "enum": ["all", "delivery", "safety", "resource", "progress", "message"]},
         "days": {"type": "INTEGER", "description": "How many days back, default 7"},
         "text": {"type": "STRING", "description": "Words to look for, e.g. JCB, cement, Block C"}}}},
    {"name": "end_conversation",
     "description": "The user wants to stop talking: stop, close, bye, enough, that's all, நிறுத்து, போதும், "
                    "bas, band karo, aapu, chaalu. Call it, then say a very short goodbye.",
     "parameters": {"type": "OBJECT", "properties": {}}},
    {"name": "check_status",
     "description": "Get the CURRENT status of today's safety incidents and approval requests "
                    "(pending / approved / rejected, by whom). Always call this before answering any question "
                    "about approvals, incidents or what the engineer decided. Never answer from memory.",
     "parameters": {"type": "OBJECT", "properties": {
         "kind": {"type": "STRING", "enum": ["all", "safety", "material", "resource"]}}}},
    {"name": "search_sop", "description": "Search site SOPs and safety rules. Use before answering how-to "
                                          "or safety questions, and cite the SOP ID.",
     "parameters": {"type": "OBJECT", "properties": {"query": {"type": "STRING"}}, "required": ["query"]}},
    {"name": "daily_report", "description": "Summarise today's site activity and pending approvals.",
     "parameters": {"type": "OBJECT", "properties": {"day": {"type": "STRING", "description": "YYYY-MM-DD"}}}},
]


ENGINEER_DECLARATIONS: list[dict] = [
    {"name": "list_pending",
     "description": "Everything waiting for the engineer's decision (with details) and unanswered supervisor "
                    "messages. Call this first for 'what is pending', 'any incidents', 'what came today'.",
     "parameters": {"type": "OBJECT", "properties": {}}},
    {"name": "get_details", "description": "Full details of one record by its ID (INC-, REC-, RES-, PRO-, APP-, MES-).",
     "parameters": {"type": "OBJECT", "properties": {"ref_id": {"type": "STRING"}}, "required": ["ref_id"]}},
    {"name": "reply_to_supervisor",
     "description": "Send the engineer's reply or instruction to the supervisor's app (Kural speaks it to them). "
                    "Not for approving or rejecting.",
     "parameters": {"type": "OBJECT", "properties": {
         "text": {"type": "STRING"}, "message_id": {"type": "STRING", "description": "MES- ID if answering one"},
         "supervisor": {"type": "STRING", "description": "Supervisor name (Murugan, Raja, Suresh) for a direct "
                                                          "instruction; leave empty to tell everyone"}},
         "required": ["text"]}},
    {"name": "open_item",
     "description": "Open and highlight one item on the engineer's screen. Use whenever the engineer says open, "
                    "show, go to, select or 'which one is that' about an incident, delivery, request or message. "
                    "Find the ID with list_pending first if you don't have it.",
     "parameters": {"type": "OBJECT", "properties": {
         "item_id": {"type": "STRING", "description": "APP-, INC-, REC-, RES-, PRO- or MES- ID"}},
         "required": ["item_id"]}},
    {"name": "find_items",
     "description": "Search everything supervisors reported in the last days, decided or still open, with reasons "
                    "and replies. Use for older items: 'what did Raja report yesterday', 'which incidents did I "
                    "reject this week', 'status of the JCB request'.",
     "parameters": {"type": "OBJECT", "properties": {
         "text": {"type": "STRING"}, "supervisor": {"type": "STRING"},
         "status": {"type": "STRING", "enum": ["any", "pending", "approved", "rejected", "open", "answered", "closed"]},
         "days": {"type": "INTEGER"}}}},
    {"name": "end_conversation",
     "description": "The user wants to stop talking: stop, close, bye, enough, that's all, நிறுத்து, போதும், "
                    "bas, band karo, aapu, chaalu. Call it, then say a very short goodbye.",
     "parameters": {"type": "OBJECT", "properties": {}}},
    {"name": "show_list",
     "description": "Filter the engineer's screen: all, safety, material, resource, messages or decided.",
     "parameters": {"type": "OBJECT", "properties": {
         "filter": {"type": "STRING", "enum": ["all", "safety", "material", "resource", "messages", "decided"]}},
         "required": ["filter"]}},
    {"name": "prepare_rejection",
     "description": "When the engineer says why they want to reject an item, fill that reason in on its card. "
                    "This does NOT reject: the engineer confirms by tapping 'Reject with this reason'.",
     "parameters": {"type": "OBJECT", "properties": {
         "approval_id": {"type": "STRING", "description": "APP- ID of the card"},
         "reason": {"type": "STRING", "description": "The reason in clear English"}},
         "required": ["approval_id", "reason"]}},
    *[d for d in FUNCTION_DECLARATIONS if d["name"] in {"check_status", "daily_report", "check_stock", "search_sop"}],
]


def dispatch(tools: Tools, name: str, args: dict, allowed: list[str] | None = None) -> dict:
    """Run a voice tool by name with model-supplied args. Never raises; returns an error dict instead."""
    if name not in (allowed or VOICE_TOOL_NAMES):
        return {"ok": False, "error": f"tool '{name}' is not available"}
    fn: Callable[..., dict] = getattr(tools, name)
    try:
        return fn(**(args or {}))
    except TypeError as e:
        missing = re.findall(r"'(\w+)'", str(e))
        detail = ", ".join(missing) or "a detail"
        return {"ok": False, "error": f"missing {detail}",
                "ask_user": f"Ask the supervisor for the {detail} before saving."}
    except Exception as e:  # keep the voice session alive on tool bugs
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
