import os

os.environ.setdefault("ENGINEER_TOKEN", "test-token")
os.environ.setdefault("ALLOW_RESET", "1")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app, store  # noqa: E402
from app.tools import Tools  # noqa: E402

client = TestClient(app)
H = {"X-Engineer-Token": "test-token", "X-Engineer-Name": "Er. Lakshmi"}


def test_health():
    assert client.get("/health").json()["ok"] is True


def test_approvals_require_engineer_token():
    assert client.get("/api/approvals").status_code == 401


def test_engineer_approval_flow():
    client.post("/api/admin/reset", headers=H)
    inc = Tools(store).raise_incident("small cut", "B", "minor")
    pending = client.get("/api/approvals", headers=H).json()
    assert any(a["id"] == inc["approval_id"] for a in pending)
    r = client.post(f"/api/approvals/{inc['approval_id']}/decision", headers=H, json={"decision": "approved"})
    assert r.status_code == 200
    assert store.get("incidents", inc["incident_id"])["approved_by"] == "Er. Lakshmi"


def test_frontend_served():
    assert client.get("/").status_code == 200
    assert client.get("/engineer").status_code == 200


def test_pages_are_never_served_stale():
    assert client.get("/").headers["cache-control"] == "no-cache"
    assert client.get("/static/app.js").headers["cache-control"] == "no-cache"
    assert "Puck" in client.get("/api/voices").json()["voices"]


def test_usage_today_is_public_and_shows_credit():
    u = client.get("/api/usage/today").json()
    assert u["credit_inr"] == 9244.13 and "tokens" in u["today"]


def test_reject_without_reason_is_refused_and_messages_api():
    from app.main import store
    from app.tools import Tools
    t = Tools(store)
    i = t.raise_incident("api test incident", "C", "minor")
    h = {"X-Engineer-Token": __import__("app.config", fromlist=["x"]).settings.engineer_token}
    r = client.post(f"/api/approvals/{i['approval_id']}/decision", json={"decision": "rejected"}, headers=h)
    assert r.status_code == 400
    m = t.send_to_engineer("api test question about cement brand", kind="question")
    assert any(x["id"] == m["message_id"] for x in client.get("/api/messages", headers=h).json())
    ok = client.post(f"/api/messages/{m['message_id']}/reply", json={"text": "Use ACC"}, headers=h)
    assert ok.status_code == 200 and ok.json()["reply"] == "Use ACC"


def test_engineer_voice_needs_the_token():
    import pytest
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect("/ws/engineer?token=wrong") as ws:
            ws.receive_text()
    assert e.value.code == 4401


def test_supervisor_log_rebuilds_the_day_per_supervisor():
    from app.main import store
    from app.tools import Tools
    raja = Tools(store, actor="supervisor:Raja")
    i = raja.raise_incident("loose scaffolding plank near lift", "C", "major")
    Tools(store, actor="supervisor:Suresh").update_progress("A", activity="plastering", status="completed")
    Tools(store).decide_approval(i["approval_id"], "rejected", "Er. Lakshmi", "Wrong block")
    ev = client.get("/api/supervisor/log", params={"name": "Raja"}).json()["events"]
    names = [e.get("name") or e["type"] for e in ev]
    assert "raise_incident" in names and "approval_update" in names and "update_progress" not in names
    assert next(e for e in ev if e["type"] == "approval_update")["comment"] == "Wrong block"


def test_photo_upload_links_to_incident_and_engineer_can_view():
    import base64
    from app.main import store
    from app.config import settings
    from app.tools import Tools
    png = base64.b64encode(b"\\x89PNG\\r\\n\\x1a\\n" + b"0" * 100).decode()
    up = client.post("/api/photos", json={"image_b64": png, "mime": "image/png", "supervisor": "Murugan"}).json()
    pid = up["photo_id"]
    assert up["hint"].startswith(f"(PHOTO {pid}")
    i = Tools(store, actor="supervisor:Murugan").raise_incident("open trench without barricade", "B", "major",
                                                                photo_id=pid.lower())
    assert store.get("approvals", i["approval_id"])["photo_id"] == pid
    assert client.get(f"/api/photos/{pid}").status_code == 401
    assert client.get(f"/api/photos/{pid}", params={"token": settings.engineer_token}).status_code == 200


def test_end_of_day_report():
    from app.main import store
    from app.config import settings
    from app.tools import Tools
    t = Tools(store, actor="supervisor:Suresh")
    t.log_material("sand", 12, "C", po_id="none", supplier="Ganesh Sand")
    t.raise_incident("worker cut hand on rebar", "C", "major", injured_count=1)
    h = {"X-Engineer-Token": settings.engineer_token}
    assert client.get("/api/report/eod").status_code == 401
    r = client.get("/api/report/eod", headers=h).json()
    assert any(x["supplier"] == "Ganesh Sand" for x in r["deliveries"])
    assert any(x["severity"] == "major" and x["by"] == "Suresh" for x in r["incidents"])
    assert r["summary"]["en"] and r["summary"]["ta"]
    assert client.get("/report").status_code in (200, 404)


def test_metrics_baseline_and_history():
    from app.main import store
    from app.config import settings
    from app.store import now_iso
    from app.tools import Tools
    h = {"X-Engineer-Token": settings.engineer_token}
    t = Tools(store, actor="supervisor:Kumar")
    store.insert("turns", {"actor": "supervisor:Kumar", "role": "supervisor", "lang": "hi", "user": "50 bag cement",
                           "kural": "PO number?", "at": now_iso()})
    t.log_material("cement", 50, "D", po_id="none", supplier="Shree")
    store.insert("latency", {"ms": 640, "noise_rms": 2500, "noise_raw": True, "role": "supervisor", "at": now_iso()})
    store.insert("latency", {"ms": 820, "noise_rms": 300, "noise_raw": True, "role": "supervisor", "at": now_iso()})
    m = client.get("/api/metrics", headers=h).json()
    assert m["latency"]["noisy"]["n"] >= 1 and m["latency"]["noisy"]["under_1s_percent"] is not None
    assert m["latency"]["noisy"]["noise_dbfs_p50"] is not None and m["latency"]["noise_measured"] >= 2
    assert m["records"]["total"] >= 1 and m["engineer"]["safety_approval_mandatory"] is True
    assert client.post("/api/metrics/baseline", json={"paper_minutes_per_entry": "6", "site_notes": "Pilot, Chennai"},
                       headers=h).json()["ok"]
    assert client.get("/api/metrics", headers=h).json()["baseline"]["paper_minutes_per_entry"] == 6.0
    log = client.get("/api/supervisor/log", params={"name": "Kumar"}).json()
    assert log["turns"][-1]["kural"] == "PO number?"
    mine = t.my_reports(text="cement")
    assert mine["count"] >= 1 and mine["items"][0]["type"] == "delivery"
    assert t.find_items(supervisor="kumar")["count"] >= 1
