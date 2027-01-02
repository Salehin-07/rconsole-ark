// The experimental Alpine desktop: on/off controls plus a noVNC viewer that follows the window size.
import RFB from "./vendor/novnc/core/rfb.js";

const $ = (id) => document.getElementById(id);
const screenEl = $("screen"), vmSel = $("vm"), power = $("power"), typing = $("typing");
// The server picks the desktop from this when you don't: a small touch screen is a phone.
const device = matchMedia("(pointer: coarse)").matches && Math.min(screen.width, screen.height) < 600 ? "phone" : "pc";
document.cookie = `rc_screen=${device}; path=/; max-age=31536000; SameSite=Lax`;
let choice = null;
const label = (m) => (m === "phone" ? "Phone" : "PC");
let rfb = null, info = null, timer = null, installing = false, retryAt = 0;

const say = (text, tone = "") => {
  $("state").textContent = text;
  $("status").dataset.tone = tone;
};
const help = (text) => { $("help").textContent = text; };

async function api(body) {
  const res = await fetch(body ? "/api/gui" : "/api/gui?vm=" + encodeURIComponent(vmSel.value), body ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : undefined);
  if (res.status === 401) location.href = "/login";
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

function disconnect() {
  const old = rfb;
  rfb = null;
  if (old) old.disconnect();
  screenEl.replaceChildren();
  document.querySelector(".live").hidden = true;
  bar(true);
}

// The toolbar can be tucked away so the desktop gets the whole screen.
function bar(shown) {
  $("bar").hidden = !shown;
  $("show").hidden = shown;
}

function connect() {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const conn = new RFB(screenEl, `${scheme}://${location.host}/ws/gui?vm=${encodeURIComponent(vmSel.value)}`);
  rfb = conn;
  conn.resizeSession = true;      // the desktop takes the size of this window (phone, tablet, PC)
  conn.scaleViewport = true;
  conn.qualityLevel = device === "phone" ? 4 : 6;
  conn.compressionLevel = 1;      // less server time per frame: quicker response
  conn.showDotCursor = device === "phone";
  conn.focusOnClick = device !== "phone";   // a tap must not close the on-screen keyboard
  conn.addEventListener("connect", () => {
    say("connected", "ok");
    document.querySelector(".live").hidden = false;
  });
  conn.addEventListener("disconnect", () => {
    if (rfb !== conn) return;
    disconnect();
    retryAt = Date.now() + 3000;
  });
  conn.addEventListener("clipboard", (e) => { $("cliptext").value = e.detail.text; });
}

function render() {
  const { vms, enabled, vm, running, ready, modes = [], mode } = info;
  choice = choice || (modes.includes(device) || !modes.length ? device : modes[0]);
  const installed = modes.includes(running ? mode : choice);
  for (const button of document.querySelectorAll("[data-mode]")) {
    button.setAttribute("aria-pressed", String(button.dataset.mode === choice));
    button.disabled = running || installing;
  }
  $("swap").hidden = !running || modes.length < 2;
  $("swap").lastElementChild.textContent = label(mode === "phone" ? "pc" : "phone");
  if (vmSel.options.length !== vms.length) {
    vmSel.replaceChildren(...vms.map((v) => new Option(v, v)));
    if (vm) vmSel.value = vm;
  }
  vmSel.hidden = vms.length < 2;
  power.disabled = !enabled || !vm || installing;
  power.textContent = !installed ? `Install ${label(choice)} desktop` : running ? "Starting…" : "Turn on";
  if (running) power.disabled = true;
  $("off").hidden = !running;
  if (!enabled) { say("disabled"); help("The desktop is switched off on this server (RCONSOLE_GUI)."); }
  else if (!vm) { say("no Alpine VM"); help("Install one from the console: vm install alpine"); }
  else if (installing) { say("installing…", "busy"); }
  else if (!installed) { say("not installed"); help(choice === "phone"
    ? "A very light, thumb-friendly desktop: one app on screen, a big menu and bar. Installs once."
    : "Windows, panel, app search, files, editor and terminal. Installs once and takes a few minutes."); }
  else if (!running) { say("off"); help("The desktop is off and uses no memory or CPU. Turn it on when you need it."); }
  else if (!ready) { say("starting…", "busy"); help("Starting the desktop…"); }
  if (!running && rfb) disconnect();
  if (running && ready && !rfb && Date.now() >= retryAt) connect();
}

async function refresh() {
  clearTimeout(timer);
  try { info = await api(); render(); }
  catch (e) { say("error"); help(e.message); }
  const wait = info && info.running && !info.ready ? 1000 : 5000;
  if (!document.hidden) timer = setTimeout(refresh, wait);
}

async function install() {
  installing = true;
  render();
  const { job } = await api({ action: "install", vm: vmSel.value, mode: choice });
  const log = $("log");
  log.hidden = false;
  log.textContent = "";
  for (let off = 0, alive = true; alive;) {
    const part = await (await fetch(`/api/jobtail?job=${job}&off=${off}`)).json();
    if (part.error) break;
    log.textContent = (log.textContent + part.text).slice(-6000);
    log.scrollTop = log.scrollHeight;
    ({ off, alive } = part);
    if (alive) await new Promise((r) => setTimeout(r, 1500));
  }
}

power.addEventListener("click", async () => {
  power.disabled = true;
  try {
    if (!info.modes.includes(choice)) await install();
    else await api({ action: "on", vm: vmSel.value, mode: choice });
  } catch (e) { alert(e.message); }
  installing = false;
  refresh();
});
$("off").addEventListener("click", async () => {
  if ($("off").dataset.sure !== "yes") {             // a second tap confirms: open programs will close
    $("off").dataset.sure = "yes";
    $("off").lastElementChild.textContent = "Tap again";
    setTimeout(() => { $("off").dataset.sure = ""; $("off").lastElementChild.textContent = "Turn off"; }, 3000);
    return;
  }
  $("off").dataset.sure = "";
  $("off").lastElementChild.textContent = "Turn off";
  disconnect();
  try { await api({ action: "off", vm: vmSel.value }); } catch (e) { alert(e.message); }
  refresh();
});
for (const button of document.querySelectorAll("[data-mode]")) {
  button.addEventListener("click", () => { choice = button.dataset.mode; render(); });
}
$("swap").addEventListener("click", async () => {
  choice = info.mode === "phone" ? "pc" : "phone";
  disconnect();
  try { await api({ action: "on", vm: vmSel.value, mode: choice }); } catch (e) { alert(e.message); }
  refresh();
});
$("hide").addEventListener("click", () => bar(false));
$("show").addEventListener("click", () => bar(true));
vmSel.addEventListener("change", () => { disconnect(); $("log").hidden = true; refresh(); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });

// ---- phone helpers: on-screen keyboard, sticky modifiers, clipboard, fullscreen
const held = new Set();
function tap(keysym) {
  if (!rfb) return;
  rfb.sendKey(keysym, null);
  for (const button of held) {
    rfb.sendKey(Number(button.dataset.mod), null, false);
    button.setAttribute("aria-pressed", "false");
  }
  held.clear();
}
for (const button of document.querySelectorAll("[data-key]")) button.addEventListener("click", () => tap(Number(button.dataset.key)));
for (const button of document.querySelectorAll("[data-mod]")) {
  button.addEventListener("click", () => {
    if (!rfb) return;
    const down = !held.has(button);
    held[down ? "add" : "delete"](button);
    button.setAttribute("aria-pressed", String(down));
    rfb.sendKey(Number(button.dataset.mod), null, down);
  });
}

// Phone keyboards report text, not keys: keep one filler character so Backspace is noticed too.
const reset = () => { typing.value = "_"; typing.setSelectionRange(1, 1); };
$("kbd").addEventListener("click", () => { reset(); typing.focus(); });
typing.addEventListener("input", (e) => {
  if (e.isComposing) return;
  const text = typing.value;
  if (!text.length) tap(0xff08);
  else {
    for (const ch of text.slice(1)) {
      const code = ch.codePointAt(0);
      tap(ch === "\n" ? 0xff0d : code < 256 ? code : 0x01000000 + code);
    }
  }
  reset();
});
typing.addEventListener("compositionend", () => typing.dispatchEvent(new Event("input")));

$("clipbtn").addEventListener("click", () => { $("clip").hidden = !$("clip").hidden; });
$("clipsend").addEventListener("click", () => {
  if (rfb) rfb.clipboardPasteFrom($("cliptext").value);
  $("clip").hidden = true;
});
$("full").hidden = !document.documentElement.requestFullscreen;
$("full").addEventListener("click", () => {
  if (document.fullscreenElement) document.exitFullscreen();
  else document.documentElement.requestFullscreen();
});

const wanted = new URLSearchParams(location.search).get("vm");
if (wanted) vmSel.append(new Option(wanted, wanted, true, true));
refresh();
