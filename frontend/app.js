// Kural supervisor app.
// Voice mode: full screen, hands-free. The server's voice detection decides when you stop talking;
// the mic is muted while Kural speaks so Kural never hears (and transcribes) its own voice.
(() => {
  const $ = (id) => document.getElementById(id);
  const feed = $("feed"), entries = $("entries"), scroller = $("scroll");
  const orb = $("orb"), voice = $("voice");
  const params = new URLSearchParams(location.search);
  let userName = params.get("name") || "Murugan";
  try { userName = params.get("name") || localStorage.getItem("kuralSupervisor") || "Murugan"; } catch (_) {}
  const supSel = $("supSel");
  // names from the server, plus any the supervisor added on this phone
  let added = [];
  try { added = JSON.parse(localStorage.getItem("kuralAddedSupervisors") || "[]"); } catch (_) {}
  let baseNames = ["Murugan", "Raja", "Suresh"];
  const fillSupervisors = (names) => {
    if (names) baseNames = names;
    const all = [...new Set([...baseNames, ...added, userName])];
    const add = document.createElement("option"); add.value = "__add"; add.textContent = T("addName");
    supSel.replaceChildren(...all.map((n) => { const o = document.createElement("option"); o.value = o.textContent = n; return o; }), add);
    supSel.value = userName;
  };
  fillSupervisors(["Murugan", "Raja", "Suresh"]);
  $("today").textContent = new Date().toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long" });
  const setChrome = () => document.documentElement.style.setProperty("--chrome", $("chrome").offsetHeight + "px");
  setChrome();
  $("stateSub").textContent = T("dockSub");

  let ws = null, wantOpen = false, retries = 0, greeted = false, greetNext = false;
  const VOICE_KEY = "kuralVoice";
  let voiceName = "Kore";
  try { voiceName = localStorage.getItem(VOICE_KEY) || "Kore"; } catch (_) {}
  const pickers = [$("voiceSel"), $("voiceSel2")];
  pickers.forEach((sel) => {
    sel.value = voiceName;
    sel.addEventListener("change", () => {
      voiceName = sel.value;
      pickers.forEach((o) => { o.value = voiceName; });
      try { localStorage.setItem(VOICE_KEY, voiceName); } catch (_) {}
      restartSession();   // the voice is fixed per Gemini session: reconnect quietly with the new one
    });
  });
  function restartSession(greetAgain = false) {
    if (!ws) return;
    const old = ws; ws = null; retries = 99; old.close(); retries = 0;
    if (greetAgain && !voice.hidden) { greeted = false; greetNext = true; }
    connect().then(() => { if (!voice.hidden && !micMuted) setState("listening"); }).catch(() => {});
  }
  // a different supervisor on the same phone: fresh conversation and site log, Kural greets the new name
  function switchSupervisor(n) {
    userName = n;
    fillSupervisors();
    try { localStorage.setItem("kuralSupervisor", userName); } catch (_) {}
    feed.replaceChildren(); $("intro").hidden = false; lastRole = null;
    loadLog();
    restartSession(true);
  }
  supSel.addEventListener("change", () => {
    if (supSel.value !== "__add") return switchSupervisor(supSel.value);
    supSel.value = userName;
    $("addSup").hidden = false; setChrome(); $("newSup").value = ""; $("newSup").focus();
  });
  $("addSup").addEventListener("submit", (e) => {
    e.preventDefault();
    const n = $("newSup").value.replace(/[^\p{L}\p{M} .'-]/gu, "").replace(/\s+/g, " ").trim();
    if (!n) return;
    const nice = n.replace(/\b\p{L}/gu, (c) => c.toUpperCase());
    if (!baseNames.includes(nice) && !added.includes(nice)) {
      added.push(nice);
      try { localStorage.setItem("kuralAddedSupervisors", JSON.stringify(added)); } catch (_) {}
    }
    $("addSup").hidden = true; setChrome();
    switchSupervisor(nice);
  });
  $("addCancel").addEventListener("click", () => { $("addSup").hidden = true; setChrome(); supSel.focus(); });
  // language: page text changes at once; Kural's spoken language needs a new session
  const langSel = $("langSel");
  langSel.value = kuralLang();
  langSel.addEventListener("change", () => window.kuralSetLang(langSel.value));
  document.addEventListener("kural:lang", () => {
    fillSupervisors(); loadLog();
    langSel.value = kuralLang();
    setState(state); $("stateSub").textContent = latencyText() || T("dockSub");
    setConn(ws && ws.readyState === 1 ? T("connected") : T("notConnected"), ws && ws.readyState === 1 ? "live" : "");
    restartSession();
  });
  let micCtx = null, micNode = null, micStream = null, micMuted = false;
  let playCtx = null, playHead = 0, sources = [], dropAudio = false, speakingTimer = null;
  let lastRole = null, lastBubble = null, lastMs = null, lastNoise = null;
  const latencyText = () => (lastMs == null ? "" : T("answeredIn", { ms: lastMs })
    + (lastNoise ? ` · 🔊 ${Math.round(20 * Math.log10(lastNoise / 32768))} dBFS` : ""));
  const tally = { mat: 0, prog: 0, inc: 0, req: 0 };

  fetch("/health").then((r) => r.json()).then((h) => {
    $("demo").hidden = !h.fake_live;
    if (h.supervisors && h.supervisors.length) fillSupervisors(h.supervisors);
    if (h.site) $("site").textContent = h.site;
    setChrome();
  }).catch(() => {});

  // ---------- states (text from i18n.js, in the chosen language) ----------
  let state = "paused";
  function setState(s) {
    state = s;
    orb.dataset.state = s;
    $("vState").textContent = TS(s)[0];
    $("vSub").textContent = TS(s)[1];
    orb.setAttribute("aria-label", s === "speaking" ? "Stop Kural and talk" : s === "listening" ? "Pause listening" : "Start listening");
    $("state").firstChild.nodeValue = s === "listening" ? T("dockListen") : s === "speaking" ? T("dockSpeak") :
      s === "thinking" ? T("dockThink") : T("dockIdle");
  }
  setTimeout(() => { setState(state); loadLog(); }, 0);   // paint the idle texts in the chosen language
  const setConn = (text, kind = "") => { const c = $("conn"); c.textContent = text; c.className = "conn " + kind; };

  // ---------- connection with automatic reconnect ----------
  function connect() {
    wantOpen = true;
    if (ws && ws.readyState === 1) return Promise.resolve();
    if (ws && ws.readyState === 0) return new Promise((res, rej) => {
      ws.addEventListener("open", () => setTimeout(res, 60), { once: true });
      ws.addEventListener("error", rej, { once: true });
    });
    return new Promise((resolve, reject) => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const greet = greetNext && !greeted ? 1 : 0;
      if (greet) greeted = true;
      greetNext = false;
      const sock = new WebSocket(`${proto}://${location.host}/ws/voice?user=${encodeURIComponent(userName)}&voice=${encodeURIComponent(voiceName)}&greet=${greet}&lang=${kuralLang()}`);
      sock.binaryType = "arraybuffer";
      ws = sock;
      setConn(T("connecting"));
      sock.onmessage = (e) => {
        if (e.data instanceof ArrayBuffer) return playPcm(e.data);
        const ev = JSON.parse(e.data);
        if (ev.type === "ready") { retries = 0; setConn(T("connected"), "live"); resolve(); }
        else onEvent(ev);
      };
      sock.onerror = () => reject(new Error("ws error"));
      sock.onclose = () => {
        if (ws !== sock) return;                 // an old socket closed on purpose (voice change)
        ws = null;
        setConn(T("notConnected"));
        if (wantOpen && retries < 3) {          // dropped by the server (e.g. Gemini 1011): reconnect
          retries++;
          if (!voice.hidden) setState("offline");
          addTurn("system", T("reconnecting"), true);
          setTimeout(() => connect().then(() => { if (!voice.hidden && !micMuted) setState("listening"); })
            .catch(() => {}), 800 * retries);
        } else if (wantOpen) {
          setState("paused");
          addTurn("system", T("noReconnect"), true);
        }
      };
    });
  }

  // ---------- microphone ----------
  async function startMic() {
    if (micStream) { micMuted = false; return; }
    micStream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    micCtx = new AudioContext();
    await micCtx.audioWorklet.addModule("/static/mic-worklet.js?v=20");
    micNode = new AudioWorkletNode(micCtx, "mic-processor");
    let frames = 0;
    micNode.port.onmessage = ({ data }) => {
      const sending = !micMuted && !isSpeaking() && ws && ws.readyState === 1;
      if (sending) ws.send(data.pcm);
      if (sending && ++frames % 25 === 0) {
        const room = roomFloor();
        ws.send(JSON.stringify({ type: "noise", rms: room != null ? room : data.noise, raw: room != null }));
      }
      if (state === "listening") orb.style.setProperty("--level", Math.min(1, data.peak * 2.5).toFixed(2));
    };
    micCtx.createMediaStreamSource(micStream).connect(micNode);
    micMuted = false;
    startRoomMeter();
  }

  // ---------- site noise meter (pilot metrics) ----------
  // The speech mic has the browser's noise suppression and auto gain on, which strip steady site noise before
  // Kural hears it, so its level says nothing about how loud the site is. A second, unprocessed track from the
  // same mic is used only to measure the background level that each reply is timed against.
  let roomStream = null, roomCtx = null, roomTimer = null, roomLevels = [], roomRaw = false;
  async function startRoomMeter() {
    if (roomStream) return;
    try {
      roomStream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false },
      });
      const st = roomStream.getAudioTracks()[0].getSettings();
      roomRaw = st.noiseSuppression === false && st.autoGainControl !== true;
      roomCtx = new AudioContext();
      const an = roomCtx.createAnalyser(); an.fftSize = 2048;
      roomCtx.createMediaStreamSource(roomStream).connect(an);
      const buf = new Float32Array(an.fftSize);
      roomTimer = setInterval(() => {
        if (isSpeaking()) return;                 // Kural's own voice from the speaker is not site noise
        an.getFloatTimeDomainData(buf);
        let s2 = 0; for (let i = 0; i < buf.length; i++) s2 += buf[i] * buf[i];
        roomLevels.push(Math.sqrt(s2 / buf.length) * 32768);
        if (roomLevels.length > 40) roomLevels.shift();   // last 4 s, one reading per 100 ms
      }, 100);
    } catch (err) { roomRaw = false; }
  }
  // background level = the quieter 30% of the last 4 s, so the supervisor's own words don't count as noise
  function roomFloor() {
    if (!roomRaw || roomLevels.length < 10) return null;
    const v = [...roomLevels].sort((a, b) => a - b);
    return Math.round(v[Math.floor(v.length * 0.3)]);
  }
  function stopRoomMeter() {
    if (roomTimer) clearInterval(roomTimer);
    if (roomStream) roomStream.getTracks().forEach((t) => t.stop());
    if (roomCtx) roomCtx.close();
    roomTimer = roomStream = roomCtx = null; roomLevels = []; roomRaw = false;
  }

  function stopMic() {
    if (micNode) micNode.disconnect();
    if (micStream) micStream.getTracks().forEach((t) => t.stop());
    if (micCtx) micCtx.close();
    micNode = micStream = micCtx = null;
    stopRoomMeter();
    orb.style.setProperty("--level", 0);
  }

  // ---------- voice mode ----------
  async function openVoice() {
    voice.hidden = false;
    $("intro").hidden = true;
    ensurePlayer();
    $("vYou").textContent = ""; $("vKural").textContent = "";
    orb.focus();
    greetNext = true;   // Kural says vanakkam in Tamil the first time voice mode opens
    try {
      await connect();
      await startMic();
      setState("listening");
    } catch (err) {
      console.error(err);
      setState(err && err.name === "NotAllowedError" ? "nomic" : "offline");
    }
  }

  // "stop" / "close" / "நிறுத்து": Kural says bye, then the mic closes by itself
  function closeAfterSpeaking(tries = 0) {
    if ((isSpeaking() || state === "thinking") && tries < 40) { setTimeout(() => closeAfterSpeaking(tries + 1), 250); return; }
    if (!voice.hidden) closeVoice(); else { micMuted = true; stopMic(); setState("paused"); }
  }

  function closeVoice() {
    micMuted = true;
    stopMic();
    voice.hidden = true;
    setState("paused");
    $("mic").focus();
  }

  orb.addEventListener("click", async () => {
    if (state === "speaking" || state === "thinking") {   // barge in: stop Kural, listen again
      stopPlayback();
      dropAudio = true;                                  // ignore the rest of this answer
      setState("listening");
      return;
    }
    if (state === "listening") { micMuted = true; setState("paused"); return; }
    try { await connect(); await startMic(); micMuted = false; setState("listening"); }
    catch (err) { setState(err && err.name === "NotAllowedError" ? "nomic" : "offline"); }
  });
  $("mic").addEventListener("click", openVoice);
  $("vClose").addEventListener("click", closeVoice);
  // Esc closes voice mode, but not when it was pressed to close the voice dropdown.
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || voice.hidden || e.defaultPrevented) return;
    if (e.target && e.target.tagName === "SELECT") return;
    closeVoice();
  });

  // ---------- typed fallback ----------
  async function sendText(text) {
    if (!text) return;
    ensurePlayer();
    $("intro").hidden = true;
    addTurn("user", text, true);
    lastRole = null;
    try {
      await connect();
      ws.send(JSON.stringify({ type: "text", text }));
      setState("thinking");
    } catch (_) {
      addTurn("system", T("noServer"), true);
    }
  }
  // the typed box grows with the text (up to about 5 lines, then scrolls) so the whole update stays visible
  const typed = $("typed");
  const fitTyped = () => { typed.style.height = "auto"; typed.style.height = Math.min(typed.scrollHeight + 2, 150) + "px"; };
  typed.addEventListener("input", fitTyped);
  typed.addEventListener("keydown", (e) => {   // Enter sends, Shift+Enter starts a new line
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("typeForm").requestSubmit(); }
  });
  $("typeForm").addEventListener("submit", (e) => {
    e.preventDefault(); sendText(typed.value.trim()); typed.value = ""; fitTyped();
  });
  document.querySelectorAll(".try").forEach((b) => b.addEventListener("click", () => sendText(b.dataset.text)));   // text follows the language
  window.addEventListener("pagehide", () => { wantOpen = false; if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "stop" })); });

  // ---------- playback (24 kHz PCM) ----------
  function ensurePlayer() {
    if (!playCtx) playCtx = new AudioContext({ sampleRate: 24000 });
    if (playCtx.state === "suspended") playCtx.resume();
  }
  const isSpeaking = () => playCtx && playHead > playCtx.currentTime;

  function playPcm(buf) {
    if (dropAudio) return;
    ensurePlayer();
    const pcm = new Int16Array(buf);
    const audio = playCtx.createBuffer(1, pcm.length, 24000);
    const ch = audio.getChannelData(0);
    let peak = 0;
    for (let i = 0; i < pcm.length; i++) { ch[i] = pcm[i] / 0x8000; peak = Math.max(peak, Math.abs(ch[i])); }
    const src = playCtx.createBufferSource();
    src.buffer = audio;
    src.connect(playCtx.destination);
    playHead = Math.max(playHead, playCtx.currentTime + 0.03);
    src.start(playHead);
    playHead += audio.duration;
    sources.push(src);
    src.onended = () => { sources = sources.filter((s) => s !== src); };
    setState("speaking");
    orb.style.setProperty("--level", Math.min(1, peak * 1.5).toFixed(2));
    clearTimeout(speakingTimer);
    // when the queued audio finishes, go back to listening (hands-free)
    speakingTimer = setTimeout(afterSpeaking, (playHead - playCtx.currentTime) * 1000 + 250);
  }

  function afterSpeaking() {
    if (isSpeaking()) { speakingTimer = setTimeout(afterSpeaking, 150); return; }
    orb.style.setProperty("--level", 0);
    setState(voice.hidden ? "paused" : (micMuted ? "paused" : "listening"));
  }

  function stopPlayback() {
    sources.forEach((s) => { try { s.stop(); } catch (_) {} });
    sources = []; playHead = 0;
    clearTimeout(speakingTimer);
  }

  // ---------- events from the server ----------
  function onEvent(ev) {
    switch (ev.type) {
      case "transcript":
        if (ev.role === "kural") ev.text = ev.text.replace(/SYSTEM UPDATE:\s*|ENGINEER REPLY:\s*|SESSION START:\s*|\(Kural app opened[^)]*\)\s*|\(PHOTO PHO-[^)]*\)\s*/gi, "");
        if (!ev.text) break;
        addTurn(ev.role, ev.text);
        if (ev.role === "user") flagUnclear(lastBubble);
        if (ev.role === "user") { $("vYou").textContent = lastBubble.querySelector(".txt").textContent; if (state === "listening") setState("thinking"); }
        if (ev.role === "kural") $("vKural").textContent = lastBubble.querySelector(".txt").textContent;
        break;
      case "tool":
        // a follow-up question ("PO number?") saves nothing, so it doesn't belong in the site log
        if (ev.result && (ev.result.saved === false || (ev.result.duplicate && ev.result.ask_user))) break;
        // look-ups (status, stock, SOP, report) are answers, not records: keep them out of the site log
        if (ev.name === "end_conversation") { closeAfterSpeaking(); break; }
        if (["check_status", "check_stock", "search_sop", "daily_report", "my_reports"].includes(ev.name)) break;
        addEntry(ev); break;
      case "engineer_reply": showReply(ev); break;
      case "message_closed": markSeen(ev); break;
      case "approval_update": markDecided(ev); break;
      case "latency": lastMs = ev.ms; lastNoise = ev.raw ? ev.noise : null; $("stateSub").textContent = latencyText(); break;
      case "usage": if (window.kuralUsage) window.kuralUsage(ev); break;
      case "interrupted": stopPlayback(); lastRole = null; afterSpeaking(); break;
      case "turn_complete":
        lastRole = null; dropAudio = false;
        if (!isSpeaking()) afterSpeaking();
        break;
      case "error":
        addTurn("system", T("connProblem") + " (" + ev.message.slice(0, 120) + ")", true);
        break;
    }
  }

  // Speech-to-text sometimes returns another Indian script (e.g. Gujarati) for Tanglish. Kural's own
  // understanding is usually fine, so say the transcript is unclear instead of showing gibberish.
  // Indic scripts other than the chosen language's own (Tamil 0B80, Devanagari 0900, Telugu 0C00).
  const OWN = { ta: [0x0B80, 0x0BFF], hi: [0x0900, 0x097F], te: [0x0C00, 0x0C7F], en: [0, 0] };
  function foreignScript(text) {
    const [lo, hi] = OWN[kuralLang()] || OWN.ta;
    for (const ch of text) {
      const c = ch.codePointAt(0);
      if (c >= 0x0900 && c <= 0x0DFF && !(c >= lo && c <= hi) && !(c >= 0x0B80 && c <= 0x0BFF && kuralLang() === "en")) return true;
    }
    return false;
  }
  function flagUnclear(bubble) {
    const t = bubble && bubble.querySelector(".txt");
    if (t && foreignScript(t.textContent)) {
      t.textContent = T("unclear");
      bubble.classList.add("unclear");
    }
  }

  function addTurn(role, text, fresh = false) {
    if (role === lastRole && lastBubble && !fresh) {
      lastBubble.querySelector(".txt").textContent += text;
    } else {
      lastBubble = document.createElement("p");
      lastBubble.className = "turn " + role;
      if (role === "kural") {
        const by = document.createElement("span"); by.className = "by"; by.textContent = "Kural"; by.lang = "en";
        lastBubble.append(by);
      }
      if (role === "user" && !fresh) {   // spoken (not typed): this is the automatic transcript
        const h = document.createElement("span"); h.className = "heard"; h.textContent = T("heard");
        lastBubble.append(h);
      }
      const t = document.createElement("span"); t.className = "txt"; t.textContent = text;
      lastBubble.append(t);
      feed.append(lastBubble);
      lastRole = role;
      $("intro").hidden = true;
    }
    scroller.scrollTop = scroller.scrollHeight;
  }

  // ---------- site log ----------
  function describe(ev) {
    const r = ev.result || {};
    if (!r.ok) return { title: T("notSaved"), text: r.ask_user || T("notSavedText"), status: ["info", T("notSaved")] };
    if (r.duplicate) {
      const id = r.incident_id || r.receipt_id || r.request_id || r.progress_id || "";
      return { title: T("already"), text: T("alreadyText", { id }), status: ["dup", T("noDup")], dup: true };
    }
    switch (ev.name) {
      case "log_material": {
        const f = (r.flags || [])[0];
        const unit = (ev.args && ev.args.unit) || "";
        let text = `${r.quantity} ${unit} ${r.item}, Block ${r.block}` + (r.po_id ? ` · against ${r.po_id}` : "");
        if (f && f.type === "unknown_po") return { title: T("poUnknown"), text: r.summary || text, status: ["wait", T("toEngineer")], ref: r.receipt_id };
        if (!f) return { title: T("matReceived"), text, status: ["saved", T("matchesPo")], ref: r.receipt_id };
        const title = f.type === "no_po" ? T("noPo") : T("poMismatch");
        return { title, text: r.summary || text, status: ["wait", T("toEngineer")], ref: r.receipt_id };
      }
      case "update_progress":
        return { title: T("progress", { a: r.activity }),
                 text: `Block ${r.block}${r.floor ? ", floor " + r.floor : ""}: ${r.status.replace("_", " ")}`
                       + (r.percent_complete != null && r.status !== "completed" ? ` (${r.percent_complete}%)` : "")
                       + (r.pending_work && r.pending_work !== "none" ? ` · pending: ${r.pending_work}` : ""),
                 status: ["saved", T("saved")], ref: r.progress_id };
      case "raise_incident":
        return { title: T("incident"), text: r.summary || `${r.incident_id} · ${(ev.args && ev.args.description) || ""}`,
                 status: ["hazard", T("waitEngineer")], ref: r.incident_id };
      case "request_resource":
        return { title: T("resReq"), text: r.summary, status: ["wait", T("toEngineer")], ref: r.request_id };
      case "send_to_engineer":
        return { title: r.kind === "question" ? T("question") : T("told"), text: r.text,
                 status: ["wait", T("waitReply")], ref: r.message_id };
      case "correct_record": {
        fixEntry(r);
        return { title: T("corrected"), text: `${r.record_id}: ${r.field} ${r.old} → ${r.new}`, status: ["saved", T("engineerSees")] };
      }
      case "check_status": return { title: "Status check", text: r.pending ? `${r.pending} still waiting for the engineer` : "Nothing waiting for the engineer", status: ["info", "Looked up"] };
      case "check_stock": return { title: "Stock check", text: `${r.item}: ${r.qty} in stock`, status: ["info", "Looked up"] };
      case "search_sop": return { title: "SOP lookup", text: (r.results || []).map((s) => `${s.id} ${s.title}`).join("; ") || "No matching SOP", status: ["info", "Looked up"] };
      case "daily_report": return { title: "Daily report", text: `${r.materials.length} materials, ${r.progress.length} progress, ${r.incidents.length} incidents`, status: ["info", "Generated"] };
      case "_reply": return { title: T("instruction", { n: ev.reply.replied_by }), text: pick(ev.reply.reply, ev.reply, "reply"), status: ["saved", T("fromEngineer")], ref: ev.reply.message_id };
      default: return { title: ev.name, text: "", status: ["info", "Done"] };
    }
  }

  function fixEntry(r) {
    const li = entries.querySelector(`[data-ref="${CSS.escape(r.record_id)}"]`);
    if (!li) return;
    const p = li.querySelector("p");
    if (r.summary) p.textContent = r.summary;
    else if (r.field === "block") p.textContent = p.textContent.replace(`Block ${r.old}`, `Block ${r.new}`);
    else if (r.field === "quantity" && p.textContent.includes(String(r.old))) p.textContent = p.textContent.replace(String(r.old), String(r.new));
    else p.textContent = `${p.textContent} (${r.field}: ${r.new})`;
  }

  function markDecided(ev) {
    const li = entries.querySelector(`[data-ref="${CSS.escape(ev.ref_id || "")}"]`);
    if (!li) return;
    const ok = ev.status === "approved";
    const chip = li.querySelector(".status");
    chip.className = "status " + (ok ? "saved" : "wait");
    chip.textContent = T(ok ? "approvedBy" : "rejectedBy", { n: ev.decided_by });
    li.querySelectorAll(".why").forEach((n) => n.remove());
    if (ev.comment) { const why = document.createElement("p"); why.className = "why"; why.textContent = T("reason", { t: pick(ev.comment, ev, "comment") }); chip.before(why); }
  }

  // ---------- today's log from the server (survives a reload or a supervisor switch) ----------
  const LOOKUPS = ["check_status", "check_stock", "search_sop", "daily_report"];
  async function loadLog() {
    const who = userName;
    entries.replaceChildren(); $("emptyLog").hidden = false;
    Object.keys(tally).forEach((k) => { tally[k] = 0; }); paintTally();
    try {
      const r = await fetch(`/api/supervisor/log?name=${encodeURIComponent(who)}`, { cache: "no-store" });
      if (!r.ok || who !== userName) return;
      const data = await r.json();
      if (!feed.children.length && data.turns && data.turns.length) {   // today's conversation, after a reload
        $("intro").hidden = true;
        for (const t of data.turns) {
          if (t.user) { addTurn("user", t.user, true); flagUnclear(lastBubble); }
          const k = (t.kural || "").replace(/SYSTEM UPDATE:\s*|ENGINEER REPLY:\s*|\(Kural app opened[^)]*\)\s*|\(PHOTO PHO-[^)]*\)\s*/gi, "");
          if (k) addTurn("kural", k, true);
        }
        lastRole = null;
      }
      for (const ev of data.events) {
        if (ev.type === "tool" && !LOOKUPS.includes(ev.name)) addEntry(ev, ev.at);
        else if (ev.type === "approval_update") markDecided(ev);
        else if (ev.type === "engineer_reply") showReply(ev, ev.at);
        else if (ev.type === "message_closed") markSeen(ev);
      }
    } catch (_) {}
  }

  // ---------- site photos: Gemini reads them, Kural confirms by voice ----------
  function shrink(file) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => {
        const k = Math.min(1, 1280 / Math.max(img.width, img.height));
        const c = document.createElement("canvas");
        c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
        c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
        let url = c.toDataURL("image/jpeg", 0.72);
        if (url.length > 1100000) url = c.toDataURL("image/jpeg", 0.5);
        URL.revokeObjectURL(img.src);
        resolve(url);
      };
      img.onerror = reject;
      img.src = URL.createObjectURL(file);
    });
  }
  async function sendPhoto(file) {
    if (!file) return;
    ensurePlayer();
    $("intro").hidden = true;
    const fig = document.createElement("figure"); fig.className = "turn user photo";
    const img = document.createElement("img"); img.alt = ""; img.src = URL.createObjectURL(file);
    const cap = document.createElement("figcaption"); cap.textContent = T("reading");
    fig.append(img, cap); feed.append(fig); lastRole = null;
    scroller.scrollTop = scroller.scrollHeight;
    try {
      const data = await shrink(file);
      const r = await fetch("/api/photos", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ image_b64: data, mime: "image/jpeg", supervisor: userName }) });
      if (!r.ok) throw new Error(await r.text());
      const out = await r.json();
      cap.textContent = out.analysis.description || "";
      await connect();
      ws.send(JSON.stringify({ type: "text", text: out.hint }));
      setState("thinking");
    } catch (err) {
      console.error(err);
      cap.textContent = T("photoFail"); fig.classList.add("unclear");
    }
  }
  $("camBtn").addEventListener("click", () => $("camFile").click());
  $("vCam").addEventListener("click", () => $("camFile").click());
  $("camFile").addEventListener("change", (e) => { sendPhoto(e.target.files[0]); e.target.value = ""; });

  // Tamil page: show the engineer's words in Tamil (translated on the server), with the original underneath
  function pick(en, ev, field) {
    const tr = ev && ev[`${field}_${kuralLang()}`];
    return kuralLang() !== "en" && tr ? `${tr}\n(${en})` : en;
  }
  function paintTally() { $("tMat").textContent = tally.mat; $("tProg").textContent = tally.prog; $("tInc").textContent = tally.inc; $("tReq").textContent = tally.req; }

  function markSeen(ev) {
    const li = ev.message_id && entries.querySelector(`[data-ref="${CSS.escape(ev.message_id)}"]`);
    if (!li) return;
    const chip = li.querySelector(".status");
    chip.className = "status saved"; chip.textContent = T("seenBy", { n: ev.closed_by });
  }

  function showReply(ev, at) {
    const li = ev.message_id && entries.querySelector(`[data-ref="${CSS.escape(ev.message_id)}"]`);
    if (li) {
      const chip = li.querySelector(".status");
      chip.className = "status saved"; chip.textContent = T("repliedBy", { n: ev.replied_by });
      const p = document.createElement("p"); p.className = "why"; p.textContent = `${ev.replied_by}: ${pick(ev.reply, ev, "reply")}`;
      chip.before(p);
    } else {
      addEntry({ name: "_reply", result: { ok: true }, reply: ev }, at);
    }
  }

  const TALLY = { log_material: "mat", update_progress: "prog", raise_incident: "inc", request_resource: "req" };
  const isToday = (dt) => dt.toDateString() === new Date().toDateString();
  // the ticket number the engineer sees (APP-…), or the record number when nothing needs approval
  const ticketOf = (r) => r.approval_id || ((r.flags || []).find((f) => f.approval_id) || {}).approval_id
    || r.incident_id || r.receipt_id || r.request_id || r.progress_id || r.message_id || "";

  function addEntry(ev, at) {
    const d = describe(ev);
    const li = document.createElement("li"); li.className = "entry";
    if (d.ref) li.dataset.ref = d.ref;
    const time = document.createElement("time");
    const now = at ? new Date(at) : new Date();
    time.dateTime = now.toISOString();
    const hm = now.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false });
    time.textContent = isToday(now) ? hm : `${now.toLocaleDateString("en-IN", { day: "numeric", month: "short" })} ${hm}`;
    if (!isToday(now)) li.classList.add("older");
    const r = ev.result || {};
    if (r.ok && !r.duplicate && TALLY[ev.name] && isToday(now)) tally[TALLY[ev.name]]++;
    const h = document.createElement("h3"); h.textContent = d.title;
    const ticket = r.ok && !r.duplicate ? ticketOf(r) : "";
    if (ticket) { const t = document.createElement("span"); t.className = "ticket"; t.textContent = ticket; h.append(t); }
    const p = document.createElement("p"); p.textContent = d.text;
    const s = document.createElement("span"); s.className = "status " + d.status[0]; s.textContent = d.status[1];
    li.append(time, h, p);
    if (ev.result && ev.result.photo_id) { const ph = document.createElement("p"); ph.className = "why"; ph.textContent = T("photoAttached"); li.append(ph); }
    li.append(s);
    entries.prepend(li);
    $("emptyLog").hidden = true;
    paintTally();
  }
})();
