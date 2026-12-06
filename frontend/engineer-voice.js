// "Ask Kural" on the engineer page: a read-only voice agent. It reads out what is pending and passes the
// engineer's replies to supervisors. Approving and rejecting stay on the cards, done by the engineer.
(() => {
  const $ = (id) => document.getElementById(id);
  const btn = $("askMic");
  if (!btn) return;
  let ws = null, micCtx = null, micNode = null, micStream = null, on = false, greeted = false;
  let playCtx = null, playHead = 0, sources = [], lastRole = null, pendingHint = "";

  const setState = (t) => { $("askState").textContent = t; };
  const speaking = () => playCtx && playHead > playCtx.currentTime;
  const clean = (t) => t.replace(/\((Engineer page opened|The engineer wants to reject)[^)]*\)/g, "");

  function show(role, text) {
    const line = role === "user" ? $("askYou") : $("askKural");
    if (lastRole !== role) line.textContent = (role === "user" ? "You: " : "Kural: ");
    lastRole = role;
    line.textContent += text;
    line.hidden = false;
  }

  function play(buf) {
    if (!playCtx) playCtx = new AudioContext({ sampleRate: 24000 });
    const pcm = new Int16Array(buf);
    const audio = playCtx.createBuffer(1, pcm.length, 24000);
    const ch = audio.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 0x8000;
    const src = playCtx.createBufferSource();
    src.buffer = audio; src.connect(playCtx.destination);
    playHead = Math.max(playHead, playCtx.currentTime + 0.03);
    src.start(playHead); playHead += audio.duration;
    sources.push(src); src.onended = () => { sources = sources.filter((s) => s !== src); };
    setState("Kural is speaking…");
  }

  function stopAll() {
    on = false;
    btn.setAttribute("aria-pressed", "false"); btn.classList.remove("live");
    $("askLabel").textContent = "Ask Kural";
    sources.forEach((s) => { try { s.stop(); } catch (_) {} }); sources = []; playHead = 0;
    if (micNode) micNode.disconnect();
    if (micStream) micStream.getTracks().forEach((t) => t.stop());
    if (micCtx) micCtx.close();
    micNode = micStream = micCtx = null;
    if (ws) { const w = ws; ws = null; try { w.send(JSON.stringify({ type: "stop" })); } catch (_) {} w.close(); }
  }

  async function start() {
    const who = window.kuralEngineer ? window.kuralEngineer() : { token: "", name: "" };
    if (!playCtx) playCtx = new AudioContext({ sampleRate: 24000 });
    if (playCtx.state === "suspended") playCtx.resume();
    on = true;
    btn.setAttribute("aria-pressed", "true"); btn.classList.add("live");
    $("askLabel").textContent = "Stop";
    setState("Connecting…");
    const proto = location.protocol === "https:" ? "wss" : "ws";
    let voice = "Kore";
    try { voice = localStorage.getItem("kuralVoice") || "Kore"; } catch (_) {}
    const greet = greeted ? 0 : 1; greeted = true;
    ws = new WebSocket(`${proto}://${location.host}/ws/engineer?token=${encodeURIComponent(who.token)}&name=${encodeURIComponent(who.name)}&voice=${voice}&greet=${greet}`);
    ws.binaryType = "arraybuffer";
    ws.onmessage = (e) => {
      if (e.data instanceof ArrayBuffer) return play(e.data);
      const ev = JSON.parse(e.data);
      if (ev.type === "ready") {
        setState("Listening… ask your question.");
        if (pendingHint) { ws.send(JSON.stringify({ type: "text", text: pendingHint })); pendingHint = ""; }
      }
      else if (ev.type === "transcript") { const t = clean(ev.text); if (t.trim()) show(ev.role, t); }
      else if (ev.type === "tool" && ev.name === "reply_to_supervisor" && ev.result && ev.result.ok) setState("Sent to the supervisor.");
      else if (ev.type === "tool" && ev.name === "end_conversation") { closeWhenQuiet(); }
      else if (ev.type === "tool" && ev.name === "open_item" && ev.result && ev.result.ok) {
        if (window.kuralFocus) window.kuralFocus(ev.result.target);
      }
      else if (ev.type === "tool" && ev.name === "show_list" && ev.result && ev.result.ok) {
        if (window.kuralFilter) window.kuralFilter(ev.result.filter);
      }
      else if (ev.type === "tool" && ev.name === "prepare_rejection" && ev.result && ev.result.ok) {
        if (window.kuralDraftReject) window.kuralDraftReject(ev.result.approval_id, ev.result.reason);
        setState("Reason filled in. Check it and tap Reject with this reason.");
      }
      else if (ev.type === "turn_complete") { lastRole = null; setTimeout(loadHistory, 600); setTimeout(() => { if (on && !speaking()) setState("Listening…"); }, 400); }
      else if (ev.type === "interrupted") { sources.forEach((s) => { try { s.stop(); } catch (_) {} }); playHead = 0; }
      else if (ev.type === "error") setState("Kural had a problem: " + (ev.message || "try again"));
    };
    ws.onclose = (e) => {
      if (!on) return;
      setState(e.code === 4401 ? "Sign in again: the engineer token is not right." : "Connection closed. Tap Ask Kural to start again.");
      stopAll();
    };
    try {
      micStream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      micCtx = new AudioContext();
      await micCtx.audioWorklet.addModule("/static/mic-worklet.js?v=18");
      micNode = new AudioWorkletNode(micCtx, "mic-processor");
      // half-duplex like the supervisor app: the mic is muted while Kural speaks
      let frames = 0;
      micNode.port.onmessage = ({ data }) => {
        if (!(ws && ws.readyState === 1 && !speaking())) return;
        ws.send(data.pcm);
        if (++frames % 50 === 0) ws.send(JSON.stringify({ type: "noise", rms: data.noise }));
      };
      micCtx.createMediaStreamSource(micStream).connect(micNode);
    } catch (err) {
      setState(err && err.name === "NotAllowedError" ? "Allow microphone access in the browser, then tap Ask Kural." : "Microphone not available.");
      stopAll();
    }
  }

  // "stop" / "close": let Kural finish its goodbye, then switch the mic off
  function closeWhenQuiet(tries = 0) {
    if (speaking() && tries < 40) { setTimeout(() => closeWhenQuiet(tries + 1), 250); return; }
    stopAll(); setState("Stopped. Tap Ask Kural to talk again.");
  }

  // today's conversation with Kural, so a reload doesn't lose it
  async function loadHistory() {
    const who = window.kuralEngineer ? window.kuralEngineer() : null;
    if (!who || !who.token) return setTimeout(loadHistory, 1000);
    try {
      const r = await fetch(`/api/engineer/turns?name=${encodeURIComponent(who.name)}`, { headers: { "X-Engineer-Token": who.token } });
      if (!r.ok) return;
      const turns = await r.json();
      const list = $("askHistory");
      list.replaceChildren(...turns.flatMap((t) => [t.user && ["You", t.user], t.kural && ["Kural", clean(t.kural)]].filter(Boolean)
        .map(([w, txt]) => { const li = document.createElement("li"); const b = document.createElement("b"); b.textContent = w + ": "; li.append(b, txt); return li; })));
      $("askHistBox").hidden = !turns.length;
      $("askHistCount").textContent = turns.length;
    } catch (_) {}
  }
  loadHistory();

  btn.addEventListener("click", () => (on ? stopAll() : start()));
  // "Say the reason" on a reject box: start Kural (if needed) and tell it which card the engineer means
  window.kuralAsk = (hint) => {
    if (on && ws && ws.readyState === 1) { ws.send(JSON.stringify({ type: "text", text: hint })); return; }
    pendingHint = hint; greeted = true;   // skip the greeting: go straight to the question
    if (!on) start();
    btn.scrollIntoView({ behavior: "smooth", block: "nearest" });
  };
  window.addEventListener("pagehide", stopAll);
})();
