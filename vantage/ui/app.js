/* Vantage page: sidebar, screens, previews. Talks to Python only through window.pywebview.api. */
"use strict";

const ICONS = {
  grid: '<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/>',
  gamepad: '<path d="M6 8h12a4 4 0 0 1 4 4v1.5a3.5 3.5 0 0 1-6.3 2.1L14.5 14h-5l-1.2 1.6A3.5 3.5 0 0 1 2 13.5V12a4 4 0 0 1 4-4z"/><path d="M7 11v3M5.5 12.5h3"/><circle cx="16" cy="11.5" r=".6"/><circle cx="18" cy="13.5" r=".6"/>',
  layers: '<path d="M12 3 2 8l10 5 10-5-10-5z"/><path d="m2 16 10 5 10-5"/><path d="m2 12 10 5 10-5"/>',
  chip: '<rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9.5" y="9.5" width="5" height="5" rx="1"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  panel: '<rect x="3" y="4" width="18" height="16" rx="2"/><rect x="13" y="7" width="5" height="4" rx="1"/><path d="M3 16h18"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  cpu: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
  gpu: '<rect x="2" y="7" width="20" height="10" rx="2"/><circle cx="9" cy="12" r="2.5"/><circle cx="16" cy="12" r="2.5"/>',
  memory: '<rect x="2" y="7" width="20" height="10" rx="1.5"/><path d="M6 17v3M10 17v3M14 17v3M18 17v3M6 10v4M10 10v4M14 10v4M18 10v4"/>',
};
const svg = (name) => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ""}</svg>`;

const errors = [];
window.addEventListener("error", (e) => errors.push(`${e.message} (${(e.filename || "").split("/").pop()}:${e.lineno})`));
window.addEventListener("unhandledrejection", (e) => errors.push(`promise: ${e.reason}`));

const sections = () => Array.from(document.querySelectorAll("section[data-screen]"));
let current = null;
let api = null;

/* ---------------- what this system has. On Linux some parts aren't built yet (vantage/linux: MISSING): everything marked
   data-needs="<part>" is taken off the page, data-only="linux" is put on it, data-linux holds the words used there. On
   Windows nothing is missing and nothing here changes the page. */
const SYS = { linux: false, missing: new Set() };
function useSystem(info) {
  SYS.linux = !!info.linux;
  SYS.missing = new Set(info.missing || []);
  if (!SYS.linux) return;
  document.documentElement.classList.add("linux");
  document.querySelectorAll("[data-needs]").forEach((el) => {
    if (!SYS.missing.has(el.dataset.needs)) return;
    el.dataset.missing = "";
    if (el.dataset.screen) document.querySelector(`.nav button[data-screen="${el.dataset.screen}"]`).dataset.missing = "";
  });
  document.querySelectorAll('[data-only="linux"]').forEach((el) => { el.hidden = false; });
  document.querySelectorAll("[data-linux]").forEach((el) => { el.textContent = el.dataset.linux; });
  $("gm-exe").placeholder = "program name";
  $("gm-pick").removeAttribute("accept");
}

/* ---------------- navigation */
function buildNav() {
  for (const sec of sections()) {
    const b = document.createElement("button");
    b.dataset.screen = sec.dataset.screen;
    b.innerHTML = `${svg(sec.dataset.icon)}<span>${sec.dataset.title}</span>`;
    b.addEventListener("click", () => show(sec.dataset.screen, true));
    document.getElementById(sec.dataset.group === "bottom" ? "nav-bottom" : "nav-main").appendChild(b);
  }
  document.querySelectorAll("[data-icon]:not(section)").forEach((el) => { el.innerHTML = svg(el.dataset.icon); });
}

function show(id, remember, keepBack) {
  if (!keepBack) BACK.list = [];  // the sidebar or the tray: a fresh start
  closeSession();
  const target = sections().find((s) => s.dataset.screen === id && !("missing" in s.dataset)) || sections()[0];
  current = target.dataset.screen;
  for (const s of sections()) s.classList.toggle("shown", s === target);
  document.querySelectorAll(".nav button").forEach((b) => b.classList.toggle("active", b.dataset.screen === current));
  document.getElementById("main").scrollTop = 0;
  if (current === "overview" && LIVE.snap) renderOverview(); else drawGraphs(target);
  if (current === "settings" && api) { showHistoryInfo(); loadSettings(); refreshAlerts(); refreshPower(); }
  if (current === "hardware" && api) { renderHardware(); renderMemory(); refreshHardware(); refreshMemory(); }
  if (current === "gaming" && api) { renderGaming(); refreshGames(); }
  if (current === "overlay" && api) refreshOverlay();
  if (current === "history" && api) refreshHistory();
  if (remember && api) api.set_screen(current);
  renderBack();
  return target;
}

/* ---------------- cards that open something: go to a section of a screen (or a past session) and come back */
const BACK = { list: [] };
const isSession = () => GS.id !== null;

function renderBack() {
  const last = BACK.list[BACK.list.length - 1];
  $("backbar").hidden = !last;
  if (last) $("back").textContent = last.screen === current && !isSession() ? "← Back" : `← Back to ${sections().find((s) => s.dataset.screen === last.screen).dataset.title}`;
}

function rememberPlace(screen, session) {
  const last = BACK.list[BACK.list.length - 1];
  if (last && !session && screen === current && last.screen === current) return;  // within one screen: back to where it began
  BACK.list.push({ screen: current, top: $("main").scrollTop, lib: $("gm-lib-scroll").scrollTop, ses: $("gm-ses-scroll").scrollTop });
}

function goBack() {
  const to = BACK.list.pop();
  if (!to) return;
  show(to.screen, true, true);
  $("gm-lib-scroll").scrollTop = to.lib;
  $("gm-ses-scroll").scrollTop = to.ses;
  $("main").scrollTop = to.top;
}

/* Scroll so `el` is at the top, under the Back button, and mark its card for a moment. */
function reveal(el, card) {
  const main = $("main");
  main.scrollTop += el.getBoundingClientRect().top - main.getBoundingClientRect().top - 62;
  if (!card) return;
  card.classList.remove("mark");
  void card.offsetWidth;  // starts the animation again
  card.classList.add("mark");
  setTimeout(() => card.classList.remove("mark"), 1900);
}

function openSensors(group) {
  rememberPlace("hardware");
  HW.filter = "all";
  document.querySelectorAll("#hw-filter button").forEach((b) => b.classList.toggle("on", b.dataset.v === "all"));
  HW.mark = group;
  clearTimeout(HW.markTimer);
  HW.markTimer = setTimeout(() => { HW.mark = null; renderHardware(); }, 2500);
  show("hardware", true, true);
  const row = document.querySelector(`#hw-rows tr.group[data-head="${group}"]`);
  reveal(row || $("hw-sensors"), row ? null : $("hw-sensors"));
}

function openCard(screen, id) {
  rememberPlace(screen);
  show(screen, true, true);
  reveal($(id), $(id));
}

function openGame() {
  const play = LIVE.snap && LIVE.snap.game && LIVE.snap.game.play;
  GM.mark = play ? String(play.exe).toLowerCase() : null;
  clearTimeout(GM.markTimer);
  GM.markTimer = setTimeout(() => { GM.mark = null; renderGamesTables(); }, 2500);
  openCard("gaming", "gm-library");
  renderGamesTables();
  const row = play && document.querySelector("#gm-lib tr.mark"), box = $("gm-lib-scroll");
  if (row) box.scrollTop += row.getBoundingClientRect().top - box.getBoundingClientRect().top - 40;
  else if (play) toast(`${play.title} joins the library when this play ends`);
}

const GO = { cpu: () => openSensors("CPU"), gpu: () => openSensors("GPU"), memory: () => openCard("hardware", "hw-memory"),
  frames: () => openCard("gaming", "gm-frames"), game: openGame };

const press = (el, act) => {
  el.addEventListener("click", act);
  el.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); act(e); } });
};

/* A card for each graphics card, none without one: GPU, GPU 2, ... (copies of the first; snap.gpu.all, the main one first). */
const gpusOf = (snap) => snap.gpu.all || [snap.gpu];
const MAX_GPUS = 4;
function gpuCards(snap) {
  const n = Math.min(MAX_GPUS, gpusOf(snap).length), grid = $("ov-cards");
  $("gpu-card").hidden = n === 0;
  for (let i = 2; i <= MAX_GPUS; i++) {
    let card = document.getElementById(`gpu-card-${i}`);
    if (i > n) { if (card) card.remove(); continue; }
    if (card) continue;
    card = $("gpu-card").cloneNode(true);
    card.querySelectorAll("[id]").forEach((el) => { el.id += `-${i}`; });
    card.id = `gpu-card-${i}`;
    card.querySelector("h3").textContent = `GPU ${i}`;
    card.querySelector("canvas").dataset.key = `gpu${i}.load`;
    press(card, () => openSensors(`GPU ${i}`));
    grid.insertBefore(card, (i === 2 ? $("gpu-card") : document.getElementById(`gpu-card-${i - 1}`)).nextSibling);
  }
  put(grid, `grid ${["g3", "g4", "g5", "g3", "g4"][n]}`, "className");
}

function renderGpuCard(card, more) {
  const g = card.latest, d = card.detail || {}, id = (name) => document.getElementById(`gpu-${name}${more}`);
  const nvidia = !d.maker || d.maker === "NVIDIA";  // another maker's card may never have a reading: then its place shows another one
  put(id("load"), g ? fx(g.util) : "—");
  put(id("temp"), !g ? (SYS.linux && card.error) || "GPU not read" : num(g.temp) || nvidia ? tempTxt(g.temp) : num(g.gfx) ? `${fx(g.gfx)} MHz` : "No temperature reading");
  put(id("temp"), g ? heat(g.temp, 80, 87) : "", "className");
  put(id("temp"), g ? "" : (card.error || ""), "title");
  put(id("power"), g && num(g.power) ? `${fx(g.power, g.power < 10 && !nvidia ? 1 : 0)} W${num(g.limit) ? ` of ${fx(g.limit)}` : ""}` : nvidia && (g || !SYS.linux) ? "— W" : "");
  if (more || !nvidia || gpusOf(LIVE.snap).length > 1) put(document.getElementById(`gpu-card${more}`), `${d.name || "GPU"}: open its sensors`, "title");
}

/* Settings and overlay choices that need a graphics card, or NVIDIA's driver, hide where there is none. */
function hideMissing(snap) {
  const all = snap.gpu.all;
  if (!all) return;
  const has = { gpu: all.length > 0, nvidia: all.some((c) => (c.detail || {}).maker === "NVIDIA") };
  document.querySelectorAll("[data-needs]").forEach((el) => {
    const there = has[el.dataset.needs];  // undefined: a part of Vantage, not of the computer (useSystem)
    if (there !== undefined && el.hidden === there) el.hidden = !there;
  });
}

function setupCards() {
  document.querySelectorAll("[data-go]").forEach((c) => press(c, GO[c.dataset.go]));
  press($("gm-sessions"), (e) => { const row = e.target.closest("tr[data-id]"); if (row) openSession(Number(row.dataset.id)); });
  $("back").addEventListener("click", goBack);
}

/* ---------------- graphs (every graph is live; drawLive picks by data-live) */
function drawGraphs(sec) {
  for (const c of sec.querySelectorAll("canvas.graph")) {
    if (!c.getClientRects().length) continue;
    if (c.dataset.live) drawLive(c);
  }
}
let resizeTimer = 0;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => { const s = sections().find((x) => x.dataset.screen === current); if (s) drawGraphs(s); }, 80);
});

/* ---------------- segmented controls */
function segment(id, onChange) {
  const root = document.getElementById(id);
  root.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
    root.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
    onChange(b.dataset.v);
  }));
}

/* ---------------- Overlay (step 9): the look is saved at once (set_setting); the preview shows the rows the real
   overlay would show now (api.overlay gives every item's row; the page shows the chosen ones). */
const OV = { corner: "top-right", size: "m", bg: "see", items: new Set(["fps", "low", "cpu", "gpu"]), view: null, pending: 0 };
const OV_ITEMS = ["fps", "low", "cpu", "gpu", "load", "vram", "clock"];
const OV_LABELS = { fps: "FPS", low: "1% LOW", cpu: "CPU", gpu: "GPU", load: "GPU", vram: "VRAM", clock: "" };
const HK_LINUX = { ok: "Shows or hides it in every program", off: "Switch it on in Settings > Hotkeys" };
const OV_POS = { "top-left": "tl", "top-right": "tr", "bottom-left": "bl", "bottom-right": "br" };

function drawOverlay() {
  const el = document.getElementById("ov-preview");
  put(el, `ov ${OV_POS[OV.corner] || "tr"} ${OV.bg} sz-${OV.size}`, "className");
  const rows = OV.view ? OV.view.rows : OV_ITEMS.map((i) => [i, OV_LABELS[i], [["—", "dim"]]]);
  const chosen = rows.filter((r) => OV.items.has(r[0]));
  putHtml(el, chosen.length ? chosen.map(([, label, pieces]) => `<div>${label ? `<span class="l">${esc(label)}</span>` : ""}${pieces.map(([t, k]) =>
    `<span class="k-${MINI_KINDS.includes(k) ? k : "ink"}">${esc(t)}</span>`).join("")}</div>`).join("")
    : "<div>Nothing chosen</div>");
  document.querySelectorAll("#ov-contents button").forEach((x) => { x.hidden = !!OV.view && !rows.some((r) => r[0] === x.dataset.item); });
  document.querySelectorAll("#ov-corner button").forEach((x) => x.classList.toggle("on", x.dataset.corner === OV.corner));
  document.querySelectorAll("#ov-contents button").forEach((x) => x.classList.toggle("on", OV.items.has(x.dataset.item)));
  document.querySelectorAll("#ov-size button").forEach((x) => x.classList.toggle("on", x.dataset.v === OV.size));
  document.querySelectorAll("#ov-bg button").forEach((x) => x.classList.toggle("on", x.dataset.v === OV.bg));
}

function overlayLookFrom(v) {
  OV.corner = v.corner; OV.size = v.size; OV.bg = v.bg; OV.items = new Set(v.items);
}

async function saveOverlay(key, value) {
  /* The preview changes at once; if the core refuses (not the self-test, where nothing is saved), it goes back. */
  drawOverlay();
  OV.pending += 1;
  let ok = false;
  try { ok = await saveSetting(key, value); } finally { OV.pending -= 1; }
  if (OV.view && OV.view.selftest) return;
  await refreshOverlay();
}

function setupOverlay() {
  document.querySelectorAll("#ov-corner button").forEach((b) => b.addEventListener("click", () => {
    OV.corner = b.dataset.corner; saveOverlay("overlay_corner", OV.corner);
  }));
  document.querySelectorAll("#ov-contents button").forEach((b) => b.addEventListener("click", () => {
    if (OV.items.has(b.dataset.item)) OV.items.delete(b.dataset.item); else OV.items.add(b.dataset.item);
    saveOverlay("overlay_items", OV_ITEMS.filter((i) => OV.items.has(i)).join(","));
  }));
  document.querySelectorAll("#ov-size button").forEach((b) => b.addEventListener("click", () => {
    OV.size = b.dataset.v; saveOverlay("overlay_size", OV.size);
  }));
  document.querySelectorAll("#ov-bg button").forEach((b) => b.addEventListener("click", () => {
    OV.bg = b.dataset.v; saveOverlay("overlay_bg", OV.bg);
  }));
  document.getElementById("ov-show").addEventListener("click", async () => {
    if (!OV.view || !api) return;
    let r = null;
    try { r = await api.overlay_show(!OV.view.shown); } catch (e) { /* closing */ }
    if (r && !r.ok && r.error) toast(r.error);
    if (r) { OV.view = r; renderOverlay(); }
  });
  document.getElementById("ov-auto").addEventListener("click", async () => {
    if (!OV.view) return;
    await saveSetting("overlay_auto", !OV.view.auto);
    await refreshOverlay();
  });
  drawOverlay();
}

async function refreshOverlay() {
  let v = null;
  try { v = await api.overlay(); } catch (e) { /* closing */ }
  if (!v) return;
  const first = !OV.view;
  OV.view = v;
  if (!OV.pending && (first || !v.selftest)) overlayLookFrom(v);  // the self-test keeps what was clicked (nothing is saved)
  renderOverlay();
}

function renderOverlay() {
  drawOverlay();
  const v = OV.view;
  if (!v) return;
  const sw = (id, on, enabled = true) => {
    const b = document.getElementById(id);
    b.classList.toggle("on", !!on); b.setAttribute("aria-checked", String(!!on));
    b.disabled = !enabled;
  };
  sw("ov-show", v.shown, v.alive && !v.problem);
  sw("ov-auto", v.auto, v.alive || v.selftest);
  put($("ov-tag"), v.selftest ? "self-test numbers" : v.shown ? "live · showing now" : "live");
  const state = $("ov-state");
  put(state, v.selftest ? "pill" : "pill quiet", "className");
  putHtml(state, v.selftest ? '<span class="dot warn"></span>Self-test: nothing is saved'
    : !v.alive ? '<span class="dot bad"></span>The overlay could not start'
    : v.problem ? '<span class="dot bad"></span>Not available now'
    : v.shown ? '<span class="dot ok"></span>Overlay showing' : '<span class="dot off"></span>Overlay hidden');
  put($("ov-note"), v.problem ? v.problem : v.alive || v.selftest
    ? (v.playing ? "A game is on. It stays as you set it until the game ends." : "Over any window, until you switch it off, press the hotkey or a game ends.")
    : SYS.linux ? "The overlay could not start: there is no desktop to show it on." : "The overlay could not start; see data\\logs.");
  put($("ov-hk"), v.hotkey || "Off");
  const hkNote = SYS.linux ? HK_LINUX : { ok: "Shows or hides it anywhere, also in games", off: "No hotkey: set one in Settings > Hotkeys",
    "in use": "Used by another program: pick another in Settings > Hotkeys", "no tray": v.selftest ? "Not registered in the self-test" : "Needs the tray icon" };
  put($("ov-hk-note"), hkNote[v.hotkey_state] || "Change it in Settings > Hotkeys");
}

/* ---------------- Mini panel: the same rows the real panel shows (minitext.py), and the tray icons */
const MINI = { view: null };
const MINI_KINDS = ["ink", "dim", "hot"];

function setupMini() {
  renderMini();
  const flip = (key, field) => async () => {
    if (!MINI.view) return;
    await saveSetting(key, !MINI.view[field]);
    await refreshMini();
  };
  document.getElementById("mini-show").addEventListener("click", flip("mini_panel", "shown"));
  document.getElementById("mini-through").addEventListener("click", flip("mini_click_through", "through"));
  document.getElementById("mini-tray").addEventListener("click", flip("tray_temps", "tray_temps"));
  document.querySelectorAll("#mini-opacity button").forEach((b) => b.addEventListener("click", async () => {
    await saveSetting("mini_opacity", Number(b.dataset.v));
    await refreshMini();
  }));
}

async function refreshMini() {
  let v = null;
  try { v = await api.mini(); } catch (e) { /* closing */ }
  if (v) { MINI.view = v; renderMini(); }
}

function renderMini() {
  const v = MINI.view;
  const rows = v ? v.rows : ["CPU", "GPU", "RAM", "VRAM", "FPS"].map((k) => [k, [["—", "dim"]]]);
  const pre = document.getElementById("mini-preview");
  putHtml(pre, rows.map(([label, pieces]) => `<div class="r"><span>${esc(label)}</span><b>${pieces.map(([t, k]) =>
    `<span class="k-${MINI_KINDS.includes(k) ? k : "ink"}">${esc(t)}</span>`).join("")}</b></div>`).join(""));
  if (!v) return;
  pre.style.opacity = String(v.opacity / 100);
  pre.classList.toggle("off", !v.shown);
  const sw = (id, on, enabled = true) => {
    const b = document.getElementById(id);
    b.classList.toggle("on", !!on); b.setAttribute("aria-checked", String(!!on));
    b.disabled = !enabled;
  };
  sw("mini-show", v.shown, v.panel || v.selftest);
  const plain = v.backend === "wayland";  // Linux without XWayland: an ordinary window
  sw("mini-through", v.through && !plain, (v.panel || v.selftest) && !plain);
  sw("mini-tray", v.tray_temps, v.has_tray || v.selftest);
  document.querySelectorAll("#mini-opacity button").forEach((b) => b.classList.toggle("on", Number(b.dataset.v) === v.opacity));
  put(document.getElementById("mini-tag"), v.selftest ? "self-test numbers" : v.shown ? "live · showing now" : "live · hidden");
  const state = document.getElementById("mini-state");
  put(state, v.selftest ? "pill" : "pill quiet", "className");
  putHtml(state, v.selftest ? '<span class="dot warn"></span>Self-test: nothing is saved'
    : !v.panel || (v.problem && v.shown) ? '<span class="dot bad"></span>The panel could not start'
    : v.shown ? '<span class="dot ok"></span>Panel showing' : '<span class="dot off"></span>Panel hidden');
  if (SYS.linux) put($("mini-note"), v.problem || (plain ? "This desktop has no XWayland, so the panel is an ordinary window. To keep it on top: right-click its title bar, Always on Top."
    : "Always on top, never takes the focus. Drag it anywhere; it comes back to the same place."));
  else put(document.getElementById("mini-note"), v.panel || v.selftest
    ? "Always on top, never takes the focus from a game. Drag it anywhere; right-click it for more."
    : "The mini panel could not start; see data\\logs.");
  put(document.getElementById("mini-hk"), v.hotkey || "Off");
  const hkNote = SYS.linux ? HK_LINUX : { ok: "Works anywhere, also in games", off: "No hotkey: set one in Settings > Hotkeys",
    "in use": "Used by another program: pick another in Settings > Hotkeys", "no tray": v.selftest ? "Not registered in the self-test" : "Needs the tray icon" };
  put(document.getElementById("mini-hk-note"), hkNote[v.hotkey_state] || "Change it in Settings > Hotkeys");
  for (const part of ["cpu", "gpu"]) {
    const t = v.tray[part], el = document.getElementById(`tray-${part}`);
    el.hidden = !t;  // no graphics card, or one without a temperature
    if (!t) continue;
    put(el, t.text === null ? "--" : t.text);
    put(el, `trayicon ${part}${t.hot ? " hot" : ""}${t.text === null ? " none" : ""}`, "className");
    put(el, t.tip, "title");
  }
  document.querySelector('section[data-screen="mini"] .trayline').classList.toggle("off", !v.tray_temps);
}

/* ---------------- Overview: live readings */
const WINDOW = 600, SPARK = 60;  // seconds in the 10-minute graphs and in the tiles' sparklines
const GB = 1024 ** 3;
const NICE = [2, 4, 8, 10, 20, 40, 80, 100, 200, 400, 800, 1000];  // Mb/s tops for the network graph
const LIVE = { snap: null, cols: null, lastT: null };
const $ = (id) => document.getElementById(id);
/* For what is drawn again every second: the page is only touched where something changed, so nothing else is laid out or
   painted again. An element whose HTML is set with putHtml is never written to in another way. */
const put = (el, text, what = "textContent") => { if (el[what] !== text) el[what] = text; };
const putHtml = (el, html) => { if (el.html_ !== html) { el.html_ = html; el.innerHTML = html; } };
const esc = (v) => String(v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const num = (v) => typeof v === "number" && isFinite(v);
const fx = (v, d = 0) => (num(v) ? v.toFixed(d) : "—");
const rate = (v) => (!num(v) ? "—" : v >= 100 ? v.toFixed(0) : v >= 10 ? v.toFixed(1) : v.toFixed(2));
const mbs = (v) => (!num(v) ? "—" : v >= 1e7 ? (v / 1e6).toFixed(0) : (v / 1e6).toFixed(1));
const heat = (v, warm, hot) => (!num(v) ? "" : v >= hot ? "hot" : v >= warm ? "warm" : "");

/* The same for a list under something whose height changes: if the list moved it is made anew. Rows left alone while the card
   moves by part of a pixel can end up a pixel off. */
const putMoved = (el, html) => { const top = el.getBoundingClientRect().top + $("main").scrollTop; if (top !== el.top_) { el.top_ = top; el.html_ = null; } putHtml(el, html); };

/* Units (Settings). Readings stay in °C and bytes; only what is shown changes. Warm / hot cues use °C. */
const UNITS = { temp: "C", net: "Mbps" };
const tconv = (c) => (num(c) && UNITS.temp === "F" ? c * 9 / 5 + 32 : c);
const tunit = () => (UNITS.temp === "F" ? "°F" : "°C");
const tempTxt = (c, d = 0) => `${fx(tconv(c), d)} ${tunit()}`;
const unitText = (s) => (UNITS.temp !== "F" ? String(s)
  : String(s).replace(/(-?\d+(?:\.\d+)?) ?°C/g, (m, n) => `${(Number(n) * 9 / 5 + 32).toFixed(0)} °F`));
const netRate = (bytes) => (!num(bytes) ? null : UNITS.net === "MBps" ? bytes / 1e6 : bytes * 8 / 1e6);
const netUnit = () => (UNITS.net === "MBps" ? "MB/s" : "Mb/s");

function mergeRecent(r) {
  if (!r || !r.t || !r.t.length) return;
  if (!LIVE.cols || LIVE.lastT === null || r.t[0] <= LIVE.lastT) LIVE.cols = r;  // first time, or the clock went back
  else for (const k of Object.keys(r)) (LIVE.cols[k] = LIVE.cols[k] || []).push(...r[k]);
  const t = LIVE.cols.t, cut = t[t.length - 1] - WINDOW;
  const drop = t.findIndex((x) => x > cut);
  if (drop > 0) for (const k of Object.keys(LIVE.cols)) LIVE.cols[k].splice(0, drop);
  LIVE.lastT = LIVE.cols.t[LIVE.cols.t.length - 1];
}

/* The last `seconds` of one column: {values, xs} with xs placed by time (gaps stay gaps). */
function window_(key, seconds) {
  const c = LIVE.cols;
  if (!c || !c.t.length) return null;
  const end = c.t[c.t.length - 1], start = end - seconds;
  const from = c.t.findIndex((x) => x > start);
  const t = c.t.slice(from), v = (c[key] || []).slice(from);
  return { values: v, xs: t.map((x) => (x - start) / seconds), any: v.some(num) };
}

/* Why there is no temperature at all to wait for, or "". */
function noTemps() {
  const snap = LIVE.snap, state = snap && snap.sensors.state;
  if (!snap || !snap.gpu.all || gpusOf(snap).some((c) => c.latest && num(c.latest.temp)) || state === "on" || state === "starting") return "";
  return `CPU temperatures need the sensor reader (sensors: ${(SENSOR_TEXT[state] || ["", state])[1]})`;
}

function drawLive(c) {
  const kind = c.dataset.live;
  if (kind === "none") return Graph.empty(c, "");
  if (kind === "spark") {
    const wnd = window_(c.dataset.key, SPARK);
    if (!wnd || !wnd.any) return Graph.empty(c, "");
    let max = 100;
    if (c.dataset.key === "ram.used") { const m = LIVE.snap && LIVE.snap.windows.latest; max = m ? m.memory.total : Math.max(...wnd.values.filter(num)); }
    if (c.dataset.key === "game.fps") max = Math.max(60, ...wnd.values.filter(num)) * 1.1;
    return Graph.lines(c, [{ values: wnd.values, color: c.dataset.color || "accent" }], { grid: false, thin: true, min: 0, max, xs: wnd.xs });
  }
  if (kind === "temps") {
    const cpu = window_("cpu.temp", WINDOW), gpu = window_("gpu.temp", WINDOW), gpu2 = window_("gpu2.temp", WINDOW);
    if (!cpu || (!cpu.any && !gpu.any && !gpu2.any)) return Graph.empty(c, noTemps() || "Waiting for temperatures");
    return Graph.lines(c, [{ values: cpu.values.map(tconv) }, { values: gpu.values.map(tconv), color: "c2" }].concat(gpu2.any ? [{ values: gpu2.values.map(tconv), color: "c3", fill: false, dash: true }] : []),
      { min: tconv(30), max: tconv(90), fit: true, xs: cpu.xs, labels: ["-10 min", "-5 min", "now"] });
  }
  if (kind === "session") return drawSession(c);
  if (kind === "frametime") return drawFrameTimes(c);
  if (kind === "history") return drawHistoryTemps(c);
  if (kind === "usage") return drawUsage(c);
  if (kind === "playtime") return drawPlaytime(c);
  if (kind === "disk") {
    const [read, write] = ["disk.read", "disk.write"].map((key) => { const x = window_(key, WINDOW); return x && Object.assign(x, { values: x.values.map((v) => (num(v) ? v / 1e6 : null)) }); });
    if (!read || (!read.any && !write.any)) return Graph.empty(c, "Waiting for the drives");
    const peak = Math.max(...read.values.filter(num), ...write.values.filter(num));
    return Graph.lines(c, [{ values: read.values }, { values: write.values, color: "c2", fill: false }],
      { min: 0, max: NICE.find((n) => n >= peak) || Math.ceil(peak / 1000) * 1000, xs: read.xs, thin: true, axis: (v) => (Number.isInteger(v) ? String(v) : v.toFixed(1)) });
  }
  if (kind === "net") {
    const down = window_("net.down", WINDOW), up = window_("net.up", WINDOW);
    if (!down || (!down.any && !up.any)) return Graph.empty(c, "Waiting for the network");
    const d = down.values.map(netRate), u = up.values.map(netRate);
    const peak = Math.max(...d.filter(num), ...u.filter(num));
    const top = NICE.find((n) => n >= peak) || Math.ceil(peak / 1000) * 1000;  // so the four grid steps are round
    return Graph.lines(c, [{ values: d, color: "c2" }, { values: u, color: "c3", fill: false }],
      { min: 0, max: top, xs: down.xs, thin: true, axis: (v) => (Number.isInteger(v) ? String(v) : v.toFixed(1)) });
  }
}

const SENSOR_TEXT = { on: ["ok", "on"], starting: ["warn", "starting"], missing: ["off", "not set up"],
  off: ["off", "off"], error: ["bad", "error"], none: ["off", "none found"] };
function renderSensorsChip(sensors) {
  const chip = $("chip-sensors");
  const [dot, text] = sensors ? (SENSOR_TEXT[sensors.state] || ["off", sensors.state]) : ["off", "—"];
  put(chip.querySelector(".dot"), `dot ${dot}`, "className");
  put(chip.lastElementChild, `Sensors: ${text}`);
  put(chip, (sensors && sensors.detail) || "", "title");
}

/* FPS (step 7): the game watcher's view, carried in every snapshot as snap.game */
const FPS_TEXT = { on: ["ok", "on"], waiting: ["warn", "starting"], missing: ["off", "not set up"],
  off: ["off", "off until a game"], error: ["bad", "error"] };
/* Linux: FPS comes from MangoHud, only if the user switched it on (game.hud) and started the game with the launch option */
const FPS_LINUX = { off: (g) => ["off", g.hud ? "off until a game" : "off"], missing: (g) => ["off", g.play ? "not for this game" : "no MangoHud"] };
const noFrames = (game) => (!SYS.linux || !game.play.quiet ? "waiting for frames" : game.state === "off" ? "FPS is off" : "no FPS");
const notReady = () => (SYS.linux ? "MangoHud isn't installed" : "FPS reader not set up");
function renderFpsChip(game) {
  const chip = $("chip-fps");
  const [dot, text] = game ? (SYS.linux && FPS_LINUX[game.state] ? FPS_LINUX[game.state](game) : FPS_TEXT[game.state] || ["off", game.state]) : ["off", "—"];
  put(chip.querySelector(".dot"), `dot ${dot}`, "className");
  put(chip.lastElementChild, `FPS: ${text}`);
  put(chip, (game && game.detail) || (game && game.play ? `Playing ${game.play.title}` : ""), "title");
}

function playedFor(seconds) {
  const m = Math.floor((seconds || 0) / 60);
  return m >= 60 ? `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")} min` : `${m} min`;
}

function renderFps(game) {
  renderFpsChip(game);
  const play = game && game.play, now = play && play.now;
  put($("fps-now"), now && num(now.fps) ? fx(now.fps) : "—");
  put($("fps-low"), `1% low ${play && num(play.low1) ? fx(play.low1) : "—"}`);
  put($("fps-game"), !play ? (game && game.state === "missing" ? notReady() : "No game running")
    : now ? `${play.title} · ${playedFor(play.seconds)}` : `${play.title} · ${noFrames(game)}`);
  put($("fps-game"), play ? `${play.title} (${play.exe})` : ((game && game.detail) || ""), "title");
}

function renderOverview() {
  const snap = LIVE.snap;
  const pill = $("ov-live");
  const stale = snap && !snap.demo && Date.now() / 1000 - snap.t > 5;
  const [cls, dot, text] = !snap ? ["pill quiet", "off", "Waiting for readings"]
    : snap.demo ? ["pill", "ok", "Self-test numbers"]
    : stale ? ["pill quiet", "warn", "Readings paused"] : ["pill live", "ok", "Live"];
  put(pill, cls, "className");
  putHtml(pill, `<span class="dot ${dot}"></span>${text}`);
  renderSensorsChip(snap && snap.sensors);
  renderFps(snap && snap.game);
  if (snap) hideMissing(snap);
  if (!snap || current !== "overview") return;  // the rest is on the Overview only: show() draws it when it comes up

  const g = snap.gpu.latest, gd = snap.gpu.detail || {}, w = snap.windows.latest;
  const sensorsOn = snap.sensors.state === "on" && snap.sensors.reading;
  const r = sensorsOn ? snap.sensors.reading : null;
  const sensorWhy = `Sensors: ${(SENSOR_TEXT[snap.sensors.state] || ["", snap.sensors.state])[1]}`;

  // CPU
  put($("cpu-load"), w ? fx(w.cpu.total) : "—");
  const cpuT = r && r.cpu.package;
  put($("cpu-temp"), num(cpuT) ? tempTxt(cpuT) : (r ? `— ${tunit()}` : sensorWhy));
  put($("cpu-temp"), heat(cpuT, 80, 90), "className");
  put($("cpu-clock"), w && num(w.cpu.clock) ? `${(w.cpu.clock / 1000).toFixed(2)} GHz` : "— GHz");
  // GPU
  gpuCards(snap);
  gpusOf(snap).slice(0, MAX_GPUS).forEach((card, i) => renderGpuCard(card, i ? `-${i + 1}` : ""));
  // Memory
  put($("ram-used"), w ? fx(w.memory.used / GB, 1) : "—");
  put($("ram-total"), w ? `of ${fx(w.memory.total / GB, 1)} GB RAM` : "of — GB RAM");
  put($("vram"), g && num(g.vram_used) ? `VRAM ${fx(g.vram_used / GB, 1)} / ${fx((gd.vram || 0) / GB, 0)} GB` : gd.vram || !snap.gpu.all ? "VRAM — GB" : "");

  // Temperatures legend
  put($("leg-cpu"), num(cpuT) ? tempTxt(cpuT) : "—");
  put($("leg-gpu"), g && num(g.temp) ? tempTxt(g.temp) : "—");
  const seen = (key) => !!(LIVE.cols && LIVE.cols[key] && LIVE.cols[key].some(num));
  const t2 = ((gpusOf(snap)[1] || {}).latest || {}).temp;
  $("leg-gpu").parentElement.hidden = !!snap.gpu.all && !seen("gpu.temp");
  $("leg-gpu2").hidden = !seen("gpu2.temp");
  put($("leg-gpu2").lastElementChild, num(t2) ? tempTxt(t2) : "—");
  put($("temps-tag"), r || snap.sensors.state === "none" ? "last 10 minutes" : `last 10 minutes · CPU needs the sensor reader (${sensorWhy.toLowerCase()})`);

  // Fans
  const fans = [];
  ((gd.fan_speeds) || []).forEach((f, i, all) => {
    const [pct, rpm] = f || [];
    fans.push([`GPU fan${all.length > 1 ? " " + (i + 1) : ""}`, !num(pct) && num(rpm) ? `${fx(rpm)} rpm` : `${fx(pct)} %${num(rpm) ? `<small>${fx(rpm)} rpm</small>` : ""}`]);
  });
  if (!fans.length && g && num(g.fan)) fans.push(["GPU fans", `${fx(g.fan)} %`]);
  gpusOf(snap).slice(1).forEach((card, k) => ((card.detail || {}).fan_speeds || []).forEach(([pct, rpm], i, all) =>
    fans.push([`GPU ${k + 2} fan${all.length > 1 ? ` ${i + 1}` : ""}`, num(rpm) ? `${fx(rpm)} rpm` : `${fx(pct)} %`])));
  let stopped = 0;
  for (const [name, rpm] of (r && r.fans) || []) {
    if (num(rpm) && rpm > 0) fans.push([esc(name), `${fx(rpm)} rpm`]);
    else if (r.sure_fans && r.sure_fans.includes(name)) fans.push([esc(name), "Stopped<small>0 rpm</small>"]);  // Linux: known to be there
    else stopped += 1;
  }
  putHtml($("fans"), fans.length ? fans.map(([k, v]) => `<div class="row"><span class="k">${k}</span><span class="v">${v}</span></div>`).join("")
    : '<div class="row"><span class="k">No fan readings</span><span class="v">—</span></div>');
  put($("fans-note"), snap.sensors.state === "none" ? "No driver on this computer reports a fan."
    : SYS.linux && r ? (stopped ? `${stopped} more at 0 rpm not shown: not fitted, or stopped since Vantage started.` : r.fans.length ? "" : "No driver on this computer reports a fan.")
    : !r ? `Board fans need the sensor reader (${sensorWhy.toLowerCase()}).`
    : stopped ? `${stopped} fan header${stopped > 1 ? "s" : ""} at 0 rpm not shown (nothing plugged in, or the fan is stopped).` : "");

  if (SYS.linux) {  // under the fans: what else has a temperature (the drives have theirs in their own card)
    const more = r ? [["Hottest CPU core", r.cpu.hottest, 80, 90], ...(r.dimms || []).map(([slot, t]) => [`Memory stick ${slot}`, t]),
      ...(r.temps || []).filter(([name]) => !/CPU/.test(name)).sort((a, b) => /^(Wi-Fi|Network)/.test(b[0]) - /^(Wi-Fi|Network)/.test(a[0]))].filter((x) => num(x[1])).slice(0, 5) : [];
    $("ov-more").hidden = !more.length;
    putHtml($("ov-temps"), more.map(([k, t, warm, hot]) => `<div class="row"><span class="k">${esc(k)}</span><span class="v ${warm ? heat(t, warm, hot) : ""}">${tempTxt(t)}</span></div>`).join(""));
  }

  // Battery, and no empty card: fans hide where the sensor reader runs and finds none
  const b = w && w.battery;
  $("ov-battery").hidden = !b;
  if (b) {
    const rows = [["Charge", `${fx(b.percent)} %`], ["State", b.charging ? "Charging" : b.plugged ? "Plugged in" : "On battery"]];
    if (num(b.power) && b.power > 0) rows.push([b.charging ? "Going in" : "Going out", `${fx(b.power, 1)} W`]);
    if (num(b.seconds)) rows.push(["Time left", hoursText(b.seconds)]);
    putHtml($("battery"), rows.map(([k, v]) => `<div class="row"><span class="k">${k}</span><span class="v">${v}</span></div>`).join(""));
  }
  $("ov-fans").hidden = !!r && !fans.length && !stopped && !SYS.linux;  // Linux: the card says why there are none
  $("ov-side").hidden = $("ov-fans").hidden && !b;
  put($("ov-middle"), `grid ${$("ov-side").hidden ? "g1" : "g21"}`, "className");
  const pc = w && w.machine;
  if (pc) put($("about-computer"), [{ laptop: "Laptop", desktop: "Desktop" }[pc.kind], pc.cpu, ...gpusOf(snap).map((c) => (c.detail || {}).name)].filter(Boolean).join(" · ") || "—");

  // Drives
  if (w) {
    // In the core's order (an object's number keys would always come by number). Without it: an older core still runs.
    const listed = snap.drives || Object.entries(w.disks).map(([n, d]) => ({ n, head: d.letters.join(" ") || `Drive ${n}`, detail: "", raw: "" }));
    const html = listed.filter((a) => w.disks[a.n]).map((a) => {
      const n = a.n, d = w.disks[n];
      const info = r && r.drives ? r.drives[n] : null;
      const s = a.space || { text: "", note: "", percent: null };  // in words, from the core (drives.space); no bar without a number
      const temp = info && num(info.temp) ? `<span class="${heat(info.temp, 50, 60)}">${tempTxt(info.temp)}</span> · ` : "";
      const tip = [a.raw && `Reported as: ${a.raw}`, SYS.linux && !snap.demo && d.letters.length ? `Used at: ${d.letters.join(" ")}` : ""].filter(Boolean).join("\n");
      return `<div class="drive"${tip ? ` title="${esc(tip)}"` : ""}><div class="top"><b>${esc(a.head)}${a.detail ? `<small>${esc(a.detail)}</small>` : ""}</b>
        <span>${esc(s.text)}</span></div>
        ${num(s.percent) ? `<div class="bar"><b style="width:${s.percent.toFixed(1)}%"></b></div>` : ""}${s.note ? `<div class="meta"><span>${esc(s.note)}</span></div>` : ""}
        <div class="meta"><span>${temp}${fx(d.busy)} % busy</span><span>read ${mbs(d.read)} MB/s · write ${mbs(d.write)} MB/s</span></div></div>`;
    }).join("");
    putHtml($("drives"), html || '<div class="row"><span class="k">No drives found</span><span class="v">—</span></div>');
    put($("net-down"), `${rate(netRate(w.net.down))} ${netUnit()}`);
    put($("net-up"), `${rate(netRate(w.net.up))} ${netUnit()}`);
  }
  drawGraphs(document.querySelector('section[data-screen="overview"]'));
}

async function tick() {
  try {
    const r = await api.live(LIVE.lastT);
    if (!r) return;
    LIVE.snap = r.readings || null;
    mergeRecent(r.recent);
    if (r.goto) show(r.goto, false);  // a screen the core wants shown (a click on a notification)
    renderOverview();
  } catch (e) { /* closing */ }
  if (current === "gaming") await gamingTick();
  if (current === "hardware" || !HW.view) await refreshHardware();
  if (current === "hardware") { renderMemory(); if (Date.now() >= MEM.due) await refreshMemory(); }
}

/* ---------------- Gaming (step 8): the play going on (snap.game, once a second), frame times (Recent), the game
   library, past sessions and the Always / Never lists (api.games). Game and program names only ever as escaped text. */
const GM = { view: null, playKey: null, due: 0, again: 0, mark: null, html: {} };
const FT_SECS = 120;  // the frame-time graph's window

async function refreshGames() {
  let v = null;
  try { v = await api.games(); } catch (e) { /* closing */ }
  if (v) { GM.view = v; GM.due = Date.now() + 10000; renderGamesTables(); renderHud(); }
}

async function gamingTick() {
  renderGaming();
  const play = LIVE.snap && LIVE.snap.game && LIVE.snap.game.play;
  const key = play ? `${play.exe}@${play.start}` : null;
  if (key !== GM.playKey) { GM.playKey = key; GM.again = Date.now() + 2500; await refreshGames(); return; }  // a play began or ended
  if ((GM.again && Date.now() >= GM.again) || Date.now() >= GM.due) { GM.again = 0; await refreshGames(); }
}

const shortMode = (mode) => String(mode || "").replace(/^[^:]*:\s*/, "");
function dayTime(t) {
  if (!num(t)) return "—";
  const d = new Date(t * 1000), today = new Date();
  const days = Math.round((new Date(today.toDateString()) - new Date(d.toDateString())) / 86400000);
  const hm = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (days === 0) return `Today ${hm}`;
  if (days === 1) return `Yesterday ${hm}`;
  return d.toLocaleDateString([], days < 7 ? { weekday: "short", hour: "2-digit", minute: "2-digit" } : { day: "numeric", month: "short", year: days > 300 ? "numeric" : undefined });
}
const tShort = (c) => (num(c) ? `${Math.round(tconv(c))}°` : "—");

function renderGaming() {
  const snap = LIVE.snap, game = snap && snap.game, play = game && game.play, now = play && play.now;
  const pill = $("gm-live");
  const [cls, dot, text] = !snap ? ["pill quiet", "off", "Waiting for readings"]
    : snap.demo ? ["pill", "ok", "Self-test numbers"]
    : play && now ? ["pill live", "ok", "Playing"]
    : play && play.quiet ? ["pill live", "ok", "Playing"]  // Linux: a play without FPS
    : play ? ["pill quiet", "warn", "Waiting for frames"]
    : game && game.state === "missing" ? ["pill quiet", "off", notReady()]
    : game && game.state === "error" ? ["pill quiet", "bad", "FPS reader error"] : ["pill quiet", "off", "No game running"];
  put(pill, cls, "className");
  putHtml(pill, `<span class="dot ${dot}"></span>${text}`);
  put(pill, (game && game.detail) || "", "title");
  put($("gm-fps"), play && num(play.fps) ? fx(play.fps) : "—");
  put($("gm-fps-now"), now && num(now.fps) ? `now ${fx(now.fps)}` : "");
  put($("gm-low"), play && num(play.low1) ? fx(play.low1) : "—");
  put($("gm-low-note"), play ? "slowest 1% of frames" : "");
  put($("gm-ms"), play && num(play.fps) && play.fps > 0 ? (1000 / play.fps).toFixed(1) : "—");
  put($("gm-p99"), play && num(play.low1) && play.low1 > 0 ? `1% ${(1000 / play.low1).toFixed(1)} ms` : "");
  put($("gm-game"), play ? play.title : "None");
  put($("gm-game"), play ? `${play.title} (${play.exe})` : "", "title");
  const sub = $("gm-game-sub");
  put(sub, play ? (now ? `${playedFor(play.seconds)}${now.mode ? ` · ${shortMode(now.mode)}` : ""}` : `${playedFor(play.seconds)} · ${noFrames(game)}`)
    : game && game.state === "missing" ? notReady() : game && game.state === "error" ? "FPS reader error" : "Waiting for a game");
  put(sub, play ? ((now && now.mode) || "") : ((game && game.detail) || ""), "title");
  if (current === "gaming") drawGraphs(document.querySelector('section[data-screen="gaming"]'));
}

function drawFrameTimes(c) {
  const avg = window_("game.frame_ms", FT_SECS), p99 = window_("game.frame_p99", FT_SECS);
  const last = (w) => { const v = w ? w.values.filter(num) : []; return v.length ? v[v.length - 1] : null; };
  put($("gm-leg-avg"), num(last(avg)) ? `${last(avg).toFixed(1)} ms` : "—");
  put($("gm-leg-p99"), num(last(p99)) ? `${last(p99).toFixed(1)} ms` : "—");
  const play = LIVE.snap && LIVE.snap.game && LIVE.snap.game.play;
  if (!avg || (!avg.any && !(p99 && p99.any))) return Graph.empty(c, !play ? "No game running" : play.quiet ? "No FPS for this game (see below)" : "Waiting for frames");
  const peak = Math.max(...avg.values.filter(num), ...((p99 && p99.values) || []).filter(num));
  const top = Math.max(20, Math.ceil(peak * 1.15 / 5) * 5);
  return Graph.lines(c, [{ values: avg.values }, { values: p99 ? p99.values : [], color: "c2", fill: false }],
    { min: 0, max: top, xs: avg.xs, thin: true, labels: ["-2 min", "-1 min", "now"], axis: (v) => (Number.isInteger(v) ? String(v) : v.toFixed(1)) });
}

/* Only when something changed: a row keeps its hover, press and focus. */
function setRows(id, html) {
  if (GM.html[id] !== html) { GM.html[id] = html; $(id).innerHTML = html; }
}

function renderGamesTables() {
  const v = GM.view;
  if (!v) return;
  const never = new Set(v.never || []), always = new Set(v.always || []);
  const lib = v.library || [];
  setRows("gm-lib", lib.map((g) => {
    const exe = String(g.exe || ""), isNever = never.has(exe), isAlways = always.has(exe);
    const fps = num(g.avg_fps) ? ` · ${fx(g.avg_fps)} fps${num(g.low1_fps) ? `, low ${fx(g.low1_fps)}` : ""}` : "";
    const tag = isNever ? '<span class="tagname never">never</span>' : isAlways ? '<span class="tagname">always</span>' : "";
    const act = !exe ? "" : isNever
      ? `<button class="btn ghost" data-exe="${esc(exe)}" data-kind="none" title="Count ${esc(exe)} as a game again when it fills the screen">Count again</button>`
      : `<button class="btn ghost" data-exe="${esc(exe)}" data-kind="never" title="Never count ${esc(exe)} as a game (its past sessions stay)">Not a game</button>`;
    return `<tr class="${isNever ? "never" : ""}${exe && exe === GM.mark ? " mark" : ""}"><td>${esc(g.game)}${tag}<small>${esc(exe)}${esc(fps)}</small></td>`
      + `<td>${esc(playedFor(g.seconds))}<small>${g.plays} play${g.plays === 1 ? "" : "s"}</small></td><td>${esc(dayTime(g.last))}</td><td class="act">${act}</td></tr>`;
  }).join(""));
  $("gm-lib-empty").hidden = lib.length > 0;
  const total = lib.reduce((a, g) => a + (num(g.seconds) ? g.seconds : 0), 0);
  $("gm-lib-tag").textContent = lib.length ? `${lib.length} game${lib.length === 1 ? "" : "s"} · ${playedFor(total)}` : "";
  const ses = v.sessions || [];
  setRows("gm-sessions", ses.map((x) => {
    const cpu = num(x.max_cpu) ? `<span class="${heat(x.max_cpu, 80, 90)}">${tShort(x.max_cpu)}</span>` : "—";
    const gpu = num(x.max_gpu) ? `<span class="${heat(x.max_gpu, 80, 87)}">${tShort(x.max_gpu)}</span>` : "—";
    return `<tr class="go" data-id="${Number(x.id)}" tabindex="0" title="Open this session"><td>${esc(dayTime(x.start))}<small>${esc(playedFor(x.seconds))}</small></td>`
      + `<td class="l">${esc(x.game)}<small>${esc(x.exe)}</small></td><td>${fx(x.avg_fps)}<small>low ${fx(x.low1_fps)}</small></td>`
      + `<td>${cpu} · ${gpu}<small>CPU · GPU</small></td></tr>`;
  }).join(""));
  $("gm-ses-empty").hidden = ses.length > 0;
  $("gm-ses-tag").textContent = v.error ? `can't read: ${v.error}` : ses.length ? `latest ${ses.length}` : "";
  const chips = (names) => (names.length ? names.map((n) => `<button type="button" data-exe="${esc(n)}"><span>${esc(n)}</span><i data-kind="none" title="Take ${esc(n)} off this list" role="button" aria-label="Remove ${esc(n)}">×</i></button>`).join("")
    : '<span class="none">None</span>');
  $("gm-always").innerHTML = chips(v.always || []);
  $("gm-never").innerHTML = chips(v.never || []);
}

async function setGameList(exe, kind) {
  if (!api) return;
  let r = null;
  try { r = await api.game_list(exe, kind); } catch (e) { /* closing */ }
  if (!r) return;
  if (!r.ok) toast(r.error || "Not saved");
  else {
    toast(kind === "always" ? `${exe} always counts as a game` : kind === "never" ? `${exe} never counts as a game` : `${exe} is off the lists`);
    $("gm-exe").value = "";
  }
  if (GM.view && r.always) { GM.view.always = r.always; GM.view.never = r.never; renderGamesTables(); }
  await refreshGames();
}

function setupGaming() {
  const add = (kind) => () => {
    const name = $("gm-exe").value.trim();
    if (!name) { toast(SYS.linux ? "Type a program's file name, or press Browse" : "Type a program's file name, such as game.exe, or press Browse"); $("gm-exe").focus(); return; }
    setGameList(name, kind);
  };
  $("gm-add-always").addEventListener("click", add("always"));
  $("gm-add-never").addEventListener("click", add("never"));
  $("gm-exe").addEventListener("keydown", (e) => { if (e.key === "Enter") add("always")(); });
  $("gm-browse").addEventListener("click", () => $("gm-pick").click());
  $("gm-pick").addEventListener("change", () => {
    const f = $("gm-pick").files[0];
    if (f) $("gm-exe").value = f.name;  // the file name only; the folder is never read
    $("gm-pick").value = "";
  });
  const onClick = (e) => {
    const el = e.target.closest("[data-kind]");
    const holder = el && el.closest("[data-exe]");
    if (el && holder) setGameList(holder.dataset.exe, el.dataset.kind);
  };
  for (const id of ["gm-lib", "gm-always", "gm-never"]) $(id).addEventListener("click", onClick);
  $("gm-hud-on").addEventListener("click", async () => {
    const hud = GM.view && GM.view.mangohud;
    if (hud && await saveSetting("mangohud", !hud.on)) await refreshGames();
  });
  document.querySelectorAll("[data-copy]").forEach((b) => b.addEventListener("click", () => {
    const box = $(b.dataset.copy);
    box.focus(); box.select();
    toast(document.execCommand("copy") ? "Copied" : "Press Ctrl+C to copy it");
  }));
}

/* Linux: the MangoHud switch, how to get it, and the launch option */
function renderHud() {
  const hud = SYS.linux && GM.view && GM.view.mangohud;
  if (!hud) return;
  $("gm-hud-on").classList.toggle("on", hud.on);
  $("gm-hud-on").setAttribute("aria-checked", String(hud.on));
  $("gm-hud-get").hidden = !hud.problem;
  put($("gm-hud-why"), hud.installed ? hud.problem : `MangoHud isn't installed, and Vantage doesn't install it for you. ${hud.install ? "To get it, run this in a terminal:" : "Look for the package mangohud in your system's software."}`);
  $("gm-hud-getline").hidden = hud.installed || !hud.install;
  if ($("gm-hud-cmd").value !== hud.install) $("gm-hud-cmd").value = hud.install;
  $("gm-hud-how").hidden = !hud.on;
  if ($("gm-hud-option").value !== hud.option) $("gm-hud-option").value = hud.option;
}

/* ---------------- one past session (api.session: its row and its minutes from history.db), shown in place of the
   Gaming screen's lists. The cards fill at once from the list's row; the graphs when the answer is there. */
const GS = { id: null, view: null };
const GS_LINES = { fps: ["fps", "fps_low"], frames: ["frame_ms", "frame_p99"], temps: ["cpu_temp", "gpu_temp"], power: ["cpu_power", "gpu_power"] };
const gsView = () => (GS.view && GS.view.session && GS.view.session.id === GS.id ? GS.view : null);

async function loadSession(id) {
  let v = null;
  try { v = await api.session(id); } catch (e) { /* closing */ }
  if (v && (GS.id === null || GS.id === id)) GS.view = v;
}

async function openSession(id) {
  rememberPlace("gaming", true);
  show("gaming", false, true);
  GS.id = id;
  if (!gsView()) GS.view = null;
  $("gm-main").hidden = true;
  $("gm-session").hidden = false;
  $("main").scrollTop = 0;
  renderBack();
  renderSession();
  await loadSession(id);
  if (GS.id === id) renderSession();
}

function closeSession() {
  GS.id = null;
  $("gm-main").hidden = false;
  $("gm-session").hidden = true;
}

function renderSession() {
  if (!isSession()) return;
  const v = gsView(), err = GS.view && GS.view.error;
  const s = v ? v.session : ((GM.view && GM.view.sessions) || []).find((x) => x.id === GS.id);
  $("gs-title").textContent = s ? s.game : "Session";
  $("gs-when").textContent = s ? [`${dayTime(s.start)} to ${clockTime(s.end)}`, s.exe, shortMode(s.present_mode)].filter(Boolean).join(" · ") : "";
  const ms = (fps) => (num(fps) && fps > 0 ? (1000 / fps).toFixed(1) : "—");
  $("gs-fps").textContent = s ? fx(s.avg_fps) : "—";
  $("gs-low").textContent = s && num(s.low1_fps) ? `1% low ${fx(s.low1_fps)}` : "";
  $("gs-ms").textContent = s ? ms(s.avg_fps) : "—";
  $("gs-p99").textContent = s && num(s.low1_fps) ? `1% ${ms(s.low1_fps)} ms` : "";
  $("gs-cpu").textContent = s ? tShort(s.max_cpu) : "—";
  $("gs-gpu").textContent = s ? `GPU ${tShort(s.max_gpu)}` : "";
  $("gs-gpu").className = s ? heat(s.max_gpu, 80, 87) : "";
  $("gs-time").textContent = !s ? "—" : s.seconds < 60 ? `${Math.round(s.seconds || 0)} s` : playedFor(s.seconds);
  $("gs-load").textContent = s && num(s.avg_gpu_util) ? `GPU ${fx(s.avg_gpu_util)} % busy` : "";
  const cpu = v && v.power.cpu, gpu = v && v.power.gpu;
  $("gs-power").textContent = gpu ? fx(gpu[0]) : "—";
  $("gs-power-max").textContent = gpu ? `max ${fx(gpu[1])}` : "";
  $("gs-leg-cpu").textContent = cpu ? `${fx(cpu[0])} W average` : "—";
  $("gs-leg-gpu").textContent = gpu ? `${fx(gpu[0])} W average` : "—";
  const note = err ? `Couldn't read the history: ${err}` : GS.view && !v ? "This session is no longer in the history."
    : v && !v.lines.t.length ? `No minute readings for this session (they are kept ${v.days} days), so no graphs or power.` : "";
  $("gs-note").textContent = note;
  $("gs-note").hidden = !note;
  drawGraphs($("gm-session"));
}

function drawSession(c) {
  const v = gsView(), key = c.dataset.key;
  if (!v) return Graph.empty(c, "");
  const conv = key === "temps" ? tconv : (x) => x;
  const [a, b] = GS_LINES[key].map((name) => v.lines[name].map((x) => (num(x) ? conv(x) : null)));
  const all = a.concat(b).filter(num);
  if (!all.length) return Graph.empty(c, "Nothing recorded");
  const { start, end } = v.session, span = Math.max(60, end - start);
  const xs = v.lines.t.map((t) => Math.min(1, Math.max(0, (t + 30 - start) / span)));
  const step = key === "frames" ? 20 : 40;  // tops whose four grid steps are round
  const scale = key === "temps" ? { min: tconv(30), max: tconv(90), fit: true } : { min: 0, max: Math.ceil(Math.max(1, ...all) / step) * step };
  return Graph.lines(c, [{ values: a }, { values: b, color: "c2", fill: key === "temps" }],
    Object.assign({ xs, thin: true, labels: [start, (start + end) / 2, end].map(clockTime) }, scale));
}

/* ---------------- Hardware: every sensor with min / max, why the GPU slows down, drive health (read only) */
/* ---------------- History (step 10): the highest CPU / GPU temperature per bucket and the time played, from
   history.db (api.history, per range; the core keeps each answer 20 s). Asked when the screen is shown, when the range
   changes and once a minute while it shows. Game names only ever as escaped text. */
const HI = { range: "24h", views: {}, due: 0 };
const HI_NAMES = { "24h": "24 hours", "7d": "7 days", "30d": "30 days" };
const HI_AXIS = { "24h": ["-24 h", "-12 h", "now"], "7d": ["-7 d", "-3.5 d", "now"], "30d": ["-30 d", "-15 d", "now"] };
const HI_GAMES = 6;  // games listed under the bars; the rest are added up in one line

async function refreshHistory(rng = HI.range) {
  if (SYS.linux) await refreshUsage(rng);
  let v = null;
  try { v = await api.history(rng); } catch (e) { /* closing */ }
  if (v) { HI.views[v.range] = v; if (v.range === HI.range) { HI.due = Date.now() + 60000; renderHistory(); } }
}

/* CPU, graphics, memory, drives and network over the same ranges (api.usage): what History shows on Linux. */
const US = { views: {} };
async function refreshUsage(rng) {
  let v = null;
  try { v = await api.usage(rng); } catch (e) { /* closing */ }
  if (v) { US.views[v.range] = v; renderUsage(); }
}

function renderUsage() {
  const v = US.views[HI.range], name = HI_NAMES[HI.range];
  document.querySelectorAll(".us-tag").forEach((el) => put(el, `${name}${v && v.selftest ? " · self-test" : ""}`));
  const top = (line, text) => { const h = v && v.highest[line]; return h ? `${text(h[0])} · ${dayTime(h[1])}` : "—"; };
  put($("us-cpu"), top("cpu", (x) => `${fx(x)} %`));
  put($("us-gpu"), top("gpu", (x) => `${fx(x)} %`));
  put($("us-gpu2"), top("gpu2", (x) => `${fx(x)} %`));
  $("us-leg-gpu2").hidden = !(v && v.highest.gpu2);
  put($("us-vram"), top("vram", (x) => `${fx(x / GB, 1)} GB`));
  const main = LIVE.snap && LIVE.snap.gpu.latest;  // no card for what neither the history nor the graphics card has
  $("us-card-gpu").hidden = !!v && !v.highest.gpu && !v.highest.gpu2 && !(main && num(main.util));
  $("us-card-vram").hidden = !!v && !v.highest.vram && !(main && num(main.vram_used));
  const cards = Array.from($("us-cards").children).filter((el) => !el.hidden);
  cards.forEach((el, i) => el.classList.toggle("wide", cards.length % 2 === 1 && i === cards.length - 1));
  put($("us-ram"), top("ram", (x) => `${fx(x / GB, 1)} GB`));
  for (const line of ["read", "write"]) put($(`us-${line}`), top(line, (x) => `${mbs(x)} MB/s`));
  for (const line of ["down", "up"]) put($(`us-${line}`), top(line, (x) => `${rate(netRate(x))} ${netUnit()}`));
  const drives = ((LIVE.snap && LIVE.snap.drives) || []).map((d) => d.name).filter(Boolean);
  putHtml($("us-drives"), (drives.length > 1 ? ["All drives added up:", ...drives] : drives).map(esc).join("<br>"));
  put($("us-note"), !v ? "Loading" : v.error ? `Couldn't read the history: ${v.error}`
    : v.lines.cpu.some(num) ? "The lines are averages, Highest is the highest single second (for drives: of any one drive). Gaps are times Vantage wasn't running."
    : "Nothing recorded in this range yet: a reading is kept each minute while Vantage runs.");
}

const US_LINES = { cpu: [["cpu", "accent"]], gpu: [["gpu", "c2"], ["gpu2", "c3"], ["gpu3", "c1"], ["gpu4", "accent"]], vram: [["vram", "c2"]], ram: [["ram", "accent"]], drives: [["read", "accent"], ["write", "c2"]], net: [["down", "c2"], ["up", "c3"]] };
function drawUsage(c) {
  const v = US.views[HI.range], key = c.dataset.key;
  if (!v) return Graph.empty(c, "Loading");
  const conv = { cpu: (x) => x, gpu: (x) => x, vram: (x) => x / GB, ram: (x) => x / GB, drives: (x) => x / 1e6, net: netRate }[key];
  const series = US_LINES[key].map(([line, color], i) => ({ values: v.lines[line].map((x) => (num(x) ? conv(x) : null)), color, fill: i === 0 }));
  const all = series.flatMap((s) => s.values).filter(num);
  if (!all.length) return Graph.empty(c, "Nothing recorded yet");
  const total = LIVE.snap && LIVE.snap.windows.latest && LIVE.snap.windows.latest.memory.total, peak = Math.max(...all);
  const vram = LIVE.snap && LIVE.snap.gpu.detail && LIVE.snap.gpu.detail.vram;
  const max = key === "cpu" || key === "gpu" ? 100 : key === "vram" && vram ? Math.max(vram / GB, peak) : key === "ram" && total ? total / GB : NICE.find((n) => n >= peak) || Math.ceil(peak / 1000) * 1000;
  return Graph.lines(c, series, { min: 0, max, thin: true, xs: v.t.map((t) => Math.min(1, Math.max(0, (t - v.since) / (v.until - v.since)))),
    labels: HI_AXIS[v.range], axis: (x) => (Number.isInteger(x) ? String(x) : x.toFixed(1)) });
}

function hoursText(seconds) {
  const m = Math.round((seconds || 0) / 60);
  return m >= 60 ? `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")} min` : `${m} min`;
}
const barText = (h) => { const m = Math.round(h * 60); return m <= 0 ? "" : m < 60 ? `${m}m` : `${Math.floor(m / 60)}h${m % 60 ? String(m % 60).padStart(2, "0") : ""}`; };

function renderHistory() {
  if (SYS.linux) renderUsage();
  const v = HI.views[HI.range];
  const name = HI_NAMES[HI.range];
  $("hist-tag").textContent = `${name} · highest${v && v.selftest ? " · self-test" : ""}`;
  const hot = (h) => (h && num(h[0]) ? `${tempTxt(h[0])} · ${dayTime(h[1])}` : "—");
  $("hist-cpu").textContent = v ? hot(v.hottest.cpu) : "—";
  $("hist-gpu").textContent = v ? hot(v.hottest.gpu) : "—";
  $("hist-gpu").parentElement.hidden = !!v && !v.hottest.gpu && !!v.hottest.cpu;
  $("hist-leg-gpu2").hidden = !(v && v.hottest.gpu2);
  $("hist-gpu2").textContent = v ? hot(v.hottest.gpu2) : "—";
  const anyTemp = v && ["cpu", "gpu", "gpu2"].some((k) => (v.temps[k] || []).some(num));
  $("hist-note").textContent = !v ? "Loading" : v.error ? `Couldn't read the history: ${v.error}`
    : anyTemp ? "The highest reading in each stretch of time; gaps are times Vantage wasn't running."
    : "Nothing recorded in this range yet: a reading is kept each minute while Vantage runs.";
  $("hist-play-tag").textContent = v ? `${name} · ${hoursText(v.played)} played` : name;
  const list = (v && v.games) || [];
  const rest = list.slice(HI_GAMES), restSecs = rest.reduce((a, g) => a + g.seconds, 0);
  $("hist-games").innerHTML = !v ? "" : !list.length ? '<div class="empty"><b>No games played in this range</b>Plays are counted while Vantage runs.</div>'
    : list.slice(0, HI_GAMES).map((g) => `<div class="row"><span class="k" title="${esc(g.exe)}">${esc(g.game)}</span><span class="v">${esc(hoursText(g.seconds))}</span></div>`).join("")
      + (rest.length ? `<div class="row"><span class="k">${rest.length} more</span><span class="v">${esc(hoursText(restSecs))}</span></div>` : "");
  if (current === "history") drawGraphs(document.querySelector('section[data-screen="history"]'));
}

function drawHistoryTemps(c) {
  const v = HI.views[HI.range];
  if (!v) return Graph.empty(c, "Loading");
  const [cpu, gpu, gpu2] = [v.temps.cpu, v.temps.gpu, v.temps.gpu2 || []].map((line) => line.map((x) => (num(x) ? tconv(x) : null)));
  if (!cpu.some(num) && !gpu.some(num) && !gpu2.some(num)) return Graph.empty(c, "Nothing recorded yet");
  const xs = v.temps.t.map((t) => Math.min(1, Math.max(0, (t - v.since) / (v.until - v.since))));
  return Graph.lines(c, [{ values: cpu }, { values: gpu, color: "c2" }].concat(gpu2.length ? [{ values: gpu2, color: "c3", fill: false, dash: true }] : []),
    { min: tconv(30), max: tconv(90), fit: true, xs, labels: HI_AXIS[v.range] });
}

function drawPlaytime(c) {
  const v = HI.views[HI.range];
  if (!v) return Graph.empty(c, "Loading");
  if (!v.played) return Graph.empty(c, "No games played");
  return Graph.bars(c, v.bars.map((b) => b.seconds / 3600), v.bars.map((b) => b.label), { top: 1, value: barText });
}

/* ---------------- Power & temperature caps (step 11): opt-in (setting power_caps). The card only reads (api.power); a
   press of Apply / Reset is one api.power_apply, which asks for Windows admin permission and waits for the helper. */
const PW = { view: null, gpu: null, cpu: null, waiting: false, due: 0 };
const PW_NAMES = { "gpu-limit": "GPU power limit", "gpu-reset": "GPU reset", "cpu-max": "CPU maximum state", "cpu-reset": "CPU reset", "reset-all": "Reset" };

async function refreshPower() {
  let v = null;
  try { v = await api.power(); } catch (e) { /* closing */ }
  if (v) { PW.view = v; PW.due = Date.now() + 5000; renderPower(); }
}

function renderPower() {
  const v = PW.view;
  if (!v) return;
  const g = v.gpu, c = v.cpu;
  $("pw-capped").hidden = !v.capped;
  $("pw-tag").textContent = v.selftest ? "opt-in · needs admin · self-test" : "opt-in · needs admin";
  $("pw-body").hidden = !v.enabled;
  $("pw-card").classList.toggle("waiting", PW.waiting || !!v.busy);
  const setup = $("pw-setup");
  setup.hidden = v.installed;
  setup.textContent = v.installed ? "" : `The power helper isn't set up yet. Quit Vantage, then in an admin PowerShell run: ${v.setup}`;
  // GPU
  $("pw-gpu-field").hidden = !!g.none;  // only NVIDIA's cards can be capped
  put($("pw-reset-note"), g.none ? "The processor state to what it was before Vantage changed it"
    : "The GPU limit to the card's default, the processor state to what it was before Vantage changed it");
  const slider = $("pw-gpu");
  const known = num(g.min) && num(g.max);
  slider.disabled = !known;
  if (known) { slider.min = g.min; slider.max = g.max; }
  if (PW.gpu === null && num(g.limit)) PW.gpu = Math.round(g.limit);
  if (document.activeElement !== slider && PW.gpu !== null) slider.value = PW.gpu;
  $("pw-gpu-v").textContent = PW.gpu !== null ? `${PW.gpu} W` : "— W";
  $("pw-gpu-note").textContent = !known ? "No GPU readings: the card's range isn't known."
    : `Now ${fx(g.limit)} W${g.capped ? " (capped)" : ""} · default ${fx(g.default)} W · range ${fx(g.min)}-${fx(g.max)} W. Resets at reboot.`;
  const presets = [160, 200, g.default].filter((w, i, a) => num(w) && known && w >= g.min && w <= g.max && a.indexOf(w) === i);
  $("pw-gpu-presets").innerHTML = presets.map((w) => `<button class="btn ghost" data-w="${Math.round(w)}">${Math.round(w)} W${w === g.default ? " (default)" : ""}</button>`).join("");
  $("pw-gpu-apply").disabled = !known || !v.installed || PW.gpu === null;
  // CPU
  if (PW.cpu === null && num(c.ac)) PW.cpu = c.ac;
  $("pw-cpu").innerHTML = c.presets.map((p) => `<button data-pct="${p}" class="${p === PW.cpu ? "on" : ""}">${p} %${p === 99 ? " · no turbo" : ""}</button>`).join("");
  $("pw-cpu-note").textContent = c.error ? `Couldn't read the power plan: ${c.error}`
    : num(c.ac) ? `Now ${c.ac} % plugged in, ${c.dc} % on battery${c.changed ? " (changed by Vantage)" : ""}. 99 % turns off turbo, which cuts heat a lot.`
    : "Windows power plan; 99 % turns off turbo, which cuts heat a lot.";
  $("pw-cpu-apply").disabled = !v.installed || PW.cpu === null;
  $("pw-reset").disabled = !v.installed;
  const last = v.last;
  $("pw-last").textContent = PW.waiting ? "Waiting for the Windows admin prompt…"
    : last ? `Last change (${dayTime(last.time)}): ${last.ok ? "" : "failed: "}${last.message}` : "";
}

async function pressPower(action, value) {
  if (!api || PW.waiting) return;
  PW.waiting = true;
  renderPower();
  toast("Windows will ask for admin permission");
  let r = null;
  try { r = await api.power_apply(action, value); } catch (e) { /* closing */ }
  PW.waiting = false;
  if (r && r.view) PW.view = r.view;
  if (r) toast(r.ok ? (r.message || `${PW_NAMES[action]}: done`) : (r.error || "Not changed"));
  if (r && r.ok) { PW.gpu = null; PW.cpu = null; }  // show what the card / Windows report now
  renderPower();
}

function setupPower() {
  const slider = $("pw-gpu");
  slider.addEventListener("input", () => { PW.gpu = Number(slider.value); $("pw-gpu-v").textContent = `${PW.gpu} W`; });
  $("pw-gpu-presets").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-w]");
    if (b) { PW.gpu = Number(b.dataset.w); renderPower(); }
  });
  $("pw-cpu").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-pct]");
    if (b) { PW.cpu = Number(b.dataset.pct); renderPower(); }
  });
  $("pw-gpu-apply").addEventListener("click", () => pressPower("gpu-limit", PW.gpu));
  $("pw-cpu-apply").addEventListener("click", () => pressPower("cpu-max", PW.cpu));
  $("pw-reset").addEventListener("click", () => pressPower("reset-all", null));
}

/* ---------------- the Hardware screen's Memory card: RAM and VRAM from the snapshot, the programs using the most from
   api.memory, asked every 5 s and only while the screen shows. Program names only ever as escaped text. */
const MEM = { view: null, due: 0 };
async function refreshMemory() {
  MEM.due = Date.now() + 5000;
  let v = null;
  try { v = await api.memory(); } catch (e) { /* closing */ }
  if (v) { MEM.view = v; renderMemory(); }
}

function renderMemory() {
  const snap = LIVE.snap, w = snap && snap.windows.latest, g = snap && snap.gpu.latest, total = snap && (snap.gpu.detail || {}).vram;
  const gb = (x) => fx(num(x) ? x / GB : null, 1);
  const share = (part, all) => (num(part) && all ? `${Math.min(100, part / all * 100).toFixed(1)}%` : "0%");
  const m = w && w.memory;
  put($("hm-ram"), m ? `${gb(m.used)} of ${gb(m.total)} GB` : "—");
  $("hm-ram-bar").style.width = m ? share(m.used, m.total) : "0%";
  put($("hm-free"), m ? `${gb(m.available)} GB available` : "");
  put($("hm-cached"), m && num(m.cached) ? `${gb(m.cached)} GB cached` : "");
  $("hm-vram-row").hidden = !!(snap && snap.gpu.all) && !(g && num(g.vram_used)) && !total;
  put($("hm-vram"), g && num(g.vram_used) ? `${gb(g.vram_used)} of ${gb(total)} GB` : "—");
  $("hm-vram-bar").style.width = g ? share(g.vram_used, total) : "0%";
  const v = MEM.view;
  if (!v) return;
  putMoved($("hm-programs"), v.programs.length ? v.programs.map(([name, count, bytes]) =>
    `<div class="row"><span class="k">${esc(name)}${count > 1 ? ` ×${Number(count)}` : ""}</span><span class="v">${bytes >= GB ? `${gb(bytes)} GB` : `${fx(bytes / 1024 ** 2)} MB`}</span></div>`).join("")
    : `<div class="row"><span class="k">${esc(v.error ? `Can't read: ${v.error}` : "No programs read")}</span><span class="v">—</span></div>`);
}

const HW = { view: null, filter: "all", mark: null };
const DOT = { ok: "ok", good: "ok", info: "ok", warn: "warn", bad: "bad", off: "off", unknown: "off" };

async function refreshHardware() {
  try { const v = await api.hardware(); if (v) { HW.view = v; if (current === "hardware") renderHardware(); } } catch (e) { /* closing */ }
}

const clockTime = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
function ago(seconds) {
  if (!num(seconds)) return "";
  if (seconds < 90) return `${Math.round(seconds)} s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3600).toFixed(1)} h`;
}
const val = (v, d) => (num(v) ? v.toFixed(d) : "—");
const heatOf = (row, v) => (num(v) && num(row.hot) ? heat(v, row.warm, row.hot) : "");
function verdictHtml(level, headline) {
  return `<span class="dot ${DOT[level] || "off"}"></span><span>${esc(headline)}</span>`;
}

/* The same rows as before: only the cells that changed are written (there are over 60 rows, once a second). */
function putTable(body, table) {
  const old = body.table_;
  body.table_ = table;
  if (!old || old.length !== table.length || table.some(([row], i) => row !== old[i][0])) {
    body.innerHTML = table.map(([row, cells]) => row + (cells.length ? `${cells.map(([cls, html]) => `<td class="${cls}">${html}</td>`).join("")}</tr>` : "")).join("");
    return;
  }
  table.forEach(([, cells], i) => cells.forEach(([cls, html], k) => {
    const [wasCls, wasHtml] = old[i][1][k];
    if (cls === wasCls && html === wasHtml) return;
    const cell = body.rows[i].cells[k + 1];
    if (cls !== wasCls) cell.className = cls;
    if (html !== wasHtml) cell.innerHTML = html;
  }));
}

/* The board (or the laptop) and, on Windows, the chip its sensors are on: Linux only has the names of its drivers for those. */
const boardName = (r) => [r.board, SYS.linux && r.board ? "" : r.chip].filter(Boolean).join(" · ");

function renderHardware() {
  const v = HW.view;
  const pill = $("hw-live");
  if (!v) return;
  const stale = !v.demo && num(v.t) && Date.now() / 1000 - v.t > 5;
  const [cls, dot, text] = !num(v.t) ? ["pill quiet", "off", "Waiting for readings"] : v.demo ? ["pill", "ok", "Self-test numbers"]
    : stale ? ["pill quiet", "warn", "Readings paused"] : ["pill live", "ok", "Live"];
  put(pill, cls, "className");
  putHtml(pill, `<span class="dot ${dot}"></span>${text}`);
  put($("hw-since"), num(v.since) ? `min / max since ${clockTime(v.since)} (${ago(Math.max(0, (v.t || v.since) - v.since))})` : "min / max");

  // Sensors table
  const part = (r) => r.group.split(" ")[0];  // "GPU 2" is under GPU
  const rows = v.rows.filter((r) => HW.filter === "all" || part(r) === HW.filter);
  document.querySelectorAll("#hw-filter button").forEach((b) => { b.hidden = b.dataset.v !== "all" && b.dataset.v !== HW.filter && v.rows.length > 0 && !v.rows.some((r) => part(r) === b.dataset.v); });
  const sensorWhy = (SENSOR_TEXT[v.sensors.state] || ["", v.sensors.state])[1];
  const table = [];  // [the row without its numbers, [class, html] of its three number cells]
  let group = null, drive = null;
  for (const r of rows) {
    if (r.group !== group) {
      group = r.group;
      const card = (v.cards || []).find((c) => c.group === group), pc = LIVE.snap && LIVE.snap.windows.latest && LIVE.snap.windows.latest.machine;
      const sub = card ? card.title : group === "CPU" && pc && pc.cpu ? pc.cpu : group === "Board" && LIVE.snap && LIVE.snap.sensors.reading ? boardName(LIVE.snap.sensors.reading) : "";
      table.push([`<tr class="group${group === HW.mark ? " mark" : ""}" data-head="${esc(group)}"><td colspan="4">${esc(group)}${sub ? `<small>${esc(sub)}</small>` : ""}</td></tr>`, []]);
    }
    if (r.drive && r.id.split(".")[0] !== drive) {  // a drive's name once, above its rows
      drive = r.id.split(".")[0];
      const [head, detail, raw] = r.drive;
      table.push([`<tr class="sub" data-drive="${esc(drive)}"${raw ? ` title="${esc(`Reported as: ${raw}`)}"` : ""}><td colspan="4">${esc(head)}${detail ? `<small>${esc(detail)}</small>` : ""}</td></tr>`, []]);
    }
    const isT = r.unit === "°C", shownV = (x) => val(isT ? tconv(x) : x, r.digits);
    const u = `<span class="u">${esc(isT ? tunit() : r.unit)}</span>`;
    const now = num(r.value) ? `${shownV(r.value)}${u}` : "—";
    table.push([`<tr data-group="${esc(r.group)}"><td>${esc(r.short || r.name)}</td>`, [[num(r.value) ? heatOf(r, r.value) : "gone", now],
      ["lo", num(r.min) ? shownV(r.min) + u : "—"], [`hi ${heatOf(r, r.max)}`, num(r.max) ? shownV(r.max) + u : "—"]]]);
  }
  if (!table.length) table.push([`<tr><td colspan="4" class="empty">${v.rows.length ? "No sensors in this group" : "Waiting for readings"}</td></tr>`, []]);
  putTable($("hw-rows"), table);
  const hasSensors = v.rows.some((r) => r.group === "Board" && !r.id.startsWith("Board/b."));
  put($("hw-note"), v.sensors.state === "none" ? v.sensors.detail
    : v.sensors.state !== "on" && !hasSensors
    ? `CPU temperatures, board, memory sticks and drive temperatures need Vantage's sensor reader (sensors: ${sensorWhy}).`
    : `${v.rows.length} sensors. A dash under Now means that sensor wasn't read this second; its min / max stay.${(v.sensors.notes || []).map((x) => ` ${x}`).join("")}`);

  // Each graphics card, where the card below doesn't already tell it all; why it slows down: only NVIDIA's driver tells
  const cards = v.cards || [], why = v.why && !(SYS.linux && !v.gpu_seconds);  // Linux: a card that sleeps says so in its own card
  $("hw-why").hidden = !why;
  $("hw-cards").hidden = !cards.length || (why && cards.length === 1);
  put($("hw-cards-head"), cards.length > 1 ? "Graphics cards" : "Graphics card");
  putHtml($("hw-cards-list"), cards.map((c) => `<div class="gpu"><div class="name">${esc(c.title)}</div>${c.text ? `<p class="why-text">${esc(c.text)}</p>` : ""}
    <div class="rows">${c.facts.map(([k, x]) => `<div class="row"><span class="k">${esc(k)}</span><span class="v">${esc(unitText(x))}</span></div>`).join("")}</div>
    ${c.notes.map((n) => `<p class="note">${esc(n)}</p>`).join("")}</div>`).join(""));
  const g = v.gpu;
  put($("hw-why-head"), `verdict ${g.level}`, "className");
  putHtml($("hw-why-head"), verdictHtml(g.level, g.headline));
  put($("hw-why-text"), unitText(g.text) + (g.active.length > 1 ? ` (Also on: ${g.active.slice(1).join(", ").toLowerCase()}.)` : ""));
  putHtml($("hw-why-facts"), g.facts.map(([k, x]) => `<div class="row"><span class="k">${esc(k)}</span><span class="v">${esc(unitText(x))}</span></div>`).join(""));
  put($("hw-why-since"), v.gpu_seconds ? `over ${ago(v.gpu_seconds)}` : "");
  putHtml($("hw-slowdown"), v.slowdown.length ? v.slowdown.map((x) => {
    const pct = x.share * 100;
    return `<div class="s ${pct < 0.5 ? "zero" : ""}"><span>${esc(x.name)}</span><div class="bar"><b class="${x.level === "info" ? "" : esc(x.level)}" style="width:${pct.toFixed(1)}%"></b></div><b>${pct < 0.5 && pct > 0 ? "<1" : pct.toFixed(0)} %</b></div>`;
  }).join("") : '<p class="note">No GPU readings yet.</p>');

  // Drive health
  putMoved($("hw-drives"), v.drives.length ? v.drives.map((d) => {
    const old = num(d.age) && d.age > 90 ? `<small>SMART read ${ago(d.age)} ago</small>` : "";
    const life = num(d.life) ? `<div class="life"><span>Life left</span><div class="bar"><b class="${d.life <= 10 ? "bad" : d.life <= 30 ? "warn" : "ok"}" style="width:${d.life}%"></b></div><span>${d.life.toFixed(0)} %</span></div>` : "";
    return `<div class="disk"${d.raw ? ` title="${esc(`Reported as: ${d.raw}`)}"` : ""}><div class="top"><b>${esc(d.head || d.letters.join(" ") || `Drive ${d.n}`)}${d.detail ? `<small>${esc(d.detail)}</small>` : ""}</b>${old}</div>
      <div class="verdict ${esc(d.level)}">${verdictHtml(d.level, d.headline)}</div><p class="why-text">${esc(unitText(d.text))}</p>${life}
      <div class="rows">${d.facts.map(([k, x]) => `<div class="row"><span class="k">${esc(k)}</span><span class="v">${esc(unitText(x))}</span></div>`).join("")}</div></div>`;
  }).join("") : '<div class="empty"><b>No drives found</b></div>');
}

/* ---------------- Settings: every change goes to the core, which checks it, saves it and uses it at once */
const SET = { view: null, saving: false, alerts: null };
const HK_STATE = { ok: ["ok", "Ready"], off: ["", "Off"], "in use": ["bad", "Used by another program: pick another"],
  "no tray": ["warn", "Needs the tray icon"], bad: ["bad", "Can't be used"] };

function useUnits(values) {
  const temp = values.temp_unit === "F" ? "F" : "C", net = values.net_unit === "MBps" ? "MBps" : "Mbps";
  const changed = temp !== UNITS.temp || net !== UNITS.net;
  UNITS.temp = temp; UNITS.net = net;
  if (changed) { renderOverview(); if (HW.view) renderHardware(); renderGamesTables(); renderSession(); renderHistory(); }
}

/* The theme (Settings): its variables come from themes.py with the settings and are set on the page; every rule and graph
   uses them, so nothing else changes. The graphs are drawn again, and once more when the theme's fonts are read. */
const THEME = { id: null };
function redraw() { const s = sections().find((x) => x.dataset.screen === current); if (s) drawGraphs(s); }
function useTheme(v) {
  const root = document.documentElement, id = v.values.theme;
  root.classList.toggle("flat", v.values.card_glow === "flat");  // Card glow, on top of the theme
  if (v.theme_vars && id !== THEME.id) {
    THEME.id = id;
    for (const [name, value] of Object.entries(v.theme_vars)) root.style.setProperty(name, value);
    Graph.restyle();
    redraw();
    document.fonts.load(`11px ${v.theme_vars["--font-plain"]}`, "0").then(() => { if (THEME.id === id) { Graph.restyle(); redraw(); } }, () => {});
  }
  root.classList.remove("wait");
}

async function loadSettings() {
  let v = null;
  try { v = await api.settings(); } catch (e) { /* closing */ }
  if (v) { SET.view = v; useTheme(v); useUnits(v.values); renderSettings(); }
}

const showLimit = (key, c) => {
  const input = document.querySelector(`input[data-key="${key}"]`);
  return input && input.dataset.temp && c ? Math.round(tconv(c)) : c;
};

function renderSettings() {
  const v = SET.view;
  if (!v) return;
  const vals = v.values;
  const pill = $("set-state");
  pill.className = v.selftest ? "pill" : "pill quiet";
  pill.innerHTML = v.selftest ? '<span class="dot warn"></span>Self-test: nothing is saved' : '<span class="dot ok"></span>Saved';
  document.querySelectorAll('section[data-screen="settings"] button.toggle[data-key]').forEach((b) => {
    b.classList.toggle("on", !!vals[b.dataset.key]);
    b.setAttribute("aria-checked", String(!!vals[b.dataset.key]));
  });
  document.querySelectorAll('section[data-screen="settings"] input[type=number][data-key]').forEach((i) => {
    if (document.activeElement !== i) { i.value = showLimit(i.dataset.key, vals[i.dataset.key]); i.classList.remove("bad"); }
    const lim = v.limits[i.dataset.key];
    if (lim) { i.min = 0; i.max = Math.round(i.dataset.temp ? tconv(lim[1]) : lim[1]); }
  });
  document.querySelectorAll('[data-unit="temp"]').forEach((el) => { el.textContent = tunit(); });
  document.querySelectorAll("#set-temp-unit button").forEach((b) => b.classList.toggle("on", b.dataset.v === vals.temp_unit));
  document.querySelectorAll("#set-net-unit button").forEach((b) => b.classList.toggle("on", b.dataset.v === vals.net_unit));
  const themes = $("set-theme");
  if (themes.options.length !== v.themes.length) themes.replaceChildren(...v.themes.map(([id, name]) => new Option(name, id)));
  themes.value = vals.theme;
  document.querySelectorAll("#set-glow button").forEach((b) => b.classList.toggle("on", b.dataset.v === vals.card_glow));
  const st = v.startup || {};
  $("set-startup").classList.toggle("on", !!st.on);
  $("set-startup").setAttribute("aria-checked", String(!!st.on));
  $("startup-note").textContent = st.error || "In the tray, no window. Adds a Vantage shortcut to your Startup folder.";
  $("startup-note").className = st.error ? "warn" : "";
  $("quit-note").textContent = vals.close_to_tray && (v.tray || !SYS.linux) ? "Closing the window only hides Vantage in the tray." : "Closing the window quits Vantage.";
  if (SYS.linux) {
    $("tray-why").textContent = v.tray || v.selftest ? "History and alerts go on. Off: closing the window quits Vantage"
      : "This desktop shows no tray icons now, so closing the window quits Vantage. On GNOME they need the AppIndicator extension.";
    $("tray-why").className = v.tray || v.selftest ? "" : "warn";
    put($("about-tray"), v.tray ? "In the top bar" : "Not available (closing the window quits)");
  }
  // hotkeys
  const rows = $("hk-rows");
  const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.hk : null;
  const sc = SYS.linux ? v.shortcut : null;  // Linux: the desktop has to offer the hotkeys, so each has a switch
  if (sc) {
    rows.innerHTML = Object.entries(v.hotkeys).map(([name, h]) => {
      const key = sc.keys[name], first = name === "window";
      const [cls, text] = !sc.available ? ["warn", first ? sc.why : ""] : key.on ? ["ok", first ? "Ready. It is a shortcut in GNOME's keyboard settings; switching it off takes it out." : "Ready"]
        : ["", first ? "Off. Switching it on adds a shortcut to GNOME's keyboard settings." : "Off"];
      return `<div class="field"><span class="k">${esc(h.label)}<small class="${cls}">${esc(text)}</small></span><span class="v hkline">`
        + (sc.available ? `<input class="hk" readonly data-hk="${esc(name)}" data-key="${esc(h.key)}" value="${esc(key.text)}" aria-label="${esc(h.label)} hotkey">` : "")
        + `<button class="toggle${key.on ? " on" : ""}" role="switch" data-shortcut="${esc(name)}" aria-checked="${key.on}" aria-label="${esc(h.label)} hotkey on"${sc.available ? "" : " disabled"}></button></span></div>`;
    }).join("");
    rows.querySelectorAll("[data-shortcut]").forEach((b) => b.addEventListener("click", async () => {
      let r = null;
      try { r = api && await api.set_shortcut(!sc.keys[b.dataset.shortcut].on, b.dataset.shortcut); } catch (e) { /* closing */ }
      if (!r) return;
      SET.view = r.settings;
      if (!r.ok) toast(r.error);
      renderSettings();
    }));
  } else rows.innerHTML = Object.entries(v.hotkeys).map(([name, h]) => {
    const [cls, text] = h.state === "later" ? ["", `Saved; works from step ${h.step}`]
      : h.state === "no tray" && v.selftest ? ["", "Not registered in the self-test"] : (HK_STATE[h.state] || ["", h.state]);
    return `<div class="field"><span class="k">${esc(h.label)}<small class="${cls}">${esc(text)}</small></span>`
      + `<input class="hk" readonly data-hk="${esc(name)}" data-key="${esc(h.key)}" value="${esc(h.text || "Off")}" aria-label="${esc(h.label)} hotkey"></div>`;
  }).join("");
  rows.querySelectorAll("input.hk").forEach((i) => {
    i.addEventListener("keydown", hotkeyKey);
    i.addEventListener("focus", () => { i.classList.add("recording"); i.value = "Press keys…"; });
    i.addEventListener("blur", () => { i.classList.remove("recording"); renderSettings(); });
    if (focused === i.dataset.hk) i.focus();
  });
}

async function saveSetting(key, value, input) {
  if (!api) return false;
  let r = null;
  try { r = await api.set_setting(key, value); } catch (e) { /* closing */ }
  if (!r) return false;
  if (r.settings) { SET.view = r.settings; useTheme(r.settings); useUnits(r.settings.values); }
  if (!r.ok) {
    let why = r.error || "Not saved";
    const lim = SET.view && SET.view.limits[key];
    if (lim && input && input.dataset.temp && UNITS.temp === "F" && /^between/.test(why)) {
      why = `between ${Math.round(tconv(lim[0]))} and ${Math.round(tconv(lim[1]))} °F (or 0 for off)`;
    }
    toast(why.charAt(0).toUpperCase() + why.slice(1));
  }
  renderSettings();
  if (!r.ok && input) input.classList.add("bad");
  return r.ok;
}

function hotkeyKey(e) {
  const el = e.target;
  e.preventDefault();
  e.stopPropagation();
  if (e.key === "Escape" || e.key === "Tab") { el.blur(); return; }
  if (e.key === "Backspace" || e.key === "Delete") { el.blur(); saveSetting(el.dataset.key, "", el); return; }
  const mods = [e.ctrlKey && "Ctrl", e.altKey && "Alt", e.shiftKey && "Shift"].filter(Boolean);
  if (["Control", "Alt", "Shift", "Meta", "AltGraph"].includes(e.key)) { el.value = mods.length ? `${mods.join("+")}+…` : "Press keys…"; return; }
  let key = null;
  if (/^Key[A-Z]$/.test(e.code)) key = e.code.slice(3);
  else if (/^Digit\d$/.test(e.code)) key = e.code.slice(5);
  else if (/^F([1-9]|1\d|2[0-4])$/.test(e.key)) key = e.key;
  if (!key) { toast("Pick a letter, a digit or F1-F24"); return; }
  if (!e.ctrlKey && !e.altKey) { toast("Add Ctrl or Alt, so it never takes a key a game uses"); return; }
  el.blur();
  saveSetting(el.dataset.key, [...mods, key].join("+"), el);
}

function setupSettings() {
  const sec = document.querySelector('section[data-screen="settings"]');
  sec.querySelectorAll("button.toggle[data-key]").forEach((b) => b.addEventListener("click", async () => {
    if (!SET.view || b.classList.contains("busy")) return;
    b.classList.add("busy");
    await saveSetting(b.dataset.key, !SET.view.values[b.dataset.key]);
    b.classList.remove("busy");
    if (b.dataset.key === "power_caps") await refreshPower();
  }));
  sec.querySelectorAll("input[type=number][data-key]").forEach((i) => {
    i.addEventListener("change", () => {
      let n = Number(i.value);
      if (i.value.trim() === "" || !isFinite(n)) { toast("Enter a number (0 turns it off)"); i.classList.add("bad"); return; }
      if (i.dataset.temp && UNITS.temp === "F" && n !== 0) n = (n - 32) * 5 / 9;
      saveSetting(i.dataset.key, Math.round(n), i);
    });
    i.addEventListener("keydown", (e) => { if (e.key === "Enter") i.blur(); });
  });
  document.querySelectorAll("#set-temp-unit button").forEach((b) => b.addEventListener("click", () => saveSetting("temp_unit", b.dataset.v)));
  document.querySelectorAll("#set-net-unit button").forEach((b) => b.addEventListener("click", () => saveSetting("net_unit", b.dataset.v)));
  document.querySelectorAll("#set-glow button").forEach((b) => b.addEventListener("click", () => saveSetting("card_glow", b.dataset.v)));
  $("set-theme").addEventListener("change", (e) => saveSetting("theme", e.target.value));
  $("set-startup").addEventListener("click", async () => {
    const b = $("set-startup");
    if (!api || !SET.view || b.classList.contains("busy")) return;
    b.classList.add("busy");
    let r = null;
    try { r = await api.set_startup(!(SET.view.startup && SET.view.startup.on)); } catch (e) { /* closing */ }
    b.classList.remove("busy");
    if (r) {
      SET.view.startup = r.startup;
      if (!r.ok) toast(r.error || "Not changed");
      else toast(r.startup.on ? "Vantage will start in the tray when you sign in" : "Vantage won't start with Windows");
    }
    renderSettings();
  });
  $("al-clear").addEventListener("click", async () => {
    const done = api && await api.alerts_clear();
    if (!done) toast("Nothing to clear (self-test)");
    await refreshAlerts();
  });
  $("al-test").addEventListener("click", async () => {
    const sent = api && await api.test_notification();
    toast(sent ? "Test notification sent" : SYS.linux ? "This desktop shows no notifications" : "No tray icon: notifications are not available");
  });
}

async function refreshAlerts() {
  let a = null;
  try { a = await api.alerts(); } catch (e) { /* closing */ }
  SET.alerts = a;
  renderAlerts();
}

function renderAlerts() {
  const a = SET.alerts;
  const list = $("al-list");
  if (!a) { putHtml(list, '<div class="empty"><b>Alerts are off</b>No readers in this window.</div>'); return; }
  put($("al-tag"), !a.on ? "watching is off" : a.active.length ? `${a.active.length} active now` : "since Vantage started");
  putHtml(list, a.log.length ? a.log.map((e) => {
    const when = clockTime(e.t) + (e.until ? ` – ${clockTime(e.until)}` : " · now");
    const told = e.notified ? "" : " (no notification)";
    return `<div class="al ${e.until ? "over" : ""}"><span class="dot ${e.until ? "off" : "bad"}"></span><b>${esc(unitText(e.title))}</b>`
      + `<time>${esc(when)}</time><p>${esc(unitText(e.text))}${esc(told)}</p></div>`;
  }).join("") : `<div class="empty"><b>No alerts</b>${a.on ? "Nothing has gone past its limit." : "Watching the readings is off."}</div>`);
}

async function showHistoryInfo() {
  const el = $("about-history");
  let i = null;
  try { i = await api.history_info(); } catch (e) { /* closing */ }
  if (!i) { put(el, "Not recording (self-test)"); return; }
  const size = i.bytes >= 1e6 ? `${(i.bytes / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(i.bytes / 1e3))} KB`;
  const span = !i.minutes ? "No minutes yet (the first is written at the end of a minute)"
    : i.minutes < 120 ? `${i.minutes} min` : i.minutes < 2880 ? `${(i.minutes / 60).toFixed(0)} h` : `${(i.minutes / 1440).toFixed(1)} days`;
  put(el, i.error ? `Error: ${i.error}` : `${span} · ${size} · kept ${i.days} days`);
}

function toast(text) {
  const t = document.getElementById("toast");
  t.textContent = text; t.classList.add("on");
  clearTimeout(t._timer); t._timer = setTimeout(() => t.classList.remove("on"), 2600);
}

/* ---------------- Python */
async function connect() {
  api = window.pywebview.api;
  const info = await api.info();
  if (!info.selftest) useSystem(info);  // the self-test looks at the whole page first, then does this
  document.getElementById("version").textContent = `${info.name || "Vantage"} ${info.version || ""}`;
  document.getElementById("about-version").textContent = info.version || "—";
  document.getElementById("about-tray").textContent = info.tray && info.linux ? "In the top bar" : info.tray ? "In the notification area" : "Not available (closing the window quits)";
  await loadSettings();  // units for every screen
  const first = info.screen || "overview";
  const loads = { settings: [refreshAlerts, refreshPower], mini: [refreshMini], overlay: [refreshOverlay], gaming: [refreshGames], history: [refreshHistory] };
  const load = async (screens) => { for (const id of screens) for (const ask of loads[id] || []) await ask(); };
  const others = Object.keys(loads).filter((id) => id !== first);
  await load(info.selftest ? Object.keys(loads) : [first]);  // what comes up first; the self-test looks at every screen at once
  SELF.info = info;
  if (info.selftest && info.linux) await refreshUsage("24h");
  if (info.selftest) { await refreshHistory("7d"); await refreshHistory("30d"); await refreshMemory(); await loadSession(3); }  // the self-test switches ranges synchronously
  show(first, false);
  await tick();
  await api.ready();
  if (!info.selftest) await load(others);  // so the other screens are filled before anyone gets there
  setInterval(async () => {
    if (document.hidden) return;
    await tick();
    if (current === "settings") { showHistoryInfo(); refreshAlerts(); if (!PW.waiting && Date.now() >= PW.due) refreshPower(); }
    if (current === "mini") refreshMini();
    if (current === "overlay") refreshOverlay();
    if (current === "history" && Date.now() >= HI.due) refreshHistory();
    if (LIVE.snap && LIVE.snap.sensors.state === "starting") setTimeout(tick, 300);  // the first temperatures as soon as they are there
  }, 1000);
}

/* The self-test's last part on Linux: what isn't there yet is off the page, and the rest is still whole. */
const SELF = { info: {} };
function checkLinux(check) {
  useSystem(SELF.info);
  renderSettings();
  const seen = (el) => el.getClientRects().length > 0;
  const names = Array.from(document.querySelectorAll(".nav button")).filter(seen).map((b) => b.dataset.screen);
  check(names.join(" ") === "overview gaming overlay hardware history mini settings", `linux: screens ${names.join(", ")}`);
  const left = [], blank = [];
  for (const id of names) {
    show(id, false);
    left.push(...Array.from(document.querySelectorAll("[data-needs]")).filter((el) => SYS.missing.has(el.dataset.needs) && seen(el)));
    blank.push(...Array.from(document.querySelectorAll(`section[data-screen="${id}"] canvas.graph`)).filter((c) => seen(c) && c.dataset.drawn !== "1"));
  }
  check(left.length === 0 && blank.length === 0, `linux: ${left.length} parts shown that aren't there yet, ${blank.length} graphs not drawn`);
  show("settings", false);
  const keys = Array.from(document.querySelectorAll("#hk-rows input.hk")).map((i) => i.value).join(" "), sw = document.querySelectorAll("#hk-rows [data-shortcut]");
  check(keys === "Ctrl+Alt+V Ctrl+Alt+O Ctrl+Alt+M" && sw.length === 3 && !document.querySelector("#hk-rows [data-shortcut].on") && seen($("al-list")), `linux: hotkeys "${keys}", ${sw.length} switches, all off`);
  show("gaming", false);
  renderHud();
  check(seen($("gm-hud")) && !$("gm-hud-on").classList.contains("on") && /loads into the game/.test($("gm-hud").textContent) && /anti-cheat/.test($("gm-hud").textContent)
    && seen($("gm-hud-cmd")) && $("gm-hud-cmd").value.includes("install mangohud") && !seen($("gm-hud-option")), `linux: FPS through MangoHud is off, says what it does and how to get it ("${$("gm-hud-cmd").value}")`);
  const hud = GM.view.mangohud;
  GM.view.mangohud = Object.assign({}, hud, { on: true, installed: true, problem: "" });
  renderHud();
  check(seen($("gm-hud-option")) && /play\.sh['"]? %command%$/.test($("gm-hud-option").value) && !seen($("gm-hud-cmd")), "linux: switched on, it gives the launch option");
  GM.view.mangohud = hud;
  renderHud();
  show("mini", false);
  renderMini();
  check(seen($("mini-preview")) && seen($("test-notify")) && !seen($("mini-tray")) && $("mini-note").textContent.startsWith("Always on top"), "linux: mini panel, without the tray temperatures");
  // two made-up graphics cards, one of them asleep: each has its card, and it says so
  const snap = LIVE.snap, hw = HW.view, one = { id: "a", latest: snap.gpu.latest, detail: snap.gpu.detail, error: null };
  const two = { id: "b", latest: null, detail: { name: "Second demo GPU" }, error: "Switched off to save power." };
  LIVE.snap = Object.assign({}, snap, { gpu: Object.assign({}, snap.gpu, { all: [one, two] }) });
  HW.view = Object.assign({}, hw, { cards: [{ group: "GPU", title: "Demo GPU", text: "", facts: [["Load", "34 %"]], notes: [] }, { group: "GPU 2", title: "Second demo GPU", text: two.error, facts: [], notes: [] }] });
  show("overview", false);
  const both = [$("gpu-load").textContent, (document.querySelector("#gpu-temp-2") || {}).textContent, $("ov-cards").className].join(" | ");
  show("hardware", false);
  const listed = Array.from(document.querySelectorAll("#hw-cards-list .name")).map((el) => el.textContent).join(" | ");
  LIVE.snap = Object.assign({}, snap, { gpu: { latest: null, detail: {}, error: "No graphics card found.", all: [] } });
  show("overview", false);
  const none = !seen($("gpu-card")) && !document.querySelector("#gpu-card-2") && $("ov-cards").className === "grid g3";
  LIVE.snap = Object.assign({}, snap, { gpu: Object.assign({}, snap.gpu, { all: [one] }) }); HW.view = hw;
  show("overview", false);
  check(both === "34 | Switched off to save power. | grid g5" && listed === "Demo GPU | Second demo GPU" && none && $("ov-cards").className === "grid g4", `linux: graphics cards: two "${both}", "${listed}"; none: ${none}`);
  LIVE.snap = snap;
  show("history", false);
  check(US.views["24h"] && /GB/.test($("us-ram").textContent) && $("us-note").textContent.startsWith("The lines"), `linux: history of CPU ${$("us-cpu").textContent}, memory ${$("us-ram").textContent}`);
}

/* Run by `vantage.py --selftest`: visit every screen, check it shows and its graphs drew. Synchronous. */
function vantageSelfTest() {
  const lines = [];
  let ok = true;
  const check = (pass, text) => { lines.push(`${pass ? "ok  " : "FAIL"} ${text}`); if (!pass) ok = false; };
  const navButtons = document.querySelectorAll(".nav button");
  check(navButtons.length === sections().length && navButtons.length === 7, `sidebar has ${navButtons.length} buttons for ${sections().length} screens`);
  for (const sec of sections()) {
    const id = sec.dataset.screen;
    show(id, false);
    const visible = sec.getClientRects().length > 0 && sec.offsetHeight > 100;
    const others = sections().filter((s) => s !== sec && s.getClientRects().length > 0).length;
    const active = document.querySelector(".nav button.active");
    const canvases = Array.from(sec.querySelectorAll("canvas.graph")).filter((c) => !c.closest("[hidden]"));  // the Session view has its own check
    const drawn = canvases.filter((c) => c.dataset.drawn === "1" && c.width > 0).length;
    check(visible && others === 0 && active && active.dataset.screen === id && drawn === canvases.length,
      `${id}: shown alone, nav active, ${drawn}/${canvases.length} graphs drawn`);
  }
  show("overview", false);
  const shown = (id) => $(id).textContent.trim();
  check(shown("ov-live").includes("Self-test numbers"), `overview live badge: "${shown("ov-live")}"`);
  check(shown("cpu-load") !== "—" && shown("gpu-load") !== "—" && shown("ram-used") !== "—",
    `overview tiles: CPU ${shown("cpu-load")} %, GPU ${shown("gpu-load")} %, RAM ${shown("ram-used")} GB`);
  check(/°C/.test(shown("cpu-temp")) && /°C/.test(shown("leg-gpu")), `overview temperatures: CPU ${shown("cpu-temp")}, GPU ${shown("leg-gpu")}`);
  const fanRows = document.querySelectorAll("#fans .row").length, driveRows = document.querySelectorAll("#drives .drive").length;
  check(fanRows === 4 && driveRows === 2, `overview: ${fanRows} fan rows (4 expected), ${driveRows} drives (2 expected)`);
  check(/Mb\/s/.test(shown("net-down")) && shown("net-down") !== "— Mb/s", `overview network: down ${shown("net-down")}`);
  check(LIVE.cols && LIVE.cols.t.length >= 590, `overview graphs got ${LIVE.cols ? LIVE.cols.t.length : 0} points`);
  check(shown("chip-sensors") === "Sensors: on", `sidebar chip: "${shown("chip-sensors")}"`);
  check(shown("chip-fps") === "FPS: on" && shown("fps-now") === "144" && shown("fps-low") === "1% low 98"
    && shown("fps-game").startsWith("Demo Game · 12 min"), `overview FPS: ${shown("fps-now")} fps, "${shown("fps-low")}", "${shown("fps-game")}", chip "${shown("chip-fps")}"`);
  show("gaming", false);
  renderGaming();
  check(shown("gm-fps") === "139" && shown("gm-low") === "98" && shown("gm-ms") === "7.2" && shown("gm-game") === "Demo Game"
    && shown("gm-fps-now") === "now 144" && shown("gm-live").includes("Self-test numbers"),
    `gaming cards: ${shown("gm-fps")} fps, low ${shown("gm-low")}, ${shown("gm-ms")} ms, "${shown("gm-game")}", "${shown("gm-live")}"`);
  check(/ms$/.test(shown("gm-leg-avg")) && /ms$/.test(shown("gm-leg-p99")), `gaming frame times: average ${shown("gm-leg-avg")}, slowest 1% ${shown("gm-leg-p99")}`);
  const libRows = document.querySelectorAll("#gm-lib tr").length, sesRows = document.querySelectorAll("#gm-sessions tr").length;
  check(libRows === 2 && sesRows === 3 && $("gm-lib-empty").hidden && $("gm-ses-empty").hidden
    && shown("gm-lib").startsWith("Sample Racer"), `gaming: ${libRows} library rows (2 expected), ${sesRows} sessions (3 expected)`);
  check(document.querySelectorAll("#gm-lib button[data-kind]").length === 2 && $("gm-always").children.length >= 1 && $("gm-never").children.length >= 1,
    "gaming: Not a game buttons and both lists shown");
  show("history", false);
  const hv = HI.views["24h"];
  check(!!hv && hv.selftest && hv.bars.length === 12 && hv.temps.t.length >= 48 && /°/.test(shown("hist-cpu")) && /°/.test(shown("hist-gpu"))
    && shown("hist-tag") === "24 hours · highest · self-test", `history 24 h: CPU max ${shown("hist-cpu")}, GPU max ${shown("hist-gpu")}, "${shown("hist-tag")}"`);
  check(hv && hv.temps.cpu.includes(null) && hv.temps.cpu.some(num), "history: the temperature line has a gap where nothing was recorded");
  check(shown("hist-games").startsWith("Demo Game") && /played$/.test(shown("hist-play-tag")), `history 24 h games: "${shown("hist-games")}", "${shown("hist-play-tag")}"`);
  document.querySelector('#hist-range button[data-v="7d"]').click();
  const week = { tag: shown("hist-play-tag"), rows: Array.from(document.querySelectorAll("#hist-games .row")).map((r) => r.textContent), bars: HI.views["7d"] && HI.views["7d"].bars.length };
  document.querySelector('#hist-range button[data-v="30d"]').click();
  const month = { bars: HI.views["30d"] && HI.views["30d"].bars.length, drawn: $("graph-playtime").dataset.drawn };
  document.querySelector('#hist-range button[data-v="24h"]').click();
  check(week.bars === 7 && week.rows.length === 2 && week.rows[0] === "Sample Racer1 h 30 min" && week.rows[1].startsWith("Demo Game1 h 2")
    && week.tag === "7 days · 2 h 53 min played" && month.bars === 15 && month.drawn === "1" && HI.range === "24h",
    `history ranges: 7 days ${week.bars} bars, "${week.tag}", ${week.rows.join(" | ")}; 30 days ${month.bars} bars`);
  show("hardware", false);
  const hwRows = document.querySelectorAll("#hw-rows tr:not(.group):not(.sub)").length, hwGroups = document.querySelectorAll("#hw-rows tr.group").length;
  const withMinMax = Array.from(document.querySelectorAll("#hw-rows tr:not(.group):not(.sub)")).filter((tr) => tr.cells[2].textContent !== "—" && tr.cells[3].textContent !== "—").length;
  check(hwRows >= 30 && hwGroups === 5 && withMinMax === hwRows, `hardware: ${hwRows} sensor rows in ${hwGroups} groups (5 expected), ${withMinMax} with min / max`);
  check(HW.view && HW.view.rows.some((r) => num(r.min) && num(r.max) && r.max > r.min), "hardware: min and max differ where the reading moved");
  check(shown("hw-why-head").includes("power limit") && document.querySelectorAll("#hw-why-facts .row").length >= 4,
    `hardware GPU: "${shown("hw-why-head")}", ${document.querySelectorAll("#hw-why-facts .row").length} facts`);
  check(document.querySelectorAll("#hw-slowdown .s").length === 9, `hardware slowdown shares: ${document.querySelectorAll("#hw-slowdown .s").length} reasons (9 expected)`);
  const disks = Array.from(document.querySelectorAll("#hw-drives .disk .verdict")).map((x) => x.textContent.trim());
  const heads = (sel) => Array.from(document.querySelectorAll(sel)).map((x) => x.firstChild.textContent).join(" | "), wanted = "Main drive (C:) · SSD | Second drive (D:) · Hard drive";
  check(heads("#drives .top b") === wanted && heads("#hw-drives .top b") === wanted && heads("#hw-rows tr.sub td") === wanted, `drives in order: ${heads("#drives .top b")}`);
  const spaces = Array.from(document.querySelectorAll("#drives .drive .top > span")).map((x) => x.textContent).join(" | "), bars = document.querySelectorAll("#drives .drive .bar").length;
  check(spaces === "1,100 of 2,000 GB | 1,500 of 4,000 GB" && bars === 2, `drives' space: ${spaces}, ${bars} bars`);
  check(disks.length === 2 && disks[0] === "Healthy" && disks[1] === "Keep an eye on it", `hardware drives: ${disks.join(" / ")}`);
  check(shown("hw-live").includes("Self-test numbers"), `hardware live badge: "${shown("hw-live")}"`);
  document.querySelector('#hw-filter button[data-v="GPU"]').click();
  const gpuOnly = document.querySelectorAll("#hw-rows tr.group").length === 1 && shown("hw-rows").startsWith("GPU");
  document.querySelector('#hw-filter button[data-v="all"]').click();
  check(gpuOnly, "hardware filter shows one group");
  // cards that open something, and the way back
  const inView = (el) => { const r = el.getBoundingClientRect(), m = $("main").getBoundingClientRect(); return r.height > 0 && r.top >= m.top && r.top < m.bottom; };
  const trips = [["overview", "cpu", "hardware", '#hw-rows tr.mark[data-head="CPU"]'], ["overview", "gpu", "hardware", '#hw-rows tr.mark[data-head="GPU"]'],
    ["overview", "memory", "hardware", "#hw-memory"], ["overview", "frames", "gaming", "#gm-frames"], ["gaming", "frames", "gaming", "#gm-frames"], ["gaming", "game", "gaming", "#gm-lib tr.mark"]];
  const badTrips = trips.filter(([from, what, to, target]) => {
    show(from, false);
    document.querySelector(`section[data-screen="${from}"] [data-go="${what}"]`).click();
    const el = document.querySelector(target), there = current === to && !!el && inView(el) && !$("backbar").hidden;
    $("back").click();
    return !(there && current === from && $("backbar").hidden && $("main").scrollTop === 0);
  }).map((t) => `${t[0]} ${t[1]}`);
  const goCards = document.querySelectorAll("[data-go]").length;
  check(badTrips.length === 0 && goCards === 8, `cards: ${goCards} open something (8 expected), ${trips.length} trips there and back${badTrips.length ? `, wrong: ${badTrips.join(", ")}` : ""}`);
  show("hardware", false);
  check(shown("hm-ram") === "14.0 of 64.0 GB" && shown("hm-vram") === "2.4 of 12.0 GB" && shown("hm-programs").startsWith("demogame5.2 GB") && $("hm-programs").children.length === 3,
    `hardware memory: RAM ${shown("hm-ram")}, VRAM ${shown("hm-vram")}, ${$("hm-programs").children.length} programs (3 expected)`);
  show("gaming", false);
  document.querySelector('#gm-sessions tr[data-id="3"]').click();
  const gs = { title: shown("gs-title"), fps: shown("gs-fps"), ms: shown("gs-ms"), power: shown("gs-power"), time: shown("gs-time"), back: shown("back"), alone: $("gm-main").getClientRects().length === 0,
    drawn: Array.from(document.querySelectorAll("#gm-session canvas")).filter((c) => c.dataset.drawn === "1" && c.getClientRects().length).length };
  $("back").click();
  check(gs.title === "Demo Game" && gs.fps === "131" && gs.ms === "7.6" && Math.abs(Number(gs.power) - 150) <= 3 && gs.time === "40 min" && gs.alone && gs.drawn === 4
    && gs.back === "← Back to Gaming" && $("gm-session").hidden && !$("gm-main").hidden, `session detail: ${gs.title}, ${gs.fps} fps, ${gs.ms} ms, ${gs.power} W, ${gs.time}, ${gs.drawn}/4 graphs, "${gs.back}"`);
  // card glow: the same on every card of every screen, or every card flat
  const root = document.documentElement, wasFlat = root.classList.contains("flat");
  const looks = (selector) => Array.from(new Set(Array.from(document.querySelectorAll(selector)).map((c) => getComputedStyle(c).boxShadow)));
  root.classList.remove("flat");
  const glowing = looks(".card");
  root.classList.add("flat");
  const flat = looks(".card");
  root.classList.toggle("flat", wasFlat);
  check(glowing.length === 1 && glowing[0] !== "none" && flat.length === 1 && flat[0] === "none" && shown("set-glow") === "GlowNo glow" && document.querySelectorAll("#set-glow button.on").length === 1,
    `card glow: ${document.querySelectorAll(".card").length} cards share ${glowing.length} look; No glow: all ${flat[0] === "none" ? "flat" : "not flat"}`);
  const themed = SET.view && SET.view.theme_vars;
  const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const off = themed ? Object.keys(themed).filter((k) => token(k) !== themed[k].trim()) : ["no theme"];
  check(off.length === 0 && Object.keys(themed).length > 50 && !document.documentElement.classList.contains("wait"),
    `theme ${THEME.id}: ${themed ? Object.keys(themed).length : 0} variables on the page, accent ${token("--accent")}${off.length ? `, wrong: ${off.join(" ")}` : ""}`);
  const broken = Array.from(document.fonts).filter((f) => f.status === "error").map((f) => f.family);
  check(document.fonts.size > 20 && broken.length === 0, `theme fonts: ${document.fonts.size} bundled files known${broken.length ? `, can't read ${broken.join(", ")}` : ""}`);
  const list = $("set-theme");
  check(list.options.length === SET.view.themes.length && list.value === SET.view.values.theme, `theme list: ${list.options.length} themes, ${list.value} chosen`);
  show("overlay", false);
  const ov = document.getElementById("ov-preview");
  const ovRows = () => Array.from(ov.children).map((d) => d.textContent);
  const ovv = OV.view;
  check(!!ovv && ovv.selftest && ovv.rows.length === 7 && shown("ov-state").includes("nothing is saved"), `overlay loaded: "${shown("ov-state")}"`);
  const ovSaved = { corner: OV.corner, size: OV.size, bg: OV.bg, items: new Set(OV.items) };
  Object.assign(OV, { corner: "top-right", size: "m", bg: "see", items: new Set(["fps", "low", "cpu", "gpu"]) });  // the defaults, only on this page
  drawOverlay();
  check(ovRows().join(" | ") === (UNITS.temp === "F" ? "FPS144 | 1% LOW98 | CPU117° | GPU126°" : "FPS144 | 1% LOW98 | CPU47° | GPU52°"),
    `overlay preview rows: ${ovRows().join(" | ")}`);
  document.querySelector('#ov-contents button[data-item="clock"]').click();
  document.querySelector('#ov-contents button[data-item="vram"]').click();
  const withMore = ovRows();
  document.querySelector('#ov-contents button[data-item="clock"]').click();
  document.querySelector('#ov-contents button[data-item="vram"]').click();
  check(withMore.length === 6 && withMore[4] === "VRAM2.4 GB" && /^\d\d:\d\d$/.test(withMore[5]) && ovRows().length === 4,
    `overlay contents: VRAM and Clock added and taken off (${withMore.slice(4).join(" | ")})`);
  document.querySelector('#ov-corner button[data-corner="bottom-left"]').click();
  document.querySelector('#ov-size button[data-v="l"]').click();
  const placed = ov.classList.contains("bl") && ov.classList.contains("sz-l") && getComputedStyle(ov).fontSize === "16px";
  document.querySelector('#ov-corner button[data-corner="top-right"]').click();
  document.querySelector('#ov-size button[data-v="m"]').click();
  check(placed && ov.classList.contains("tr"), "overlay corner and size change the preview");
  document.querySelector('#ov-bg button[data-v="bare"]').click();
  const bg = getComputedStyle(ov).backgroundColor, shadow = getComputedStyle(ov).textShadow;
  check(ov.classList.contains("bare") && (bg === "rgba(0, 0, 0, 0)" || bg === "transparent") && shadow !== "none",
    `overlay "Numbers only" has no background and outlined text (${bg})`);
  document.querySelector('#ov-bg button[data-v="see"]').click();
  Object.assign(OV, ovSaved);
  drawOverlay();
  check(!!ovv && $("ov-show").getAttribute("aria-checked") === "false" && $("ov-auto").getAttribute("aria-checked") === String(ovv.auto)
    && shown("ov-hk") === (ovv.hotkey || "Off"), `overlay switches: show ${$("ov-show").getAttribute("aria-checked")}, auto ${$("ov-auto").getAttribute("aria-checked")}, hotkey ${shown("ov-hk")}`);
  show("settings", false);
  const sv = SET.view;
  check(!!sv && sv.selftest === true && shown("set-state").includes("nothing is saved"), `settings loaded: "${shown("set-state")}"`);
  if (sv) {
    const toggles = Array.from(document.querySelectorAll('section[data-screen="settings"] button.toggle[data-key]'));
    const agree = toggles.filter((b) => b.classList.contains("on") === !!sv.values[b.dataset.key]).length;
    check(toggles.length === 8 && agree === 8, `settings: ${agree}/${toggles.length} switches match the saved values (8 expected)`);
    const inputs = Array.from(document.querySelectorAll('section[data-screen="settings"] input[type=number][data-key]'));
    const same = inputs.filter((i) => Number(i.value) === Math.round(i.dataset.temp ? tconv(sv.values[i.dataset.key]) : sv.values[i.dataset.key])).length;
    check(inputs.length === 5 && same === 5, `settings: ${same}/${inputs.length} limits shown (5 expected)`);
    const hk = document.querySelectorAll("#hk-rows input.hk").length;
    check(hk === 3, `settings: ${hk} hotkey boxes (3 expected)`);
    check(typeof sv.startup.on === "boolean", `settings: Start with Windows is ${sv.startup.on ? "on" : "off"}`);
  }
  const pv = PW.view;
  if (pv) { PW.view = Object.assign({}, pv, { enabled: true }); PW.gpu = null; PW.cpu = null; renderPower(); }
  const pwShown = { badge: getComputedStyle($("pw-capped")).display !== "none", body: getComputedStyle($("pw-body")).display !== "none", min: $("pw-gpu").min, max: $("pw-gpu").max, w: shown("pw-gpu-v"),
    presets: Array.from(document.querySelectorAll("#pw-gpu-presets button")).map((b) => b.textContent), cpu: document.querySelectorAll("#pw-cpu button").length,
    cpuOn: shown("pw-cpu").includes("100 %"), apply: !$("pw-gpu-apply").disabled && !$("pw-cpu-apply").disabled, note: shown("pw-gpu-note") };
  if (pv) { PW.view = Object.assign({}, pv, { capped: false }); renderPower(); }
  const badgeHides = getComputedStyle($("pw-capped")).display === "none";
  PW.view = pv; PW.gpu = null; PW.cpu = null; renderPower();
  check(!!pv && pv.selftest && pwShown.badge && badgeHides && pwShown.body && pwShown.min === "100" && pwShown.max === "250" && pwShown.w === "160 W"
    && pwShown.presets.join("|") === "160 W|200 W|250 W (default)" && pwShown.cpu === 4 && pwShown.cpuOn && pwShown.apply && pwShown.note.includes("default 250 W")
    && $("pw-body").hidden === !pv.enabled, `power caps card: Capped ${pwShown.badge}, ${pwShown.w} in ${pwShown.min}-${pwShown.max} W, presets ${pwShown.presets.join(" / ")}, ${pwShown.cpu} CPU choices`);
  show("mini", false);
  const mv = MINI.view;
  const miniRows = Array.from(document.querySelectorAll("#mini-preview .r")).map((r) => r.textContent);
  check(!!mv && mv.selftest && miniRows.length === 5 && /^CPU\d+ °[CF] · \d+%$/.test(miniRows[0]) && /^RAM[\d.]+ \/ \d+ GB$/.test(miniRows[2]),
    `mini panel rows: ${miniRows.join(" | ")}`);
  check(miniRows[4] === "FPS144 · low 98", `mini panel FPS row: ${miniRows[4]}`);
  const trayWant = UNITS.temp === "F" ? ["117", "126"] : ["47", "52"];
  check(shown("tray-cpu") === trayWant[0] && shown("tray-gpu") === trayWant[1] && $("mini-show").getAttribute("aria-checked") !== null,
    `mini panel tray icons: CPU ${shown("tray-cpu")}, GPU ${shown("tray-gpu")}`);
  const alertRows = document.querySelectorAll("#al-list .al").length, activeRows = document.querySelectorAll("#al-list .al:not(.over)").length;
  check(alertRows === 2 && activeRows === 1, `alerts list: ${alertRows} alerts, ${activeRows} active (2 and 1 expected)`);
  const saved = { temp_unit: UNITS.temp, net_unit: UNITS.net };
  useUnits({ temp_unit: "F", net_unit: "MBps" });
  show("overview", false);
  const fOk = /°F/.test(shown("cpu-temp")) && /MB\/s/.test(shown("net-down"));
  show("hardware", false);
  const fHw = /°F/.test(shown("hw-rows")) && !/°C/.test(shown("hw-rows")) && !/°C/.test(shown("hw-why-facts"));
  const fGm = shown("gm-sessions").includes("160°");  // 71 °C in °F
  const fHi = /°F/.test(shown("hist-cpu")) && !/°C/.test(shown("hist-cpu"));
  useUnits(saved);
  check(fOk && fHw && fGm && fHi && /°/.test(shown("cpu-temp")), `units: °F and MB/s shown on Overview and Hardware, then back (${shown("cpu-temp")})`);
  check(api !== null, "page reached Python");
  if (SELF.info.linux) checkLinux(check);
  check(errors.length === 0, `${errors.length} page errors`);
  show("overview", false);
  return { ok, lines, errors };
}
window.vantageSelfTest = vantageSelfTest;

/* ---------------- start */
buildNav();
setupOverlay();
setupMini();
segment("hist-range", (v) => {
  HI.range = v;
  renderHistory();
  if (api) refreshHistory();
});
document.getElementById("test-notify").addEventListener("click", async () => {
  const sent = api && await api.test_notification();
  toast(sent ? "Test notification sent" : "No tray icon: notifications are not available");
});
setupSettings();
setupPower();
setupGaming();
setupCards();
segment("hw-filter", (v) => { HW.filter = v; renderHardware(); });
document.getElementById("hw-reset").addEventListener("click", async () => {
  const done = api && await api.hardware_reset();
  toast(done ? "Min / max start again from now" : "Nothing to reset (self-test)");
  await refreshHardware();
});
document.getElementById("quit").addEventListener("click", () => api && api.quit_app());
setTimeout(() => document.documentElement.classList.remove("wait"), 1500);  // no Python (opened in a browser), or very slow: the fallback look
show(location.hash.slice(1) || "overview", false);  // index.html#gaming opens Gaming (for screenshots)
if (window.pywebview && window.pywebview.api && window.pywebview.api.info) connect();
else window.addEventListener("pywebviewready", connect, { once: true });
