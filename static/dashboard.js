"use strict";
// Dashboard (admins see everything, normal users only their own things): plain DOM, no libraries. All text is inserted with textContent (never as markup),
// so usernames, commands and log output can never inject markup.
(() => {
  const ME = window.RCONSOLE_USER;
  const ADMIN = !!window.RCONSOLE_ADMIN;
  // [id, label, icon, shown in the phone's bottom bar, short label for it]
  const ADMIN_TABS = [["overview", "Overview", "grid", 1, "Overview"], ["systems", "Systems", "server", 1, "Systems"],
                ["repo", "Storage", "cloud", 1, "Storage"], ["settings", "Settings", "sliders", 1, "Settings"],
                ["agent", "AI agent", "spark", 0], ["mcp", "MCP", "lock", 0],
                ["processes", "Processes", "list", 0], ["users", "Users", "users", 0], ["apps", "Apps", "arrows", 0],
                ["cluster", "Cluster", "cloud", 0],
                ["activity", "Activity", "pulse", 0], ["health", "Health", "heart", 0], ["account", "Account", "lock", 0]];
  // A normal user's dashboard: only their own account, services, apps, systems and processes.
  const USER_TABS = [["overview", "Overview", "grid", 1, "Overview"], ["services", "Services", "refresh", 1, "Services"],
                     ["apps", "Apps", "arrows", 1, "Apps"], ["systems", "Systems", "server", 1, "Systems"],
                     ["processes", "Processes", "list", 0], ["account", "Account", "lock", 0]];
  // The menu is read in groups: what runs here, where data lives, AI, then administration.
  const GROUPS = ADMIN ? [["", ["overview"]], ["Workloads", ["systems", "processes", "apps", "cluster"]], ["Data", ["repo"]],
      ["AI", ["agent", "mcp"]], ["Manage", ["users", "activity", "health", "settings", "account"]]]
    : [["", ["overview"]], ["Workloads", ["services", "apps", "systems", "processes"]], ["Manage", ["account"]]];
  const RAW = ADMIN ? ADMIN_TABS : USER_TABS;
  const TABS = GROUPS.flatMap(([, ids]) => ids.map((id) => RAW.find((t) => t[0] === id)));
  const groupOf = (id) => { const g = GROUPS.find(([label, ids]) => label && ids[0] === id); return g ? g[0] : null; };
  let metric = "cpu";
  const cacheV = {};
  const main = document.getElementById("dmain");
  const tabsEl = document.getElementById("dtabs");
  const liveEl = document.getElementById("dh-live");
  let tab = "overview", minutes = 15, timer = null, busy = false, paused = false;

  // ---------------------------------------------------------------- helpers
  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === false || v == null) continue;
      if (k === "class") el.className = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else if (v === true) el.setAttribute(k, "");
      else el.setAttribute(k, v);
    }
    for (const kid of kids.flat()) {
      if (kid == null || kid === false) continue;
      el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }
  // The DOM's own append()/replaceChildren() print null as the word "null": drop empty entries first.
  const present = (...nodes) => nodes.flat().filter((n) => n != null && n !== false);
  const NA = "n/a";
  const bytes = (n) => {
    if (n == null) return NA;
    const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0;
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return (i ? n.toFixed(n < 10 ? 1 : 0) : n) + " " + u[i];
  };
  const pct = (n) => (n == null ? NA : n.toFixed(n < 10 ? 1 : 0) + "%");
  const dur = (s) => {
    s = Math.max(0, Math.round(s || 0));
    const d = Math.floor(s / 86400), hh = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
    return d ? `${d}d ${hh}h` : hh ? `${hh}h ${m}m` : m ? `${m}m ${s % 60}s` : `${s}s`;
  };
  const ago = (t) => (t ? dur(Date.now() / 1000 - t) + " ago" : "never");
  const clock = (t) => new Date(t * 1000).toLocaleString();
  const level = (p) => (p >= 90 ? "bad" : p >= 70 ? "warn" : "");

  // ---------------------------------------------------------------- icons, toast, dialogs
  const ICONS = {
    check: ["M5 13l4 4L19 7"], x: ["M6 6l12 12M18 6L6 18"], info: ["M12 16v-4M12 8h.01", "M22 12a10 10 0 11-20 0 10 10 0 0120 0z"],
    alert: ["M12 9v4M12 17h.01", "M10.3 3.9L1.8 18a2 2 0 001.7 3h17a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z"],
    cloud: ["M18 10a6 6 0 00-11.5-1.5A4.5 4.5 0 007 18h11a4 4 0 000-8z"],
    server: ["M4 4h16v6H4zM4 14h16v6H4z", "M8 7h.01M8 17h.01"], lock: ["M6 11V8a6 6 0 0112 0v3", "M5 11h14v10H5z"],
    sliders: ["M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3", "M1 14h6M9 8h6M17 16h6"],
    refresh: ["M20 11a8 8 0 00-14.9-3M4 4v4h4", "M4 13a8 8 0 0014.9 3M20 20v-4h-4"], chevron: ["M6 9l6 6 6-6"],
    search: ["M21 21l-4.3-4.3", "M17 10a7 7 0 11-14 0 7 7 0 0114 0z"], more: ["M5 12h.01M12 12h.01M19 12h.01"],
    grid: ["M3 3h7v7H3zM14 3h7v7h-7zM14 14h7v7h-7zM3 14h7v7H3z"], list: ["M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"],
    users: ["M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2", "M9 11a4 4 0 100-8 4 4 0 000 8z", "M23 21v-2a4 4 0 00-3-3.9M16 3.1a4 4 0 010 7.8"],
    arrows: ["M4 8h13M13 4l4 4-4 4", "M20 16H7M11 12l-4 4 4 4"], pulse: ["M22 12h-4l-3 9L9 3l-3 9H2"],
    heart: ["M20.8 4.6a5.5 5.5 0 00-7.8 0L12 5.7l-1-1.1a5.5 5.5 0 00-7.8 7.8l1 1.1L12 21l7.8-7.5 1-1.1a5.5 5.5 0 000-7.8z"],
    spark: ["M12 3l2.1 5.4L19.5 10.5 14.1 12.6 12 18l-2.1-5.4L4.5 10.5 9.9 8.4z", "M19 3v4M17 5h4M5 17v4M3 19h4"],
    folder: ["M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z"],
    box: ["M21 8l-9-5-9 5v8l9 5 9-5z", "M3 8l9 5 9-5M12 13v8"], download: ["M12 3v12m0 0l-4-4m4 4l4-4", "M4 21h16"],
    back: ["M15 18l-6-6 6-6"], menu: ["M4 6h16M4 12h16M4 18h16"], trash: ["M4 7h16M10 11v6M14 11v6", "M6 7l1 13h10l1-13M9 7V4h6v3"],
  };
  function icon(name, cls) {
    const el = svg("svg", { class: "ico" + (cls ? " " + cls : ""), viewBox: "0 0 24 24", "aria-hidden": "true" });
    for (const d of ICONS[name] || []) el.append(svg("path", { d }));
    return el;
  }
  let toastTimer;
  function toast(msg, bad) {
    const el = document.getElementById("dtoast");
    el.replaceChildren(icon(bad ? "alert" : "check"), h("span", {}, msg));
    el.className = "show" + (bad ? " bad" : "");
    clearTimeout(toastTimer); toastTimer = setTimeout(() => { el.className = ""; }, bad ? 6000 : 3800);
  }

  // "Back to the console": when you came from the console, step back in history so it comes back instantly, exactly as
  // you left it (tabs, scroll, running programs). Opened directly or in a new tab: a normal link to /console.
  function backToConsole(e) {
    if (e && (e.ctrlKey || e.metaKey || e.shiftKey || e.button === 1)) return;
    try {
      const ref = document.referrer ? new URL(document.referrer) : null;
      if (ref && ref.origin === location.origin && ref.pathname.replace(/\/+$/, "") === "/console" && history.length > 1) { e.preventDefault(); history.back(); }
    } catch (_) { /* fall through to the link */ }
  }
  document.getElementById("dh-back").addEventListener("click", backToConsole);

  // A dialog that resolves with whatever the chosen action returns (null on Esc / backdrop). On phones it is a
  // bottom sheet. Focus moves into it and is restored afterwards; Tab stays inside.
  function dialog({ ico = "info", title, body, danger = false, field = null, actions, content = null }) {
    return new Promise((resolve) => {
      const prev = document.activeElement;
      const bg = h("div", { class: "modal-bg", role: "presentation" });
      const box = h("div", { class: "modal-box dlg" + (danger ? " danger" : ""), role: "dialog", "aria-modal": "true", "aria-labelledby": "dlg-title" });
      const close = (v) => { bg.remove(); document.body.classList.remove("noscroll"); if (prev && prev.focus) prev.focus(); resolve(v); };
      const input = field ? h("input", { type: field.type || "text", placeholder: field.placeholder || "", autocomplete: "off", spellcheck: "false",
                                         "aria-label": field.label || title, onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); main_.click(); } } }) : null;
      const btns = actions.map((a) => h("button", { type: "button", class: "b " + (a.cls || ""), onclick: () => close(a.value === "$input" ? input.value : a.value) }, a.label));
      const main_ = btns[btns.length - 1];
      box.append(...present(h("div", { class: "d-ico" }, icon(ico)), h("h3", { id: "dlg-title" }, title),
                 body ? h("div", { class: "d-body" }, body) : null, typeof content === "function" ? content(close) : content,
                 input ? h("div", { class: "d-field" }, input) : null, h("div", { class: "d-actions" }, btns)));
      bg.append(box);
      bg.addEventListener("mousedown", (e) => { if (e.target === bg) close(null); });
      bg.addEventListener("keydown", (e) => {
        if (e.key === "Escape") { e.stopPropagation(); close(null); return; }
        if (e.key !== "Tab") return;
        const f = [...box.querySelectorAll("button, input, [tabindex='0']")].filter((x) => !x.disabled);
        if (!f.length) return;
        const first = f[0], last = f[f.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      });
      document.body.append(bg);
      document.body.classList.add("noscroll");
      (input || main_).focus();
    });
  }
  const DANGER_WORDS = /delete|remove|kill|stop|reset|clear|wipe|revoke|restart|disable|signs? out|sigterm|back to/i;
  async function ask(opts) {
    const o = typeof opts === "string" ? { body: opts } : opts;
    const danger = o.danger != null ? o.danger : DANGER_WORDS.test((o.title || "") + " " + (o.body || ""));
    const r = await dialog({ ico: danger ? "alert" : "info", title: o.title || "Are you sure?", body: o.body, danger,
      actions: [{ label: o.cancel || "Cancel", value: false, cls: "ghost" }, { label: o.ok || "Continue", value: true, cls: danger ? "danger" : "solid" }] });
    return r === true;
  }
  async function askText({ title, body, type = "text", placeholder, ok = "Save" }) {
    const r = await dialog({ ico: "lock", title, body, field: { type, placeholder, label: title },
      actions: [{ label: "Cancel", value: null, cls: "ghost" }, { label: ok, value: "$input", cls: "solid" }] });
    return r;
  }

  // A searchable model list in a dialog (no native <datalist>: it does not work on phones). Resolves with the chosen
  // model id, or null. `src` = { id, name, base, apiKey, current } so a key typed but not saved yet can be used.
  function pickModel(src) {
    return dialog({ ico: "search", title: "Choose a model", body: src.name, actions: [{ label: "Cancel", value: null, cls: "ghost" }],
      content: (close) => {
        let all = [], active = -1, rows = [], busy = true;
        const touch = window.matchMedia && matchMedia("(pointer: coarse)").matches;
        const q = h("input", { type: "search", class: "mp-q", placeholder: "Search, or type a model id", autocomplete: "off", spellcheck: "false", autocapitalize: "none", enterkeyhint: "go", "aria-label": "Search models" });
        const info = h("div", { class: "mp-info", role: "status" }, "Loading models…");
        const list = h("div", { class: "mp-list", role: "listbox", "aria-label": "Models", tabindex: "-1" });
        const reload = h("button", { type: "button", class: "b mp-reload", title: "Load the list again", "aria-label": "Load the list again", onclick: () => load(true) }, icon("refresh", "sm"));
        function setActive(i) {
          rows.forEach((r, n) => r.classList.toggle("act", n === i));
          active = i; if (rows[i] && rows[i].scrollIntoView) rows[i].scrollIntoView({ block: "nearest" });
        }
        function row(id, sub, extra) {
          const r = h("div", { class: "mp-row" + (id === src.current && !extra ? " on" : ""), role: "option", tabindex: "-1", "aria-selected": id === src.current ? "true" : "false", onclick: () => close(id) },
            h("div", { class: "mp-t" }, h("b", {}, id), sub ? h("span", {}, sub) : null), id === src.current && !extra ? icon("check", "sm") : null);
          return r;
        }
        function paint() {
          const term = q.value.trim(), low = term.toLowerCase();
          const hits = all.filter((m) => !low || m.toLowerCase().includes(low));
          const shown = hits.slice(0, 150);
          list.replaceChildren(); rows = [];
          if (term && !all.includes(term)) rows.push(row(term, "use this id as typed", true));
          shown.forEach((m) => rows.push(row(m)));
          rows.forEach((r) => list.append(r));
          if (busy) return;
          if (!all.length) return;
          info.textContent = hits.length > shown.length ? `Showing ${shown.length} of ${hits.length}. Type to narrow it down.` : `${hits.length} of ${all.length} models`;
          if (!hits.length && !term) info.textContent = "No models";
          setActive(rows.length ? 0 : -1);
        }
        async function load(fresh) {
          busy = true; info.textContent = "Loading models…"; list.replaceChildren(); reload.disabled = true;
          let d = {};
          try {
            const r = await api("/api/agent/models", { method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ provider: src.id, base: src.base || "", api_key: src.apiKey || "", refresh: !!fresh }) });
            d = await r.json();
          } catch (e) { d = { error: "could not reach the server" }; }
          busy = false; reload.disabled = false;
          if (d.error) { all = []; info.textContent = ""; list.replaceChildren(h("div", { class: "mp-empty err" }, d.error, h("div", {}, "You can still type the model id yourself and press Enter."))); paint0(); return; }
          all = d.models || [];
          if (!all.length) { info.textContent = ""; list.replaceChildren(h("div", { class: "mp-empty" }, "This provider did not list any models. Type the model id yourself and press Enter.")); paint0(); return; }
          paint();
        }
        function paint0() { rows = []; active = -1; }
        q.addEventListener("input", () => { if (!busy) paint(); });
        q.addEventListener("keydown", (e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); setActive(Math.min(rows.length - 1, active + 1)); }
          else if (e.key === "ArrowUp") { e.preventDefault(); setActive(Math.max(0, active - 1)); }
          else if (e.key === "Enter") { e.preventDefault(); const t = q.value.trim(); if (rows[active]) rows[active].click(); else if (t) close(t); }
        });
        load(false);
        if (!touch) setTimeout(() => q.focus(), 30);
        return h("div", { class: "mp" }, h("div", { class: "mp-bar" }, q, reload), info, list);
      } });
  }

  async function api(url, opts) {
    const r = await fetch(url, opts);
    if (r.status === 401) { location = "/login"; throw new Error("unauthorized"); }
    if (r.status === 403 || r.status === 404) { location = "/console"; throw new Error("not allowed"); }
    return r;
  }
  async function act(body, { confirm: confirmOpts, refresh = true } = {}) {
    if (confirmOpts && !(await ask(confirmOpts))) return false;
    try {
      const r = await api("/api/dashboard/action", { method: "POST", headers: { "Content-Type": "application/json" },
                                                   body: JSON.stringify(body) });
      const d = await r.json();
      toast(d.message || (d.ok ? "done" : "failed"), !d.ok);
      if (refresh) load();
      return d.ok;
    } catch (e) { toast("request failed", true); return false; }
  }

  // ---------------------------------------------------------------- charts (inline SVG)
  const NS = "http://www.w3.org/2000/svg";
  function svg(tag, attrs) {
    const el = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v);
    return el;
  }
  // series: [{key, color}], rows: samples; max: fixed top of the scale (e.g. 100) or null for auto
  function chart(rows, series, { max = null, fmt = (v) => String(v) } = {}) {
    const W = 600, H = 120, L = 36, B = 16;
    const box = h("div", { class: "chartbox" });
    const s = svg("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img" });
    box.append(s);
    const vals = rows.flatMap((r) => series.map((x) => r[x.key]).filter((v) => v != null));
    if (rows.length < 2 || !vals.length) {
      const t = svg("text", { x: W / 2, y: H / 2, "text-anchor": "middle" }); t.textContent = "collecting data…";
      s.append(t); return box;
    }
    let top = max != null ? max : Math.max(...vals, 1) * 1.15;
    const t0 = rows[0].t, t1 = rows[rows.length - 1].t || t0 + 1;
    const X = (t) => L + (t - t0) / Math.max(1, t1 - t0) * (W - L - 4);
    const Y = (v) => H - B - Math.min(v, top) / top * (H - B - 6);
    for (const f of [0, .5, 1]) {
      s.append(svg("line", { class: "grid", x1: L, x2: W, y1: Y(top * f), y2: Y(top * f) }));
      const t = svg("text", { x: L - 4, y: Y(top * f) + 3, "text-anchor": "end" }); t.textContent = fmt(top * f); s.append(t);
    }
    const t = svg("text", { x: W - 2, y: H - 2, "text-anchor": "end" }); t.textContent = "now"; s.append(t);
    const t2 = svg("text", { x: L, y: H - 2 }); t2.textContent = dur(t1 - t0) + " ago"; s.append(t2);
    for (const x of series) {
      const pts = rows.filter((r) => r[x.key] != null).map((r) => [X(r.t), Y(r[x.key])]);
      if (pts.length < 2) continue;
      const line = pts.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join(" ");
      s.append(svg("path", { d: line + ` L${pts[pts.length - 1][0].toFixed(1)} ${Y(0)} L${pts[0][0].toFixed(1)} ${Y(0)} Z`,
                             fill: x.color, "fill-opacity": ".16" }));
      s.append(svg("path", { d: line, fill: "none", stroke: x.color, "stroke-width": "1.6", "vector-effect": "non-scaling-stroke" }));
    }
    // hover / touch: a cursor line and a small readout of the nearest sample
    const cur = svg("line", { class: "cursor", y1: 6, y2: H - B, x1: 0, x2: 0, visibility: "hidden" });
    s.append(cur);
    const tip = h("div", { class: "ctip", hidden: true });
    box.append(tip);
    const hide = () => { tip.hidden = true; cur.setAttribute("visibility", "hidden"); };
    s.addEventListener("pointermove", (e) => {
      const r = s.getBoundingClientRect();
      const t = t0 + ((e.clientX - r.left) / r.width * W - L) / (W - L - 4) * (t1 - t0);
      let best = rows[0];
      for (const row of rows) if (Math.abs(row.t - t) < Math.abs(best.t - t)) best = row;
      const x = X(best.t);
      cur.setAttribute("x1", x); cur.setAttribute("x2", x); cur.setAttribute("visibility", "visible");
      tip.replaceChildren(h("b", {}, new Date(best.t * 1000).toLocaleTimeString()),
        ...series.map((q) => h("div", {}, h("i", { style: `background:${q.color}` }), `${q.name || q.key} `, best[q.key] == null ? NA : fmt(best[q.key]))));
      tip.hidden = false;
      const frac = x / W;
      tip.style.left = frac > 0.6 ? "auto" : `${(frac * 100).toFixed(1)}%`;
      tip.style.right = frac > 0.6 ? `${((1 - frac) * 100).toFixed(1)}%` : "auto";
    });
    s.addEventListener("pointerleave", hide);
    return box;
  }
  // a tiny trend line for the meter cards
  function spark(rows, key, color) {
    const pts = rows.filter((r) => r[key] != null);
    const s = svg("svg", { class: "spark", viewBox: "0 0 100 28", preserveAspectRatio: "none", "aria-hidden": "true" });
    if (pts.length < 2) return s;
    const hi = Math.max(...pts.map((r) => r[key]), 1), t0 = pts[0].t, t1 = pts[pts.length - 1].t;
    const P = pts.map((r) => [(r.t - t0) / Math.max(1, t1 - t0) * 100, 26 - r[key] / hi * 24]);
    const line = P.map((q, i) => (i ? "L" : "M") + q[0].toFixed(1) + " " + q[1].toFixed(1)).join(" ");
    s.append(svg("path", { d: line + " L100 28 L0 28 Z", fill: color, "fill-opacity": ".15" }));
    s.append(svg("path", { d: line, fill: "none", stroke: color, "stroke-width": "1.4", "vector-effect": "non-scaling-stroke" }));
    return s;
  }
  const legend = (items) => h("div", { class: "legend" }, items.map(([c, n]) => h("span", {}, h("b", { style: `background:${c}` }), n)));

  const C = { green: "#5ee08a", blue: "#6db3ff", amber: "#ffcb6b", red: "#ff6b6b" };

  function meter(label, value, sub, p, trend) {
    return h("div", { class: "card stat " + (p != null ? level(p) : "") }, h("h3", {}, label), h("div", { class: "big" }, value),
             sub ? h("div", { class: "sub" }, sub) : null,
             p != null ? h("div", { class: "bar " + level(p) }, h("i", { style: `width:${Math.min(100, p)}%` })) : null,
             trend || null);
  }

  function table(head, rows, empty) {
    if (!rows.length) return h("div", { class: "card empty" }, empty || "Nothing here.");
    const labels = head.map((x) => x.replace(/^#/, ""));
    for (const tr of rows) [...tr.children].forEach((cell, i) => { if (labels[i]) cell.setAttribute("data-label", labels[i]); });
    return h("div", { class: "tablewrap" }, h("table", { class: "t" },
      h("thead", {}, h("tr", {}, head.map((x) => h("th", { class: x.startsWith("#") ? "num" : "" }, x.replace(/^#/, ""))))),
      h("tbody", {}, rows)));
  }
  const td = (v, cls) => h("td", { class: cls || "" }, v);
  const btn = (label, fn, cls) => h("button", { class: "b " + (cls || ""), type: "button", onclick: fn }, label);
  const statePill = (st) => h("span", { class: "pill " + ({ running: "ok", ready: "ok", stopped: "", starting: "warn", backoff: "bad",
    restarting: "warn", failed: "bad", installing: "warn", updating: "warn", restoring: "warn", working: "warn" }[st] || "") }, st);

  async function showLog(kind, owner, id, title) {
    const bg = h("div", { class: "modal-bg", onclick: (e) => { if (e.target === bg) bg.remove(); } });
    const pre = h("pre", { class: "log" }, "loading…");
    bg.append(h("div", { class: "modal-box" }, h("div", { class: "tools" }, h("b", {}, title), h("span", { class: "sp" }),
      btn("Close", () => bg.remove())), pre));
    document.body.append(bg);
    try {
      const q = new URLSearchParams({ kind, owner, id });
      const r = await api("/api/dashboard/log?" + q);
      pre.textContent = r.ok ? ((await r.json()).text || "(no output yet)") : "(nothing to show)";
      pre.scrollTop = pre.scrollHeight;
    } catch (e) { pre.textContent = "could not load"; }
  }

  // ---------------------------------------------------------------- ra-apps (installed apps and the store)
  // The page is redrawn every few seconds, so everything here is built once and reused until its data changes:
  // the store is not sent again (?have=), logos are not reloaded and the search box keeps its text.
  const STORE_PAGE = 24;
  const logos = new Map();
  const apc = { stamp: "", list: [], query: "", shown: STORE_PAGE, target: "" };
  const extLink = (href, text) => h("a", { href, target: "_blank", rel: "noopener noreferrer", style: "color:var(--blue)" }, text);
  function appLogo(where, a) {
    const fallback = () => h("span", { class: "app-logo", "aria-hidden": "true" }, a.icon || (a.title || a.name).slice(0, 1).toUpperCase());
    if (!a.logo) return fallback();
    const key = where + " " + a.logo;
    if (!logos.has(key)) {
      const img = h("img", { class: "app-logo", src: a.logo, alt: "", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer",
                             onerror: () => img.replaceWith(fallback()) });
      logos.set(key, img);
    }
    return logos.get(key);
  }
  function appCell(where, a, href) {
    const links = [[a.creator_link, a.author || "creator"], [a.docs_link, "docs"], [a.homepage, "website"], [a.support_link, "support"]]
      .filter(([url]) => url && /^https?:\/\//i.test(url)).map(([url, label]) => extLink(url, label));
    if (a.author && !a.creator_link) links.unshift(h("span", {}, a.author));
    return td(h("div", { class: "app-cell" }, appLogo(where, a), h("div", {},
      href ? extLink(href, a.title) : h("span", {}, a.title),
      a.description ? h("div", { class: "sub" }, a.description) : null,
      links.length ? h("div", { class: "sub app-links" }, links) : null)));
  }
  async function installApp(source) {
    if (!(await ask({ title: "Install " + source + "?", ok: "Install",
      body: "An app is not sandboxed: it can read and change everything this console can. Install only code you trust." }))) return;
    act({ action: "app.install", source, yes: true, system: apc.target });
  }
  async function uninstallApp(a) {
    const keep = await dialog({ ico: "alert", title: "Uninstall " + a.title + "?", danger: true,
      body: "Keep its data to have it back if you install the app again. Deleted data cannot be recovered.",
      actions: [{ label: "Cancel", value: null, cls: "ghost" }, { label: "Keep data", value: true },
                { label: "Delete everything", value: false, cls: "danger" }] });
    if (keep === true || keep === false) act({ action: "app.remove", name: a.name, keep_data: keep });
  }
  function installedBox(apps) {
    const rows = apps.map((a) => h("tr", {},
      appCell("installed", a, a.web ? `/${a.name}/` : ""),
      td(a.version), td(a.system || "host"), td(a.commands.join(", ") || "-"),
      td(a.service ? statePill(a.running ? "running" : a.enabled ? "starting" : "stopped") : statePill("ready")),
      ADMIN ? td(h("div", { class: "row-actions" },
        a.web ? btn(a.enabled ? "Stop" : "Start", () => act({ action: a.enabled ? "app.stop" : "app.start", name: a.name })) : null,
        a.service ? btn("Logs", () => showLog("service", "", "app-" + a.name, a.title)) : null,
        btn("Update", () => act({ action: "app.update", name: a.name }, { confirm: { title: "Update " + a.title + "?", body: "Fetches the newest code. Your data is kept.", ok: "Update" } })),
        btn("Uninstall", () => uninstallApp(a), "danger"))) : td("")));
    return h("div", {}, h("h2", { class: "sec" }, "Installed apps"),
      table(["App", "Version", "System", "Commands", "State", ""], rows, "No apps installed yet."));
  }
  // Where the next install goes. It starts on the system the console is on.
  function targetPicker() {
    const list = apc.targets || [];
    const pick = h("select", { "aria-label": "Install on", title: "Install on", onchange: (e) => { apc.target = e.target.value; } },
      list.map((t) => h("option", { value: t }, "Install on " + (t === "host" ? "host" : t.slice(3)))));
    pick.value = apc.target;
    return list.length > 1 ? pick : null;
  }
  async function loadTargets() {
    try {
      const t = await (await api("/api/targets")).json();
      apc.targets = (t.targets || []).map((x) => x.id || x);
      if (!apc.targets.includes(apc.target)) apc.target = apc.targets.includes(t.current) ? t.current : "";
    } catch (e) { apc.targets = []; apc.target = ""; }
  }
  function storeBox(note, loading) {
    const have = new Set(apc.installed.map((a) => a.name));
    const results = h("div", {});
    const draw = () => {
      const q = apc.query.trim().toLowerCase();
      const found = apc.list.filter((a) => [a.name, a.title, a.description, a.owner, a.author, ...(a.tags || [])].join(" ").toLowerCase().includes(q));
      const rows = found.slice(0, apc.shown).map((a) => h("tr", {},
        appCell("store", a, a.url),
        td([a.owner, " ", h("span", { class: "pill " + (a.trusted ? "ok" : "warn") }, a.trusted ? "trusted" : "unreviewed")]),
        td(a.version), td(a.stars, "num"),
        td(have.has(a.name) ? "installed" : btn("Install", () => installApp(a.repo.split("/")[0] + "/" + a.name)))));
      results.replaceChildren(...present(
        table(["App", "By", "Version", "#Stars", ""], rows, loading ? "Loading the store…" : q ? "No app matches." : "No apps published yet."),
        found.length > apc.shown ? btn(`Show more (${found.length - apc.shown})`, () => { apc.shown += STORE_PAGE; draw(); }, "ghost") : null));
    };
    const search = h("input", { type: "search", placeholder: "Search apps", "aria-label": "Search apps", autocomplete: "off",
                                oninput: (e) => { apc.query = e.target.value; apc.shown = STORE_PAGE; draw(); } });
    search.value = apc.query;
    draw();
    return h("div", {}, h("h2", { class: "sec" }, "App store ", h("small", {}, "ra-app-<name> repositories with the topic rconsole-app")),
      h("form", { class: "inline", onsubmit: (e) => e.preventDefault() }, search, targetPicker(),
        btn("Install from GitHub", async () => {
          const source = await askText({ title: "Install an app", body: "The GitHub owner and app name.", placeholder: "owner/name", ok: "Next" });
          if (source) installApp(source.trim());
        }),
        btn(loading ? "Refreshing…" : "Refresh list", async () => { await api("/api/apps?refresh=1"); load(); }, "ghost")),
      note ? h("p", { class: "hint" }, note) : null, results);
  }
  async function appsSection() {
    let d;
    try { d = await (await api("/api/apps?have=" + encodeURIComponent(apc.stamp))).json(); } catch (e) { return []; }
    if (!d || !Array.isArray(d.installed)) return [];
    if (Array.isArray(d.store)) { apc.list = d.store; apc.stamp = d.stamp || ""; }
    apc.installed = d.installed;
    const mine = JSON.stringify(d.installed);
    if (mine !== apc.mine) { apc.mine = mine; apc.mineEl = installedBox(d.installed); }
    if (!ADMIN) return [apc.mineEl];
    await loadTargets();
    const sig = JSON.stringify([apc.stamp, d.note, d.loading, d.installed.map((a) => a.name), apc.targets]);
    if (sig !== apc.sig) { apc.sig = sig; apc.storeEl = storeBox(d.note, d.loading); }
    return [apc.mineEl, apc.storeEl];
  }

  // ---------------------------------------------------------------- sections
  const VIEWS = {
    async overview(d) {
      let hist = { samples: [] };
      try { hist = await (await api("/api/dashboard/history?minutes=" + minutes)).json(); } catch (e) { /* keep empty */ }
      const rows = hist.samples, c = d.current, k = d.counts;
      const out = [];
      if (d.alerts.length) out.push(h("div", { class: "alerts" }, d.alerts.map((a) => h("div", { class: "alert " + a.level }, h("span", { class: "ai", "aria-hidden": "true" }, a.level === "info" ? "ℹ" : "⚠"), h("span", {}, a.text)))));
      out.push(h("div", { class: "dgrid ov-meters" },
        meter("CPU", pct(c.cpu), c.load != null ? `load ${c.load}` : "", c.cpu, spark(rows, "cpu", C.green)),
        meter("Memory", pct(c.mem_pct), c.mem != null ? `${bytes(c.mem)} of ${bytes(c.mem_total)}` : "", c.mem_pct, spark(rows, "mem_pct", C.blue)),
        meter("Disk", pct(c.disk_pct), c.disk != null ? `${bytes(c.disk)} of ${bytes(c.disk_total)}` : "", c.disk_pct, spark(rows, "disk_pct", C.amber))));
      const M = { cpu: ["CPU", [{ key: "cpu", color: C.green, name: "CPU" }], { max: 100, fmt: (v) => Math.round(v) + "%" }],
        mem: ["Memory", [{ key: "mem_pct", color: C.blue, name: "Memory" }], { max: 100, fmt: (v) => Math.round(v) + "%" }],
        net: ["Network", [{ key: "rx", color: C.green, name: "download" }, { key: "tx", color: C.amber, name: "upload" }], { fmt: (v) => bytes(v) }] };
      const [, series, opts] = M[metric];
      out.push(h("div", { class: "card" },
        h("div", { class: "ov-tools" },
          h("span", {}, Object.entries(M).map(([id, m]) => btn(m[0], () => { metric = id; load(); }, id === metric ? "solid" : "ghost"))),
          h("span", {}, [5, 15, 60].map((m) => btn(m + " min", () => { minutes = m; load(); }, m === minutes ? "solid" : "ghost")))),
        chart(rows, series, opts), metric === "net" ? legend([[C.green, "download"], [C.amber, "upload"]]) : null));
      const tile = (id, ico, label, value) => h("button", { type: "button", class: "ov-tile", onclick: () => select(id) }, icon(ico), h("span", {}, label), h("b", {}, value));
      out.push(h("div", { class: "ov-tiles" },
        tile("processes", "refresh", "Services running", `${k.services_running}/${k.services_total}`),
        tile("processes", "list", "Open terminals", `${k.terminals}`),
        tile("apps", "arrows", "Published apps", `${k.exposures}`),
        tile("users", "users", "Users online", `${d.users_online}/${k.users}`)));
      out.push(h("p", { class: "hint" }, `Up ${dur(d.server.uptime)} on ${d.server.host}`));
      return out;
    },

    async processes(d) {
      const out = [];
      out.push(h("h2", { class: "sec" }, "Services ", h("small", {}, "supervised bots and workers")));
      out.push(table(["Name", "Owner", "State", "Uptime", "#Restarts", "Where", "Command", ""], d.services.map((s) => h("tr", {},
        td(s.name), td(s.owner), td([statePill(s.state), s.last_error ? h("div", { class: "sub" }, s.last_error) : null]),
        td(s.state === "running" ? dur(s.uptime) : "-"), td(s.restarts, "num"), td(s.target), td(s.cmd, "cmd"),
        td(h("div", { class: "acts" },
          s.enabled ? btn("Restart", () => act({ action: "service.restart", name: s.name })) : null,
          s.enabled ? btn("Stop", () => act({ action: "service.stop", name: s.name }), "danger")
                    : btn("Start", () => act({ action: "service.start", name: s.name })),
          btn("Logs", () => showLog("service", "", s.name, `service ${s.name}`)),
          btn("Remove", () => act({ action: "service.remove", name: s.name }, { confirm: `Remove service '${s.name}' and stop it?` }), "danger"))))),
        "No services. Users create them with the `service` command."));

      out.push(h("h2", { class: "sec" }, "Jobs ", h("small", {}, "background commands")));
      out.push(table(["Owner", "Job", "State", "Runtime", "PID", "Where", "Command", ""], d.jobs.map((j) => h("tr", {},
        td(j.owner), td("%" + j.jid), td(statePill(j.alive ? "running" : "stopped")), td(dur(j.runtime)), td(j.pid || "-", "num"),
        td(j.vm || "host"), td(j.cmd, "cmd"),
        td(h("div", { class: "acts" }, btn("Output", () => showLog("job", j.owner, String(j.jid), `job %${j.jid} of ${j.owner}`)),
          j.alive ? btn("Kill", () => act({ action: "job.kill", owner: j.owner, jid: j.jid }, { confirm: `Kill job %${j.jid} of ${j.owner}?` }), "danger") : null)))),
        "No jobs."));

      out.push(h("h2", { class: "sec" }, "Terminals"));
      out.push(table(["Owner", "Tab", "Where", "Command", "Clients", "PID", ""], d.terminals.map((t) => h("tr", {},
        td(t.owner), td(t.tab), td(t.vm || "host"), td(t.cmd || "shell", "cmd"), td(t.clients, "num"), td(t.pid || "-", "num"),
        td(btn("Close", () => act({ action: "term.kill", owner: t.owner, tab: t.tab }, { confirm: `Close ${t.owner}'s terminal ${t.tab}?` }), "danger")))),
        "No open terminals."));

      out.push(h("h2", { class: "sec" }, "Host processes ", h("small", {}, d.host.supported ? `top ${d.host.rows.length} of ${d.host.total}, by CPU` : "")));
      out.push(d.host.supported ? table(["PID", "Name", "Owner", "State", "#CPU", "#Memory", "#CPU time", "Command"], d.host.rows.map((p) => h("tr", {},
        td(p.pid, "num"), td(p.name), td(p.owner || "-"), td(p.state), td(p.cpu == null ? "…" : p.cpu + "%", "num"), td(bytes(p.rss), "num"),
        td(dur(p.cpu_s), "num"), td(p.cmd, "cmd"))))
        : h("div", { class: "card muted" }, "Process listing needs Linux (/proc)."));
      return out;
    },

    async users(d) {
      const out = [];
      const form = h("form", { class: "inline", onsubmit: async (e) => {
        e.preventDefault();
        const f = e.target.elements;
        const ok = await act({ action: "user.create", username: f.u.value.trim(), password: f.p.value, admin: f.a.checked });
        if (ok) e.target.reset();
      } },
        h("input", { type: "text", name: "u", placeholder: "username", autocomplete: "off", required: true }),
        h("input", { type: "password", name: "p", placeholder: `password (min ${d.min_password})`, autocomplete: "new-password", required: true }),
        h("label", {}, h("input", { type: "checkbox", name: "a" }), "admin"),
        h("button", { class: "b solid", type: "submit" }, "Create user"));
      out.push(h("div", { class: "card" }, h("h3", {}, "New user ", h("span", { class: "sp" }), h("span", { class: "muted" }, `${d.users.length} of ${d.max_users}`)), form));
      out.push(h("h2", { class: "sec" }, "Accounts"));
      out.push(table(["User", "Role", "Seen", "#Terms", "#Jobs", "#Services", "#Apps", "#Systems", ""], d.users.map((u) => h("tr", {},
        td([h("span", { class: "dot" + (u.online ? " on" : "") }), u.name, u.you ? h("span", { class: "muted" }, " (you)") : null]),
        td(h("span", { class: "pill " + (u.admin ? "admin" : "") }, u.admin ? "admin" : "user")),
        td(u.online ? "online" : u.last_seen ? ago(u.last_seen) : "since restart: never", ""),
        td(u.terminals, "num"), td(u.jobs, "num"), td(`${u.services_running}/${u.services}`, "num"), td(u.exposures, "num"), td(u.systems, "num"),
        td(u.you ? h("span", { class: "muted" }, "—") : h("div", { class: "acts" },
          u.admin ? btn("Demote", () => act({ action: "user.demote", username: u.name }, { confirm: `Remove admin rights from '${u.name}'?` }))
                  : btn("Promote", () => act({ action: "user.promote", username: u.name }, { confirm: `Make '${u.name}' an admin? Admins can reach the host shell and this dashboard.` })),
          btn("Password", async () => { const p = await askText({ title: `New password for ${u.name}`, body: `At least ${d.min_password} characters.`, type: "password", ok: "Change password" }); if (p) act({ action: "user.password", username: u.name, password: p }); }),
          btn("Stop all", () => act({ action: "user.stop", username: u.name }, { confirm: `Kill every job, terminal and hosted app of '${u.name}'?` })),
          btn("Delete", () => act({ action: "user.delete", username: u.name }, { confirm: `Delete '${u.name}' and ALL their data, systems and services? This cannot be undone.` }), "danger"))))),
        "No users."));
      out.push(h("div", { class: "sub" }, "You cannot demote or delete yourself here; use sudo nauser / sudo ruser. The last admin can never be removed."));
      return out;
    },

    async systems(d) {
      const out = [];
      const pn = d.pid_namespaces || {};
      out.push(h("div", { class: "sub" }, pn.active ? "Each system has its own process list (PID namespaces on)." : `PID namespaces are off${pn.reason ? ": " + pn.reason : ""}; processes are found through their tracer.`));
      out.push(h("h2", { class: "sec" }, "Linux systems"));
      out.push(table(["Owner", "System", "State", "#Processes", ""], d.systems.map((v) => h("tr", {},
        td(v.owner), td([v.distro, v.version ? " " + v.version : ""]), td([statePill(v.state), v.message ? h("div", { class: "sub" }, v.message) : null]),
        td(v.proc_count, "num"), td(v.proc_count ? btn("Processes", () => showVmProcs(v)) : ""))), "No systems installed."));
      out.push(...portsSection(d.systems, true));
      out.push(...copiesSection(d, true));
      const st = d.storage;
      out.push(h("h2", { class: "sec" }, "Disk usage ", h("small", {}, st.age != null ? `measured ${dur(st.age)} ago${st.partial ? " (partial)" : ""}` : st.busy ? "measuring…" : ""),
        h("span", { class: "sp" }), btn("Measure again", () => act({ action: "storage.rescan" }))));
      const total = st.items.reduce((a, b) => a + b.bytes, 0) || 1;
      out.push(table(["Path", "#Size", "Share"], st.items.map((i) => h("tr", {}, td(i.path), td(bytes(i.bytes), "num"),
        td(h("div", { class: "bar", style: "min-width:120px" }, h("i", { style: `width:${(i.bytes / total * 100).toFixed(1)}%` }))))),
        st.busy ? "Measuring… this can take a while on a big disk." : "No data yet."));
      return out;
    },

    async apps(d) {
      const out = [];
      out.push(...(await appsSection()));
      out.push(h("h2", { class: "sec" }, "Exposed ports ", h("small", {}, "expose <port> <name>")));
      out.push(table(["Name", "Port", "Owner", "Access", "State", ""], d.exposures.map((e) => h("tr", {},
        td(h("a", { href: `/${e.name}/`, target: "_blank", rel: "noopener", style: "color:var(--blue)" }, `/${e.name}/`)), td(e.port, "num"), td(e.owner),
        td(h("span", { class: "pill " + (e.public ? "warn" : "") }, e.public ? "public" : "login required")),
        td(h("span", { class: "pill " + (e.listening ? "ok" : "bad") }, e.listening ? "listening" : "nothing listening")),
        td(btn("Remove", () => act({ action: "expose.remove", name: e.name }, { confirm: `Stop publishing /${e.name}/?` }), "danger")))), "No exposed ports."));
      out.push(h("h2", { class: "sec" }, "Hosted apps"));
      out.push(table(["Folder", "Port", "Owner", "State", "PID"], d.hosted.map((a) => h("tr", {}, td(a.folder), td(a.port, "num"), td(a.owner),
        td(statePill(a.alive ? "running" : "stopped")), td(a.pid || "-", "num"))), "No hosted apps."));
      return out;
    },

    async cluster(d) {
      const out = [];
      if (!d.enabled) {
        out.push(h("div", { class: "card" }, h("h3", {}, "Several instances, one console"),
          h("div", { class: "sub" }, "Join this instance with others (more Render accounts, a VPS ...). Open any of them and see the same accounts, settings, services and files; combine their memory and CPU; keep a free host awake from an always-on one. Nothing you do waits on another node: every node keeps a full local copy and syncs in the background."),
          h("div", { class: "row", style: "margin-top:12px;gap:8px;flex-wrap:wrap" },
            btn("Create a cluster here", () => act({ action: "cluster.init" }, { confirm: { title: "Create a cluster?", body: "This instance becomes the head. You get a key to add other instances with.", ok: "Create" } })),
            btn("Join an existing cluster", async () => {
              const url = await askText({ title: "Address of any node", body: "e.g. https://my-head.onrender.com", ok: "Next" });
              if (!url) return;
              const key = await askText({ title: "Cluster key", body: "From `cluster key` on that cluster.", type: "password", ok: "Join" });
              if (key) act({ action: "cluster.join", url, key });
            })),
          d.url ? null : h("div", { class: "sub", style: "margin-top:10px" }, "This instance has no public address yet: set RCONSOLE_CLUSTER_URL (or RCONSOLE_PUBLIC_URL) so the other nodes can reach it.")));
        return out;
      }
      const t = d.totals || {};
      const pct = (a, b) => (b ? Math.round(a / b * 100) : null);
      out.push(h("div", { class: "dgrid" },
        meter("Nodes", `${t.up}/${t.nodes}`, `head: ${d.head} \u00b7 epoch ${d.epoch}`, t.nodes ? Math.round((t.nodes - t.up) / t.nodes * 100) : 0),
        meter("Memory (combined)", bytes(t.ram_used), `of ${bytes(t.ram)} across ${t.up} node(s)`, pct(t.ram_used, t.ram)),
        meter("CPUs (combined)", `${t.cpus}`, "cores or quota available", null),
        meter("Disk (combined)", bytes(t.disk_used), `of ${bytes(t.disk)}`, pct(t.disk_used, t.disk)),
        meter("Data", d.synced ? "in step" : "catching up", d.files && d.files.enabled ? `${d.files.files} files tracked, ${d.files.pending} waiting` : "file sync off", null)));
      for (const w of d.warnings || []) out.push(h("div", { class: "card", style: "border-left:3px solid var(--amber,#ffcb6b)" }, w));
      out.push(h("h2", { class: "sec" }, "Nodes ", h("small", {}, "open any of them: same accounts, same files"), h("span", { class: "sp" }), btn("Sync now", () => act({ action: "cluster.sync" }))));
      out.push(table(["Node", "Role", "State", "#Latency", "Memory", "#CPU", "#Services", "Tags", ""], d.nodes.map((n) => {
        const m = n.metrics || {};
        const mp = m.mem_total ? Math.round((m.mem || 0) / m.mem_total * 100) : null;
        return h("tr", {},
          td([h("b", {}, n.name), n.self ? h("span", { class: "pill" }, " this node") : null, h("div", { class: "sub" }, n.url || "")]),
          td(h("span", { class: "pill " + (n.head ? "ok" : "") }, n.head ? "head" : "member")),
          td([h("span", { class: "pill " + ({ up: "ok", suspect: "warn", down: "bad" }[n.state] || "bad") }, n.state), n.err && n.state !== "up" ? h("div", { class: "sub" }, n.err) : null]),
          td(n.self ? "-" : n.rtt != null ? n.rtt + " ms" : "-", "num"),
          td(m.mem_total ? [`${bytes(m.mem || 0)} / ${bytes(m.mem_total)}`, h("div", { class: "bar " + level(mp) }, h("i", { style: `width:${Math.min(100, mp)}%` }))] : "-"),
          td(m.cpu != null ? Math.round(m.cpu) + "% of " + m.cpus : "-", "num"),
          td(m.svc != null ? m.svc : "-", "num"),
          td((n.tags || []).map((x) => h("span", { class: "pill", style: "margin-right:4px" }, x))),
          td(h("span", { class: "row", style: "gap:6px;flex-wrap:wrap" },
            !n.self && n.state !== "down" ? h("a", { class: "b", href: `/api/cluster/hop?to=${encodeURIComponent(n.name)}` }, "Open") : null,
            n.self && !n.head ? btn("Make head", () => act({ action: "cluster.promote" }, { confirm: { title: `Make ${n.name} the head?`, body: "The other nodes follow within seconds.", ok: "Make head" } })) : null,
            d.is_head && !n.self ? btn("Remove", () => act({ action: "cluster.kick", name: n.name }, { confirm: `Remove ${n.name} from the cluster? It is banned from rejoining with its old identity.` }), "danger") : null)));
      }), "No nodes."));
      if (d.services && d.services.length) {
        out.push(h("h2", { class: "sec" }, "Where services run"));
        out.push(table(["Service", "Node", "Owner", "Moves if node dies", "Needs"], d.services.map((s) => h("tr", {},
          td(s.name), td(s.node), td(s.owner), td(s.failover ? "yes" : "no"), td((s.need || []).join(", ") || "-"))), "No services."));
      }
      const jn = d.join || {};
      out.push(h("h2", { class: "sec" }, "Add another node"));
      out.push(h("div", { class: "card" },
        h("div", { class: "sub" }, "On the new instance (a Render service, a VPS ...) set these two environment variables and deploy; it joins, copies everything and keeps in step. The key controls every node: keep it secret."),
        h("pre", { class: "log", id: "cl-env", style: "margin-top:8px" }, jn.env ? jn.env.replace(/KEY=.*/, "KEY=\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022 (reveal to copy)") : ""),
        h("div", { class: "row", style: "gap:8px;margin-top:8px;flex-wrap:wrap" },
          btn("Reveal", (e) => { document.getElementById("cl-env").textContent = jn.env; e.target.remove(); }),
          btn("Copy", async () => { try { await navigator.clipboard.writeText(jn.env); } catch (_) {} }),
          h("span", { class: "sub" }, `key fingerprint ${d.fingerprint}`))));
      out.push(h("h2", { class: "sec" }, "This node"));
      out.push(h("div", { class: "row", style: "gap:8px;flex-wrap:wrap" },
        btn("Leave the cluster", () => act({ action: "cluster.leave" }, { confirm: { title: "Leave the cluster?", body: "This node keeps a standalone copy of the data it has now.", ok: "Leave" } }), "danger")));
      if ((d.events || []).length) {
        out.push(h("h2", { class: "sec" }, "Recent events"));
        out.push(table(["When", "Event"], d.events.map((e) => h("tr", {}, td(clock(e.t)), td(e.text))), "No events."));
      }
      return out;
    },

    async activity(d) {
      return [h("div", { class: "sub" }, "Logins, logouts and every account or process change made from here or with sudo commands."),
        table(["When", "Who", "Event", "Target", "Details", "IP"], d.events.map((e) => h("tr", {},
          td(clock(e.t)), td(e.actor), td(h("span", { class: "pill " + (e.ok ? "" : "bad") }, e.action)), td(e.target), td(e.detail, "cmd"), td(e.ip || "")))
          , "No events yet.")];
    },

    // ------------------------------------------------------------ Repo storage (forms are built once so the
    // 5-second refresh never wipes what you are typing; only the status block is redrawn)
    async repo(d) {
      const st = d.status, rp = d.repo, S = d.settings;
      const busyNow = st.state && st.state !== "idle";
      const failed = !!st.last_error && !busyNow;
      let tone = "ok", ico = "cloud", title, text;
      if (busyNow) { tone = "ok"; title = ({ scanning: "Checking for changes…", uploading: "Saving your files to the repo…", restoring: "Restoring your files…", hydrating: "Bringing files back to this disk…", "re-encoding": "Re-encrypting your files…" })[st.state] || "Working…"; text = st.message || ""; }
      else if (st.blocked) { tone = "bad"; ico = "alert"; title = "Syncing is paused"; text = st.blocked; }
      else if (st.wanted && st.problems.length) { tone = "warn"; ico = "alert"; title = "Almost there: finish the setup"; text = st.problems.join(". ") + ". Until then your files stay on this host."; }
      else if (st.active) { title = st.provider === "github" ? "Your files live in your GitHub repo" : `Your files live in ${st.target}`; text = `${st.files} file${st.files === 1 ? "" : "s"} · ${bytes(st.bytes)} saved · last synced ${st.last_time ? ago(st.last_time) : "never"}`; }
      else { tone = "off"; ico = "server"; title = "Your files live on this host"; text = "They are lost if the host wipes its disk. Connect Google Drive, Dropbox, GitHub or another service below to keep them safe."; }
      const hero = h("div", { class: "hero " + tone }, h("div", { class: "h-ico" }, icon(ico, "lg")),
        h("div", { class: "h-txt" }, h("h2", {}, title), text ? h("p", {}, text) : null,
          failed ? h("p", { class: "hint err" }, "Last sync failed: " + st.last_error) : null,
          busyNow ? h("div", { class: "meter busy" }, h("i", {})) : null,
          busyNow && st.total ? h("p", {}, `${st.done} of ${st.total}`) : null));
      const cachePct = st.cache_limit ? Math.min(100, Math.round(st.cache_bytes / st.cache_limit * 100)) : 0;
      const tiles = h("div", { class: "tiles" },
        h("div", { class: "tile" }, h("div", { class: "k" }, "Files"), h("div", { class: "v" }, String(st.files)), h("div", { class: "s" }, `${st.pieces} piece${st.pieces === 1 ? "" : "s"} in the repo`)),
        h("div", { class: "tile" }, h("div", { class: "k" }, "Saved size"), h("div", { class: "v" }, bytes(st.bytes)), h("div", { class: "s" }, st.encrypted ? "encrypted" : "plain text")),
        h("div", { class: "tile" }, h("div", { class: "k" }, "On this disk"), h("div", { class: "v" }, bytes(st.cache_bytes)),
          h("div", { class: "s" }, `of ${bytes(st.cache_limit)} cache`), h("div", { class: "meter " + level(cachePct) }, h("i", { style: `width:${cachePct}%` }))),
        h("div", { class: "tile" }, h("div", { class: "k" }, "Not on disk"), h("div", { class: "v" }, String(st.placeholders)), h("div", { class: "s" }, st.placeholders ? bytes(st.placeholder_bytes) + " fetched when opened" : "big files appear here")));
      const statusBlock = h("div", { style: "display:flex;flex-direction:column;gap:12px" },
        h("div", { class: "page-head" }, h("h2", {}, "Storage"), h("p", {}, "Keep your files in Google Drive, Dropbox, GitHub and more, instead of only on this host's disk.")), hero, tiles);

      if (!cacheV.repo) {
        const mk = (type, val, ph) => h("input", { type, value: val || "", placeholder: ph || "", autocomplete: type === "password" ? "new-password" : "off", spellcheck: "false", autocapitalize: "none" });
        const url = mk("text", rp.url, "https://github.com/you/rconsole-data.git");
        const tok = mk("password", "", rp.token_set ? "Saved. Type to replace" : "Paste a token with Contents: read and write");
        const pw = mk("password", "", rp.passphrase_set ? "Saved. Type to replace" : "Choose a passphrase and keep a copy");
        const br = mk("text", rp.branch, "rconsole-storage");
        const secretField = (label, inputEl, isSet, hint, what) => h("div", { class: "field" },
          h("div", { class: "field-top" }, h("label", {}, label), h("span", { class: "chip " + (isSet ? "ok" : "") }, isSet ? [icon("check"), "Saved"] : "Not set")),
          inputEl, h("p", { class: "hint" }, hint),
          isSet ? h("div", { class: "field-foot" }, h("button", { type: "button", class: "link danger", onclick: async () => {
            if (!(await ask({ title: `Remove the saved ${what}?`, body: what === "passphrase" ? "Without it nothing already stored in the repo can be read. Make sure you have a copy." : "Syncing stops until you add a token again.", ok: "Remove" }))) return;
            delete cacheV.repo; act({ action: "repo.configure", [what]: "", ["clear_" + what]: true }); } }, `Remove saved ${what}`)) : null);
        const textField = (label, inputEl, hint) => h("div", { class: "field" }, h("div", { class: "field-top" }, h("label", {}, label)), inputEl, h("p", { class: "hint" }, hint));
        const save = async () => { const b = { action: "repo.configure", url: url.value.trim(), branch: br.value.trim() };
          if (tok.value) b.token = tok.value; if (pw.value) b.passphrase = pw.value;
          delete cacheV.repo; const ok = await act(b); if (!ok) cacheV.repo = null; };
        const done = [[!!rp.url, "Repository address", rp.url ? rp.url : "Add the address of a private repository"],
                      [rp.token_set, "Access token", rp.token_set ? "Saved" : "Needs Contents: read and write"],
                      [rp.passphrase_set || !st.encrypted, "Passphrase", st.encrypted ? (rp.passphrase_set ? "Saved" : "Needed because encryption is on") : "Not needed: encryption is off"]];
        const step1 = h("div", { class: "card" }, h("div", { class: "step" }, h("span", { class: "n" }, "1"), h("div", {}, h("h3", {}, "Connect your repository"),
            h("p", { class: "sub" }, "Use a private repository. Backups share it on a different branch."))),
          h("ul", { class: "checklist", style: "margin-bottom:16px" }, done.map(([ok, t, sub]) => h("li", { class: ok ? "done" : "bad" }, h("span", { class: "dotk" }, ok ? icon("check", "sm") : null), h("div", {}, t, h("small", {}, sub))))),
          textField("Repository address", url, "The HTTPS address of your private repository."),
          secretField("Access token", tok, rp.token_set, "Create a fine-grained token limited to this repository with Contents: read and write.", "token"),
          secretField("Passphrase", pw, rp.passphrase_set, "Encrypts your files in the repo. If you lose it they cannot be read.", "passphrase"),
          textField("Storage branch", br, "Where files are kept. It must differ from the backup branch (" + rp.backup_branch + ")."),
          h("div", { style: "display:flex;gap:10px;flex-wrap:wrap;margin-top:16px" }, h("button", { type: "button", class: "b solid lg", onclick: save }, "Save connection"),
            h("button", { type: "button", class: "b lg", onclick: () => act({ action: "repo.test" }) }, "Test connection")));

        // where files live
        let mode = S.RCONSOLE_STORAGE ? S.RCONSOLE_STORAGE.value : st.mode;
        const modeNote = h("p", { class: "hint" });
        const apply = h("button", { type: "button", class: "b solid", disabled: true }, "Apply");
        const descs = { host: "Files stay on this machine's disk. If the host wipes its disk they are gone unless you restore a backup.",
                        github: "Files are saved in your repo and this disk only caches them, so a restart or a new deploy brings everything back.",
                        s3: "Files are saved in your S3 bucket and this disk only caches them.",
                        webdav: "Files are saved on your WebDAV server and this disk only caches them.",
                        cloud: "Files are saved in your Google Drive, Dropbox or OneDrive and this disk only caches them.",
                        folder: "Files are saved in the storage folder (for example a mounted disk)." };
        const seg = h("div", { class: "seg", role: "radiogroup", "aria-label": "Where files live" });
        const which = h("select", { "aria-label": "Other service", style: "margin-top:10px" }, [["s3", "S3 compatible"], ["webdav", "WebDAV"], ["cloud", "Google Drive, Dropbox, OneDrive"], ["folder", "Folder"]].map(([v, l]) => h("option", { value: v }, l)));
        const isOther = () => mode !== "host" && mode !== "github";
        if (isOther()) which.value = mode;
        which.addEventListener("change", () => { mode = which.value; refreshSeg(); });
        const refreshSeg = () => { for (const b of seg.children) b.setAttribute("aria-checked", String(b.dataset.v === (isOther() ? "other" : mode))); which.style.display = isOther() ? "" : "none"; modeNote.textContent = descs[mode]; apply.disabled = mode === st.mode; };
        for (const [v, label] of [["host", "This host"], ["github", "GitHub repo"], ["other", "Other"]]) seg.append(h("button", { type: "button", role: "radio", "data-v": v, onclick: () => { mode = v === "other" ? which.value : v; refreshSeg(); } }, label));
        apply.onclick = async () => {
          if (mode === "host" && st.placeholders && !(await ask({ title: "Move files back to this disk?", body: `${st.placeholders} large file(s) (${bytes(st.placeholder_bytes)}) will be downloaded to this host. Make sure there is enough free disk space.`, ok: "Move them back", danger: false }))) return;
          delete cacheV.repo; act({ action: "repo.mode", mode });
        };
        refreshSeg();
        const step2 = h("div", { class: "card" }, h("div", { class: "step" }, h("span", { class: "n" }, "2"), h("div", {}, h("h3", {}, "Where your files live"),
            h("p", { class: "sub" }, "Your workspace and each system's /home, /srv and /data. System folders such as /root, /etc and /app always stay on the host."))),
          seg, which, modeNote, h("div", { style: "margin-top:14px" }, apply));

        // other storage services: one form per service, usable for files and for backups
        const SERVICES = {
          cloud: ["Google Drive, Dropbox, OneDrive", [], "Sign in below. Files go to a Rconsole folder in your account."],
          s3: ["S3 compatible", ["ENDPOINT", "BUCKET", "REGION", "ACCESS_KEY", "SECRET_KEY"].map((x) => "RCONSOLE_S3_" + x),
               "AWS, Cloudflare R2, Backblaze B2, Wasabi, MinIO, DigitalOcean Spaces, Google Cloud (HMAC keys)."],
          webdav: ["WebDAV", ["URL", "USER", "PASSWORD"].map((x) => "RCONSOLE_WEBDAV_" + x), "Nextcloud, ownCloud and other WebDAV servers."],
          folder: ["Folder", ["RCONSOLE_STORE_DIR"], "A folder or mounted disk on this machine."],
        };
        const pick = h("select", { "aria-label": "Service" }, Object.entries(SERVICES).map(([k, [label]]) => h("option", { value: k }, label)));
        pick.value = SERVICES[mode] ? mode : "cloud";
        const form = h("div", {});
        let inputs = {};
        const drawForm = () => {
          const [, envs, hint] = SERVICES[pick.value];
          inputs = {};
          form.replaceChildren(h("p", { class: "hint" }, hint), ...envs.map((env) => {
            const s = S[env] || {};
            const secret = s.kind === "secret";
            const el = h("input", { type: secret ? "password" : "text", autocomplete: secret ? "new-password" : "off", spellcheck: "false", autocapitalize: "none", placeholder: secret && s.set ? "Saved. Type to replace" : (s.placeholder || "") });
            if (!secret) el.value = s.value || "";
            inputs[env] = [el, secret];
            return h("div", { class: "field" }, h("div", { class: "field-top" }, h("label", {}, s.label || env)), el);
          }));
        };
        pick.addEventListener("change", drawForm);
        drawForm();
        // sign in from here: no tools on your own device
        const connect = h("div", {});
        const cloud = async (body) => {
          try {
            const r = await api("/api/cloud", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
            const d = await r.json();
            if (!d.ok) toast(d.message || d.error || "failed", true); else if (d.message) toast(d.message);
            return d;
          } catch (e) { toast("request failed", true); return { ok: false }; }
        };
        const field = (label, el) => h("div", { class: "field" }, h("div", { class: "field-top" }, h("label", {}, label)), el);
        const text = (secret, value) => { const el = h("input", { type: secret ? "password" : "text", autocomplete: "off", autocapitalize: "none", spellcheck: "false" }); el.value = value || ""; return el; };
        const button = (label, onclick, solid) => h("button", { type: "button", class: solid ? "b solid" : "b", style: "margin:8px 8px 0 0", onclick }, label);
        const link = (url, label) => h("a", { class: "b solid", href: url, target: "_blank", rel: "noopener noreferrer", style: "display:inline-block;margin:10px 0" }, label);
        const drawConnect = (info) => {
          const svc = h("select", { "aria-label": "Account" }, info.services.map((s) => h("option", { value: s.id }, s.label)));
          const body = h("div", {});
          const draw = () => {
            const s = info.services.find((x) => x.id === svc.value) || info.services[0];
            const step = h("div", {});
            const boxes = {};
            const parts = [];
            if (s.need.length) {
              for (const n of s.need) boxes[n] = text(n === "client_secret");
              parts.push(field(s.id === "dropbox" ? "App key" : "Client ID", boxes.client_id));
              if (boxes.client_secret) parts.push(field("Client secret", boxes.client_secret));
              parts.push(h("p", { class: "hint" }, s.help + " ", h("a", { href: s.help_url, target: "_blank", rel: "noopener noreferrer" }, "Open")));
            }
            const go = button(`Connect ${s.label}`, async () => {
              go.disabled = true;
              const d = await cloud({ step: "start", service: s.id, client_id: boxes.client_id ? boxes.client_id.value : "", client_secret: boxes.client_secret ? boxes.client_secret.value : "" });
              go.disabled = false;
              if (!d.ok) return;
              if (d.type === "paste") {
                const code = text(false);
                step.replaceChildren(link(d.url, "Allow on Dropbox"), field("Paste the code it shows", code),
                  button("Done", () => cloud({ step: "finish", service: s.id, code: code.value }), true));
                return;
              }
              const note = h("p", { class: "hint" }, "Waiting for you to allow…");
              step.replaceChildren(h("p", { class: "hint" }, "Enter this code on the next page:"),
                h("div", { style: "font:700 28px monospace;letter-spacing:3px;user-select:all" }, d.code), link(d.url, "Open and allow"), note);
              const poll = async () => {
                if (!step.isConnected) return;                  // left the page or picked another account
                const r = await cloud({ step: "finish", service: s.id });
                if (r.ok && r.waiting) setTimeout(poll, d.interval * 1000);
                else note.textContent = r.ok ? r.message : (r.message || "Not connected. Tap Connect again.");
              };
              setTimeout(poll, d.interval * 1000);
            }, true);
            body.replaceChildren(...parts, go, step);
          };
          svc.addEventListener("change", draw);
          const env = h("div", {});
          connect.replaceChildren(field("Account", svc), body, button("Show as environment variable", async () => {
            const d = await cloud({ step: "env" });
            if (!d.ok) return;
            const box = h("textarea", { rows: 5, readonly: "readonly" });
            box.value = d.env;
            env.replaceChildren(h("p", { class: "hint" }, "Secret. If your host wipes its disk (Render free does), add this to its environment."), box);
          }), env);
          draw();
        };
        cloud({ step: "info" }).then((d) => { if (d.ok && d.services) drawConnect(d); });
        let saveButton = null;
        const showConnect = () => { const c = pick.value === "cloud"; connect.style.display = c ? "" : "none"; if (saveButton) saveButton.style.display = c ? "none" : ""; };
        pick.addEventListener("change", showConnect);
        showConnect();

        const saveRemote = async () => {
          const values = {};
          for (const [env, [el, secret]] of Object.entries(inputs)) if (!secret || el.value) values[env] = el.value.trim();
          delete cacheV.repo; await act({ action: "repo.remote", values });
        };
        const backupTo = h("select", { "aria-label": "Back up to" }, [["auto", "Git repo / folder (default)"], ["s3", "S3"], ["webdav", "WebDAV"], ["cloud", "Cloud account"], ["folder", "Folder"]].map(([v, l]) => { const off = v !== "auto" && !(d.backup_ready || {})[v]; return h("option", { value: v, disabled: off }, off ? l + " (not set up)" : l); }));
        backupTo.value = (S.RCONSOLE_BACKUP_TO && S.RCONSOLE_BACKUP_TO.value) || "auto";
        backupTo.addEventListener("change", () => { delete cacheV.repo; act({ action: "repo.remote", values: { RCONSOLE_BACKUP_TO: backupTo.value } }); });
        const remote = h("div", { class: "card" }, h("h3", {}, "Cloud and other storage"),
          h("div", { class: "field" }, h("div", { class: "field-top" }, h("label", {}, "Service")), pick), connect, form,
          h("div", { style: "display:flex;gap:10px;flex-wrap:wrap;margin-top:16px" }, (saveButton = h("button", { type: "button", class: "b solid", onclick: saveRemote }, "Save")),
            h("button", { type: "button", class: "b", onclick: () => act({ action: "repo.remote_test", provider: pick.value }) }, "Test saved settings")),
          h("div", { class: "field" }, h("div", { class: "field-top" }, h("label", {}, "Backups go to")), backupTo));
        showConnect();

        // encryption
        let encOn = S.RCONSOLE_STORAGE_ENCRYPT ? S.RCONSOLE_STORAGE_ENCRYPT.value === "1" : true;
        const rewrite = h("input", { type: "checkbox", id: "rw" });
        const encSw = h("button", { type: "button", class: "switch", role: "switch", "aria-checked": String(encOn), "aria-label": "Encrypt files in the repo" });
        const encApply = h("button", { type: "button", class: "b solid", disabled: true }, "Apply");
        const encNote = h("p", { class: "hint" });
        const syncEnc = () => { encSw.setAttribute("aria-checked", String(encOn)); encApply.disabled = encOn === st.encrypted;
          encNote.textContent = encOn ? "File names and contents are encrypted with AES-256 before they leave this server." : "File names and contents are stored as plain text. Anyone with access to the repo can read them."; };
        encSw.onclick = () => { encOn = !encOn; syncEnc(); };
        encApply.onclick = () => { delete cacheV.repo; act({ action: "repo.encrypt", on: encOn, rewrite: rewrite.checked }); };
        syncEnc();
        const step3 = h("div", { class: "card" }, h("div", { class: "step" }, h("span", { class: "n" }, "3"), h("div", {}, h("h3", {}, "Encryption"))),
          h("div", { class: "field switchrow", style: "padding-top:0;border-top:0", onclick: (e) => { if (e.target.closest("button")) return; encSw.click(); } }, h("div", { class: "grow" }, h("span", { class: "field-label" }, "Encrypt files in the repo"), encNote), encSw),
          h("label", { class: "check", for: "rw" }, rewrite, h("span", {}, "Also convert the files already stored (slower)")),
          h("div", { style: "margin-top:12px" }, encApply));

        const maint = h("div", { class: "card" }, h("div", { class: "step" }, h("span", { class: "n" }, "4"), h("div", {}, h("h3", {}, "Maintenance"))),
          h("div", { class: "rows" },
            h("div", { class: "row-act" }, h("div", { class: "grow" }, h("div", { class: "t" }, "Save changes now"), h("div", { class: "d" }, "Normally files are saved every few seconds on their own.")),
              h("button", { type: "button", class: "b", onclick: () => act({ action: "repo.sync" }) }, "Sync now")),
            h("div", { class: "row-act" }, h("div", { class: "grow" }, h("div", { class: "t" }, "Bring every file back to this disk"), h("div", { class: "d" }, "Downloads all big files that are only in the repo. Needs enough free disk space.")),
              h("button", { type: "button", class: "b", onclick: () => act({ action: "repo.hydrate" }, { confirm: { title: "Download every file?", body: "All files that are only in the repo are copied to this host's disk. Make sure there is enough space.", ok: "Download all", danger: false } }) }, "Download all"))),
          h("p", { class: "hint", style: "margin-top:14px" }, "Piece size, cache size and sync timing are under Settings, in Files in your GitHub repo."));
        cacheV.repo = h("div", { style: "display:flex;flex-direction:column;gap:12px" }, remote, step1, step2, step3, maint);
      }
      return [statusBlock, cacheV.repo];
    },

    // ------------------------------------------------------------ MCP (outside AI agents)
    async mcp(d) {
      const base = location.origin + "/mcp";
      const riskChip = (r) => h("span", { class: "pill " + (r === "high" ? "bad" : r === "medium" ? "warn" : "ok") }, r + " risk");
      const when = (t) => (t ? agoTs(t) : "never");
      const sel = (opts, val) => { const e = h("select", {}, opts.map(([v, l]) => h("option", { value: v }, l))); e.value = val; return e; };
      const mk = (val, ph) => h("input", { type: "text", value: val == null ? "" : String(val), placeholder: ph || "", autocomplete: "off", spellcheck: "false", autocapitalize: "none" });
      const lab = (label, ctl, hint) => h("div", { class: "field" }, h("div", { class: "field-top" }, h("label", {}, label)), ctl, hint ? h("p", { class: "hint" }, hint) : null);
      const userOpts = d.users.map((u) => [u.name, u.name + (u.admin ? " (admin: can use the host)" : " (own VM only)")]);
      const targetOpts = (u) => { const us = d.users.find((x) => x.name === u) || { systems: [], host: false }; return [["auto", "Automatic (the account's usual system)"], ...(us.host ? [["host", "The host (the server itself)"]] : []), ...us.systems.map((n) => ["vm:" + n, "VM: " + n])]; };

      const snippets = (token) => h("div", { class: "snips" },
        ...[["Claude Code", `claude mcp add --transport http rconsole ${base} --header "Authorization: Bearer ${token}"`],
            ["OpenCode (opencode.json)", JSON.stringify({ mcp: { rconsole: { type: "remote", url: base, headers: { Authorization: "Bearer " + token } } } })],
            ["Codex (~/.codex/config.toml)", `[mcp_servers.rconsole]\nurl = "${base}"\nhttp_headers = { Authorization = "Bearer ${token}" }`],
            ["Anything else (stdio bridge)", `npx -y mcp-remote ${base} --header "Authorization: Bearer ${token}"`]]
          .map(([t, c]) => h("details", { class: "adv" }, h("summary", {}, t), h("pre", { class: "code" }, c),
                              h("button", { type: "button", class: "b", onclick: async () => { try { await navigator.clipboard.writeText(c); toast("copied", false); } catch (_) { toast("copy failed: select the text instead", true); } } }, "Copy"))));

      const showToken = (token, rec) => dialog({ ico: "check", title: "Token for " + rec.name, danger: false,
        body: "Copy it now. It is shown only once and cannot be recovered; if you lose it, revoke it and make another.",
        content: () => h("div", {}, h("input", { type: "text", readonly: "readonly", value: token, class: "tokenbox", onfocus: (e) => e.target.select() }),
                         h("button", { type: "button", class: "b solid", onclick: async () => { try { await navigator.clipboard.writeText(token); toast("copied", false); } catch (_) { toast("copy failed: select the text instead", true); } } }, "Copy token"),
                         h("p", { class: "hint" }, "Connect an agent:"), snippets(token)),
        actions: [{ label: "Done", cls: "solid", value: true }] });

      const newToken = async () => {
        const name = mk("", "for example: laptop-claude");
        const user = sel(userOpts, (d.users.find((u) => !u.admin) || d.users[0] || { name: "" }).name);
        const preset = sel(Object.entries(d.presets).map(([k, v]) => [k, v.split(":")[0]]), "read");
        const approval = sel([["exec", "Ask me before commands that change things (recommended)"], ["all", "Also ask before every file write"], ["off", "Never ask"]], "exec");
        const days = sel(d.ttl.map((n) => [String(n), n ? n + (n === 1 ? " day" : " days") : "Never expires"]), "30");
        const target = sel(targetOpts(user.value), "auto");
        const consoleBox = h("input", { type: "checkbox", id: "mcp-console" });
        const ips = mk("", "optional, for example 203.0.113.7 or 10.0.0.0/8");
        const rate = mk(60, "60");
        const presetHint = h("p", { class: "hint" }, d.presets.read);
        const riskHint = h("p", { class: "hint" });
        const upd = () => {
          presetHint.textContent = d.presets[preset.value];
          const u = d.users.find((x) => x.name === user.value) || { admin: false };
          const host = target.value === "host" || (target.value === "auto" && u.admin);
          riskHint.textContent = host ? "This token can run on the host, where the server's own files live. Prefer an account without admin rights: it stays inside its own VM." : "This token stays inside the account's own VM.";
        };
        user.addEventListener("change", () => { const keep = target.value; target.replaceChildren(...targetOpts(user.value).map(([v, l]) => h("option", { value: v }, l))); target.value = [...target.options].some((o) => o.value === keep) ? keep : "auto"; upd(); });
        for (const e of [preset, target]) e.addEventListener("change", upd);
        upd();
        const r = await dialog({ ico: "lock", title: "New agent token",
          content: () => h("div", { class: "form" },
            lab("Name", name, "Shown in the activity log."), lab("Acts as account", user, "The token can never do more than this account can."),
            lab("What it may do", preset, null), presetHint, lab("Approval", approval, "Approval is your defence if the agent is tricked by text it reads."),
            lab("Runs on", target), riskHint, lab("Lasts", days),
            h("label", { class: "check", for: "mcp-console" }, consoleBox, h("span", {}, "Also allow Rconsole commands (service, expose, vm ...)")),
            h("details", { class: "adv" }, h("summary", {}, "More limits"), lab("Only from these addresses", ips), lab("Calls per minute", rate))),
          actions: [{ label: "Cancel", value: null }, { label: "Create token", cls: "solid", value: true }] });
        if (!r) return;
        const body = { name: name.value.trim(), user: user.value, preset: preset.value, approval: approval.value, days: Number(days.value), target: target.value, console: consoleBox.checked, ips: ips.value, rate: Number(rate.value) || 60 };
        const risky = body.preset === "full" && body.approval === "off" && (body.target === "host" || (body.target === "auto" && (d.users.find((x) => x.name === body.user) || {}).admin));
        if (risky && !(await ask({ title: "Full access to the host with no approvals?", body: "Anyone who gets this token, or any text that tricks the agent, can run anything on the server. Choose approval 'exec' or an account with its own VM instead.", ok: "I understand, create it", danger: true }))) return;
        try {
          const resp = await api("/api/mcp/tokens", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
          const j = await resp.json();
          if (!j.ok) { toast(j.message || "could not create the token", true); return; }
          load();
          await showToken(j.token, j.record);
        } catch (e) { toast("request failed", true); }
      };

      const edit = async (t) => {
        const preset = sel(Object.entries(d.presets).map(([k, v]) => [k, v.split(":")[0]]), t.preset);
        const approval = sel([["exec", "Ask before commands that change things"], ["all", "Also ask before every file write"], ["off", "Never ask"]], t.approval);
        const days = sel([["", "Keep the current expiry"], ...d.ttl.map((n) => [String(n), n ? "Extend: " + n + " days from now" : "Never expires"])], "");
        const ips = mk((t.ips || []).join(" "), "any address"); const rate = mk(t.rate, "60");
        const consoleBox = h("input", { type: "checkbox", id: "mcp-c2" }); consoleBox.checked = !!t.console;
        const r = await dialog({ ico: "sliders", title: "Edit " + t.name,
          content: () => h("div", { class: "form" }, lab("What it may do", preset), lab("Approval", approval), lab("Expiry", days),
            h("label", { class: "check", for: "mcp-c2" }, consoleBox, h("span", {}, "Allow Rconsole commands (service, expose, vm ...)")),
            lab("Only from these addresses", ips), lab("Calls per minute", rate)),
          actions: [{ label: "Cancel", value: null }, { label: "Save", cls: "solid", value: true }] });
        if (r) act({ action: "mcp.token.update", id: t.id, preset: preset.value, approval: approval.value, console: consoleBox.checked, ips: ips.value, rate: Number(rate.value) || 60, days: days.value === "" ? undefined : Number(days.value) });
      };

      const power = h("label", { class: "switch-row" }, h("input", { type: "checkbox", role: "switch", checked: d.enabled ? "" : null, onchange: (e) => act({ action: "mcp.enable", enabled: e.target.checked }) }),
        h("span", {}, h("b", {}, d.enabled ? "MCP server is on" : "MCP server is off"), h("small", {}, d.enabled ? "Agents with a valid token can connect." : "Nothing can connect; /mcp answers 404.")));
      const head = h("div", { class: "card" }, h("h3", {}, "Connect an AI agent"),
        h("p", { class: "hint" }, "Claude app or claude.ai: Settings → Connectors → Add custom connector, URL ", h("code", {}, base), ". No token needed: Claude opens a page here where you sign in as an admin and approve. It then appears in the list below."),
        h("p", { class: "hint" }, "Claude Code, Codex, OpenCode and other MCP clients can run commands and edit files here, as an account you choose, with limits you set. Everything they do is listed below, and anything that changes something can wait for your approval."),
        h("div", { class: "kv" }, h("span", {}, "Address"), h("code", {}, base)), power,
        h("div", { class: "prov-actions" }, h("button", { type: "button", class: "b solid", onclick: newToken }, "New token"),
          d.tokens.length ? h("button", { type: "button", class: "link danger", onclick: () => act({ action: "mcp.revoke_all" }, { confirm: { title: "Revoke every token?", body: "All agents are cut off at once.", ok: "Revoke all" } }) }, "Revoke all") : null));

      const pend = d.pending.length ? h("div", { class: "card warnbox" }, h("h3", {}, `Waiting for your approval (${d.pending.length})`),
        h("p", { class: "hint" }, "Nothing has run. Approve only what you recognise; an approval is for this one call."),
        ...d.pending.map((p) => h("div", { class: "pend" }, h("div", {}, h("b", {}, p.token), " (", p.user, ") ", h("span", { class: "dim" }, agoTs(p.created))),
          h("pre", { class: "code" }, p.tool + ": " + p.summary),
          h("div", { class: "prov-actions" }, h("button", { type: "button", class: "b solid", onclick: () => act({ action: "mcp.approve", pid: p.id }) }, "Approve"),
            h("button", { type: "button", class: "b", onclick: () => act({ action: "mcp.deny", pid: p.id }) }, "Deny"))))) : null;

      const rows = d.tokens.map((t) => {
        const st = !t.user_ok ? h("span", { class: "pill bad" }, "account gone") : t.expired ? h("span", { class: "pill bad" }, "expired") : t.enabled ? h("span", { class: "pill ok" }, "on") : h("span", { class: "pill" }, "off");
        return h("tr", {}, td(h("div", {}, h("b", {}, t.name), t.oauth ? h("span", { class: "pill" }, "sign-in: " + t.oauth) : null, h("div", { class: "dim" }, t.oauth ? "renews itself" : t.hint)), ""), td(t.user), td(t.preset + (t.console ? " + commands" : "")),
          td(t.approval), td(riskChip(t.risk)), td(st), td(t.expires ? new Date(t.expires * 1000).toLocaleDateString() : "never"), td(t.calls ? when(t.last_used) + (t.last_ip ? " from " + t.last_ip : "") : "never used"),
          td(h("div", { class: "row-actions" }, btn("Edit", () => edit(t)), btn(t.enabled ? "Turn off" : "Turn on", () => act({ action: "mcp.token.update", id: t.id, enabled: !t.enabled })),
            btn("Revoke", () => act({ action: "mcp.token.revoke", id: t.id }, { confirm: { title: "Revoke " + t.name + "?", body: "The agent using it is cut off at once.", ok: "Revoke" } }), "danger"))));
      });
      const tokens = h("div", { class: "card" }, h("h3", {}, "Tokens"),
        table(["Name", "Account", "May do", "Approval", "Risk", "State", "Expires", "Last used", ""], rows, "No tokens yet. Make one to let an agent in."));

      const recent = h("div", { class: "card" }, h("h3", {}, "Latest calls"),
        table(["When", "Token", "Tool", "What", "Result"], d.recent.map((e) => h("tr", {}, td(agoTs(e.t)), td(e.token), td(e.tool), td(h("code", {}, e.summary)),
          td(h("span", { class: "pill " + (e.ok ? "ok" : (e.note === "waiting" ? "warn" : "bad")) }, e.ok ? "ok" + (e.note === "approved" ? " (approved)" : "") : (e.note || "failed"))))), "No calls yet."));

      const how = h("details", { class: "card adv" }, h("summary", {}, "How this stays safe"),
        h("ul", { class: "hint" },
          h("li", {}, "Off until you switch it on; tokens only (never in a URL); each is random, stored hashed and shown once."),
          h("li", {}, "A token acts as one account and no more. A normal account stays inside its own VM; an admin token can reach the host."),
          h("li", {}, "Read-only commands run at once; anything that changes things waits for you (unless you chose Never ask)."),
          h("li", {}, "Reading the server's secret files, destructive host commands, and managing tokens, users or updates are blocked for every token."),
          h("li", {}, "Text an agent reads (web pages, files) can try to steer it. Approval is the defence that does not rely on the agent resisting.")));
      const keep = d.backup ? null : h("div", { class: "alert" }, h("span", { class: "ai" }, icon("alert")),
        h("span", {}, "Backups are not set up, so on a host whose disk is wiped on restart (Render free) tokens disappear and agents lose access. Set up backups (", h("code", {}, "sudo backup"), ") and tokens are saved to your repo at once, every time you change one."));
      return [keep, head, pend, tokens, recent, how];
    },

    // ------------------------------------------------------------ AI agent
    async agent(d) {
      const sig = JSON.stringify([d.default, d.options, d.providers.map((p) => [p.id, p.usable, p.has_key, p.key_source, p.base, p.model, p.enabled, p.saved])]);
      if (cacheV.agent && cacheV.agentSig === sig) return cacheV.agent;
      cacheV.agentSig = sig;
      const mk = (type, val, ph) => h("input", { type, value: val == null ? "" : String(val), placeholder: ph || "", autocomplete: type === "password" ? "new-password" : "off", spellcheck: "false", autocapitalize: "none" });
      const area = (val, ph) => { const t = h("textarea", { rows: 3, placeholder: ph || "", spellcheck: "false" }); t.value = val || ""; return t; };
      const lab = (label, ctl, hint, extra) => h("div", { class: "field" }, h("div", { class: "field-top" }, h("label", {}, label), extra || null), ctl, hint ? h("p", { class: "hint" }, hint) : null);
      const ready = d.providers.filter((p) => p.usable);
      const def = d.providers.find((p) => p.id === d.default) || ready[0];
      const tiles = h("div", { class: "tiles" },
        h("div", { class: "tile" }, h("div", { class: "k" }, "Providers ready"), h("div", { class: "v" }, String(ready.length)), h("div", { class: "s" }, ready.length ? ready.map((p) => p.name).slice(0, 3).join(", ") : "add a key below")),
        h("div", { class: "tile" }, h("div", { class: "k" }, "Default model"), h("div", { class: "v", style: "font-size:16px;word-break:break-all" }, def ? def.model : "none"), h("div", { class: "s" }, def ? def.name : "no provider yet")),
        h("div", { class: "tile" }, h("div", { class: "k" }, "Chats saved"), h("div", { class: "v" }, String(d.chats)), h("div", { class: "s" }, d.active ? d.active + " running now" : "none running")));

      const provCard = (p) => {
        const key = mk("password", "", p.has_key ? (p.key_source === "dashboard" ? "Saved. Type to replace" : `Using ${p.key_env} from the ${p.key_source}. Type to override`) : (p.needs_key ? "Paste your API key" : "No key needed"));
        const base = mk("text", p.base, "https://api.example.com/v1");
        const model = mk("text", p.model, "model id");
        const ctxIn = mk("number", p.context || "", "automatic"); const maxIn = mk("number", p.max_tokens || "", "provider default");
        const hdr = area(Object.keys(p.headers || {}).length ? JSON.stringify(p.headers, null, 1) : "", '{"X-Header": "value"}');
        const body = area(Object.keys(p.extra_body || {}).length ? JSON.stringify(p.extra_body, null, 1) : "", '{"provider": {"order": ["Together"]}}');
        const en = h("input", { type: "checkbox", id: "en-" + p.id }); en.checked = p.enabled;
        const status = p.id === d.default && p.usable ? h("span", { class: "chip ok" }, icon("check"), "Default") : (p.usable ? h("span", { class: "chip ok" }, "Ready") : (p.has_key && !p.enabled ? h("span", { class: "chip" }, "Off") : h("span", { class: "chip" }, p.needs_key ? "Needs a key" : "Not added")));
        const save = () => {
          const b = { action: "agent.save", id: p.id, base: base.value.trim(), model: model.value.trim(), enabled: en.checked, context: ctxIn.value || 0, max_tokens: maxIn.value || 0, headers: hdr.value.trim(), extra_body: body.value.trim() };
          if (key.value.trim()) b.api_key = key.value.trim();
          if (p.custom) { b.kind = p.kind; b.name = p.name; b.needs_key = p.needs_key; }
          return act(b);
        };
        const browse = async () => {
          const m = await pickModel({ id: p.id, name: p.name, base: base.value.trim() !== p.base ? base.value.trim() : "", apiKey: key.value.trim(), current: model.value.trim() });
          if (m) { model.value = m; model.dispatchEvent(new Event("input", { bubbles: true })); toast("Model set to " + m + ". Press Save to keep it.", false); }
        };
        const advanced = h("details", { class: "adv" }, h("summary", {}, "Advanced"),
          lab("Context window (tokens)", ctxIn, "Used to decide when to summarise a long chat. Leave empty to guess from the model name."),
          lab("Max output tokens", maxIn, "Empty uses the provider's default."),
          lab("Extra request headers", hdr, "JSON. Rarely needed (for example routing headers)."),
          lab("Extra request body", body, "JSON merged into every request, for example OpenRouter provider routing or a reasoning setting."),
          h("label", { class: "check", for: "en-" + p.id }, en, h("span", {}, "Enabled")));
        const actions = h("div", { class: "prov-actions" },
          h("button", { type: "button", class: "b solid", onclick: save }, "Save"),
          h("button", { type: "button", class: "b", onclick: async () => { if (key.value.trim() || base.value.trim() !== p.base || model.value.trim() !== p.model) { if (!(await save())) return; } act({ action: "agent.test", id: p.id }, { refresh: false }); } }, "Test"),
          p.usable && p.id !== d.default ? h("button", { type: "button", class: "b", onclick: () => act({ action: "agent.default", id: p.id }) }, "Make default") : null,
          p.has_key && p.key_source === "dashboard" ? h("button", { type: "button", class: "link danger", onclick: () => act({ action: "agent.save", id: p.id, clear_key: true }, { confirm: { title: "Remove the saved key?", body: "The agent stops using " + p.name + " until a key is added again.", ok: "Remove" } }) }, "Remove key") : null,
          p.saved ? h("button", { type: "button", class: "link danger", onclick: () => act({ action: "agent.remove", id: p.id }, { confirm: { title: "Remove " + p.name + "?", body: p.custom ? "This provider is deleted." : "Its saved key and settings are deleted. The built-in entry stays.", ok: "Remove" } }) }, p.custom ? "Delete" : "Reset") : null);
        const envs = p.env && p.env.length ? h("p", { class: "hint" }, "Also read from: " + p.env.join(", ") + ". Set one with ", h("code", {}, "sudo env set " + p.env[0] + "=…"), " in the console.") : null;
        return h("details", { class: "card prov", open: p.usable ? null : (p.has_key ? "" : null) },
          h("summary", { class: "prov-head" }, h("b", {}, p.name), status, h("span", { class: "sp" }), h("span", { class: "dim" }, p.model)),
          p.note ? h("p", { class: "hint" }, p.note) : null,
          lab("API key", key, p.needs_key ? "Stored on this server. It is never shown again and never sent to your browser." : "Only needed if the server asks for one.",
            p.has_key ? h("span", { class: "chip ok" }, icon("check"), p.key_source === "dashboard" ? "Saved" : "From " + p.key_source) : h("span", { class: "chip" }, "Not set")),
          lab("Server address", base, "The OpenAI-compatible base URL (it ends in /v1 for most providers)."),
          lab("Model", h("div", { class: "mp-field" }, model, h("button", { type: "button", class: "b", onclick: browse }, icon("search", "sm"), "Browse")), "Pick from the provider's list with Browse, or type any model id it offers."),
          advanced, envs, actions);
      };

      // add your own provider
      const nName = mk("text", "", "My server"), nId = mk("text", "", "myserver"), nBase = mk("text", "", "https://my-server.example/v1"), nKey = mk("password", "", "API key (leave empty if none)"), nModel = mk("text", "", "model id");
      const nKind = h("select", {}, h("option", { value: "openai" }, "OpenAI-compatible (most servers)"), h("option", { value: "anthropic" }, "Anthropic (Claude API)"));
      const addCard = h("details", { class: "card prov" }, h("summary", { class: "prov-head" }, h("b", {}, "Add your own provider"), h("span", { class: "sp" }), h("span", { class: "dim" }, "any OpenAI-compatible server")),
        h("p", { class: "hint" }, "vLLM, LiteLLM, a self-hosted gateway, Azure-style proxies, or any service that speaks the OpenAI chat API."),
        lab("Name", nName), lab("Short id", nId, "Letters, digits, - and _ only."), lab("Server address", nBase), lab("API format", nKind), lab("API key", nKey), lab("Default model", nModel),
        h("div", { class: "prov-actions" }, h("button", { type: "button", class: "b solid", onclick: () => {
          const id = (nId.value || nName.value).toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "");
          const b = { action: "agent.save", id, name: nName.value.trim() || id, kind: nKind.value, base: nBase.value.trim(), model: nModel.value.trim(), needs_key: !!nKey.value.trim() };
          if (nKey.value.trim()) b.api_key = nKey.value.trim();
          act(b);
        } }, "Add provider")));

      // global options
      const o = d.options;
      const modeSel = h("select", {}, d.modes.map((m) => { const op = h("option", { value: m.id }, m.id + " — " + m.help); if (m.id === o.mode) op.selected = true; return op; }));
      const steps = mk("number", o.max_steps), runs = mk("number", o.max_runs), comp = mk("number", o.compact_pct), tmo = mk("number", o.bash_timeout);
      const inst = area(o.instructions, "Always answer in English. Prefer small changes. Run the tests before you finish.");
      inst.rows = 5;
      const optCard = h("div", { class: "card" }, h("h3", {}, "Agent behaviour"),
        lab("Starting mode for new chats", modeSel, "Ask: asks before edits and commands. Edit: edits freely, asks before commands. Auto: never asks. Plan: read-only."),
        lab("Steps per message", steps, "How many model calls one message may use before it stops (5 to 200)."),
        lab("Chats running at once", runs, "Each running chat uses a thread and memory. Keep it low on a small server (1 to 8)."),
        lab("Summarise a chat at (% of the model's window)", comp, "Older tool output is trimmed earlier. This is when the whole earlier chat is summarised (40 to 95)."),
        lab("Command time limit (seconds)", tmo, "A command is stopped after this long unless the agent asks for more (10 to 900)."),
        lab("Standing instructions", inst, "Added to every chat on top of a project's AGENTS.md. Up to 8,000 characters."),
        h("div", { style: "margin-top:14px" }, h("button", { type: "button", class: "b solid lg", onclick: () => act({ action: "agent.options", mode: modeSel.value, max_steps: steps.value, max_runs: runs.value, compact_pct: comp.value, bash_timeout: tmo.value, instructions: inst.value }) }, "Save options")));

      const head = h("div", { class: "page-head" }, h("h2", {}, "AI agent"),
        h("p", {}, "Connect the AI providers the built-in agent may use. Keys stay on this server. Then open the agent from the console with ", h("code", {}, "sudo agent"), " or the button below."),
        h("div", { style: "margin-top:8px" }, h("button", { type: "button", class: "b solid lg", onclick: () => { location.href = "/agent"; } }, "Open the agent")));
      cacheV.agent = [h("div", { style: "display:flex;flex-direction:column;gap:12px" }, head, tiles,
        h("div", { class: "ag-provs" }, d.providers.filter((p) => p.usable || p.has_key || p.saved).map(provCard)),
        h("h3", { class: "ag-sub" }, "More providers"),
        h("div", { class: "ag-provs" }, d.providers.filter((p) => !(p.usable || p.has_key || p.saved)).map(provCard)), addCard, optCard)];
      return cacheV.agent;
    },

    // ------------------------------------------------------------ Settings
    async settings(d) {
      const sig = JSON.stringify(d.restart_needed);
      if (cacheV.settings && cacheV.settingsVer === sig) return cacheV.settings;
      cacheV.settingsVer = sig;
      const fields = [];
      const fmtVal = (s, v) => (s.kind === "bool" ? (v === "1" ? "On" : "Off") : (v === "" || v == null ? "the built-in default" : v + (s.unit ? " " + s.unit : "")));
      const out = [h("div", { class: "page-head" }, h("h2", {}, "Settings"),
        h("p", {}, "Every option of this console, in one place. Changes are saved on this server and apply right away unless marked “Restart to apply”."))];
      if (d.restart_needed.length) out.push(h("div", { class: "alert" }, h("span", { class: "ai" }, icon("refresh")),
        h("div", { style: "flex:1" }, h("b", {}, "Restart needed"), h("div", { class: "hint" }, "These saved changes apply after a restart: " + d.restart_needed.join(", ") + ".")),
        h("button", { type: "button", class: "b danger", onclick: () => act({ action: "server.restart" }, { confirm: { title: "Restart the server?", body: "The console and your services restart. The page reconnects in a few seconds.", ok: "Restart now" } }) }, "Restart now")));

      const dirtyInfo = () => {
        const n = fields.filter((f) => f.dirty()).length;
        for (const f of fields) f.node.classList.toggle("changed", f.dirty());
        saveBar.update(n);
      };
      const buildField = (s) => {
        let get, set, ctl, dirty;
        const orig = s.kind === "secret" ? "" : s.value;
        const node = h("div", { class: "field" + (s.kind === "bool" ? " switchrow" : "") });
        const chips = [];
        if (!s.live) chips.push(h("span", { class: "chip warn", title: "Takes effect after a restart" }, icon("refresh"), "Restart to apply"));
        if (s.source === "dashboard") chips.push(h("span", { class: "chip info" }, "Set here"));
        else if (s.source === "environment") chips.push(h("span", { class: "chip" }, "From environment"));
        const help = s.help ? h("p", { class: "hint" }, s.help) : null;
        if (s.kind === "bool") {
          const sw = h("button", { type: "button", class: "switch", role: "switch", "aria-checked": String(orig === "1"), "aria-label": s.label });
          const flip = () => { sw.setAttribute("aria-checked", String(sw.getAttribute("aria-checked") !== "true")); dirtyInfo(); };
          sw.onclick = (e) => { e.stopPropagation(); flip(); };
          node.addEventListener("click", (e) => { if (!e.target.closest("button, a")) flip(); });
          get = () => (sw.getAttribute("aria-checked") === "true" ? "1" : "0");
          set = (v) => sw.setAttribute("aria-checked", String(v === "1"));
          node.append(h("div", { class: "grow" }, h("div", { class: "field-top" }, h("span", { class: "field-label" }, s.label), chips), help), sw);
        } else {
          let el;
          if (s.kind === "choice" && s.choices.length <= 3) {
            el = h("div", { class: "seg", role: "radiogroup", "aria-label": s.label });
            let cur = orig;
            for (const c of s.choices) el.append(h("button", { type: "button", role: "radio", "data-v": c, onclick: () => { cur = c; sync(); dirtyInfo(); } }, c));
            const sync = () => { for (const b of el.children) b.setAttribute("aria-checked", String(b.dataset.v === cur)); };
            sync(); get = () => cur; set = (v) => { cur = v; sync(); };
          } else if (s.kind === "choice") {
            el = h("select", { "aria-label": s.label }, s.choices.map((c) => h("option", { value: c }, c))); el.value = orig;
            el.addEventListener("change", dirtyInfo); get = () => el.value; set = (v) => { el.value = v; };
          } else {
            const input = h("input", { type: s.kind === "secret" ? "password" : s.kind === "int" ? "number" : "text", "aria-label": s.label, autocomplete: s.kind === "secret" ? "new-password" : "off",
              spellcheck: "false", autocapitalize: "none", inputmode: s.kind === "int" ? "numeric" : null, min: s.min, max: s.max, value: orig,
              placeholder: s.kind === "secret" ? (s.set ? "Saved. Type to replace" : "Not set") : (s.placeholder || "") });
            input.addEventListener("input", dirtyInfo);
            el = (s.kind === "int" && s.unit) ? h("div", { class: "input-wrap" }, input, h("span", { class: "unit" }, s.unit)) : input;
            if (s.kind === "int" && s.unit) input.classList.add("has-unit");
            get = () => input.value; set = (v) => { input.value = v; };
          }
          const top = h("div", { class: "field-top" }, h("label", {}, s.label), s.kind === "secret" ? h("span", { class: "chip " + (s.set ? "ok" : "") }, s.set ? [icon("check"), "Saved"] : "Not set") : null, chips);
          node.append(top, el); if (help) node.append(help);
          if (s.kind === "int" && (s.min != null || s.max != null)) node.append(h("p", { class: "hint" }, `Between ${s.min} and ${s.max}${s.unit ? " " + s.unit : ""}.`));
        }
        const foot = [];
        if (s.source === "dashboard") foot.push(h("button", { type: "button", class: "link", onclick: () => { cacheV.settings = null; act({ action: "settings.reset", names: [s.env] }); } }, `Reset to ${fmtVal(s, s.fallback)}`));
        if (s.kind === "secret" && s.set) foot.push(h("button", { type: "button", class: "link danger", onclick: async () => {
          if (await ask({ title: `Remove ${s.label.toLowerCase()}?`, body: "It is deleted from this server's settings.", ok: "Remove" })) { cacheV.settings = null; act({ action: "settings.save", changes: { [s.env]: "" } }); } } }, "Remove saved value"));
        if (foot.length) (s.kind === "bool" ? node.querySelector(".grow") : node).append(h("div", { class: "field-foot" }, foot));
        dirty = () => (s.kind === "secret" ? get() !== "" : get() !== orig);
        const f = { s, node, get, set, orig, dirty, text: (s.label + " " + (s.help || "") + " " + s.env).toLowerCase() };
        fields.push(f);
        return f;
      };

      // the sticky save bar, shared by every group
      const saveBar = (() => {
        const bar = document.getElementById("dsave") || document.body.appendChild(h("div", { id: "dsave", role: "region", "aria-label": "Unsaved changes" }));
        const msg = h("div", { class: "msg" }), n = { v: 0 };
        const discard = h("button", { type: "button", class: "b ghost", onclick: () => { for (const f of fields) { if (f.dirty()) f.set(f.s.kind === "secret" ? "" : f.orig); } dirtyInfo(); } }, "Discard");
        const save = h("button", { type: "button", class: "b solid", onclick: async () => {
          const changes = {}, bad = [];
          for (const f of fields) {
            if (!f.dirty()) continue;
            const v = f.get();
            if (f.s.kind === "int") { const x = Number(v); if (v === "" || !Number.isInteger(x) || (f.s.min != null && x < f.s.min) || (f.s.max != null && x > f.s.max)) { bad.push(f.s.label); continue; } }
            changes[f.s.env] = v;
          }
          if (bad.length) { toast(`Check: ${bad.slice(0, 3).join(", ")}`, true); return; }
          cacheV.settings = null;
          const ok = await act({ action: "settings.save", changes });
          if (!ok) { cacheV.settings = null; }
        } }, "Save changes");
        bar.replaceChildren(h("div", { class: "bar-in" }, msg, discard, save));
        const api_ = { update(count) { n.v = count; msg.replaceChildren(`${count} unsaved change${count === 1 ? "" : "s"}`, h("small", {}, "Saved on this server")); api_.sync(); },
          sync() { bar.classList.toggle("show", tab === "settings" && n.v > 0); } };
        window.__saveBarSync = api_.sync;
        return api_;
      })();

      // search
      const groupsEl = [];
      const search = h("input", { type: "search", placeholder: "Search settings", "aria-label": "Search settings", autocomplete: "off", spellcheck: "false" });
      const empty = h("div", { class: "card empty", hidden: true }, "No setting matches your search.");
      search.addEventListener("input", () => {
        const q = search.value.trim().toLowerCase(); let any = false;
        for (const g of groupsEl) {
          let vis = 0;
          for (const f of g.fields) { const show = !q || f.text.includes(q); f.node.classList.toggle("hidden", !show); if (show) vis++; }
          g.el.hidden = vis === 0; if (q && vis) g.el.open = true; any = any || vis > 0;
        }
        empty.hidden = any || !q;
      });
      out.push(h("div", { class: "searchbox" }, icon("search"), search));

      const gIcons = { storage: "cloud", backup: "lock", server: "server", login: "users", systems: "box", services: "refresh", files: "folder", keepalive: "pulse", update: "download" };
      d.groups.forEach((g, i) => {
        const fs = g.settings.map(buildField);
        const body = h("div", { class: "g-body cols" }, fs.map((f) => f.node));
        const el = h("details", { class: "group" }, h("summary", {}, h("span", { class: "g-ico" }, icon(gIcons[g.key] || "sliders")),
          h("span", { class: "g-txt" }, h("div", { class: "g-title" }, g.title), h("div", { class: "g-blurb" }, g.blurb)), h("span", { class: "g-chev" }, icon("chevron"))), body);
        if (i === 0) el.open = true;
        groupsEl.push({ el, fields: fs });
        out.push(el);
      });
      out.push(empty);
      out.push(h("details", { class: "group" }, h("summary", {}, h("span", { class: "g-ico" }, icon("lock")),
        h("span", { class: "g-txt" }, h("div", { class: "g-title" }, "Fixed settings"), h("div", { class: "g-blurb" }, "Protected on purpose; set them as environment variables.")), h("span", { class: "g-chev" }, icon("chevron"))),
        h("div", { class: "g-body" }, d.read_only.map((r) => h("div", { class: "field" }, h("div", { class: "field-top" }, h("label", {}, r.env)), h("p", { class: "hint" }, r.why))))));
      cacheV.settings = out;
      return out;
    },

    async health(d) {
      const kv = (o) => h("dl", { class: "kv" }, Object.entries(o).flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v == null || v === "" ? "-" : String(v))]));
      const s = d.server, b = d.backup || {}, k = d.keepalive || {}, u = d.update || {};
      const when = (t) => (t ? ago(t) : "never");
      return [h("div", { class: "dgrid" },
        h("div", { class: "card" }, h("h3", {}, "Server"), kv({ Version: s.version, Host: s.host, Python: s.python, System: s.platform, CPUs: s.cpus, PID: s.pid,
          Threads: s.threads, Uptime: dur(s.uptime), "Data dir": s.data_dir, "Account limit": s.max_users, "Sample every": s.metrics_interval + " s" })),
        h("div", { class: "card" }, h("h3", {}, "Backups ", h("span", { class: "sp" }),
          b.configured ? btn("Back up now", () => act({ action: "backup.now" })) : null),
          kv({ Configured: b.configured ? "yes" : "no", Target: b.target, Encrypted: b.encrypted ? "yes" : "no", Interval: b.interval ? dur(b.interval) : "",
            "Last backup": when(b.last_time), "Last result": b.last_error ? "failed: " + b.last_error : b.last_time ? "ok" : "-",
            Problems: (b.problems || []).join("; ") || "none" })),
        h("div", { class: "card" }, h("h3", {}, "Keep-alive"), kv({ Enabled: k.enabled ? "yes" : "no", Interval: k.interval ? dur(k.interval) : "",
          Targets: (k.targets || []).join(", "), "Last ping": when(k.last && k.last.last_time), "Pings": k.last && k.last.pings, Failures: k.last && k.last.failures })),
        h("div", { class: "card" }, h("h3", {}, "Updates"), kv({ Installed: u.version, "Update running": u.updating ? "yes: " + u.stage : "no",
          "Last update": u.last ? `${u.last.from || "?"} → ${u.last.to || "?"} (${u.last.ok ? "ok" : "failed"}) ${when(u.last.at)}` : "none", Error: u.error })))];
    },
  };


  // ---------------------------------------------------------------- Account (everyone) and the normal user's own views
  async function changePassword(form, status) {
    const f = form.elements, min = (cacheV.minPassword || 4);
    const say = (msg, bad) => { status.textContent = msg; status.className = "form-status " + (bad ? "bad" : "ok"); toast(msg, bad); };
    if (!f.current.value) return say("Enter your current password", true);
    if (f.password.value.length < min) return say(`The new password needs at least ${min} characters`, true);
    if (f.password.value !== f.confirm.value) return say("The new passwords do not match", true);
    const submit = form.querySelector("button[type=submit]");
    submit.disabled = true;
    try {
      const r = await api("/api/dashboard/password", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ current: f.current.value, password: f.password.value, confirm: f.confirm.value }) });
      const d = await r.json();
      say(d.message || (d.ok ? "Password changed" : "Failed"), !d.ok);
      if (d.ok) form.reset();
    } catch (e) { say("Request failed", true); }
    finally { submit.disabled = false; }
  }

  async function accountView(d) {
    if (cacheV.account) return cacheV.account;            // built once so a half-typed form is never redrawn
    const a = d.account;
    cacheV.minPassword = a.min_password;
    const kv = (o) => h("dl", { class: "kv" }, Object.entries(o).flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v == null || v === "" ? "-" : String(v))]));
    const status = h("div", { class: "form-status", role: "status" }, "");
    const field = (id, label, ac, hint) => h("div", { class: "field" }, h("div", { class: "field-top" }, h("label", { for: "pw-" + id }, label)),
      h("input", { id: "pw-" + id, name: id, type: "password", autocomplete: ac, required: true }), hint ? h("p", { class: "hint" }, hint) : null);
    const form = h("form", { class: "pwform", novalidate: true, onsubmit: (e) => { e.preventDefault(); changePassword(form, status); } },
      field("current", "Current password", "current-password"),
      field("password", "New password", "new-password", `At least ${a.min_password} characters.`),
      field("confirm", "Repeat the new password", "new-password"),
      h("div", { class: "form-actions" }, h("button", { class: "b solid", type: "submit" }, "Change password"), status));
    cacheV.account = [h("div", { class: "dgrid" },
      h("div", { class: "card" }, h("h3", {}, "Your account"), kv({ Username: a.name, Role: a.admin ? "admin" : "normal user",
        "Host shell": a.admin || a.host_access ? "allowed" : "not allowed", "Last active": a.last_seen ? ago(a.last_seen) : "now" }),
        h("p", { class: "hint" }, "The same change as the `sudo cpass` command in the console.")),
      h("div", { class: "card" }, h("h3", {}, "Change password"), form))];
    return cacheV.account;
  }

  const USER_VIEWS = {
    async overview(d) {
      const k = d.counts, out = [];
      const alerts = d.alerts.length ? d.alerts : [{ level: "ok", text: "Everything of yours looks healthy." }];
      out.push(h("div", { class: "alerts" }, alerts.map((a) => h("div", { class: "alert " + a.level }, h("span", { class: "ai", "aria-hidden": "true" }, { ok: "✓", info: "ℹ" }[a.level] || "⚠"), h("span", {}, a.text)))));
      out.push(h("div", { class: "dgrid small" },
        meter("Services", `${k.services_running}/${k.services}`, "running / defined", null),
        meter("Apps", `${k.apps}`, "published ports", null),
        meter("Systems", `${k.systems}`, "Linux systems", null),
        meter("Jobs", `${k.jobs_running}`, "running", null),
        meter("Terminals", `${k.terminals}`, "open shells", null),
        meter("Server", dur(d.server.uptime), `v${d.server.version} · ${d.server.host}`, null)));
      out.push(h("h2", { class: "sec" }, "Your services"));
      out.push(table(["Name", "State", "Uptime", "Where"], d.services.map((s) => h("tr", {}, td(s.name), td(statePill(s.state)),
        td(s.state === "running" ? dur(s.uptime) : "-"), td(s.target))), "You have no services. Create one with the `service` command."));
      out.push(h("h2", { class: "sec" }, "Your systems"));
      out.push(table(["System", "State", "#Processes"], d.systems.map((v) => h("tr", {}, td([v.distro, v.version ? " " + v.version : ""]),
        td(statePill(v.state)), td(v.proc_count, "num"))), "No Linux systems installed. Try `vm install debian`."));
      return out;
    },

    async services(d) {
      return [table(["Name", "State", "Uptime", "#Restarts", "Where", "Command", ""], d.services.map((s) => h("tr", {},
        td(s.name), td([statePill(s.state), s.last_error ? h("div", { class: "sub" }, s.last_error) : null]),
        td(s.state === "running" ? dur(s.uptime) : "-"), td(s.restarts, "num"), td(s.target), td(s.cmd, "cmd"),
        td(btn("Logs", () => showLog("service", "", s.name, `service ${s.name}`))))),
        "You have no services. Create one with the `service` command; it keeps your bot or worker running."),
        h("p", { class: "hint" }, "Start, stop and restart services from the console with the `service` command.")];
    },

    async apps(d) {
      return [...(await appsSection()), h("h2", { class: "sec" }, "Your published ports ", h("small", {}, "expose <port> <name>")),
        table(["Name", "Port", "Access", "State"], d.exposures.map((e) => h("tr", {},
          td(h("a", { href: `/${e.name}/`, target: "_blank", rel: "noopener", style: "color:var(--blue)" }, `/${e.name}/`)), td(e.port, "num"),
          td(h("span", { class: "pill " + (e.public ? "warn" : "") }, e.public ? "public" : "login required")),
          td(h("span", { class: "pill " + (e.listening ? "ok" : "bad") }, e.listening ? "listening" : "nothing listening")))), "You have not published any port."),
        h("h2", { class: "sec" }, "Your hosted apps"),
        table(["Folder", "Port", "State", "PID"], d.hosted.map((a) => h("tr", {}, td(a.folder), td(a.port, "num"),
          td(statePill(a.alive ? "running" : "stopped")), td(a.pid || "-", "num"))), "No hosted apps.")];
    },

    async systems(d) {
      return [h("h2", { class: "sec" }, "Your Linux systems"),
        table(["System", "State", "#Processes", ""], d.systems.map((v) => h("tr", {},
          td([v.distro, v.version ? " " + v.version : ""]), td([statePill(v.state), v.message ? h("div", { class: "sub" }, v.message) : null]),
          td(v.proc_count, "num"), td(v.proc_count ? btn("Processes", () => showVmProcs(v, true)) : ""))), "No systems installed. Try `vm install debian` in the console."),
        ...portsSection(d.systems, false), ...copiesSection(d, false)];
    },

    async processes(d) {
      return [h("h2", { class: "sec" }, "Your jobs ", h("small", {}, "background commands")),
        table(["Job", "State", "Runtime", "PID", "Where", "Command", ""], d.jobs.map((j) => h("tr", {},
          td("%" + j.jid), td(statePill(j.alive ? "running" : "stopped")), td(dur(j.runtime)), td(j.pid || "-", "num"), td(j.vm || "host"), td(j.cmd, "cmd"),
          td(btn("Output", () => showLog("job", j.owner, String(j.jid), `job %${j.jid}`))))), "You have no jobs."),
        h("h2", { class: "sec" }, "Your terminals"),
        table(["Tab", "Where", "Command", "PID"], d.terminals.map((t) => h("tr", {}, td(t.tab), td(t.vm || "host"), td(t.cmd || "shell", "cmd"), td(t.pid || "-", "num"))),
          "No open terminals."),
        h("h2", { class: "sec" }, "Your services"),
        table(["Name", "State", "Uptime", "Command"], d.services.map((s) => h("tr", {}, td(s.name), td(statePill(s.state)), td(s.state === "running" ? dur(s.uptime) : "-"), td(s.cmd, "cmd"))),
          "You have no services.")];
    },
    account: accountView,
  };

  VIEWS.account = accountView;
  const V = ADMIN ? VIEWS : USER_VIEWS;


  // ---------------------------------------------------------------- Active ports + snapshots (Systems page)
  const agoTs = (ts) => (ts ? dur(Math.max(0, Date.now() / 1000 - ts)) + " ago" : "");
  async function togglePort(v, p, on) {
    try {
      const r = await api("/api/vm/ports", { method: "POST", headers: { "Content-Type": "application/json" },
                                              body: JSON.stringify({ owner: v.owner, vm: v.vm, port: p.port, on }) });
      const d = await r.json();
      toast(d.message || d.error || (d.ok ? "done" : "failed"), !d.ok);
    } catch (e) { toast("request failed", true); }
    load();
  }
  function portsSection(systems, withOwner) {
    const rows = [];
    for (const v of systems) for (const p of v.ports || []) {
      const sw = h("button", { type: "button", class: "switch", role: "switch", "aria-checked": String(!!p.exposed),
        "aria-label": `Open port ${p.port} in the proxy`, disabled: !p.proxyable && !p.exposed ? true : null, title: p.why || "" });
      sw.onclick = () => togglePort(v, p, sw.getAttribute("aria-checked") !== "true");
      rows.push(h("tr", {}, withOwner ? td(v.owner) : null, td(v.vm), td(p.port, "num"), td(p.addr), td(p.cmd || "-", "cmd"),
        td(p.exposed ? h("a", { href: `/${p.exposed}/`, target: "_blank", rel: "noopener", style: "color:var(--blue)" }, `/${p.exposed}/ ↗`)
                     : h("span", { class: "sub" }, p.why || "not published")), td(sw)));
    }
    const head = (withOwner ? ["Owner"] : []).concat(["System", "#Port", "Address", "Program", "Proxy", "Open in Proxy"]);
    return [h("h2", { class: "sec" }, "Active ports ", h("small", {}, "every TCP port a system is listening on")),
      table(head, rows,
        "Nothing is listening. Start a server inside a system (e.g. python -m http.server 8000) and it appears here.")];
  }
  function copiesSection(d, withOwner) {
    const snaps = [];
    for (const v of d.systems) for (const s of v.snapshots || [])
      snaps.push(h("tr", {}, withOwner ? td(v.owner) : null, td(v.vm), td(s.name), td(bytes(s.bytes), "num"), td(agoTs(s.created)), td(s.note || "")));
    const tpl = (d.templates || []).map((t) => h("tr", {}, td(t.name), td(t.label || t.distro), td((t.setups || []).join(", ") || "-"),
      td(bytes(t.bytes || 0), "num"), td(t.shared ? "shared" : "yours"), td(t.description || "")));
    return [h("h2", { class: "sec" }, "Snapshots ", h("small", {}, "vm snapshot create / restore / delete")),
      table((withOwner ? ["Owner"] : []).concat(["System", "Name", "#Size", "Taken", "Note"]), snaps, "No snapshots yet. `vm snapshot create` in the console saves one."),
      h("h2", { class: "sec" }, "Templates ", h("small", {}, "vm template save / bake / use")),
      table(["Name", "Based on", "Tools", "#Size", "Who", "About"], tpl, "No templates yet. `vm template bake pydev debian python` builds one.")];
  }

  function showVmProcs(v, readOnly) {
    const bg = h("div", { class: "modal-bg", onclick: (e) => { if (e.target === bg) bg.remove(); } });
    bg.append(h("div", { class: "modal-box" }, h("div", { class: "tools" }, h("b", {}, `${v.owner} / ${v.distro}`), h("span", { class: "sp" }), btn("Close", () => bg.remove())),
      table(["PID", "State", "#Memory", "#CPU time", "Command", ""], v.procs.filter((p) => p.pid !== 1).map((p) => h("tr", {}, td(p.pid, "num"), td(p.state), td(bytes(p.rss_kb * 1024), "num"),
        td(dur(p.cpu_s), "num"), td(p.cmd, "cmd"),
        td(readOnly ? "" : btn("Stop", async () => { if (await act({ action: "vmproc.kill", owner: v.owner, vm: v.vm, pid: p.pid }, { confirm: `Send SIGTERM to ${p.pid}?` })) bg.remove(); }, "danger")))), "No processes.")));
    document.body.append(bg);
  }

  // ---------------------------------------------------------------- loop
  async function load() {
    const want = tab;
    if (paused || busy === want) return;          // one request per page at a time; another page never waits
    busy = want;
    try {
      const r = await api("/api/dashboard/data?section=" + want);
      if (!r.ok) throw new Error("bad response");
      const data = await r.json();
      if (want !== tab) return;                     // a late answer for a page that was left
      const nodes = await V[want](data);
      if (want !== tab) return;
      if (document.querySelector(".modal-bg")) { liveEl.textContent = "live"; return; }   // never redraw under an open dialog
      const y = window.scrollY, active = document.activeElement;
      const keep = active && active.closest && active.closest("form.inline") ? null : undefined;
      const same = main.children.length === nodes.length && nodes.slice(1).every((n, i) => n === main.children[i + 1]);
      if (same && nodes[0] === main.children[0]) { /* built once (settings): leave the form alone */ }
      else if (same && want === "repo") main.replaceChild(nodes[0], main.children[0]);   // only the status card refreshes
      else if (keep !== null) { main.replaceChildren(...present(nodes)); window.scrollTo(0, y); }
      liveEl.textContent = "live"; liveEl.classList.remove("off");
    } catch (e) {
      liveEl.textContent = "offline"; liveEl.classList.add("off");
    } finally { if (busy === want) busy = false; }
  }
  function select(name) {
    tab = TABS.some((t) => t[0] === name) ? name : "overview";
    if (location.hash !== "#" + tab) history.replaceState(null, "", "#" + tab);
    for (const b of tabsEl.children) b.classList.toggle("on", b.dataset.tab === tab);
    tabTitle.textContent = TABS.find((t) => t[0] === tab)[1];
    if (window.__saveBarSync) window.__saveBarSync();
    main.replaceChildren(h("div", { class: "muted" }, "loading…"));
    load();
  }
  for (const [id, label, ico] of TABS) tabsEl.append(...present(groupOf(id) ? h("span", { class: "nav-group", role: "presentation" }, groupOf(id)) : null, h("button", { type: "button", role: "tab", "data-tab": id, onclick: () => select(id) },
    h("span", { class: "ti", "aria-hidden": "true" }, icon(ico)), h("span", { class: "tl" }, label))));

  // Phones: a menu button in the header opens a drawer with every page (the tab strip is for wide screens).
  const header = document.getElementById("dh");
  const tabTitle = h("span", { class: "dh-tab" }, "");
  const menuBtn = h("button", { type: "button", class: "dh-menu", "aria-label": "Open menu", "aria-haspopup": "dialog", "aria-expanded": "false" }, icon("menu"));
  header.prepend(menuBtn);
  header.insertBefore(tabTitle, header.querySelector(".dh-title").nextSibling);
  function openDrawer() {
    const prev = document.activeElement;
    const bg = h("div", { class: "drawer-bg", role: "presentation" });
    const close = () => { bg.classList.add("leaving"); menuBtn.setAttribute("aria-expanded", "false"); document.body.classList.remove("noscroll");
      setTimeout(() => bg.remove(), 160); if (prev && prev.focus) prev.focus(); };
    const go = (id) => { close(); select(id); };
    const nav = h("nav", { class: "drawer", role: "dialog", "aria-modal": "true", "aria-label": "Dashboard menu" },
      h("div", { class: "drawer-head" }, h("span", { class: "drawer-title" }, "Dashboard"), h("button", { type: "button", class: "b ghost", "aria-label": "Close menu", onclick: close }, icon("x"))),
      h("a", { class: "drawer-back", href: "/console", onclick: backToConsole }, icon("back"), h("span", {}, "Back to the console"), h("small", {}, "Your terminal, as you left it")),
      h("div", { class: "drawer-list" }, TABS.flatMap((t) => [groupOf(t[0]) ? h("span", { class: "nav-group" }, groupOf(t[0])) : null, h("button", { type: "button", class: t[0] === tab ? "on" : "", "aria-current": t[0] === tab ? "page" : null, onclick: () => go(t[0]) }, icon(t[2]), t[1])])),
      h("div", { class: "drawer-foot" }, h("p", { class: "hint" }, `Signed in as ${window.RCONSOLE_USER || ""}`)));
    bg.append(nav);
    bg.addEventListener("mousedown", (e) => { if (e.target === bg) close(); });
    bg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); return; }
      if (e.key !== "Tab") return;
      const f = [...nav.querySelectorAll("button, a")]; const first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    });
    document.body.append(bg);
    document.body.classList.add("noscroll");
    menuBtn.setAttribute("aria-expanded", "true");
    (nav.querySelector(".on") || nav.querySelector("button")).focus();
  }
  menuBtn.onclick = openDrawer;
  window.addEventListener("hashchange", () => select(location.hash.slice(1)));
  document.addEventListener("visibilitychange", () => { paused = document.hidden; if (!paused) load(); });
  timer = setInterval(load, 5000);
  select(location.hash.slice(1));
})();
