// Site engineer desk: decide what supervisors reported, answer their messages, and let Kural drive the screen.
// Refreshes every 3 s. Approve and Reject are only ever done here, by the engineer's own tap.
(() => {
  const $ = (id) => document.getElementById(id);
  let token = "", name = "", timer = null, filter = "all", focusedId = "";
  const rejectOpen = new Set(), drafts = {}, bigPhotos = new Set();
  let last = { pending: [], all: [], report: null, messages: [] };

  const KIND = {
    safety_incident: { group: "safety", title: "Safety incident" },
    material_variance: { group: "material", title: "PO quantity mismatch" },
    material_no_po: { group: "material", title: "Delivery without a PO" },
    material_unknown_po: { group: "material", title: "PO number not in the list" },
    resource_request: { group: "resource", title: "Resource request" },
  };
  const groupOf = (a) => (KIND[a.kind] || { group: "other" }).group;
  const sevOf = (a) => (a.kind === "safety_incident" ? ((a.summary.match(/^(critical|major|minor)/i) || [])[1] || "").toLowerCase() : "");
  const rank = (a) => ({ critical: 0, major: 1 }[sevOf(a)] ?? 2);

  fetch("/health").then((r) => r.json()).then((h) => { if (h.site) $("site").textContent = h.site; }).catch(() => {});
  const headers = () => ({ "X-Engineer-Token": token, "X-Engineer-Name": name, "Content-Type": "application/json" });
  const time = (iso) => (iso ? new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false }) : "");
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const who = (actor) => (actor || "").split(":").pop();

  window.kuralEngineer = () => ({ token, name });

  async function refresh() {
    try {
      const [p, all, rep, msg] = await Promise.all([
        fetch("/api/approvals?status=pending", { headers: headers() }),
        fetch("/api/approvals?status=all", { headers: headers() }),
        fetch("/api/report"),
        fetch("/api/messages", { headers: headers() }),
      ]);
      if (p.status === 401) return signOut("That token is not right. Use the engineer token printed by deploy.ps1.");
      $("conn").textContent = "Live"; $("conn").className = "conn live";
      last = { pending: await p.json(), all: await all.json(), report: await rep.json(), messages: msg.ok ? await msg.json() : [] };
      const focused = document.activeElement && document.activeElement.dataset.draft;
      const caret = focused ? document.activeElement.selectionStart : 0;
      render();
      if (focused) { const f = document.querySelector(`[data-draft="${focused}"]`); if (f) { f.focus(); f.setSelectionRange(caret, caret); } }
    } catch (_) { $("conn").textContent = "Server not reachable"; $("conn").className = "conn err"; }
  }

  // ---------- rendering ----------
  function render() {
    const { report, messages } = last;
    const pending = [...last.pending].sort((x, y) => rank(x) - rank(y) || (x.requested_at || "").localeCompare(y.requested_at || ""));
    alerts(pending);

    $("sWait").textContent = pending.length;
    $("sAppr").textContent = report.approved_today || 0;
    $("sRej").textContent = report.rejected_today || 0;
    $("sInc").textContent = report.incidents.length;
    $("sMat").textContent = report.materials.length;
    $("sReq").textContent = (report.resource_requests || []).length;
    $("sProg").textContent = report.progress.length;

    const counts = { all: pending.length, safety: 0, material: 0, resource: 0 };
    pending.forEach((a) => { counts[groupOf(a)] = (counts[groupOf(a)] || 0) + 1; });
    $("fAll").textContent = counts.all; $("fSafety").textContent = counts.safety;
    $("fMaterial").textContent = counts.material; $("fResource").textContent = counts.resource;
    document.querySelectorAll("[data-filter]").forEach((b) => {
      if (b.closest(".filters")) b.setAttribute("aria-pressed", String(b.dataset.filter === filter));
    });

    const shown = filter === "all" ? pending : pending.filter((a) => groupOf(a) === filter);
    const q = $("queue");
    if (!shown.length) {
      q.replaceChildren(el("p", "empty", pending.length ? "Nothing in this group. Choose All to see everything waiting." :
        "Nothing is waiting for you. New items appear here as supervisors report them."));
    } else {
      q.replaceChildren(...shown.map(ticket));
    }

    renderMessages(messages);
    renderHistory(last.all.filter((a) => a.status !== "pending"));
  }

  function ticket(a) {
    const k = KIND[a.kind] || { group: "other", title: a.kind };
    const sev = sevOf(a);
    const card = el("article", `tk tk-${k.group}${sev ? " sev-" + sev : ""}${a.id === focusedId ? " is-focused" : ""}`);
    card.dataset.approval = a.id; card.dataset.ref = a.ref_id; card.tabIndex = -1;
    const top = el("header", "tk-top");
    top.append(el("span", "tk-kind", k.title));
    if (sev) top.append(el("span", "tk-sev", sev));
    if (a.id === focusedId) top.append(el("span", "tk-kural", "Opened by Kural"));
    top.append(el("span", "tk-meta", `${who(a.requested_by)} · ${time(a.requested_at)} · ${a.id}`));
    card.append(top, el("p", "tk-text", a.summary));
    if (a.photo_id) card.append(photo(a.photo_id));
    card.append(actions(a));
    return card;
  }

  function actions(a) {
    const acts = el("div", "tk-acts");
    if (!rejectOpen.has(a.id)) {
      const ok = el("button", "btn approve", "Approve");
      ok.addEventListener("click", () => decide(a.id, "approved", ok));
      const no = el("button", "btn reject", "Reject…");
      no.addEventListener("click", () => { rejectOpen.add(a.id); render(); const b = document.querySelector(`[data-draft="rej-${a.id}"]`); if (b) b.focus(); });
      acts.append(ok, no);
      return acts;
    }
    // a rejection always carries a reason: Kural reads it to the supervisor in their language
    const form = el("form", "rejectform");
    const id = "rej-" + a.id;
    const lab = el("label", "rlabel", "Reason for rejecting (the supervisor hears it in their own language)");
    lab.htmlFor = id;
    const box = draftBox(id, "textarea", "For example: wrong block, it was Block D. Report it again.");
    box.id = id; box.required = true; box.rows = 2;
    const go = el("button", "btn reject solid", "Reject with this reason"); go.type = "submit";
    const say = el("button", "btn ghost", "Say the reason"); say.type = "button";
    say.addEventListener("click", () => window.kuralAsk && window.kuralAsk(
      `(The engineer wants to reject ${a.id}: "${a.summary}". Ask them for the reason in one short question, then call prepare_rejection.)`));
    const cancel = el("button", "btn ghost", "Cancel"); cancel.type = "button";
    cancel.addEventListener("click", () => { rejectOpen.delete(a.id); render(); });
    form.addEventListener("submit", (e) => { e.preventDefault(); decide(a.id, "rejected", go, box.value.trim()); });
    const row = el("div", "tk-acts");
    row.append(go, say, cancel);
    form.append(lab, box, row);
    acts.append(form);
    return acts;
  }

  function renderMessages(messages) {
    const open = messages.filter((m) => m.status === "open");
    $("msgCount").hidden = !open.length; $("msgCount").textContent = `${open.length} new`;
    $("noMsg").hidden = messages.length > 0;
    $("messages").replaceChildren(...messages.slice(0, 20).map((m) => {
      const card = el("article", "msg" + (m.status === "open" ? " open" : "") + (m.id === focusedId ? " is-focused" : ""));
      card.dataset.msg = m.id; card.tabIndex = -1;
      const from = who(m.from);
      if (m.text) {
        const top = el("header", "msg-top");
        top.append(el("span", "tk-kind", m.kind === "question" ? "Question" : "Site news"),
                   el("span", "tk-meta", `${from} · ${time(m.sent_at)}${m.block ? " · Block " + m.block : ""}`));
        card.append(top, el("p", "msg-text", m.text));
      } else {
        const top = el("header", "msg-top");
        top.append(el("span", "tk-kind", "Your instruction"), el("span", "tk-meta", `to ${m.to && m.to !== "all" ? who(m.to) : "all supervisors"} · ${time(m.sent_at)}`));
        card.append(top);
      }
      if (m.reply) {
        const rep = el("div", "msg-reply");
        rep.append(el("p", null, `${m.replied_by}: ${m.reply}`));
        if (m.reply_ta) rep.append(el("p", "ta", m.reply_ta));
        card.append(rep);
      } else {
        const form = el("form", "replyform");
        const box = draftBox("msg-" + m.id, "textarea", "Reply; Kural tells the supervisor");
        box.rows = 1;
        box.addEventListener("keydown", (e) => {   // Enter sends, Shift+Enter starts a new line
          if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
        });
        box.setAttribute("aria-label", `Reply to ${from}`);
        const go = el("button", "btn", "Send"); go.type = "submit";
        form.addEventListener("submit", (e) => { e.preventDefault(); reply(m.id, box.value.trim(), go); });
        form.append(box, go);
        card.append(form);
        if (m.status === "open") {
          const done = el("button", "btn ghost small", "Mark done (no reply needed)"); done.type = "button";
          done.addEventListener("click", () => closeMsg(m.id, done));
          card.append(done);
        } else if (m.status === "closed") {
          card.querySelector(".replyform").remove();
          card.append(el("p", "msg-done", `Marked done by ${m.closed_by || "engineer"}`));
        }
      }
      return card;
    }));
  }

  function renderHistory(done) {
    $("histCount").textContent = done.length;
    $("noHistory").hidden = done.length > 0;
    $("history").replaceChildren(...done.map((a) => {
      const li = el("li", a.status === "approved" ? "ok" : "no");
      const top = el("div", "h-top");
      top.append(el("span", "h-st", a.status === "approved" ? "Approved" : "Rejected"), el("span", "tk-meta", `${time(a.decided_at)} · ${who(a.requested_by)}`));
      li.append(top, el("p", "h-text", a.summary));
      if (a.comment) li.append(el("p", "h-why", `Reason: ${a.comment}`));
      if (a.comment_ta) li.append(el("p", "h-why ta", a.comment_ta));
      return li;
    }));
  }

  function photo(id) {
    const img = el("img", "thumb" + (bigPhotos.has(id) ? " big" : ""));
    img.src = `/api/photos/${encodeURIComponent(id)}?token=${encodeURIComponent(token)}`;
    img.alt = "Site photo from the supervisor (tap to enlarge)"; img.loading = "lazy"; img.tabIndex = 0;
    const toggle = () => { img.classList.toggle("big"); img.classList.contains("big") ? bigPhotos.add(id) : bigPhotos.delete(id); };
    img.addEventListener("click", toggle);
    img.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
    return img;
  }

  function draftBox(key, tag, placeholder) {
    const box = el(tag, "draft");
    box.dataset.draft = key; box.placeholder = placeholder; box.value = drafts[key] || "";
    if (tag === "textarea") {   // grows with the text so nothing is hidden while typing
      const fit = () => { box.style.height = "auto"; box.style.height = Math.min(box.scrollHeight + 2, 200) + "px"; };
      box.addEventListener("input", fit);
      requestAnimationFrame(fit);
    }
    box.addEventListener("input", () => { drafts[key] = box.value; });
    return box;
  }

  // ---------- Kural drives the screen ----------
  function setFilter(f) {
    if (f === "messages") { reveal($("msgSection")); return; }
    if (f === "decided") { $("histBox").open = true; reveal($("histBox")); return; }
    filter = ["all", "safety", "material", "resource"].includes(f) ? f : "all";
    render();
    reveal($("qTitle"));
  }
  function reveal(node) {
    if (!node) return;
    node.scrollIntoView({ behavior: "smooth", block: "center" });
    node.classList.remove("flash"); void node.offsetWidth; node.classList.add("flash");
  }
  function focusItem(id) {
    focusedId = id;
    const isMsg = id.startsWith("MES-");
    if (!isMsg) {
      const a = last.pending.find((x) => x.id === id);
      if (a && filter !== "all" && groupOf(a) !== filter) filter = "all";
      if (!a) { $("histBox").open = true; }
    }
    render();
    const node = document.querySelector(isMsg ? `[data-msg="${id}"]` : `[data-approval="${id}"]`)
      || [...document.querySelectorAll("#history li")].find((li) => li.textContent.includes(id));
    if (node) { reveal(node); node.focus({ preventScroll: true }); }
  }
  window.kuralFocus = focusItem;
  window.kuralFilter = setFilter;
  window.kuralDraftReject = (id, reason) => { rejectOpen.add(id); drafts["rej-" + id] = reason; focusItem(id); };
  document.querySelectorAll("[data-filter]").forEach((b) => b.addEventListener("click", () => setFilter(b.dataset.filter)));

  // ---------- actions ----------
  async function decide(id, decision, btn, comment = "") {
    btn.disabled = true;
    const r = await fetch(`/api/approvals/${id}/decision`, { method: "POST", headers: headers(), body: JSON.stringify({ decision, comment }) });
    if (!r.ok) { btn.disabled = false; $("conn").textContent = (await r.json()).detail; $("conn").className = "conn err"; }
    else { rejectOpen.delete(id); delete drafts["rej-" + id]; if (focusedId === id) focusedId = ""; }
    refresh();
  }

  async function closeMsg(id, btn) {
    btn.disabled = true;
    const r = await fetch(`/api/messages/${id}/close`, { method: "POST", headers: headers() });
    if (!r.ok) btn.disabled = false;
    refresh();
  }

  async function reply(id, text, btn) {
    if (!text) return;
    btn.disabled = true;
    const r = await fetch(`/api/messages/${id}/reply`, { method: "POST", headers: headers(), body: JSON.stringify({ text }) });
    if (r.ok) delete drafts["msg-" + id]; else btn.disabled = false;
    refresh();
  }

  // ---------- instant alert for serious safety incidents ----------
  let seen = null, audioCtx = null;
  function beep() {
    try {
      audioCtx = audioCtx || new AudioContext();
      [0, 0.35, 0.7].forEach((t) => {
        const o = audioCtx.createOscillator(), g = audioCtx.createGain();
        o.frequency.value = 880; o.connect(g); g.connect(audioCtx.destination);
        g.gain.setValueAtTime(0.25, audioCtx.currentTime + t); g.gain.setValueAtTime(0, audioCtx.currentTime + t + 0.22);
        o.start(audioCtx.currentTime + t); o.stop(audioCtx.currentTime + t + 0.25);
      });
    } catch (_) {}
  }
  function alerts(pending) {
    const serious = pending.filter((a) => ["critical", "major"].includes(sevOf(a)));
    const box = $("alert");
    box.hidden = !serious.length;
    if (serious.length) {
      const a = serious[0], row = el("div", "alertrow");
      row.append(el("b", null, "⚠ " + sevOf(a).toUpperCase()),
                 el("span", null, `${a.summary.replace(/^(critical|major) incident at /i, "")} · ${who(a.requested_by)}, ${time(a.requested_at)}`));
      if (serious.length > 1) {
        const more = el("button", "btn ghost more", `+${serious.length - 1} more`);
        more.addEventListener("click", () => setFilter("safety"));
        row.append(more);
      }
      const go = el("button", "btn", "Open");
      go.addEventListener("click", () => focusItem(a.id));
      row.append(go);
      box.replaceChildren(row);
    }
    const fresh = seen ? serious.filter((a) => !seen.has(a.id)) : [];
    seen = new Set(pending.map((a) => a.id));
    if (!fresh.length) return;
    beep();
    if (navigator.vibrate) navigator.vibrate([300, 150, 300]);
    if ("Notification" in window && Notification.permission === "granted") {
      fresh.forEach((a) => { try { new Notification("Kural: safety incident", { body: `${a.summary} (${who(a.requested_by)})`, tag: a.id, requireInteraction: sevOf(a) === "critical" }); } catch (_) {} });
    }
    document.title = "⚠ Safety incident · Kural";
  }
  $("alertsOn").addEventListener("click", async () => {
    audioCtx = audioCtx || new AudioContext();
    if (audioCtx.state === "suspended") audioCtx.resume();
    let pop = false;
    if ("Notification" in window) pop = (await Notification.requestPermission()) === "granted";
    $("alertsOn").setAttribute("aria-pressed", "true");
    $("alertsLbl").textContent = pop ? "Alerts on" : "Sound on";
    beep();
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) document.title = "Kural · Site engineer"; });

  // compare Gemini Live regions/models from the server itself (takes ~20-40 s, a few hundred tokens)
  $("speedBtn").addEventListener("click", async () => {
    const out = $("speed"); out.hidden = false; out.replaceChildren(el("p", null, "Testing each Gemini region from the server… up to a minute."));
    $("speedBtn").disabled = true;
    try {
      const r = await (await fetch("/api/admin/live-check", { headers: headers() })).json();
      const lines = r.results.map((x) => `${x.location} · ${x.model}: ` + (x.error ? `not available (${x.error.slice(0, 60)})` : `connects in ${x.connect_ms} ms, first answer in ${x.first_audio_ms ?? "–"} ms`));
      const close = el("button", "btn ghost", "Close"); close.addEventListener("click", () => { out.hidden = true; });
      out.replaceChildren(...lines.map((l) => el("p", null, l)),
        el("p", "best", r.fastest ? `Fastest: ${r.fastest.location} with ${r.fastest.model}. Now using ${r.current.location} with ${r.current.model}.` : "No region answered."), close);
    } catch (_) { out.replaceChildren(el("p", null, "The check failed. Try again.")); }
    $("speedBtn").disabled = false;
  });
  ["eodLink", "metricsLink"].forEach((id) => $(id).addEventListener("click", () => { try { localStorage.setItem("kuralReportToken", token); } catch (_) {} }));

  // ---------- sign in ----------
  function signIn() {
    token = $("token").value; name = $("eng").value.trim();
    try { sessionStorage.setItem("kuralToken", token); sessionStorage.setItem("kuralEng", name); } catch (_) {}
    $("engName").textContent = name ? ` · ${name}` : "";
    $("gate").hidden = true; $("board").hidden = false;
    refresh(); clearInterval(timer); timer = setInterval(refresh, 3000);
  }
  function signOut(msg) {
    clearInterval(timer);
    try { sessionStorage.removeItem("kuralToken"); } catch (_) {}
    $("gate").hidden = false; $("board").hidden = true; $("gateErr").textContent = msg || "";
    $("conn").textContent = "Signed out"; $("conn").className = "conn";
  }
  $("gate").addEventListener("submit", (e) => { e.preventDefault(); $("gateErr").textContent = ""; signIn(); });
  try {
    const t = sessionStorage.getItem("kuralToken");
    if (t) { $("token").value = t; $("eng").value = sessionStorage.getItem("kuralEng") || $("eng").value; signIn(); }
  } catch (_) {}
})();
