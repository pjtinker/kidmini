// KidPrint tablet UI. No framework: one poll loop, a few screens.
const $ = (id) => document.getElementById(id);
const S = { kid: null, item: null, state: null, library: [], muted: localStorage.getItem("kp-muted") === "1", lastSpoken: "", busy: false };

// ------------------------------------------------------------------ helpers
async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(data.error || r.statusText), { kid: data.kid_message });
  return data;
}
function say(text) {
  if (S.muted || !("speechSynthesis" in window) || !text || text === S.lastSpoken) return;
  S.lastSpoken = text;
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text.replace(/[^\p{L}\p{N}\s!?.,']/gu, ""));
  u.rate = 0.95; u.pitch = 1.15;
  speechSynthesis.speak(u);
}
function toast(text, ms = 3500) {
  const t = $("toast"); t.textContent = text; t.hidden = false; say(text);
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), ms);
}
function kidTime(sec) {
  if (sec == null) return "";
  const m = Math.round(sec / 60);
  if (m < 2) return "almost done!";
  if (m < 60) return `about ${m} minutes`;
  const h = Math.floor(m / 60), r = m % 60;
  return `about ${h} hour${h > 1 ? "s" : ""}${r >= 10 ? ` ${r} min` : ""}`;
}
function speedBadge(sec) {
  if (sec == null) return "";
  return sec < 30 * 60 ? "🐇 quick" : sec < 90 * 60 ? "🐢 a while" : "🐌 long";
}
function show(id) {
  for (const s of ["screen-kids", "screen-shelf", "screen-confirm"]) $(s).hidden = s !== id;
  $("who").hidden = id === "screen-kids";
}
const kidById = (id) => S.state?.kids.find((k) => k.id === id);

// ------------------------------------------------------------------ screens
function renderKids() {
  const box = $("kids"); box.innerHTML = "";
  for (const k of S.state.kids) {
    const b = document.createElement("button"); b.className = "kid";
    const left = k.daily_limit ? Math.max(0, k.daily_limit - k.today) : null;
    b.innerHTML = `<div class="face">${k.avatar}</div><div class="name"></div><div class="stars">${left == null ? "" : "⭐".repeat(left) || "💤"}</div>`;
    b.querySelector(".name").textContent = k.name;
    b.onclick = () => pickKid(k.id);
    box.appendChild(b);
  }
}
async function pickKid(id) {
  S.kid = id;
  const k = kidById(id);
  $("who").innerHTML = `${k.avatar}<span></span>`; $("who").querySelector("span").textContent = k.name;
  if (k.daily_limit && k.today >= k.daily_limit) { toast("That's all the prints for today. More tomorrow!"); return; }
  S.library = await api(`/api/library?kid=${encodeURIComponent(id)}`);
  const shelf = $("shelf"); shelf.innerHTML = "";
  for (const it of S.library) {
    const c = document.createElement("button"); c.className = "card";
    c.innerHTML = (it.has_thumbnail ? `<img loading="lazy" src="/api/thumb/${it.id}" alt="">` : `<div class="noimg">🧩</div>`) + `<div class="t"></div><div class="tm">${speedBadge(it.est_seconds)}</div>`;
    c.querySelector(".t").textContent = it.title;
    c.onclick = () => pickItem(it);
    shelf.appendChild(c);
  }
  show("screen-shelf");
  say(`Hi ${k.name}! Pick something to print.`);
}
function pickItem(it) {
  S.item = it;
  $("confirm-img").src = it.has_thumbnail ? `/api/thumb/${it.id}` : "";
  $("confirm-title").textContent = it.title;
  $("confirm-time").textContent = [speedBadge(it.est_seconds), kidTime(it.est_seconds)].filter(Boolean).join(" · ");
  show("screen-confirm");
  say(`${it.title}? Press the green button!`);
}
$("btn-back").onclick = () => show("screen-shelf");
$("who").onclick = () => { S.kid = null; renderKids(); show("screen-kids"); };
$("btn-go").onclick = async () => {
  if (S.busy) return; S.busy = true;
  try {
    S.state = await api("/api/print", { item_id: S.item.id, kid_id: S.kid });
    S.kid = null; S.kidsKey = null; show("screen-kids"); // next time: "who's printing?"
    render();
  } catch (e) { toast(e.kid || "Oops! Try again."); }
  finally { S.busy = false; }
};

// ------------------------------------------------------------------ printer takeover
function button(label, cls, fn) {
  const b = document.createElement("button"); b.className = `btn ${cls}`; b.textContent = label;
  b.onclick = async () => { if (S.busy) return; S.busy = true; try { S.state = await fn(); render(); } catch (e) { toast(e.kid || "Hmm, not yet!"); } finally { S.busy = false; } };
  return b;
}
function overlayFor(st) {
  const last = st.last_finished && kidById(st.last_finished.kid_id);
  switch (st.state) {
    case "OFFLINE": return { e: "😴", t: "The printer is asleep", s: "Ask a grown-up to turn it on." };
    case "NEEDS_GROWNUP": return { e: "🙋", t: "Ask a grown-up", s: st.reason };
    case "NEEDS_PARK": return { e: "🌅", t: "Wake up the printer!", actions: [["Get ready! ☀️", "btn-sun", () => api("/api/park", {})]] };
    case "PARKING": return { e: "🤸", t: "Getting ready…", s: "The printer is stretching." };
    case "CHECKING": return { e: "👀", t: "Looking at the plate…", s: st.reason === "Hands in the way" ? "Hands away please!" : "", cam: true };
    case "NEEDS_CLEARING": {
      const fresh = st.awaiting_pickup && st.last_finished && !S.ackDone;
      return {
        e: fresh ? "🎉" : "🧹",
        t: fresh ? `${st.last_finished.title} is ready!` : "Take everything off the plate",
        s: fresh ? `${last ? last.name + ", go" : "Go"} get it! Wait for the grown-up if it's still hot.` : "I can still see something. Look for the circle!",
        cam: true, confetti: fresh,
        actions: [["I took it off! ✋", "btn-sun", () => { S.ackDone = true; return api("/api/cleared", {}); }]],
      };
    }
    case "PRINTING": return { e: "", t: st.job?.kind === "print" && st.job?.title ? `Printing ${st.job.title}` : "Printing…", progress: true };
    default: return null;
  }
}
let camTimer = null;
function render() {
  const st = S.state; if (!st) return;
  const pill = $("pill");
  const pillMap = { READY: ["Ready! ✅", "ok"], PRINTING: ["Printing 🖨️", "wait"], CHECKING: ["Checking 👀", "wait"], PARKING: ["Getting ready", "wait"], NEEDS_CLEARING: ["Clear the plate", "bad"], NEEDS_PARK: ["Sleepy", "wait"], NEEDS_GROWNUP: ["Grown-up!", "bad"], OFFLINE: ["Asleep 😴", "bad"] };
  const [pt, pc] = pillMap[st.state] || [st.state, ""]; pill.textContent = pt; pill.className = `pill ${pc}`;

  const ov = overlayFor(st);
  $("overlay").hidden = !ov;
  if (st.state === "READY") {
    S.ackDone = false;
    if (!S.wasReady) { S.wasReady = true; if (!$("screen-kids").hidden) say("Who's printing?"); }
  } else S.wasReady = false;
  if (!ov) {
    clearInterval(camTimer); camTimer = null;
    const kk = JSON.stringify(st.kids);
    if (!$("screen-kids").hidden && kk !== S.kidsKey) { S.kidsKey = kk; renderKids(); }
    return;
  }

  $("overlay").classList.toggle("printing", !!ov.progress);
  $("ov-emoji").textContent = ov.e; $("ov-emoji").hidden = !ov.e;
  $("ov-title").textContent = ov.t; $("ov-sub").textContent = ov.s || "";
  const key = st.state + ov.t; if (key !== S.ovKey) { S.ovKey = key; say(ov.t); if (ov.confetti) confetti(); }

  // progress: the picture "prints" from the bottom up, like the real thing
  $("ov-progress").hidden = !ov.progress;
  if (ov.progress && st.job) {
    const src = st.job.item_id ? `/api/thumb/${st.job.item_id}` : "";
    if ($("ov-thumb").getAttribute("src") !== src) { $("ov-thumb").src = src; $("ov-thumb-dim").src = src; }
    const p = Math.max(2, Math.min(100, st.job.progress || 0));
    $("ov-reveal").style.height = `${p}%`;
    $("ov-bar").style.width = `${p}%`;
    $("ov-time").textContent = kidTime(st.job.time_remaining);
  }

  // live camera for clearing/checking, slower refresh while printing
  const wantCam = ov.cam || ov.progress;
  $("ov-cam").hidden = !wantCam;
  if (wantCam && !camTimer) {
    const refresh = () => { $("ov-cam").src = `/api/camera.jpg?overlay=1&t=${Date.now()}`; };
    refresh(); camTimer = setInterval(refresh, ov.progress ? 10000 : 2000);
  } else if (!wantCam && camTimer) { clearInterval(camTimer); camTimer = null; }

  const acts = $("ov-actions"); const actKey = (ov.actions || []).map((a) => a[0]).join("|");
  if (acts.dataset.key !== actKey) {
    acts.dataset.key = actKey; acts.innerHTML = "";
    for (const [label, cls, fn] of ov.actions || []) acts.appendChild(button(label, cls, fn));
  }
}

// ------------------------------------------------------------------ confetti
function confetti() {
  const c = $("confetti"), x = c.getContext("2d");
  c.width = innerWidth; c.height = innerHeight;
  const colors = ["#ffc93c", "#2ec27e", "#ff6b6b", "#6cc6ff", "#9b7bff"];
  const ps = Array.from({ length: 160 }, () => ({ x: Math.random() * c.width, y: -20 - Math.random() * c.height * 0.5, vx: (Math.random() - 0.5) * 4, vy: 3 + Math.random() * 4, r: 6 + Math.random() * 8, a: Math.random() * 6, col: colors[(Math.random() * colors.length) | 0] }));
  const t0 = performance.now();
  (function frame(t) {
    x.clearRect(0, 0, c.width, c.height);
    for (const p of ps) { p.x += p.vx; p.y += p.vy; p.a += 0.1; x.save(); x.translate(p.x, p.y); x.rotate(p.a); x.fillStyle = p.col; x.fillRect(-p.r / 2, -p.r / 4, p.r, p.r / 2); x.restore(); }
    if (t - t0 < 4000) requestAnimationFrame(frame); else x.clearRect(0, 0, c.width, c.height);
  })(t0);
}

// ------------------------------------------------------------------ chrome
$("mute").textContent = S.muted ? "🔇" : "🔊";
$("mute").onclick = () => { S.muted = !S.muted; localStorage.setItem("kp-muted", S.muted ? "1" : "0"); $("mute").textContent = S.muted ? "🔇" : "🔊"; if (S.muted) speechSynthesis.cancel(); };
// grown-up door: hold the printer logo for 3 seconds
let holdT; const logo = $("logo");
logo.addEventListener("pointerdown", () => (holdT = setTimeout(() => (location.href = "/parent"), 3000)));
["pointerup", "pointerleave", "pointercancel"].forEach((ev) => logo.addEventListener(ev, () => clearTimeout(holdT)));
// go back to "who's printing" after 3 idle minutes
let idleT; const resetIdle = () => { clearTimeout(idleT); idleT = setTimeout(() => { S.kid = null; renderKids(); show("screen-kids"); }, 180000); };
["pointerdown", "keydown"].forEach((ev) => addEventListener(ev, resetIdle)); resetIdle();

async function poll() {
  try { S.state = await api("/api/state"); render(); }
  catch { S.state = { ...(S.state || { kids: [] }), state: "OFFLINE" }; render(); }
  setTimeout(poll, 1500);
}
poll();
