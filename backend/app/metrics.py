"""Pilot metrics: what Kural measured on a real site, next to the site's own baseline (paper / WhatsApp / phone).

Everything here is computed from records the app already keeps (latency samples with the room's noise level,
conversation turns, audit log, approvals). The baseline is typed in once by the team from a real site visit, so
the comparison is real data on both sides, not harness targets.
"""
from __future__ import annotations

import math
import os
import statistics
from datetime import date, datetime, timedelta

# Background level (16-bit RMS, measured on the phone's unprocessed mic track) at or above this counts as a
# noisy site. 1000 is about -30 dBFS. Calibrate per phone with a quiet run and a noisy run (env NOISY_RMS).
NOISY_RMS = int(os.getenv("NOISY_RMS", "1000"))
VAD_SILENCE_MS = int(os.getenv("VAD_SILENCE_MS", "600"))


def dbfs(rms: float | None) -> float | None:
    return round(20 * math.log10(rms / 32768), 1) if rms else None
BASELINE_FIELDS = {
    "paper_minutes_per_entry": "Minutes to record one delivery/progress entry the old way (register, WhatsApp, call)",
    "incident_hours_to_engineer": "Hours until the site engineer hears about a safety incident today",
    "po_check_percent": "Percent of deliveries checked against the PO on the same day today",
    "reporting_minutes_per_day": "Minutes a supervisor spends on reporting per day today",
    "safety_signoff_percent": "Percent of safety incidents that get a written engineer sign-off today",
    "site_notes": "Where and when this baseline was collected (site, date, people)",
}


def _t(iso: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(iso) if iso else None
    except ValueError:
        return None


def _pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    k = max(0, min(len(v) - 1, round(p / 100 * (len(v) - 1))))
    return v[k]


def compute(store, days: int = 7) -> dict:
    since = (date.today() - timedelta(days=max(1, days) - 1)).isoformat()
    lat = [x for x in store.query("latency") if (x.get("at") or "") >= since]
    # only replies whose site noise was measured on the raw mic can be called quiet or noisy; older samples
    # came through the browser's noise suppression, which hides the site noise
    measured = [x for x in lat if x.get("noise_raw")]
    quiet_s = [x for x in measured if (x.get("noise_rms") or 0) < NOISY_RMS]
    noisy_s = [x for x in measured if (x.get("noise_rms") or 0) >= NOISY_RMS]
    quiet, noisy = [x["ms"] for x in quiet_s], [x["ms"] for x in noisy_s]
    all_ms = [x["ms"] for x in lat]

    def lat_block(v: list[float], samples: list[dict] | None = None) -> dict:
        b = {"n": len(v), "p50": _pct(v, 50), "p95": _pct(v, 95),
             "under_1s_percent": round(100 * sum(1 for x in v if x < 1000) / len(v)) if v else None}
        if samples:
            b["noise_dbfs_p50"] = dbfs(_pct([x["noise_rms"] for x in samples], 50))
        return b

    records = []
    for coll, at, who in (("receipts", "received_at", "reported_by"), ("progress", "updated_at", "reported_by"),
                          ("incidents", "reported_at", "reported_by"), ("resource_requests", "requested_at",
                                                                         "requested_by")):
        for r in store.query(coll):
            if (r.get(at) or "") >= since:
                records.append({"coll": coll, "at": r[at], "by": r.get(who, ""), "id": r["id"]})
    corrections = [a for a in store.query("audit") if a.get("action") == "correct_record"
                   and (a.get("at") or "") >= since]
    corrected_ids = {a.get("details", {}).get("record_id") for a in corrections}

    # speak -> saved: from the supervisor's first words in that exchange to the moment the record existed
    turns = sorted((t for t in store.query("turns") if (t.get("at") or "") >= since), key=lambda t: t["at"])
    speak_to_saved = []
    for r in records:
        rt = _t(r["at"])
        mine = [_t(t["at"]) for t in turns if t.get("actor") == r["by"] and _t(t["at"]) and _t(t["at"]) <= rt]
        if not mine:
            continue
        start = mine[-1]
        for prev in reversed(mine[:-1]):          # walk back through the same back-and-forth
            if (start - prev).total_seconds() > 90:
                break
            start = prev
        speak_to_saved.append((rt - start).total_seconds() + 3)   # + the first sentence itself (~3 s)

    approvals = [a for a in store.query("approvals") if (a.get("requested_at") or "") >= since]
    decided = [a for a in approvals if a.get("decided_at")]
    decision_min = [(_t(a["decided_at"]) - _t(a["requested_at"])).total_seconds() / 60 for a in decided
                    if _t(a["decided_at"]) and _t(a["requested_at"])]
    safety_min = [(_t(a["decided_at"]) - _t(a["requested_at"])).total_seconds() / 60 for a in decided
                  if a["kind"] == "safety_incident" and _t(a["decided_at"]) and _t(a["requested_at"])]
    msgs = [m for m in store.query("messages") if (m.get("sent_at") or "") >= since and m.get("text")]
    langs: dict[str, int] = {}
    for t in turns:
        if t.get("role") == "supervisor" and t.get("user"):
            langs[t.get("lang", "ta")] = langs.get(t.get("lang", "ta"), 0) + 1
    by_kind: dict[str, int] = {}
    for r in records:
        by_kind[r["coll"]] = by_kind.get(r["coll"], 0) + 1

    return {
        "days": days, "since": since,
        "latency": {"all": lat_block(all_ms), "quiet": lat_block(quiet, quiet_s), "noisy": lat_block(noisy, noisy_s),
                    "noisy_threshold_rms": NOISY_RMS, "noisy_threshold_dbfs": dbfs(NOISY_RMS),
                    "noise_measured": len(measured), "end_of_speech_wait_ms": VAD_SILENCE_MS},
        "records": {"total": len(records), "by_kind": by_kind,
                    "supervisors": sorted({r["by"].split(":", 1)[-1] for r in records}),
                    "first_time_right_percent": round(100 * (1 - len(corrected_ids & {r["id"] for r in records})
                                                             / len(records))) if records else None,
                    "speak_to_saved_seconds_p50": round(_pct(speak_to_saved, 50), 1) if speak_to_saved else None},
        "engineer": {"sent_for_approval": len(approvals), "decided": len(decided),
                     "decision_minutes_p50": round(statistics.median(decision_min), 1) if decision_min else None,
                     "safety_decision_minutes_p50": round(statistics.median(safety_min), 1) if safety_min else None,
                     "incident_seconds_to_engineer": 0 if any(a["kind"] == "safety_incident" for a in approvals)
                     else None,
                     "safety_approval_mandatory": True},
        "messages": {"sent": len(msgs), "answered_or_closed": sum(1 for m in msgs if m["status"] != "open")},
        "languages": langs,
    }
