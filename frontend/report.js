// End-of-day report: today's facts in tables plus a short summary in English and Tamil, printable as PDF.
(() => {
  const $ = (id) => document.getElementById(id);
  let token = "";
  try { token = sessionStorage.getItem("kuralToken") || localStorage.getItem("kuralReportToken") || ""; } catch (_) {}
  const today = new Date();
  $("day").value = new Date(today.getTime() - today.getTimezoneOffset() * 60000).toISOString().slice(0, 10);

  const t = (iso) => (iso ? new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false }) : "");
  const status = (r) => r.status === "ok" ? "Matches PO" : r.status === "pending" || r.status === "pending_approval" ? "Waiting"
    : r.status === "approved" ? `Approved by ${r.decided_by || ""}` : r.status === "rejected" ? `Rejected by ${r.decided_by || ""}` : r.status;

  function table(rows, cols, empty) {
    if (!rows.length) { const p = document.createElement("p"); p.className = "nothing"; p.textContent = empty; return p; }
    const wrap = document.createElement("div"); wrap.className = "tablewrap";
    const tb = document.createElement("table");
    const head = tb.createTHead().insertRow();
    cols.forEach(([label]) => { const th = document.createElement("th"); th.scope = "col"; th.textContent = label; head.append(th); });
    const body = tb.createTBody();
    rows.forEach((r) => { const tr = body.insertRow(); cols.forEach(([, f]) => { tr.insertCell().textContent = f(r) ?? ""; }); });
    wrap.append(tb);
    return wrap;
  }

  async function load() {
    $("rep").hidden = true;
    const r = await fetch(`/api/report/eod?day=${$("day").value}`, { headers: { "X-Engineer-Token": token }, cache: "no-store" });
    if (r.status === 401) { $("gate").hidden = false; return; }
    const d = await r.json();
    $("gate").hidden = true; $("rep").hidden = false;
    $("site").textContent = d.site;
    const nice = new Date(d.day + "T12:00:00").toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
    $("title").textContent = `${d.site}: ${nice}`;
    $("meta").textContent = `${d.deliveries.length} deliveries · ${d.progress.length} progress updates · ${d.incidents.length} safety incidents · ${d.requests.length} resource requests · ${d.pending.length} waiting for a decision`;
    $("sumEn").textContent = d.summary.en; $("sumTa").textContent = d.summary.ta;
    $("sumBy").textContent = d.summary.by === "gemini" ? "Summary written by Gemini from the records below. Check figures against the tables." : "Summary from the counts below.";
    $("tPending").replaceChildren(table(d.pending, [["Time", (x) => t(x.time)], ["Item", (x) => x.summary], ["Reported by", (x) => x.by], ["ID", (x) => x.id]], "Nothing is waiting. All items are decided."));
    $("tInc").replaceChildren(table(d.incidents, [["Time", (x) => t(x.time)], ["Severity", (x) => x.severity], ["Block", (x) => x.block], ["What happened", (x) => x.description + (x.photo ? " (photo)" : "")], ["Injured", (x) => x.injured], ["By", (x) => x.by], ["Status", status], ["Reason", (x) => x.decision_reason]], "No safety incidents reported."));
    $("tDel").replaceChildren(table(d.deliveries, [["Time", (x) => t(x.time)], ["Material", (x) => `${x.quantity} ${x.unit} ${x.item}`], ["Block", (x) => x.block], ["PO", (x) => x.po || "No PO"], ["Supplier", (x) => x.supplier], ["By", (x) => x.by], ["Check", (x) => (x.status === "ok" ? "Matches PO" : x.flag)], ["Decision", (x) => (x.status === "ok" ? "" : status(x) + (x.decision_reason ? `: ${x.decision_reason}` : ""))]], "No deliveries recorded."));
    $("tProg").replaceChildren(table(d.progress, [["Time", (x) => t(x.time)], ["Block", (x) => x.block + (x.floor ? ", floor " + x.floor : "")], ["Work", (x) => x.activity], ["Status", (x) => x.status.replace("_", " ") + (x.percent != null && x.status !== "completed" ? ` (${x.percent}%)` : "")], ["Pending", (x) => (x.pending === "none" ? "" : x.pending)], ["By", (x) => x.by]], "No progress updates."));
    $("tReq").replaceChildren(table(d.requests, [["Time", (x) => t(x.time)], ["Need", (x) => `${x.quantity} × ${x.resource}`], ["Block", (x) => x.block], ["Why", (x) => x.reason], ["Urgency", (x) => x.urgency], ["By", (x) => x.by], ["Status", status], ["Engineer's reason", (x) => x.decision_reason]], "No resource requests."));
    $("tMsg").replaceChildren(table(d.messages, [["Time", (x) => t(x.time)], ["From", (x) => x.from || x.replied_by], ["Message", (x) => x.text || "(instruction from the engineer)"], ["Reply", (x) => (x.reply ? `${x.replied_by}: ${x.reply}` : "No reply yet")]], "No messages."));
  }

  $("gate").addEventListener("submit", (e) => {
    e.preventDefault(); token = $("token").value;
    try { localStorage.setItem("kuralReportToken", token); } catch (_) {}
    load();
  });
  $("day").addEventListener("change", load);
  $("print").addEventListener("click", () => window.print());
  load();
})();
