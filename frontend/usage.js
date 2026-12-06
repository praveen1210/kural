// Header token-usage button + panel, shared by the supervisor and engineer pages.
(() => {
  const btn = document.getElementById("usageBtn"), pop = document.getElementById("usagePop");
  if (!btn || !pop) return;
  const n = (v) => Number(v || 0).toLocaleString("en-IN");
  const inr = (v) => "₹" + Number(v || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const set = (id, t) => { const e = document.getElementById(id); if (e) e.textContent = t; };
  let last = null;

  function paint(d) {
    if (d.today) {
      set("uTodayTok", n(d.today.tokens));
      set("uTodayCost", inr(d.today.cost_inr));
      set("uTurns", `${n(d.today.turns)} ${d.today.turns === 1 ? "answer" : "answers"} today`);
      btn.querySelector(".ucount").textContent = d.today.tokens >= 1000 ? (d.today.tokens / 1000).toFixed(d.today.tokens >= 100000 ? 0 : 1) + "k" : n(d.today.tokens);
    }
    if (last) set("uLast", `Last answer: ${n(last.tokens)} tokens, ${inr(last.cost_inr)}`);
    if (d.all_time) {
      set("uAll", inr(d.all_time.cost_inr));
      set("uLeft", inr(d.credit_left_inr));
      const used = Math.min(100, (d.all_time.cost_inr / d.credit_inr) * 100);
      const bar = document.getElementById("uBar"); if (bar) bar.style.width = used.toFixed(1) + "%";
      set("uPct", `${used < 0.1 && used > 0 ? "<0.1" : used.toFixed(1)}% of the ₹9,244 credit used`);
    }
  }

  async function load() {
    try { const r = await fetch("/api/usage/today", { cache: "no-store" }); if (r.ok) paint(await r.json()); } catch (_) {}
  }
  function open(show) {
    pop.hidden = !show; btn.setAttribute("aria-expanded", String(show));
    if (show) load();
  }
  btn.addEventListener("click", (e) => { e.stopPropagation(); open(pop.hidden); });
  document.addEventListener("click", (e) => { if (!pop.hidden && !pop.contains(e.target)) open(false); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !pop.hidden) { open(false); btn.focus(); } });

  // live updates from the voice socket (supervisor page)
  window.kuralUsage = (ev) => {
    last = ev.turn;
    paint({ today: ev.today });
    btn.classList.remove("bump"); void btn.offsetWidth; btn.classList.add("bump");
    if (!pop.hidden) load();
  };
  load();
  setInterval(load, 30000);
})();
