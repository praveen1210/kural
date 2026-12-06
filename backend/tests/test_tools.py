import pytest

from app.store import MemoryStore
from app.tools import FUNCTION_DECLARATIONS, VOICE_TOOL_NAMES, Tools, dispatch


@pytest.fixture
def tools():
    return Tools(MemoryStore(), actor="supervisor:test")


def test_demo_sentence_flow(tools):
    """'Cement 40 bags vandhuchu, Block B 3rd floor slab casting mudinjiduchu, oru worker-ku chinna injury.'"""
    m = tools.log_material("cement", 40, "Block B", unit="bags", supplier="Ramco")
    assert m["ok"] and m["po_id"] == "PO-4512" and m["po_expected"] == 35
    assert m["flags"][0]["type"] == "po_excess" and m["flags"][0]["variance"] == 5

    p = tools.update_progress("B", "3", "slab casting", "completed")
    assert p["ok"] and p["status"] == "completed"

    i = tools.raise_incident("worker got a small cut on hand", "B", "minor", floor="3", injured_count=1,
                             first_aid_given=True)
    assert i["status"] == "pending_approval"

    pending = tools.store.query("approvals", status="pending")
    assert {a["kind"] for a in pending} == {"material_variance", "safety_incident"}
    assert tools.check_stock("cement")["qty"] == 18 + 40


def test_safety_incident_is_never_auto_approved(tools):
    i = tools.raise_incident("fall from scaffold", "A", "major")
    assert tools.store.get("incidents", i["incident_id"])["status"] == "pending_approval"
    # The voice model cannot reach the approval function.
    assert "decide_approval" not in VOICE_TOOL_NAMES
    assert "decide_approval" not in {d["name"] for d in FUNCTION_DECLARATIONS}
    assert dispatch(tools, "decide_approval", {"approval_id": i["approval_id"], "decision": "approved",
                                               "engineer": "x"})["ok"] is False
    assert tools.store.get("incidents", i["incident_id"])["status"] == "pending_approval"


def test_engineer_can_approve_incident(tools):
    i = tools.raise_incident("small cut", "B", "minor")
    r = tools.decide_approval(i["approval_id"], "approved", "Er. Lakshmi")
    assert r["ok"]
    assert tools.store.get("incidents", i["incident_id"])["status"] == "approved"
    assert tools.decide_approval(i["approval_id"], "rejected", "someone")["ok"] is False  # no double decision


def test_unknown_severity_is_treated_as_major(tools):
    i = tools.raise_incident("something happened", "B", "medium")
    assert tools.store.get("incidents", i["incident_id"])["severity"] == "major"


def test_critical_incident_returns_urgent_instruction(tools):
    assert "108" in tools.raise_incident("worker fell from 4th floor", "A", "critical")["urgent_instruction"]


def test_tamil_and_tanglish_item_names(tools):
    assert tools.log_material("சிமெண்ட்", 10, "A", supplier="Ramco")["item"] == "cement"
    assert tools.log_material("kambi", 2, "B", supplier="Ramco")["item"] == "steel"


def test_material_with_no_po_needs_approval(tools):
    m = tools.log_material("bricks", 500, "C", supplier="Ramco")
    assert m["flags"][0]["type"] == "no_po"


def test_missing_details_ask_follow_up(tools):
    assert "ask_user" in tools.log_material("cement", 0, "B")
    assert "ask_user" in tools.update_progress("B", "3", "slab", "maybe")


def test_dispatch_survives_bad_args(tools):
    r = dispatch(tools, "log_material", {"item": "cement"})
    assert r["ok"] is False and "quantity" in r["ask_user"]


def test_sop_search_returns_ids(tools):
    r = tools.search_sop("how to report injury")
    assert r["results"][0]["id"] == "SOP-SAF-01"


def test_every_write_is_audited(tools):
    tools.log_material("cement", 35, "B", supplier="Ramco")
    tools.update_progress("B", "2", "brickwork", "in_progress", 40, pending_work="plastering")
    actions = [a["action"] for a in tools.store.query("audit")]
    assert "log_material" in actions and "update_progress" in actions


def test_second_delivery_on_full_po_is_flagged_as_excess(tools):
    tools.log_material("cement", 35, "B", supplier="Ramco")          # fills PO-4512 exactly
    m = tools.log_material("cement", 10, "B", supplier="Ramco")      # extra delivery
    assert m["po_id"] == "PO-4512" and m["flags"][0]["type"] == "po_excess" and m["flags"][0]["variance"] == 10


def test_check_status_reflects_engineer_decision(tools):
    i = tools.raise_incident("worker injury", "C", "major")
    assert tools.check_status("safety")["items"][0]["status"] == "pending"
    tools.decide_approval(i["approval_id"], "approved", "Er. Praveenkumar")
    item = tools.check_status("safety")["items"][0]
    assert item["status"] == "approved" and item["decided_by"] == "Er. Praveenkumar"
    assert tools.check_status()["pending"] == 0


def test_same_incident_is_not_created_twice(tools):
    a = tools.raise_incident("Two people injured", "B", "minor")
    b = tools.raise_incident("Two people injured, one seriously", "B", "major")
    assert b["duplicate"] and b["incident_id"] == a["incident_id"]
    assert len(tools.store.query("incidents")) == 1
    assert tools.store.get("incidents", a["incident_id"])["severity"] == "major"  # upgraded, not duplicated


def test_same_delivery_is_not_logged_twice_unless_additional(tools):
    tools.log_material("cement", 5, "B", supplier="Ramco")
    assert tools.log_material("cement", 5, "B", supplier="Ramco")["duplicate"] is True
    assert len(tools.store.query("receipts")) == 1
    assert tools.log_material("cement", 5, "B", additional=True, supplier="Ramco").get("duplicate") is None
    assert len(tools.store.query("receipts")) == 2


def test_jcb_is_a_resource_request_with_engineer_approval(tools):
    r = tools.request_resource("JCB", "B", reason="material shifting")
    assert r["status"] == "pending_approval" and "JCB" in r["summary"]
    assert tools.request_resource("JCB vehicle", "B")["duplicate"] is True
    appr = tools.store.query("approvals", kind="resource_request")[0]
    assert appr["summary"] == r["summary"]  # supervisor and engineer see the same words
    tools.decide_approval(appr["id"], "approved", "Er. Lakshmi")
    assert tools.store.get("resource_requests", r["request_id"])["status"] == "approved"


def test_flagged_material_result_carries_engineer_summary(tools):
    m = tools.log_material("cement", 5, "B", supplier="Ramco")
    appr = tools.store.query("approvals", kind="material_variance")[0]
    assert m["summary"] == appr["summary"] and "short" in m["summary"]


def test_correct_record_moves_block_and_updates_engineer_card(tools):
    r = tools.request_resource("replacement worker", "B", reason="injured worker")
    c = dispatch(tools, "correct_record", {"record_id": r["request_id"], "field": "block", "value": "Block C"})
    assert c["ok"] and c["new"] == "C"
    assert tools.store.get("resource_requests", r["request_id"])["block"] == "C"
    assert "Block C" in tools.store.get("approvals", r["approval_id"])["summary"]


def test_decided_records_cannot_be_silently_changed(tools):
    i = tools.raise_incident("fall", "B", "minor")
    tools.decide_approval(i["approval_id"], "approved", "Er. Lakshmi")
    assert tools.correct_record(i["incident_id"], "block", "C")["ok"] is False


def test_missing_argument_gives_plain_language_not_python(tools):
    r = dispatch(tools, "raise_incident", {"block": "B", "severity": "minor"})
    assert r["ok"] is False and "description" in r["ask_user"] and "positional" not in r["error"]


def test_latency_clock_ignores_steady_site_noise():
    import struct

    from app.live_bridge import LatencyClock

    clock = LatencyClock()
    noise = struct.pack("<640h", *([1500, -1500] * 320))     # loud, steady machinery
    for _ in range(200):
        clock.on_user_audio(noise)
    clock.waiting = False
    clock.on_user_audio(noise)
    assert clock.waiting is False                               # noise alone is not speech
    clock.on_user_audio(struct.pack("<640h", *([9000, -9000] * 320)))
    assert clock.waiting is True                                # a voice over the noise is


def test_usage_split_cost_and_daily_total(tools):
    from google.genai import types

    from app import usage

    meta = types.UsageMetadata(prompt_token_count=1000, response_token_count=200,
                               prompt_tokens_details=[types.ModalityTokenCount(modality="AUDIO", token_count=800)],
                               response_tokens_details=[types.ModalityTokenCount(modality="AUDIO", token_count=200)])
    t = usage.split(meta)
    assert t == {"in_text": 200, "in_audio": 800, "out_text": 0, "out_audio": 200}
    s = usage.summary(t)
    # 200*0.5 + 800*3 + 200*12 = 4900 per 1M -> $0.0049
    assert s["tokens"] == 1200 and abs(s["cost_usd"] - 0.005) < 1e-9
    usage.record(tools.store, t)
    today = usage.record(tools.store, t)
    assert today["turns"] == 2 and today["tokens"] == 2400


def test_daily_report_counts_requests_and_decisions(tools):
    r = tools.request_resource("JCB", "B")
    tools.request_resource("cement mixer", "B")
    tools.decide_approval(r["approval_id"], "approved", "Er. Lakshmi")
    rep = tools.daily_report()
    assert len(rep["resource_requests"]) == 2
    assert rep["approved_today"] == 1 and rep["rejected_today"] == 0 and rep["pending_approvals"] == 1


# ---- the five sample conversations from the supervisor (4 Dec) ----

def test_delivery_asks_for_po_then_saves(tools):
    """'Block A-la 200 cement bags received.' -> 'PO number?' -> '1023.'"""
    q = tools.log_material("cement", 200, "A", unit="bags")
    assert q["ok"] is False and "PO number" in q["ask_user"] and not tools.store.query("receipts")
    r = tools.log_material("cement", 200, "A", unit="bags", po_id="1023")
    assert r["ok"] and r["po_id"] == "PO-1023"
    assert r["flags"][0]["type"] == "unknown_po"          # not in the PO list -> engineer checks it


def test_known_po_number_is_matched(tools):
    r = tools.log_material("cement", 120, "A", po_id="po 4520")
    assert r["po_id"] == "PO-4520" and r["flags"] == []


def test_progress_asks_for_pending_work_then_saves(tools):
    """'Block B concreting 70% complete.' -> 'Any pending activities?' -> 'Curing and finishing pending.'"""
    q = tools.update_progress("B", activity="concreting", percent_complete=70)
    assert q["ok"] is False and "pending" in q["ask_user"].lower() and not tools.store.query("progress")
    r = dispatch(tools, "update_progress", {"block": "B", "activity": "concreting", "percent_complete": 70,
                                            "pending_work": "curing and finishing"})
    assert r["ok"] and r["status"] == "in_progress" and r["pending_work"] == "curing and finishing"


def test_no_po_asks_for_supplier(tools):
    """'100 steel rods received' (no PO) -> 'Which supplier?' -> 'ABC Traders.'"""
    assert "supplier" in tools.log_material("steel", 100, "C", unit="rods", po_id="none")["ask_user"]
    r = tools.log_material("steel", 100, "C", unit="rods", po_id="none", supplier="ABC Traders")
    assert r["ok"] and r["flags"][0]["type"] == "no_po"
    assert "ABC Traders" in tools.store.query("approvals", status="pending")[0]["summary"]


def test_quantity_correction_updates_stock_po_and_engineer_card(tools):
    """'Block A-la 50 bags received.' then 'Actually 65 bags, not 50.'"""
    before = tools.check_stock("cement")["qty"]
    r = tools.log_material("cement", 50, "A", po_id="4520")
    c = tools.correct_record(r["receipt_id"], "qty", "65 bags")
    assert c["ok"] and c["old"] == 50 and c["new"] == 65
    assert tools.check_stock("cement")["qty"] == before + 65
    assert tools.store.get("purchase_orders", "PO-4520")["qty_received"] == 65
    assert tools.store.get("receipts", r["receipt_id"])["quantity"] == 65


def test_quantity_correction_refused_after_engineer_decided(tools):
    r = tools.log_material("cement", 10, "D", po_id="none", supplier="Ramco")
    tools.decide_approval(r["flags"][0]["approval_id"], "approved", "Er. Lakshmi")
    assert tools.correct_record(r["receipt_id"], "quantity", "12")["ok"] is False


def test_duplicate_reply_has_no_code_words(tools):
    tools.log_material("cement", 5, "B", supplier="Ramco")
    d = tools.log_material("cement", 5, "B", supplier="Ramco")
    assert d["duplicate"] and "additional" not in d["ask_user"] and "=" not in d["ask_user"]


def test_heard_blocks_reads_the_transcript():
    from app.tools import heard_blocks
    assert heard_blocks("Okay Block D 60% complete") == {"D"}
    assert heard_blocks("பிளாக் b-la cement") == {"B"}
    assert heard_blocks("E k 200 mm deck") == set()


# ---- engineer side (4 Dec evening) ----

def test_rejection_needs_a_reason(tools):
    i = tools.raise_incident("worker without helmet", "B", "minor")
    assert tools.decide_approval(i["approval_id"], "rejected", "Er. Lakshmi")["ok"] is False
    r = tools.decide_approval(i["approval_id"], "rejected", "Er. Lakshmi", "Wrong block, it was Block D")
    assert r["ok"] and tools.store.get("approvals", i["approval_id"])["comment"] == "Wrong block, it was Block D"


def test_supervisor_info_reaches_engineer_and_reply_comes_back(tools):
    m = tools.send_to_engineer("Steel delivery not come yet, PO already raised", block="B")
    assert m["ok"] and tools.send_to_engineer("steel delivery not come yet, PO raised")["duplicate"]
    pend = tools.list_pending()
    assert pend["open_messages"][0]["message_id"] == m["message_id"]
    r = tools.reply_to_supervisor("I will call the supplier today", m["message_id"])
    assert r["ok"] and r["question"].startswith("Steel")
    assert tools.store.get("messages", m["message_id"])["status"] == "answered"


def test_engineer_agent_can_never_decide(tools):
    from app.tools import ENGINEER_TOOL_NAMES, ENGINEER_DECLARATIONS
    i = tools.raise_incident("worker fell", "A", "major")
    assert "decide_approval" not in ENGINEER_TOOL_NAMES
    assert all(d["name"] != "decide_approval" for d in ENGINEER_DECLARATIONS)
    out = dispatch(tools, "decide_approval", {"approval_id": i["approval_id"], "decision": "approved",
                                              "engineer": "x"}, ENGINEER_TOOL_NAMES)
    assert out["ok"] is False and tools.store.get("approvals", i["approval_id"])["status"] == "pending"
    d = dispatch(tools, "get_details", {"ref_id": i["incident_id"]}, ENGINEER_TOOL_NAMES)
    assert d["ok"] and d["record"]["description"] == "worker fell"


def test_po_number_can_be_corrected(tools):
    r = tools.log_material("cement", 30, "D", po_id="none", supplier="L&T")
    c = tools.correct_record(r["receipt_id"], "po_id", "4520")
    assert c["ok"] and tools.store.get("receipts", r["receipt_id"])["po_id"] == "PO-4520"


def test_prepare_rejection_only_fills_the_reason(tools):
    i = tools.raise_incident("worker slipped on wet floor", "C", "minor")
    r = dispatch(tools, "prepare_rejection", {"approval_id": i["approval_id"].lower(), "reason": "Wrong block"},
                 __import__("app.tools", fromlist=["x"]).ENGINEER_TOOL_NAMES)
    assert r["ok"] and r["reason"] == "Wrong block"
    assert tools.store.get("approvals", i["approval_id"])["status"] == "pending"   # still the engineer's call


def test_direct_instruction_goes_to_one_supervisor(tools):
    r = tools.reply_to_supervisor("Stop work near the lift", supervisor="raja")
    assert r["to"] == "supervisor:Raja"
    assert tools.reply_to_supervisor("Site closes at 5 today")["to"] == "all"


def test_engineer_agent_can_open_and_filter(tools):
    from app.tools import ENGINEER_TOOL_NAMES
    i = tools.raise_incident("worker got electric shock", "R", "minor")
    by_ref = dispatch(tools, "open_item", {"item_id": i["incident_id"]}, ENGINEER_TOOL_NAMES)
    assert by_ref["ok"] and by_ref["target"] == i["approval_id"]
    assert dispatch(tools, "open_item", {"item_id": "APP-404"}, ENGINEER_TOOL_NAMES)["ok"] is False
    assert dispatch(tools, "show_list", {"filter": "incidents"}, ENGINEER_TOOL_NAMES)["filter"] == "safety"


def test_answer_without_id_closes_the_one_open_question(tools):
    q = tools.send_to_engineer("Can we buy ACC or Ramco cement? Budget is tight.", kind="question")
    tools.send_to_engineer("500 bricks came from Sri Balaji Traders", kind="info")
    r = tools.reply_to_supervisor("Both are fine, buy ACC this week")
    assert r["message_id"] == q["message_id"] and r["question"].startswith("Can we buy")
    assert tools.store.get("messages", q["message_id"])["status"] == "answered"
    # the info note stays open until the engineer marks it done
    info = [m for m in tools.store.query("messages", status="open")][0]
    assert tools.close_message(info["id"])["ok"] and not tools.store.query("messages", status="open")


def test_new_instruction_with_two_open_questions_does_not_guess(tools):
    tools.send_to_engineer("Can we start plastering on Block A tomorrow?", kind="question")
    tools.send_to_engineer("Which supplier should we call for river sand?", kind="question")
    assert tools.reply_to_supervisor("Site closes at 5 today")["question"] == ""


def test_supervisor_hears_engineer_instructions(tools):
    tools.reply_to_supervisor("Give the injured worker two days of leave", supervisor="Murugan")
    tools.reply_to_supervisor("Site closes at 5 today")
    other = tools.reply_to_supervisor("Raja, stop work near the lift", supervisor="Raja")
    from app.tools import Tools
    mine = Tools(tools.store, actor="supervisor:Murugan").my_reports(kind="message")
    texts = [i["summary"] for i in mine["items"]]
    assert "Give the injured worker two days of leave" in texts and "Site closes at 5 today" in texts
    assert other["reply"] not in texts
