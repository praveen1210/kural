// Supervisor page language: Tamil (default), English, Hindi or Telugu. Kural's spoken language follows the choice.
(() => {
  const LANGS = ["ta", "en", "hi", "te"];
  const D = {
    supervisor: ["சூப்பர்வைசர்", "Supervisor", "सुपरवाइज़र", "సూపర్‌వైజర్"],
    voice: ["குரல்", "Kural's voice", "आवाज़", "గొంతు"],
    voiceShort: ["குரல்", "Voice", "आवाज़", "గొంతు"],
    language: ["மொழி", "Language", "भाषा", "భాష"],
    introH1: ["இன்றைய அப்டேட் சொல்லுங்க", "Tell me today's update", "आज का अपडेट बताइए", "ఈరోజు అప్‌డేట్ చెప్పండి"],
    introP: ["தமிழ், English அல்லது Tanglish-ல சொல்லுங்க. மெட்டீரியல், வேலை, சேஃப்டி எல்லாம் Kural பதிவு பண்ணும்; PO-வோட செக் பண்ணி, ரிஸ்க் இருந்தா இன்ஜினியருக்கு அனுப்பும்.", "Say today's update in Tamil, English or Tanglish. Kural saves the materials, progress and safety records, checks them against the PO, and sends anything risky to the site engineer.", "हिंदी, English या Hinglish में बोलिए। Kural material, काम और safety का रिकॉर्ड रखेगा, PO से मिलाएगा, और जोखिम वाली बात engineer को भेजेगा।", "తెలుగు, English లేదా రెండూ కలిపి చెప్పండి. Kural మెటీరియల్, పని, సేఫ్టీ రికార్డులు రాస్తుంది, PO తో సరిచూస్తుంది, రిస్క్ ఉన్నవి engineer కి పంపుతుంది."],
    tryH: ["இப்படி சொல்லிப் பாருங்க", "Try saying", "ऐसे बोलकर देखिए", "ఇలా చెప్పి చూడండి"],
    try1: ["மெட்டீரியல், வேலை, சேஃப்டி — ஒரே வாக்கியத்தில்", "Material, progress and a safety incident in one sentence", "सामान, काम और safety — एक ही वाक्य में", "మెటీరియల్, పని, సేఫ్టీ — ఒకే వాక్యంలో"],
    try2: ["English-ல வேலை அப்டேட்", "Progress update", "काम की प्रगति", "పని పురోగతి"],
    try3: ["சிமெண்ட் எப்படி அடுக்கணும்? SOP-ல இருந்து பதில்", "Ask how to stack cement; Kural answers from the site SOP", "सीमेंट कैसे रखें? साइट SOP से जवाब", "సిమెంట్ ఎలా పేర్చాలి? సైట్ SOP నుండి సమాధానం"],
    typePh: ["சத்தமா இருக்கா? இங்கே டைப் பண்ணுங்க", "Too noisy? Type it here", "बहुत शोर है? यहाँ टाइप कीजिए", "చాలా శబ్దం ఉందా? ఇక్కడ టైప్ చేయండి"],
    send: ["அனுப்பு", "Send", "भेजें", "పంపు"],
    logH: ["சைட் லாக் · கடந்த 7 நாள்", "Site log · last 7 days", "साइट लॉग · पिछले 7 दिन", "సైట్ లాగ్ · గత 7 రోజులు"],
    tMat: ["மெட்டீரியல்", "materials", "सामान", "మెటీరియల్"],
    tProg: ["வேலை", "progress", "काम", "పని"],
    tInc: ["சேஃப்டி", "incidents", "सेफ्टी", "సేఫ్టీ"],
    tReq: ["தேவைகள்", "requests", "ज़रूरतें", "అవసరాలు"],
    emptyLog: ["இன்னும் எதுவும் பதிவு ஆகல. நீங்க சொல்றது இங்கே வரும்.", "Nothing saved yet today. Your first spoken update will appear here.", "आज अभी कुछ दर्ज नहीं हुआ। आप जो बोलेंगे, वो यहाँ दिखेगा।", "ఈరోజు ఇంకా ఏమీ నమోదు కాలేదు. మీరు చెప్పేది ఇక్కడ కనిపిస్తుంది."],
    vHint: ["வட்டத்தை தட்டினா நிறுத்தலாம். ✕ தட்டினா பேச்சு எழுத்தா தெரியும்.", "Tap the circle to pause or to stop Kural talking. Close (✕) to read the conversation.", "रोकने के लिए गोले को दबाइए। बातचीत पढ़ने के लिए ✕ दबाइए।", "ఆపడానికి వృత్తాన్ని నొక్కండి. మాటలు చదవడానికి ✕ నొక్కండి."],
    st_listening: [["கேட்கிறேன்… பேசுங்க", "அப்டேட் சொல்லுங்க"], ["Listening… speak now", "Say your update."], ["सुन रहा हूँ… बोलिए", "अपना अपडेट बताइए"], ["వింటున్నాను… చెప్పండి", "మీ అప్‌డేట్ చెప్పండి"]],
    st_thinking: [["பதிவு பண்றேன்…", "செக் பண்ணிட்டு இருக்கேன்"], ["Saving…", "Saving and checking your update."], ["दर्ज कर रहा हूँ…", "जाँच कर रहा हूँ"], ["నమోదు చేస్తున్నాను…", "సరిచూస్తున్నాను"]],
    st_speaking: [["Kural பேசுது", "நிறுத்த வட்டத்தை தட்டுங்க"], ["Kural is speaking", "Tap the circle to stop Kural and talk."], ["Kural बोल रहा है", "रोकने के लिए गोले को दबाइए"], ["Kural మాట్లాడుతోంది", "ఆపడానికి వృత్తాన్ని నొక్కండి"]],
    st_paused: [["நிறுத்தி வெச்சிருக்கேன்", "பேச வட்டத்தை தட்டுங்க"], ["Paused", "Tap the circle to talk again."], ["रुका हुआ है", "बोलने के लिए गोले को दबाइए"], ["ఆపి ఉంచాను", "మాట్లాడటానికి వృత్తాన్ని నొక్కండి"]],
    st_offline: [["மறுபடி கனெக்ட் பண்றேன்…", "இணைப்பு போச்சு"], ["Reconnecting…", "Connection dropped."], ["फिर से जोड़ रहा हूँ…", "कनेक्शन टूट गया"], ["మళ్లీ కనెక్ట్ చేస్తున్నాను…", "కనెక్షన్ పోయింది"]],
    st_nomic: [["மைக் அனுமதி வேணும்", "பிரவுசர்ல மைக் அனுமதி கொடுத்து வட்டத்தை தட்டுங்க"], ["Microphone needed", "Allow microphone access in the browser, then tap the circle."], ["माइक की अनुमति चाहिए", "ब्राउज़र में माइक की अनुमति दीजिए, फिर गोले को दबाइए"], ["మైక్ అనుమతి కావాలి", "బ్రౌజర్‌లో మైక్ అనుమతి ఇచ్చి వృత్తాన్ని నొక్కండి"]],
    dockIdle: ["மைக்கை தட்டி பேசுங்க", "Tap the mic and speak", "माइक दबाकर बोलिए", "మైక్ నొక్కి మాట్లాడండి"],
    dockListen: ["கேட்கிறேன்…", "Listening…", "सुन रहा हूँ…", "వింటున్నాను…"],
    dockSpeak: ["Kural பேசுது", "Kural is speaking", "Kural बोल रहा है", "Kural మాట్లాడుతోంది"],
    dockThink: ["Kural வேலை செய்யுது…", "Kural is working…", "Kural काम कर रहा है…", "Kural పని చేస్తోంది…"],
    dockSub: ["பேசி முடிச்சதும் Kural பதில் சொல்லும்", "Kural answers when you stop talking", "आप रुकेंगे तो Kural जवाब देगा", "మీరు ఆపగానే Kural సమాధానం ఇస్తుంది"],
    answeredIn: ["பதில் {ms} ms-ல", "Answered in {ms} ms", "{ms} ms में जवाब", "{ms} ms లో సమాధానం"],
    heard: ["Kural கேட்டது", "Kural heard", "Kural ने सुना", "Kural విన్నది"],
    unclear: ["(சரியா எழுத முடியல — Kural பதில்ல புரிஞ்சது தெரியும்)", "(not transcribed clearly — Kural's reply shows what it understood)", "(साफ़ लिखा नहीं जा सका — Kural का जवाब बताता है कि उसने क्या समझा)", "(సరిగ్గా రాయలేకపోయింది — Kural సమాధానంలో అర్థం చేసుకున్నది కనిపిస్తుంది)"],
    reconnecting: ["இணைப்பு துண்டிச்சுது, மறுபடி கனெக்ட் பண்றேன்…", "Connection dropped, reconnecting…", "कनेक्शन टूट गया, फिर से जोड़ रहा हूँ…", "కనెక్షన్ పోయింది, మళ్లీ కనెక్ట్ చేస్తున్నాను…"],
    noReconnect: ["கனெக்ட் ஆகல. சர்வர் ஓடுதான்னு பாருங்க.", "Could not reconnect. Check the server is running.", "जुड़ नहीं पाया। देखिए सर्वर चल रहा है या नहीं।", "కనెక్ట్ కాలేదు. సర్వర్ నడుస్తోందో చూడండి."],
    noServer: ["சர்வர் கிடைக்கல.", "Could not reach the Kural server.", "सर्वर तक नहीं पहुँच पाया।", "సర్వర్ దొరకలేదు."],
    connProblem: ["இணைப்பில் பிரச்சனை, மறுபடி முயற்சிக்கிறேன்.", "Connection problem, trying again.", "कनेक्शन में दिक्कत, फिर कोशिश कर रहा हूँ।", "కనెక్షన్ సమస్య, మళ్లీ ప్రయత్నిస్తున్నాను."],
    notSaved: ["பதிவு ஆகல", "Not saved", "दर्ज नहीं हुआ", "నమోదు కాలేదు"],
    notSavedText: ["Kural-ஆல பதிவு பண்ண முடியல. வேற மாதிரி சொல்லுங்க.", "Kural could not save this. Say it again in a different way.", "Kural इसे दर्ज नहीं कर पाया। थोड़ा अलग तरीके से बोलिए।", "Kural దీన్ని నమోదు చేయలేకపోయింది. కొంచెం వేరేలా చెప్పండి."],
    already: ["ஏற்கனவே பதிவு ஆச்சு", "Already recorded", "पहले से दर्ज है", "ఇప్పటికే నమోదైంది"],
    alreadyText: ["{id} முன்னாடியே பதிவு ஆச்சு, மறுபடி சேர்க்கல.", "{id} was saved earlier, so it was not added again.", "{id} पहले ही दर्ज हो चुका है, दोबारा नहीं जोड़ा।", "{id} ఇంతకుముందే నమోదైంది, మళ్లీ చేర్చలేదు."],
    noDup: ["டூப்ளிகேட் இல்ல", "No duplicate created", "डुप्लिकेट नहीं बना", "డూప్లికేట్ కాలేదు"],
    matReceived: ["மெட்டீரியல் வந்துச்சு", "Material received", "सामान आ गया", "మెటీరియల్ వచ్చింది"],
    matchesPo: ["பதிவு ஆச்சு, PO-வோட சரியா இருக்கு", "Saved, matches PO", "दर्ज हुआ, PO से मेल खाता है", "నమోదైంది, PO కి సరిపోయింది"],
    poUnknown: ["PO லிஸ்ட்ல இல்ல", "PO not in the list", "PO लिस्ट में नहीं है", "PO లిస్ట్‌లో లేదు"],
    noPo: ["PO இல்லாத மெட்டீரியல்", "Material without a PO", "बिना PO का सामान", "PO లేని మెటీరియల్"],
    poMismatch: ["PO அளவு வித்தியாசம்", "Purchase-order mismatch", "PO मात्रा में फ़र्क", "PO పరిమాణంలో తేడా"],
    toEngineer: ["இன்ஜினியர் அப்ரூவலுக்கு அனுப்பியாச்சு", "Sent to engineer for approval", "Engineer को approval के लिए भेजा", "Engineer approval కి పంపాను"],
    progress: ["வேலை: {a}", "Progress: {a}", "काम: {a}", "పని: {a}"],
    saved: ["பதிவு ஆச்சு", "Saved", "दर्ज हुआ", "నమోదైంది"],
    incident: ["சேஃப்டி இன்சிடென்ட்", "Safety incident", "सेफ्टी घटना", "సేఫ్టీ సంఘటన"],
    waitEngineer: ["இன்ஜினியர் அப்ரூவலுக்கு வெயிட்டிங்", "Waiting for site engineer approval", "Engineer के approval का इंतज़ार", "Engineer approval కోసం ఎదురుచూస్తోంది"],
    resReq: ["தேவை கோரிக்கை", "Resource request", "ज़रूरत की माँग", "అవసరం అభ్యర్థన"],
    corrected: ["திருத்தியாச்சு", "Corrected", "सुधार दिया", "సరిచేశాను"],
    engineerSees: ["இன்ஜினியருக்கு அப்டேட் தெரியும்", "Engineer sees the update", "Engineer को अपडेट दिखेगा", "Engineer కి అప్‌డేట్ కనిపిస్తుంది"],
    question: ["இன்ஜினியருக்கு கேள்வி", "Question for the engineer", "Engineer से सवाल", "Engineer కి ప్రశ్న"],
    told: ["இன்ஜினியருக்கு சொல்லியாச்சு", "Told the engineer", "Engineer को बता दिया", "Engineer కి చెప్పాను"],
    waitReply: ["இன்ஜினியர் பதிலுக்கு வெயிட்டிங்", "Waiting for the engineer's reply", "Engineer के जवाब का इंतज़ार", "Engineer సమాధానం కోసం ఎదురుచూస్తోంది"],
    approvedBy: ["{n} அப்ரூவ் பண்ணாங்க", "Approved by {n}", "{n} ने approve किया", "{n} approve చేశారు"],
    rejectedBy: ["{n} ரிஜெக்ட் பண்ணாங்க", "Rejected by {n}", "{n} ने reject किया", "{n} reject చేశారు"],
    reason: ["காரணம்: {t}", "Reason: {t}", "कारण: {t}", "కారణం: {t}"],
    repliedBy: ["{n} பதில் சொன்னாங்க", "Replied by {n}", "{n} ने जवाब दिया", "{n} సమాధానం ఇచ్చారు"],
    instruction: ["{n} சொன்னது", "Instruction from {n}", "{n} का निर्देश", "{n} సూచన"],
    seenBy: ["{n} பார்த்தாச்சு", "Seen by {n}", "{n} ने देख लिया", "{n} చూశారు"],
    fromEngineer: ["இன்ஜினியர்கிட்ட இருந்து", "From the engineer", "Engineer की तरफ़ से", "Engineer నుండి"],
    newName: ["சூப்பர்வைசர் பெயர்", "Supervisor's name", "सुपरवाइज़र का नाम", "సూపర్‌వైజర్ పేరు"],
    add: ["சேர்", "Add", "जोड़ें", "చేర్చు"],
    cancel: ["வேண்டாம்", "Cancel", "रहने दें", "వద్దు"],
    addName: ["＋ புது பெயர் சேர்க்க…", "＋ Add a name…", "＋ नया नाम जोड़ें…", "＋ కొత్త పేరు చేర్చండి…"],
    photoBtn: ["போட்டோ அனுப்பு", "Send a photo", "फ़ोटो भेजें", "ఫోటో పంపండి"],
    reading: ["போட்டோவை Gemini படிக்குது…", "Gemini is reading the photo…", "Gemini फ़ोटो पढ़ रहा है…", "Gemini ఫోటో చదువుతోంది…"],
    photoFail: ["போட்டோ அனுப்ப முடியல. மறுபடி எடுங்க.", "Could not send the photo. Try again.", "फ़ोटो नहीं भेज पाया। फिर से लीजिए।", "ఫోటో పంపలేకపోయింది. మళ్లీ తీయండి."],
    photoAttached: ["📷 போட்டோ சேர்த்தாச்சு", "📷 Photo attached", "📷 फ़ोटो जुड़ गई", "📷 ఫోటో జతచేశాను"],
    connected: ["இணைந்தது", "Connected", "जुड़ा हुआ", "కనెక్ట్ అయింది"],
    notConnected: ["இணைப்பு இல்ல", "Not connected", "जुड़ा नहीं", "కనెక్ట్ కాలేదు"],
    connecting: ["இணைக்கிறேன்…", "Connecting…", "जोड़ रहा हूँ…", "కనెక్ట్ చేస్తున్నాను…"],
    say1: ["Cement 40 bags vandhuchu, Block B 3rd floor slab casting mudinjiduchu, oru worker-ku chinna injury.", "40 bags of cement arrived, Block B 3rd floor slab casting is done, one worker has a small injury.", "Block B mein 40 bag cement aa gaya, 3rd floor slab casting ho gaya, ek worker ko thodi chot lagi.", "Block B lo 40 bags cement vachindi, 3rd floor slab casting aipoyindi, oka worker ki chinna debba tagilindi."],
    say2: ["Block A second floor brickwork is in progress, about sixty percent done.", "Block A second floor brickwork is in progress, about sixty percent done.", "Block A doosri manzil brickwork chal raha hai, lagbhag saath percent ho gaya.", "Block A rendo antasthu brickwork jarugutondi, dadapu aravai shatam aipoyindi."],
    say3: ["Cement eppadi stack pannanum?", "How should cement bags be stacked?", "Cement ke bag kaise stack karne hain?", "Cement bags ela stack cheyali?"],
  };
  let lang = "ta";
  try { const s = localStorage.getItem("kuralLang"); if (LANGS.includes(s)) lang = s; } catch (_) {}
  const i = () => Math.max(0, LANGS.indexOf(lang));

  window.kuralLang = () => lang;
  window.T = (key, vars) => {
    const v = D[key]; if (!v) return key;
    let s = v[i()];
    if (vars) for (const [k, x] of Object.entries(vars)) s = s.replace("{" + k + "}", x);
    return s;
  };
  window.TS = (state) => D["st_" + state][i()];

  function apply() {
    document.documentElement.lang = lang;
    document.querySelectorAll("[data-i18n]").forEach((e) => { e.textContent = T(e.dataset.i18n); });
    document.querySelectorAll("[data-i18n-ph]").forEach((e) => { e.placeholder = T(e.dataset.i18nPh); });
    document.querySelectorAll("[data-i18n-label]").forEach((e) => { e.setAttribute("aria-label", T(e.dataset.i18nLabel)); });
    document.querySelectorAll("[data-say]").forEach((e) => { e.dataset.text = T(e.dataset.say); });
  }
  window.kuralSetLang = (l) => {
    lang = LANGS.includes(l) ? l : "ta";
    try { localStorage.setItem("kuralLang", lang); } catch (_) {}
    apply();
    document.dispatchEvent(new CustomEvent("kural:lang", { detail: lang }));
  };
  apply();
})();
