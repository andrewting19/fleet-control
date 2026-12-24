"use strict";
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const UI = Object.assign({ win: "24h", prov: "all", metric: "cost" }, JSON.parse(localStorage.getItem("fc-ui") || "{}"));
const openHosts = new Set(JSON.parse(localStorage.getItem("fc-open") || "[]"));
let STATE = null, RAW = null, STATIC = false, showNotes = false;
UI.private = new URLSearchParams(location.search).has("private"); // ?private=1 hides names; it is not saved

const PALETTE = ["#6aa8ff", "#4dd4c6", "#b48cff", "#e5a54b", "#f07fa8", "#a3d65c", "#d9895c", "#818cf8", "#4cc38a", "#f2c94c", "#5ec8f2", "#e57fd8"];
let RANK = {};
let FIXED = { system: "#5c6068" };
const OTHER = "#454950";
// Projects get palette colors in order of their token use this week, so the top projects never share a color.
function color(name) {
  if (FIXED[name]) return FIXED[name];
  if (RANK[name] != null) return PALETTE[RANK[name] % PALETTE.length];
  let h = 0; for (const c of name) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return PALETTE[h % PALETTE.length];
}
const short = (l) => String(l || "").split("@")[0];
const ACOL = ["#6aa8ff", "#d9895c", "#b48cff", "#4dd4c6", "#f07fa8"];
const fmtN = (n) => n >= 1e9 ? (n / 1e9).toFixed(n >= 1e10 ? 0 : 1) + "B" : n >= 1e6 ? (n / 1e6).toFixed(n >= 1e7 ? 0 : 1) + "M" : n >= 1e3 ? (n / 1e3).toFixed(0) + "k" : String(Math.round(n));
const fmt$ = (n) => n >= 1000 ? "$" + (n / 1000).toFixed(n >= 10000 ? 0 : 1) + "k" : n >= 10 ? "$" + Math.round(n) : "$" + n.toFixed(n >= 1 ? 1 : 2);
const fmtM = (v) => UI.metric === "cost" ? fmt$(v) : fmtN(v);
const fmtB = (b) => b >= 1 << 30 ? (b / (1 << 30)).toFixed(b >= 100 * (1 << 30) ? 0 : 1) + " GB" : Math.round(b / (1 << 20)) + " MB";
function rel(sec) {
  const a = Math.abs(sec); let s;
  if (a < 90) s = Math.round(a) + "s"; else if (a < 3600) s = Math.round(a / 60) + "m";
  else if (a < 86400) s = Math.floor(a / 3600) + "h " + Math.round((a % 3600) / 60) + "m";
  else s = Math.floor(a / 86400) + "d " + Math.round((a % 86400) / 3600) + "h";
  return sec < 0 ? s + " ago" : "in " + s;
}
function when(ts) {
  if (!ts) return "?";
  const d = new Date(ts * 1000), now = new Date();
  const day = d.toDateString() === now.toDateString() ? "today" : d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
  return day + " " + d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}
const dateOnly = (ts) => new Date(ts * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
const whenShort = (ts) => { const d = new Date(ts * 1000); return d.toLocaleDateString(undefined, { weekday: "short" }) + " " + d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" }); };
const barColor = (p, warn, crit) => p >= crit ? "var(--crit)" : p >= warn ? "var(--warn)" : "var(--barok)";
const tip = () => $("#tip");
const IC = (n, cls) => '<i class="ic ic-' + n + (cls ? " " + cls : "") + '"></i>';
// Provider look (name, color, icon) comes from the server, so new providers need no UI change.
const PROV = () => (STATE && STATE.meta.providers) || {};
const pname = (p) => (PROV()[p] || {}).name || p;
const PIC = (p) => { const m = PROV()[p]; if (!m) return ""; return m.icon ? '<i class="ic ic-' + m.icon + '" style="color:' + m.color + '"></i>' : '<span class="pdot" style="background:' + m.color + '"></span>'; };
const OSIC = (h) => IC(h.os === "windows" ? "windows" : h.os === "macos" ? "apple" : "linux", "os");
function placeTip(e) {
  const t = tip(), w = t.offsetWidth, h = t.offsetHeight;
  let x = e.clientX + 14, y = e.clientY + 16;
  if (x + w > innerWidth - 8) x = e.clientX - w - 14;
  if (y + h > innerHeight - 8) y = e.clientY - h - 12;
  t.style.transform = "translate(" + Math.max(8, x) + "px," + Math.max(8, y) + "px)";
}
function showTip(e, html) { const t = tip(); t.innerHTML = html; t.style.display = "block"; placeTip(e); }
// One custom tooltip for every [data-tip] element: no delay, follows the cursor, keeps line breaks.
let tipEl = null;
document.addEventListener("mouseover", (e) => {
  const el = e.target.closest("[data-tip]");
  if (el && el.dataset.tip) { tipEl = el; showTip(e, '<div class="tt">' + esc(el.dataset.tip) + "</div>"); }
});
document.addEventListener("mousemove", (e) => { if (tipEl && tipEl.contains(e.target)) placeTip(e); });
document.addEventListener("mouseout", (e) => { if (tipEl && !tipEl.contains(e.relatedTarget)) { tipEl = null; hideTip(); } });
addEventListener("scroll", () => { tipEl = null; hideTip(); }, { passive: true });
function hideTip() { tip().style.display = "none"; }

// ---------------------------------------------------------------- header: status, problems in a drop-down
function renderTop(s) {
  const main = s.issues.filter((i) => i.level !== "info"), info = s.issues.filter((i) => i.level === "info");
  const nc = main.filter((i) => i.level === "crit").length, nw = main.length - nc;
  $("#lvl").className = "dot " + s.level;
  $("#status").textContent = main.length ? [nc && nc + (nc > 1 ? " problems" : " problem"), nw && nw + (nw > 1 ? " warnings" : " warning")].filter(Boolean).join(", ") : "All healthy";
  const row = (i) => '<div class="iss"><span class="dot ' + i.level + '"></span><div>' + esc(i.text) +
    (i.who ? '<span class="mut"> · ' + esc(i.who) + "</span>" : "") + (i.fix ? ' <code class="fix" data-tip="Click to copy">' + esc(i.fix) + "</code>" : "") + "</div></div>";
  $("#issues").innerHTML = (main.map(row).join("") || '<div class="mut">No problems.</div>') + (info.length ? '<div class="mut small" style="margin:8px 0 2px">Notes</div>' + info.map(row).join("") : "");
}
$("#status").onclick = (e) => { e.stopPropagation(); $("#issues").classList.toggle("open"); };
document.addEventListener("click", (e) => { if (!e.target.closest("#issues")) $("#issues").classList.remove("open"); });

document.addEventListener("click", (e) => {
  const c = e.target.closest("code.fix"); if (!c) return;
  navigator.clipboard && navigator.clipboard.writeText(c.textContent);
  const old = c.textContent; c.textContent = "copied"; setTimeout(() => (c.textContent = old), 900);
});

// ---------------------------------------------------------------- accounts: one pooled chart per provider
function renderPools(s) {
  const provs = Object.keys(s.meta.providers).filter((p) => s.accounts.some((a) => a.provider === p));
  const box = $("#pools");
  if (!provs.length) { box.innerHTML = '<div class="card mut">No accounts yet. Add an account source in config.toml (see docs/plugins.md).</div>'; return; }
  if (box.dataset.provs !== provs.join()) {
    box.dataset.provs = provs.join();
    box.innerHTML = provs.map((p) => '<div class="card pv" style="--pc:' + s.meta.providers[p].color + '"><h3>' + PIC(p) + esc(pname(p)) + ' <span id="ah-' + p + '"></span></h3><div class="achart" id="ac-' + p + '"></div><div id="al-' + p + '"></div></div>').join("");
  }
  provs.forEach((p) => renderPool(s, p));
}
// Pace gauge: the use of the last 2 hours against the safe steady rate. The tick is the safe rate; the scale
// is 0 to 2x safe. Numbers are in the tooltip.
function paceHtml(P) {
  const r = P.recent_pct_day, k = P.pace;
  if (r == null || !k || !k.max) return "";
  const lo = k.min <= k.max ? k.min : null;
  const col = r > k.max * 1.15 ? "var(--warn)" : lo != null && r < lo * 0.85 ? "var(--dim)" : "var(--ok)";
  const tip = "Last 2 hours: " + r + "%/day\nSafe: up to " + k.max + "%/day" + (lo != null ? "\nBelow " + lo + "%/day, quota resets unused" : "");
  return '<span class="pace" data-tip="' + esc(tip) + '">pace<span class="pbar"><i style="width:' + Math.min(100, (50 * r) / k.max) + "%;background:" + col + '"></i><u></u></span></span>';
}
function renderPool(s, prov) {
  const P = (s.pools || {})[prov], el = $("#ac-" + prov), now = s.now;
  const accts = s.accounts.filter((a) => a.provider === prov).sort((x, y) => (y.weekly_reset || 0) - (x.weekly_reset || 0));
  // Colors follow the account name, so they do not move when the reset order changes.
  accts.slice().sort((x, y) => (x.label || x.id).localeCompare(y.label || y.id)).forEach((a, i) => (a._c = ACOL[i % ACOL.length]));
  const head = $("#ah-" + prov);
  if (!P) { el.innerHTML = '<div class="mut">No quota data</div>'; head.textContent = ""; }
  else {
    const hr = (ts) => { const d = new Date(ts * 1000); return d.toLocaleDateString(undefined, { weekday: "short" }) + " " + d.toLocaleTimeString(undefined, { hour: "numeric" }).replace(":00", ""); };
    const dryAll = P.dry.map((d) => hr(d[0]) + (d[1] ? " to " + hr(d[1]) : " on")).join(", ");
    head.innerHTML = "<b>" + Math.round(P.left_now) + "%</b> left" + (P.dry.length ? ' · <span class="c-warn" data-tip="Empty: ' + esc(dryAll) + '">empty ' + hr(P.dry[0][0]) + "</span>" : "");
    head.parentElement.querySelector(".pace")?.remove();
    head.insertAdjacentHTML("afterend", paceHtml(P));
    const T = P.times, n = T.length, t0 = now - 7 * 86400, t1 = now + 7 * 86400, ni = P.now_idx;
    const W = 1400, H = 300, L = 40, R = 8, TP = 10, B = 26;
    const X = (t) => L + ((Math.max(t0, Math.min(t1, t)) - t0) / (t1 - t0)) * (W - L - R);
    const Y = (v) => TP + (1 - v / 100) * (H - TP - B);
    const ids = accts.map((a) => a.id).filter((e) => P.bands[e]);
    // Plan weight of an account at a time (plan changes resize its band), and the pool size then.
    const steps = (P.plan_steps || []).slice().sort((x, y) => x[0] - y[0]);
    const wAt = (e, t) => { const st = steps.filter((s) => s[1] === e); let w = st.length ? st[0][2] : P.weights[e]; for (const s of st) if (t >= s[0]) w = s[3]; return w; };
    // Pool size at index k: only the accounts that have data then (an account joins at its first data point).
    const uAt = (k) => ids.reduce((a, e) => a + (P.bands[e][k] != null ? wAt(e, T[k]) : 0), 0);
    let g = '<rect x="' + X(now) + '" y="' + TP + '" width="' + (X(t1) - X(now)) + '" height="' + (H - TP - B) + '" fill="rgba(255,255,255,.025)"/>';
    for (const v of [0, 50, 100]) g += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + Y(v) + '" y2="' + Y(v) + '" stroke="#26282d"/><text x="' + (L - 6) + '" y="' + (Y(v) + 4) + '" fill="#5c6068" font-size="12" text-anchor="end">' + v + "%</text>";
    for (let d = new Date(new Date(t0 * 1000).setHours(24, 0, 0, 0)); d.getTime() / 1000 < t1; d = new Date(d.getFullYear(), d.getMonth(), d.getDate() + 1)) {
      const x = X(d.getTime() / 1000);
      g += '<line x1="' + x + '" x2="' + x + '" y1="' + (H - B) + '" y2="' + (H - B + 3) + '" stroke="#3a3d44"/><text x="' + (x + 2) + '" y="' + (H - 6) + '" fill="#5c6068" font-size="12">' + d.toLocaleDateString(undefined, { weekday: "narrow" }) + d.getDate() + "</text>";
    }
    for (const d of P.dry) g += '<rect x="' + X(d[0]) + '" y="' + (H - B - 3) + '" width="' + Math.max(1, X(d[1] || t1) - X(d[0])) + '" height="3" fill="var(--warn)" opacity=".8"/>';
    // stacked bands; an account with no data yet at a time is not in the pool then; break where no account has data
    const ok = T.map((_, k) => ids.some((e) => P.bands[e][k] != null));
    const ranges = [];
    for (let k = 0; k < n; k++) if (ok[k]) { if (ranges.length && ranges[ranges.length - 1][1] === k - 1) ranges[ranges.length - 1][1] = k; else ranges.push([k, k]); }
    const parts = [];
    for (const [a, b] of ranges) { if (a < ni && b > ni) { parts.push([a, ni, true]); parts.push([ni, b, false]); } else parts.push([a, b, b <= ni]); }
    for (const [a, b, past] of parts) {
      if (b <= a) continue;
      const base = new Array(b - a + 1).fill(0);
      for (const e of ids) {
        const c = accts.find((x) => x.id === e)._c;
        let up = "", lo = "";
        for (let k = a; k <= b; k++) { const v = P.bands[e][k] ?? 0; up += (k === a ? "M" : "L") + X(T[k]).toFixed(1) + " " + Y(base[k - a] + v).toFixed(1); }
        for (let k = b; k >= a; k--) lo += "L" + X(T[k]).toFixed(1) + " " + Y(base[k - a]).toFixed(1);
        g += '<path d="' + up + lo + 'Z" fill="' + c + '" opacity="' + (past ? 0.55 : 0.22) + '"/>';
        for (let k = a; k <= b; k++) base[k - a] += P.bands[e][k] ?? 0;
      }
      const top = base.map((v, i) => (i ? "L" : "M") + X(T[a + i]).toFixed(1) + " " + Y(v).toFixed(1)).join("");
      g += '<path d="' + top + '" fill="none" stroke="#e4e5e7" stroke-width="1.4"' + (past ? "" : ' stroke-dasharray="4 4"') + "/>";
    }
    // Markers at almost the same time are stacked, so that none hides another.
    const stacker = (step) => { const xs = []; return (x) => { const k = xs.filter((v) => Math.abs(v - x) < 9).length; xs.push(x); return k * step; }; };
    const dotY = stacker(10), freeY = stacker(-11);
    for (const r of P.resets) { const a = accts.find((x) => x.id === r[1]); if (a) g += '<circle cx="' + X(r[0]) + '" cy="' + (TP + 3 + dotY(X(r[0]))) + '" r="4" fill="' + a._c + '" data-tip="' + esc(a.label) + " resets " + whenShort(r[0]) + ", adds " + r[2] + '% of the pool"></circle>'; }
    for (const s of steps) if (s[0] > t0 && s[0] < t1) {
      const a = accts.find((x) => x.id === s[1]); if (!a) continue;
      const x = X(s[0]), y = TP + 3, lost = (P.downgrades || []).find((d) => d[1] === s[1] && Math.abs(d[0] - s[0]) < 3600);
      g += '<path d="M' + (x - 5) + " " + (y - 3) + " L" + (x + 5) + " " + (y - 3) + " L" + x + " " + (y + 5) + ' Z" fill="' + a._c + '" data-tip="' + esc(a.label) + (s[0] > now ? " moves to " : " moved to ") + esc(String(s[4]).replace(/_/g, " ")) + " " + whenShort(s[0]) + (lost && lost[2] ? ", loses " + lost[2] + "% of the pool" : "") + '"></path>';
    }
    for (const a of accts) for (const r of a.resets || []) if (r.weekly && r.expires && r.expires < t1) {
      const x = X(r.expires), y = H - B - 9 + freeY(x);
      g += '<path d="M' + x + " " + (y - 4) + " L" + (x + 4) + " " + y + " L" + x + " " + (y + 4) + " L" + (x - 4) + " " + y + ' Z" fill="none" stroke="' + a._c + '" stroke-width="1.4" data-tip="Free reset of ' + esc(a.label) + " expires " + whenShort(r.expires) + '"></path>';
    }
    g += '<line x1="' + X(now) + '" x2="' + X(now) + '" y1="' + TP + '" y2="' + (H - B) + '" stroke="#6b7079"/><text x="' + (X(now) + 4) + '" y="' + (TP + 18) + '" fill="#8b8f97" font-size="12">now</text>';
    g += '<line class="hv" y1="' + TP + '" y2="' + (H - B) + '" stroke="#8b8f97" stroke-width="0.8" visibility="hidden"/>';
    el.innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '">' + g + "</svg>";
    const svg = el.querySelector("svg"), hv = el.querySelector(".hv");
    svg.onmousemove = (e) => {
      if (e.target.closest("[data-tip]")) return;
      const r = svg.getBoundingClientRect(), x = ((e.clientX - r.left) / r.width) * W;
      if (x < L) return hideTip();
      const t = t0 + ((x - L) / (W - L - R)) * (t1 - t0);
      let k = 0; for (let j = 0; j < n; j++) if (Math.abs(T[j] - t) < Math.abs(T[k] - t)) k = j;
      hv.setAttribute("x1", x); hv.setAttribute("x2", x); hv.setAttribute("visibility", "visible");
      if (!ok[k]) return showTip(e, '<div class="mut">' + when(t) + "</div>No data yet");
      const tot = ids.reduce((a, em) => a + (P.bands[em][k] ?? 0), 0);
      const rows = ids.slice().reverse().filter((em) => P.bands[em][k] != null).map((em) => { const a = accts.find((x) => x.id === em), own = (P.bands[em][k] * uAt(k)) / wAt(em, T[k]);
        return '<div class="r"><span><span class="sw" style="background:' + a._c + '"></span>' + esc(short(a.label)) + '</span><span class="mut">' + Math.round(own) + "% of its limit</span></div>"; }).join("");
      showTip(e, '<div class="mut">' + when(T[k]) + (T[k] > now ? " · projected" : "") + '</div><div class="r"><span>Pool left</span><b>' + Math.round(tot) + "%</b></div>" + rows);
    };
    svg.onmouseleave = () => { hv.setAttribute("visibility", "hidden"); hideTip(); };
  }
  // one line per account
  const leg = accts.slice().reverse().map((a) => {
    const left = a.weekly_used == null ? null : Math.max(0, 100 - a.weekly_used);
    const warn = a.status === "signed_out" ? ["c-crit", "signed out"] : a.runs_out_before_reset && a.eta ? [a.eta - s.now < 86400 ? "c-crit" : "c-warn", "runs out " + whenShort(a.eta)] : null;
    return '<span class="li" data-tip="' + esc(a.label + " · " + (a.plan || "") + (a.weekly_reset ? "\nResets " + when(a.weekly_reset) : "") + (a.short_used != null ? "\nShort window " + Math.round(a.short_used) + "% used" : "")) + '"><span class="sw" style="background:' + a._c + '"></span>' + esc(short(a.label)) + (a.active ? ' <span class="mut small" data-tip="The router sends new requests to this account">active</span>' : "") + " <b>" + (left == null ? "?" : Math.round(left) + "%") + "</b>" + (warn ? ' <span class="' + warn[0] + '">' + esc(warn[1]) + "</span>" : "") + "</span>";
  }).join("");
  let h = '<table class="alist"><tr><th>Account</th><th class=n>Left</th><th>Weekly reset</th><th class=n data-tip="Short window, for example 5 hours">Short</th><th data-tip="Count, then the first expiry date">Resets</th><th></th></tr>';
  for (const a of accts.slice().reverse()) {
    const left = a.weekly_used == null ? null : Math.max(0, 100 - a.weekly_used);
    let note = "", cls = "";
    if (a.status === "signed_out") { note = "signed out, log in again"; cls = "c-crit"; }
    else if (a.weekly_used == null) { note = "no quota data"; cls = "c-warn"; }
    else if (a.weekly_used >= 100) { note = "empty until reset"; cls = "mut"; }
    else if (a.runs_out_before_reset && a.eta) { note = "runs out " + whenShort(a.eta); cls = a.eta - s.now < 86400 ? "c-crit" : "c-warn"; }
    else if (a.plan_change) { note = "moves to " + a.plan_change.plan.replace(/_/g, " ") + " " + dateOnly(a.plan_change.at) + (a.plan_change.before_reset ? ", use first" : ""); cls = a.plan_change.before_reset ? "c-warn" : "mut"; }
    const fr = (a.resets || []).filter((r) => r.weekly), exps = fr.map((r) => r.expires).filter(Boolean).sort((x, y) => x - y);
    const part = (a.resets || []).filter((r) => !r.weekly), partTip = part.length ? "\nAlso " + part.length + " for one model only, first expires " + dateOnly(Math.min(...part.map((r) => r.expires || Infinity))) : "";
    const frs = a.resets == null ? '<span class="dim">?</span>' : fr.length ? '<span data-tip="Expire: ' + esc(exps.map(dateOnly).join(", ") + partTip) + '">' + fr.length + (exps.length ? ' <span class="mut">· ' + dateOnly(exps[0]) + "</span>" : "") + "</span>" : '<span class="dim"' + (partTip ? ' data-tip="' + esc(partTip.trim()) + '"' : "") + ">0</span>";
    const share = P && P.weights[a.id] ? Math.round((100 * P.weights[a.id]) / P.units) + "% of pool" : "";
    h += '<tr><td><span class="sw" style="background:' + a._c + '"></span>' + esc(a.label) + '<span class="tag" data-tip="' + esc(share) + '">' + esc((a.plan || "").replace("_", " ")) + "</span>" + (a.active ? '<span class="tag">active</span>' : "") +
      "</td><td class=n>" + (left == null ? "" : "<b>" + Math.round(left) + "%</b>") + "</td><td>" + (a.weekly_reset ? whenShort(a.weekly_reset) : "") +
      "</td><td class=n>" + (a.short_used != null ? Math.round(a.short_used) + "%" : "") + "</td><td>" + frs + '</td><td class="' + cls + '">' + esc(note) + "</td></tr>";
  }
  $("#al-" + prov).innerHTML = '<div class="legend2">' + leg + '</div><details' + (openHosts.has("__acct") ? " open" : "") + ' class="acctd"><summary>Account details</summary>' + h + "</table></details>";
}


// ---------------------------------------------------------------- machines
// Jobs started with "job run" (jobs/job.py): memory-capped, queued for memory, with an owner thread.
const JOB_BAD = { killed: "c-warn", lost: "c-warn", failed: "c-warn" };
function jobPill(h) {
  const js = h.jobs || [], run = js.filter((j) => j.state === "run").length, q = js.filter((j) => j.state === "queued").length;
  const bad = js.filter((j) => JOB_BAD[j.state]).length;
  const ev = h.job_events || {};
  if (!run && !q && !bad && !ev.kill) return "";
  const t = [run && run + " running", q && q + " waiting for memory", bad && bad + " killed or failed (6 h)",
    (ev.pause || ev.kill || ev.reject) && "memory watcher in 24 h: " + (ev.pause || 0) + " paused, " + (ev.kill || 0) + " killed, " + (ev.reject || 0) + " rejected"].filter(Boolean).join(", ");
  return '<span class="mut' + (bad || ev.kill ? " c-warn" : "") + '" data-tip="Jobs started with job run: ' + t + '">' + (run + q) + (run + q === 1 ? " job" : " jobs") + (q ? " · " + q + " queued" : "") + (ev.kill ? " · " + ev.kill + " killed" : "") + "</span>";
}
function jobTable(h) {
  const js = (h.jobs || []).slice().reverse().slice(0, 8);
  if (!js.length) return "";
  return "<table><tr><th>Job</th><th>State</th><th class=n>Mem / cap</th><th>Owner</th></tr>" + js.map((j) => {
    const mem = j.state === "run" ? j.mem_now : j.peak_bytes;
    const tip = j.cmd + (j.why ? "\n" + j.why : "") + "\njob logs " + j.id;
    return '<tr><td class="cmd" data-tip="' + esc(tip) + '">' + esc(j.project + " · " + j.name) + '</td><td class="' + (JOB_BAD[j.state] || "") + '">' + esc(j.state) +
      '</td><td class=n>' + fmtB(mem || 0) + " / " + j.mem_gb + 'G</td><td class="mut" data-tip="' + esc(j.owner || "no owner given") + '">' + esc((j.owner || "").slice(0, 8)) + "</td></tr>";
  }).join("") + "</table>";
}

function meter(l, pct, val, col, title) {
  return '<div class="meter"' + (title ? ' data-tip="' + esc(title) + '"' : "") + '><span class="l">' + l + '</span><div class="bar"><i style="width:' + Math.min(100, Math.max(0, pct)) + "%;background:" + col + '"></i></div><span class="v">' + val + "</span></div>";
}
// rich tooltips for machine meters
const HOSTMAP = {};
function mrow(k, v, cls) { return '<div class="r"><span class="mut">' + k + '</span><span' + (cls ? ' class="' + cls + '"' : "") + ">" + v + "</span></div>"; }
function mbar(pct, col) { return '<span class="tb"><i style="width:' + Math.min(100, Math.max(0, pct)) + "%;background:" + col + '"></i></span>'; }
function meterTip(h, kind) {
  let x = '<div class="tth">' + esc(h.name) + " · " + kind + "</div>";
  if (kind === "CPU") {
    x += mrow("Busy (1 min avg)", Math.round(h.cpu || 0) + "%") + mrow("Load", h.load[0].toFixed(1) + " / " + h.cores + " cores");
    if (h.iowait != null) x += mrow("Waits for disk", Math.round(h.iowait) + "%", h.iowait >= 30 ? "c-warn" : "");
    const ps = (h.projects || []).filter((p) => p.cpu >= 10).slice(0, 4);
    if (ps.length) x += '<div class="tts">Top projects</div>' + ps.map((p) => mrow('<span class="sq" style="background:' + color(p.project) + '"></span>' + esc(p.project), (p.cpu / 100).toFixed(1) + " cores")).join("");
  } else if (kind === "Memory") {
    x += mrow("Used", fmtB(h.mem_total - h.mem_avail) + " / " + fmtB(h.mem_total)) + mrow("Free", fmtB(h.mem_avail));
    const grp = {};
    for (const p of h.mem_top || []) { const k = p.project === "system" ? p.comm : p.project + " · " + p.comm; const g = (grp[k] = grp[k] || { n: 0, b: 0 }); g.n++; g.b += p.rss; }
    const ps = Object.entries(grp).sort((a, b) => b[1].b - a[1].b).slice(0, 4);
    if (ps.length) x += '<div class="tts">Biggest processes</div>' + ps.map(([k, g]) => mrow(esc(k) + (g.n > 1 ? ' <span class="dim">×' + g.n + "</span>" : ""), fmtB(g.b))).join("");
  } else if (kind === "Swap") {
    x += mrow("Used", fmtB(h.swap_used) + " / " + fmtB(h.swap_total)) + mrow("Reads from swap", (h.swap_in_mbps || 0).toFixed(1) + " MB/s");
    if (h.psi && h.psi.some != null) x += mrow("Tasks wait for memory", Math.round(h.psi.some) + "% of the time");
    x += mrow("Thrashing", h.thrash === "ok" ? "no" : h.thrash === "crit" ? "yes, bad" : "yes", h.thrash === "ok" ? "c-ok" : "c-" + h.thrash);
    const ps = (h.mem_top || []).filter((p) => p.swap > 50 * 1048576).sort((a, b) => b.swap - a.swap).slice(0, 3);
    if (ps.length) x += '<div class="tts">Most in swap</div>' + ps.map((p) => mrow(esc(p.project + " · " + p.comm), fmtB(p.swap))).join("");
    if (h.thrash === "ok" && h.swap_pct >= 90) x += '<div class="tts">Full swap with no reads is fine.</div>';
  } else if (kind === "Disk") {
    x += '<div class="dg">' + h.disks.slice().sort((a, b) => b.pct - a.pct).map((d) => '<span class="mut">' + esc(d.mount) + "</span>" + mbar(d.pct, barColor(d.pct, 90, 95)) + "<span>" + Math.round(d.pct) + '%</span><span class="mut">' + fmtB(d.total - d.used) + " free</span>").join("") + "</div>";
  }
  return x;
}
document.addEventListener("mouseover", (e) => {
  const el = e.target.closest("[data-mtip]"); if (!el) return;
  const [name, kind] = el.dataset.mtip.split("|"), h = HOSTMAP[name]; if (!h) return;
  tipEl = el; showTip(e, meterTip(h, kind));
});

function renderHosts(s) {
  const live = s.hosts.filter((h) => h.cores), dead = s.hosts.filter((h) => !h.cores);
  const card = (h) => {
    const stale = !h.reachable, disk = h.disks.slice().sort((a, b) => b.pct - a.pct)[0];
    HOSTMAP[h.name] = h;
    const big = (l, pct, col, tip) => '<div class="m" data-mtip="' + esc(h.name + "|" + l) + '"><div class="mh"><span>' + l + "</span><b" + (col !== "var(--barok)" ? ' style="color:' + col + '"' : "") + ">" + Math.round(pct) + '%</b></div><div class="bar"><i style="width:' + Math.min(100, Math.max(0, pct)) + "%;background:" + col + '"></i></div></div>';
    const none = (l, why) => '<div class="m"><div class="mh"><span>' + l + '</span><span class="mut">' + why + '</span></div><div class="bar"></div></div>';
    const thc = h.thrash === "crit" ? "var(--crit)" : h.thrash === "warn" ? "var(--warn)" : "var(--barok)";
    let x = '<div class="host ' + h.status + (stale ? " stale" : "") + '"><div class="hh">' + OSIC(h) + '<b>' + esc(h.name) + '</b><span class="dot ' + h.status + '"></span>'  + (h.label !== h.name ? '<span class="dim small">' + esc(h.label) + "</span>" : "") + (stale ? '<span class="mut c-warn" data-tip="' + esc(h.error || "No answer from this machine") + '">no data for ' + rel(-h.age).replace(" ago", "") + "</span>" : "") + (h.active_sessions ? '<span class="mut" data-tip="Agent sessions active in the last 15 min">' + h.active_sessions + (h.active_sessions > 1 ? " agents" : " agent") + "</span>" : "") + jobPill(h) + '</div><div class="ms">';
    x += big("CPU", h.cpu, barColor(h.cpu, 80, 95), "Load " + h.load[0].toFixed(1) + " on " + h.cores + " cores" + (h.hog && h.hog.cores >= 0.3 ? "\nTop: " + h.hog.project + (h.hog.sub ? " / " + h.hog.sub : "") + ", " + h.hog.cores + " cores" : ""));
    x += big("Memory", h.mem_pct, barColor(h.mem_pct, 88, 95), fmtB(h.mem_total - h.mem_avail) + " of " + fmtB(h.mem_total) + " used");
    x += h.swap_total ? big("Swap", h.swap_pct, thc, fmtB(h.swap_used) + " of " + fmtB(h.swap_total) + " used" + (h.thrash !== "ok" ? "\nThrashing: " + h.thrash_why : "\nNo thrashing (full swap alone is fine)")) : none("Swap", "no swap");
    x += disk ? big("Disk", disk.pct, barColor(disk.pct, 90, 95), h.disks.map((d) => d.mount + ": " + Math.round(d.pct) + "%, " + fmtB(d.total - d.used) + " free").join("\n")) : none("Disk", "no data");
    x += "</div>";
    // details: everything else
    let d = '<div class="kv">' + h.cores + " cores · " + fmtB(h.mem_total) + " RAM" + (h.gpus || []).map((g) => " · " + esc(g.name) + " " + Math.round(g.util) + "%").join("") + "</div>";
    if (h.hog && h.hog.cores >= 0.3) d += '<div class="kv">Top: ' + esc(h.hog.project) + (h.hog.sub ? " / " + esc(h.hog.sub) : "") + " · " + h.hog.cores + " cores</div>";
    const reasons = (h.reasons || []).filter((r) => !r.startsWith("swap thrashing"));
    if (h.status !== "ok" && reasons.length) d += '<div class="kv c-' + h.status + '">' + esc(reasons.join("; ")) + "</div>";
    if (h.thrash && h.thrash !== "ok" && h.mem_top[0]) { const p = h.mem_top[0]; d += '<div class="kv c-' + h.thrash + '">Swap thrashing: ' + esc(h.thrash_why) + '</div><div class="kv">Biggest: ' + esc(p.project) + " pid " + p.pid + " · " + fmtB(p.rss + (p.swap || 0)) + ' <code class="fix" data-tip="Click to copy">' + esc(h.kill_prefix + "kill " + p.pid) + "</code></div>"; }
    d += jobTable(h);
    d += "<table><tr><th class=n>CPU</th><th class=n>Mem</th><th>Project</th><th>Command</th></tr>" + h.procs.slice(0, 8).map((p) => "<tr><td class=n>" + Math.round(p.cpu) + "%</td><td class=n>" + fmtB(p.rss) + "</td><td>" + esc(p.project) + '</td><td class="cmd" data-tip="' + esc(p.cmd + "\n" + p.cwd) + '">' + esc(p.cmd) + "</td></tr>").join("") + "</table>";
    if (h.mem_top && h.mem_top.length) d += "<table><tr><th class=n>RAM</th><th class=n>Swap</th><th>Project</th><th>Process</th></tr>" + h.mem_top.slice(0, 5).map((p) => "<tr><td class=n>" + fmtB(p.rss) + "</td><td class=n>" + (p.swap ? fmtB(p.swap) : "") + "</td><td>" + esc(p.project) + '</td><td class="cmd" data-tip="' + esc(p.cmd) + '">' + p.pid + " " + esc(p.comm) + "</td></tr>").join("") + "</table>";
    x += '<details data-host="' + esc(h.name) + '"' + (openHosts.has(h.name) ? " open" : "") + "><summary>Details</summary>" + d + "</details>";
    return x + "</div>";
  };
  const main = live.filter((h) => !h.hidden), minor = live.filter((h) => h.hidden);
  const bad = minor.filter((h) => h.status !== "ok").length + dead.length;
  $("#hosts").innerHTML = main.map(card).join("");
  $("#more-hosts").innerHTML = '<details id="mh"' + (openHosts.has("__more") ? " open" : "") + '><summary>' + (minor.length + dead.length) + " more machines" + (bad ? ' <span class="dot warn"></span>' : "") + '</summary><div class="hosts">' + minor.map(card).join("") + "</div>" +
    (dead.length ? '<div class="mut small">' + dead.map((h) => esc(h.name) + " " + (h.status === "online" ? "online" : h.status === "down" ? "no data" : "offline")).join(" · ") + "</div>" : "") + "</details>";
  document.querySelectorAll("details[data-host], #mh").forEach((el) => el.addEventListener("toggle", () => {
    const k = el.id === "mh" ? "__more" : el.dataset.host;
    el.open ? openHosts.add(k) : openHosts.delete(k);
    localStorage.setItem("fc-open", JSON.stringify([...openHosts]));
  }));
}

function renderMatrix(s) {
  const hosts = s.hosts.filter((h) => h.cores), rows = {};
  for (const h of hosts) for (const p of h.projects) if (p.project !== "system") (rows[p.project] = rows[p.project] || {})[h.name] = p.cpu / 100;
  const list = Object.entries(rows).map(([p, v]) => [p, v, Object.values(v).reduce((a, b) => a + b, 0)]).filter((r) => r[2] >= 0.2).sort((a, b) => b[2] - a[2]).slice(0, 12);
  if (!list.length) { $("#matrix").innerHTML = '<div class="mut">No project uses CPU now.</div>'; return; }
  const used = hosts.filter((x) => list.some((r) => (r[1][x.name] || 0) >= 0.05));
  let h = '<div class="card"><table class="mx"><tr><th>Project</th>' + used.map((x) => "<th>" + esc(x.name) + "</th>").join("") + "<th>Total</th></tr>";
  for (const [p, v, t] of list) {
    h += '<tr><td><span class="sq" style="background:' + color(p) + '"></span>' + esc(p) + "</td>";
    for (const x of used) {
      const c = v[x.name] || 0, share = c / x.cores;
      h += "<td>" + (c >= 0.05 ? '<span class="heat" style="background:rgba(' + (share > 0.5 ? "229,72,77" : share > 0.25 ? "229,165,75" : "106,168,255") + "," + Math.min(0.45, 0.06 + share * 0.8).toFixed(2) + ')">' + c.toFixed(1) + "</span>" : '<span class="dim">·</span>') + "</td>";
    }
    h += "<td><b>" + t.toFixed(1) + "</b></td></tr>";
  }
  $("#matrix").innerHTML = h + "</table></div>";
}

// ---------------------------------------------------------------- token use
const WIN = { "1h": 1, "24h": 24, "7d": 168 };
// The 30-day and all-time views use daily totals (api/history). They get the same shape as the hourly data of the
// state, with one column per day or week, so the charts and lists below work for both.
let PRIV = new Map(), HIST = null, histAt = 0, histReq = false;
const isLong = () => !WIN[UI.win];
function loadHistory() {
  if (histReq || Date.now() - histAt < 60000) return;
  histReq = true;
  const get = (u) => fetch(u, { cache: "no-store" }).then((r) => (r.ok ? r.json() : Promise.reject()));
  (STATIC ? get("history.json").then((h) => { const d = Date.now() / 1000 - 43200 - h.days[h.days.length - 1]; h.days = h.days.map((t) => t + Math.round(d / 86400) * 86400); return h; }) : get("api/history"))
    .then((h) => { if (UI.private) h.projects = h.projects.map((p, i) => PRIV.get(p) || (["system", "other"].includes(p) ? p : "project-" + (i + 1))); HIST = h; histAt = Date.now(); LONG = {}; histReq = false; renderUsage(STATE); }).catch(() => { histReq = false; histAt = Date.now(); });
}
let LONG = {};
const EMPTY = { hours: [], ends: [], series: {}, model_series: {}, proj_win: {}, proj_models: {}, models: {}, subs: {}, threads: {}, noThreads: true };
function longUsage(win) {
  loadHistory();
  if (!HIST || !HIST.days.length) return EMPTY;
  if (LONG[win]) return LONG[win];
  const D = HIST.days, last = D[D.length - 1], first = win === "all" ? D[0] : last - 29.5 * 86400;
  // Bars: one per day, or per week when there are more than 120 days. Date math keeps days right over clock changes.
  const step = (last - first) / 86400 > 120 ? 7 : 1, hours = [], end = new Date(last * 1000); end.setDate(end.getDate() + 1);
  const ends = [];
  for (let e = end; ;) { const b = new Date(e); b.setDate(b.getDate() - step); hours.unshift(b.getTime() / 1000); ends.unshift(e.getTime() / 1000); if (hours[0] <= first) break; e = b; }
  const n = hours.length, rows = [], series = {}, ms = {};
  for (const r of HIST.rows) {
    const t = D[r[0]] + 7200; if (t < hours[0]) continue;
    let b = Math.min(n - 1, Math.floor((t - hours[0]) / (step * 86400))); while (b > 0 && t < hours[b]) b--; while (b < n - 1 && t >= ends[b]) b++;
    const p = HIST.projects[r[1]], m = HIST.models[r[2]], pr = HIST.provs[r[2]];
    rows.push([b, p, m, pr, r]);
    const arr = () => ({ cost: new Array(n).fill(0), tok: new Array(n).fill(0) });
    const x = ((series[p] ||= {})[pr] ||= arr()), y = (ms[m] ||= Object.assign({ prov: pr }, arr()));
    x.cost[b] += r[3]; x.tok[b] += r[4]; y.cost[b] += r[3]; y.tok[b] += r[4];
  }
  const sum = (from, to) => {
    const pw = {}, pm = {};
    for (const [b, p, m, pr, r] of rows) if (b >= from && b <= to) {
      const w = ((pw[p] ||= {})[pr] ||= { cost: 0, tok: 0 }); w.cost += r[3]; w.tok += r[4];
      const v = ((pm[p] ||= {})[m] ||= [pr, 0, 0, 0, 0, 0, 0, 0]); for (let i = 0; i < 7; i++) v[1 + i] += r[3 + i];
    }
    return { proj_win: pw, proj_models: pm, subs: {}, threads: [] };
  };
  const all = sum(0, n - 1);
  return (LONG[win] = { hours, ends, step, series, model_series: ms, proj_win: { [win]: all.proj_win }, proj_models: { [win]: all.proj_models }, subs: {}, threads: {}, noThreads: true, sum });
}
const usageOf = (s) => (isLong() ? longUsage(UI.win) : s.usage);
const allProvs = () => [...Object.keys(PROV()), "other"];
const provs = () => (UI.prov === "all" || !PROV()[UI.prov] ? allProvs() : [UI.prov]);
function projTotals(u, hb) {
  const n = u.hours.length, from = n - hb, k = UI.metric, res = [];
  for (const [p, pv] of Object.entries(u.series)) {
    const r = { p, total: 0, all: 0, by: {} };
    for (const pr of Object.keys(pv)) { const v = pv[pr][k].slice(from).reduce((a, b) => a + b, 0); r.by[pr] = v; r.all += v; if (provs().includes(pr)) r.total += v; }
    if (r.total > 0) res.push(r);
  }
  return res.sort((a, b) => b.total - a.total);
}
// Project totals of the selected window, counted back from now (the chart uses clock hours).
function projWin(win) {
  const k = UI.metric, res = [];
  for (const [p, pv] of Object.entries(win || {})) {
    const r = { p, total: 0, all: 0, by: {} };
    for (const [pr, x] of Object.entries(pv)) { r.by[pr] = x[k]; r.all += x[k]; if (provs().includes(pr)) r.total += x[k]; }
    if (r.total > 0) res.push(r);
  }
  return res.sort((a, b) => b.total - a.total);
}
function renderBurn(s) {
  if (isLong()) {
    const u = usageOf(s), by = {};
    for (const pv of Object.values(u.proj_win[UI.win] || {})) for (const [pr, x] of Object.entries(pv)) by[pr] = (by[pr] || 0) + x[UI.metric];
    const t = Object.values(by).reduce((a, b) => a + b, 0);
    $("#burn").innerHTML = !u.hours.length ? (histReq ? "loading" : "No daily history yet") :
      '<span style="color:var(--text)">' + fmtM(t) + "</span> " + (UI.win === "all" ? "since " + new Date(HIST.days[0] * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }) : "in 30 days") + " &nbsp;·&nbsp; " +
      Object.keys(PROV()).filter((p) => by[p]).map((p) => PIC(p) + esc(pname(p)) + ' <span style="color:var(--text)">' + fmtM(by[p]) + "</span>").join(" &nbsp;·&nbsp; ");
    return;
  }
  const u = s.usage, n = u.hours.length;
  const tot = (pr, a, b) => Object.values(u.series).reduce((t, p) => t + (p[pr] ? p[pr].cost.slice(a, b).reduce((x, y) => x + y, 0) : 0), 0);
  $("#burn").innerHTML = Object.keys(PROV()).map((pr) => {
    const d = tot(pr, n - 24, n), avg = tot(pr, 0, n - 24) / 6, r = avg > 0 ? d / avg : null;
    if (!d && !avg) return "";
    return PIC(pr) + esc(pname(pr)) + " " + '<span style="color:var(--text)">' + fmt$(d) + "</span> in 24h" + (r ? ' <span class="' + (r > 1.5 ? "c-warn" : "") + '">(' + r.toFixed(1) + "× avg)</span>" : "");
  }).filter(Boolean).join(" &nbsp;·&nbsp; ");
}
// Both charts (projects and models) share the window, the bar grid and the selected bar.
function chartGrid(u) {
  if (isLong()) { const n = u.hours.length; return { n, hb: n, from: 0, bucket: 1, nb: n, sel: selBar && selBar.bucket === UI.win ? u.hours.indexOf(selBar.t) : -1, long: true }; }
  const n = u.hours.length, hb = Math.max(24, WIN[UI.win]), from = n - hb, bucket = hb > 48 ? 3 : 1, nb = Math.ceil(hb / bucket);
  // The selected bar is kept as its start time, so it stays selected when the grid moves to a new hour.
  let sel = -1;
  if (selBar && selBar.bucket === bucket) for (let b = 0; b < nb; b++) { const t0 = u.hours[from + b * bucket]; if (selBar.t === t0) sel = b; }
  return { n, hb, from, bucket, nb, sel };
}
function renderCharts(s) {
  const u = usageOf(s), g = chartGrid(u), k = UI.metric;
  // Projects: the top 8 of the shown span, the rest as "other".
  const top = projTotals(u, g.hb).slice(0, 8).map((r) => r.p);
  const ps = Array.from({ length: g.nb }, () => ({}));
  for (const [p, pv] of Object.entries(u.series)) {
    const key = top.includes(p) ? p : "other";
    for (const pr of provs()) if (pv[pr]) for (let i = g.from; i < g.n; i++) { const b = Math.floor((i - g.from) / g.bucket); ps[b][key] = (ps[b][key] || 0) + pv[pr][k][i]; }
  }
  stackChart($("#chart"), $("#legend"), u, g, ps, [...top, "other"].filter((x) => ps.some((st) => st[x])), (x) => (x === "other" ? OTHER : color(x)), esc);
  // Models: the same, by model.
  const ms = u.model_series || {}, mine = Object.entries(ms).filter(([, x]) => provs().includes(x.prov));
  // The top 8 models, grouped by provider in the stack (each provider is one band of shades), largest first.
  const po = Object.keys(PROV()), pi = (m) => { const i = po.indexOf(ms[m].prov); return i < 0 ? po.length : i; };
  const mtop = mine.map(([m, x]) => [m, x[k].slice(g.from).reduce((a, b) => a + b, 0)]).filter((e) => e[1] > 0).sort((a, b) => b[1] - a[1]).slice(0, 8)
    .sort((a, b) => pi(a[0]) - pi(b[0]) || b[1] - a[1]).map((e) => e[0]);
  const mst = Array.from({ length: g.nb }, () => ({}));
  for (const [m, x] of mine) {
    const key = mtop.includes(m) ? m : "other";
    for (let i = g.from; i < g.n; i++) if (x[k][i]) { const b = Math.floor((i - g.from) / g.bucket); mst[b][key] = (mst[b][key] || 0) + x[k][i]; }
  }
  stackChart($("#mchart"), $("#mlegend"), u, g, mst, [...mtop, "other"].filter((x) => mst.some((st) => st[x])), mcolor, (m) => (ms[m] ? PIC(ms[m].prov) : "") + esc(m));
  renderBarDetail(u, g.sel >= 0 ? g.from + g.sel * g.bucket : -1, g.bucket);
}
function stackChart(el, leg, u, g, stacks, keys, col, label) {
  const { from, bucket, nb, sel, hb } = g;
  const max = Math.max(1e-9, ...stacks.map((st) => Object.values(st).reduce((a, b) => a + b, 0)));
  const W = 1200, H = 170, pad = 40, bw = (W - pad) / nb;
  let svg = '<svg viewBox="0 0 ' + W + " " + (H + 20) + '">';
  for (let gl = 0; gl <= 2; gl++) { const y = H - (gl / 2) * (H - 8); svg += '<line x1="' + pad + '" x2="' + W + '" y1="' + y + '" y2="' + y + '" stroke="#26282d"/><text x="' + (pad - 6) + '" y="' + (y + 4) + '" fill="#5c6068" font-size="10" text-anchor="end">' + fmtM((max * gl) / 2) + "</text>"; }
  stacks.forEach((st, b) => {
    let y = H; const x = pad + b * bw, d = new Date(u.hours[from + b * bucket] * 1000);
    for (const key of keys) { const v = st[key] || 0; if (!v) continue; const hh = (v / max) * (H - 8); y -= hh; svg += '<rect x="' + (x + 0.5) + '" y="' + y + '" width="' + Math.max(1, bw - 1.5) + '" height="' + hh + '" fill="' + col(key) + '"/>'; }
    svg += '<rect class="hov" data-b="' + b + '" x="' + x + '" y="0" width="' + bw + '" height="' + H + '" fill="transparent"/>';
    if (b === sel) svg += '<rect x="' + (x + 0.5) + '" y="0.5" width="' + Math.max(1, bw - 1.5) + '" height="' + (H - 0.5) + '" fill="rgba(255,255,255,.06)" stroke="#8a8f98" pointer-events="none"/>';
    if (g.long) {
      const pd = b ? new Date(u.hours[b - 1] * 1000) : null, mon = !pd || pd.getMonth() !== d.getMonth();
      if (u.step === 1 ? (nb - 1 - b) % 3 === 0 : mon && b < nb - 1) svg += '<text x="' + (x + bw / 2) + '" y="' + (H + 14) + '" fill="#5c6068" font-size="10" text-anchor="middle">' + d.toLocaleDateString(undefined, u.step === 1 ? { month: "short", day: "numeric" } : { month: "short" }) + "</text>";
    } else if ((bucket === 1 && d.getHours() % 6 === 0) || (bucket === 3 && d.getHours() < 3)) svg += '<text x="' + (x + bw / 2) + '" y="' + (H + 14) + '" fill="#5c6068" font-size="10" text-anchor="middle">' + (bucket === 3 || d.getHours() === 0 ? d.toLocaleDateString(undefined, { weekday: "short" }) : d.toLocaleTimeString(undefined, { hour: "numeric" })) + "</text>";
  });
  if (!g.long && WIN[UI.win] < hb) { const x = pad + ((hb - WIN[UI.win]) / bucket) * bw; svg += '<rect x="' + pad + '" y="0" width="' + (x - pad) + '" height="' + H + '" fill="rgba(14,15,17,.6)"/>'; }
  el.innerHTML = svg + "</svg>";
  leg.innerHTML = keys.map((k2) => '<span><span class="sq" style="background:' + col(k2) + '"></span>' + label(k2) + "</span>").join("");
  el.querySelectorAll(".hov").forEach((r) => {
    r.onmousemove = (e) => {
      const st = stacks[+r.dataset.b];
      const rows = keys.filter((x) => st[x]).sort((a, c) => st[c] - st[a]).map((x) => '<div class="r"><span><span class="sq" style="background:' + col(x) + '"></span>' + label(x) + "</span><b>" + fmtM(st[x]) + "</b></div>").join("");
      const i = from + +r.dataset.b * bucket;
      showTip(e, '<div class="mut">' + (g.long ? spanName(u, i) : when(u.hours[i])) + "</div>" + (rows || '<span class="mut">no use</span>'));
    };
    r.onmouseleave = hideTip;
    r.onclick = () => {
      const b = +r.dataset.b;
      selBar = b === sel ? null : { t: u.hours[from + b * bucket], bucket: g.long ? UI.win : bucket };
      hideTip(); renderCharts(STATE);
    };
  });
}

// "Dec 23", or "Dec 16 – 22" for a week.
function spanName(u, i) {
  const f = (t) => new Date(t * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  return u.step === 1 ? new Date(u.hours[i] * 1000).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" }) : f(u.hours[i]) + " – " + f(u.ends[i] - 43200);
}
let selBar = null, BAR = null, barReq = null;
const renderLists = (s) => { renderProjects(s); renderThreads(s); renderModels(s); };
// A selected chart bar switches the Projects, Threads and Models cards to that time span (from /api/usage).
function renderBarDetail(u, i0, bucket) {
  const els = [[$("#bardetail"), "Projects and threads below:"], [$("#mbardetail"), "Models below:"]];
  if (i0 < 0) { els.forEach(([el]) => (el.innerHTML = "")); if (BAR) { BAR = null; renderLists(STATE); } return; }
  const lo = u.hours[i0], hi = Math.min(lo + bucket * 3600, u.hours[u.hours.length - 1] + 3600), key = lo + "-" + hi;
  const end = hi > STATE.now ? "now" : new Date(hi * 1000).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  const head = (x) => els.forEach(([el, t]) => {
    el.innerHTML = '<div class="bd-head"><span class="mut">' + t + "</span> <b>" + esc(when(lo)) + " – " + esc(end) + "</b> " + x + '<button class="bd-x" data-tip="Back to the ' + esc(UI.win) + ' window">×</button></div>';
    el.querySelector(".bd-x").onclick = () => { selBar = null; renderCharts(STATE); };
  });
  if (isLong()) {
    BAR = Object.assign(u.sum(i0, i0), { key: UI.win + lo });
    let t = 0; for (const pv of Object.values(BAR.proj_win)) for (const [pr, x] of Object.entries(pv)) if (provs().includes(pr)) t += x[UI.metric];
    els[0][1] = "Projects below:";
    els.forEach(([el, name]) => {
      el.innerHTML = '<div class="bd-head"><span class="mut">' + name + "</span> <b>" + esc(spanName(u, i0)) + '</b> <span class="mut">' + fmtM(t) + '</span><button class="bd-x">×</button></div>';
      el.querySelector(".bd-x").onclick = () => { selBar = null; renderCharts(STATE); };
    });
    return renderLists(STATE);
  }
  const show = () => {
    let sum = 0; for (const pv of Object.values(BAR.proj_win)) for (const [pr, x] of Object.entries(pv)) if (provs().includes(pr)) sum += x[UI.metric];
    head('<span class="mut">' + fmtM(sum) + "</span>"); renderLists(STATE);
  };
  // Reuse the loaded span; load it again only if it is the current hour and older than one refresh.
  if (BAR && BAR.key === key && (hi < STATE.now - 300 || Date.now() - BAR.at < 14000)) return show();
  if (UI.private) return head('<span class="mut">not available with hidden names</span>');
  head('<span class="mut">loading</span>');
  if (barReq === key) return;
  barReq = key;
  fetch("api/usage?from=" + lo + "&to=" + hi, { cache: "no-store" }).then((r) => (r.ok ? r.json() : Promise.reject())).then((d) => {
    barReq = null; if (!selBar) return;
    BAR = Object.assign(d, { key, at: Date.now() }); show();
  }).catch(() => { barReq = null; head('<span class="mut">not available here</span>'); });
}

// ---------------------------------------------------------------- models
// A model gets a shade of its provider's color. The provider's most used model this week gets the full color.
const SHADES = [0, 0.42, -0.32, 0.66, -0.5, 0.8];
let MRANK = {};
function mix(hex, t) {
  if (!/^#[0-9a-f]{6}$/i.test(hex || "")) return hex || OTHER;
  const n = parseInt(hex.slice(1), 16);
  return "#" + [n >> 16, (n >> 8) & 255, n & 255].map((x) => Math.round(t > 0 ? x + (255 - x) * t : x * (1 + t)).toString(16).padStart(2, "0")).join("");
}
function mcolor(m) {
  const r = MRANK[m], base = r && (PROV()[r.prov] || {}).color;
  return base ? mix(base, SHADES[r.i % SHADES.length]) : OTHER;
}
function rankModels(u) {
  MRANK = {}; const n = {};
  Object.entries(u.model_series || {}).map(([m, x]) => [m, x.prov, x.cost.reduce((a, b) => a + b, 0)]).sort((a, b) => b[2] - a[2])
    .forEach(([m, p]) => { n[p] = n[p] || 0; MRANK[m] = { prov: p, i: n[p]++ }; });
  // Models of the past come after the current ones, so their colors do not change this week's colors.
  if (HIST) { const c = {}; for (const r of HIST.rows) c[r[2]] = (c[r[2]] || 0) + r[3];
    Object.keys(c).sort((a, b) => c[b] - c[a]).forEach((i) => { const m = HIST.models[i], p = HIST.provs[i]; if (!MRANK[m]) { n[p] = n[p] || 0; MRANK[m] = { prov: p, i: n[p]++ }; } }); }
}
const bval = (b) => (UI.metric === "cost" ? b[1] : b[2]);
function renderModels(s) {
  const u = usageOf(s), B = BAR;
  const pm = (B ? B.proj_models : (u.proj_models || {})[UI.win]) || {}, threads = (B ? B.threads : u.threads[UI.win]) || [];
  const agg = {};
  for (const [p, mv] of Object.entries(pm)) for (const [m, b] of Object.entries(mv)) {
    if (!provs().includes(b[0])) continue;
    const a = agg[m] || (agg[m] = { m, prov: b[0], v: [b[0], 0, 0, 0, 0, 0, 0, 0], projs: {} });
    for (let i = 1; i < 8; i++) a.v[i] += b[i];
    a.projs[p] = b;
  }
  const rows = Object.values(agg).filter((a) => bval(a.v) > 0).sort((a, b) => bval(b.v) - bval(a.v)), all = rows.reduce((t, a) => t + bval(a.v), 0) || 1;
  // The left card lists the models; the right card shows the selected model (the top one until you click one) by project.
  const cur = rows.find((a) => a.m === UI.model) || rows[0];
  $("#models").innerHTML = rows.length ? "<table>" + rows.slice(0, 12).map((a) => {
    const t = bval(a.v) || 1, ps = Object.entries(a.projs).filter((e) => bval(e[1]) > 0).sort((x, y) => bval(y[1]) - bval(x[1]));
    const split = '<div class="split">' + ps.map(([p, b]) => '<i data-tip="' + esc(p + "\n" + fmtM(bval(b)) + ", " + Math.round((100 * bval(b)) / t) + "% of " + a.m) + '" style="width:' + (100 * bval(b)) / t + "%;background:" + color(p) + '"></i>').join("") + "</div>";
    return '<tr class="pick' + (a === cur ? " sel" : "") + '" data-m="' + esc(a.m) + '"><td><span class="sq" style="background:' + mcolor(a.m) + '"></span>' + PIC(a.prov) + esc(a.m) + split +
      "</td><td class=n>" + fmtM(bval(a.v)) + '</td><td class="n mut">' + Math.round((100 * bval(a.v)) / all) + "%</td></tr>";
  }).join("") + "</table>" : '<div class="mut">No use in this window.</div>';
  if (!cur) { $("#mdh").innerHTML = "By project"; $("#mdetail").innerHTML = ""; return; }
  const th = threads.map((z) => [z, (z.by_model || {})[cur.m]]).filter((e) => e[1] && bval(e[1]) > 0).sort((x, y) => bval(y[1]) - bval(x[1])).slice(0, 6);
  $("#mdh").innerHTML = PIC(cur.prov) + "<b>" + esc(cur.m) + "</b><span>by project · " + fmtM(bval(cur.v)) + "</span>";
  $("#mdetail").innerHTML = bucketTable(cur.projs, "Project", (p) => '<span class="sq" style="background:' + color(p) + '"></span>' + esc(p)) +
    (th.length ? '<div class="mut small" style="margin:14px 0 4px">Top threads</div><table class="mt">' + th.map(([z, b]) => '<tr><td><div class="title" data-tip="' + esc(z.title) + '">' + esc(z.title) + '</div><div class="dim small">' + esc(z.project) + (z.sub ? " / " + esc(z.sub) : "") + " · " + esc(z.client) + " · " + esc(z.host) + "</div></td><td class=n>" + fmtM(bval(b)) + "</td></tr>").join("") + "</table>" : "");
}
document.addEventListener("click", (e) => {
  const tr = e.target.closest("tr.pick"); if (!tr) return;
  UI.model = tr.dataset.m; localStorage.setItem("fc-ui", JSON.stringify(UI)); renderModels(STATE);
});

const openRows = new Set();
// A table of token buckets by name: [provider, cost, tokens, uncached input, cache read, cache write, output, requests].
function bucketTable(by, head, cell) {
  const arr = Object.entries(by || {}).filter((e) => bval(e[1]) > 0).sort((a, b) => bval(b[1]) - bval(a[1]));
  const all = arr.reduce((t, x) => t + bval(x[1]), 0) || 1;
  return '<table class="mt"><tr><th>' + head + '</th><th class=n>$ weight</th><th class=n>Tokens</th><th class=n>Output</th><th class=n data-tip="Share of input tokens read from cache">Cache hit</th><th class=n>Requests</th><th class=n>Share</th></tr>' +
    arr.map(([m, v]) => { const inp = v[3] + v[4] + v[5];
      return "<tr><td>" + cell(m, v) + "</td><td class=n>" + fmt$(v[1]) + "</td><td class=n>" + fmtN(v[2]) + "</td><td class=n>" + fmtN(v[6]) + "</td><td class=n>" + (inp ? Math.round((100 * v[4]) / inp) + "%" : "") + "</td><td class=n>" + fmtN(v[7]) + '</td><td class="n mut">' + Math.round((100 * bval(v)) / all) + "%</td></tr>"; }).join("") + "</table>";
}
const modelTable = (by) => bucketTable(by, "Model", (m, v) => '<span class="sq" style="background:' + mcolor(m) + '"></span>' + PIC(v[0]) + esc(m));
function provFilter(by) {
  if (provs().length > 1) return by;
  const o = {}; for (const [m, v] of Object.entries(by || {})) if (v[0] === UI.prov) o[m] = v; return o;
}
function renderProjects(s) {
  const u = usageOf(s), B = BAR, rows = projWin(B ? B.proj_win : (u.proj_win || {})[UI.win]), all = rows.reduce((a, b) => a + b.total, 0) || 1;
  const subs = (B ? B.subs : u.subs[UI.win]) || {}, pm = (B ? B.proj_models : (u.proj_models || {})[UI.win]) || {};
  const threads = (B ? B.threads : u.threads[UI.win]) || [];
  $("#projects").innerHTML = rows.length ? "<table>" + rows.slice(0, 12).map((r) => {
    const sb = Object.entries(subs[r.p] || {}).filter((e) => e[0] !== "-").sort((a, b) => b[1] - a[1]).slice(0, 3).map((e) => e[0]).join(", ");
    const t = r.all || 1, id = "p:" + r.p, open = openRows.has(id);
    let x = '<tr class="click' + (open ? " open" : "") + '" data-id="' + esc(id) + '"><td><span class="sq" style="background:' + color(r.p) + '"></span>' + esc(r.p) + (sb ? ' <span class="dim small">' + esc(sb) + "</span>" : "") +
      "</td>" + (UI.prov === "all" ? '<td class="n dim small pshare">' + Object.entries(r.by).filter((e) => e[1] > 0 && PROV()[e[0]]).sort((a, b) => b[1] - a[1]).map((e) => PIC(e[0]) + Math.round((100 * e[1]) / t) + "%").join(" ") + "</td>" : "") + "<td class=n>" + fmtM(r.total) + '</td><td class="n mut">' + Math.round((100 * r.total) / all) + "%</td></tr>";
    if (open) {
      const th = threads.filter((z) => z.project === r.p).slice(0, 6);
      x += '<tr class="exp"><td colspan="4">' + modelTable(provFilter(pm[r.p]), UI.metric) +
        (th.length ? '<div class="mut small" style="margin:10px 0 4px">Top threads</div><table class="mt">' + th.map((z) => '<tr><td><div class="title">' + esc(z.title) + '</div></td><td class=n>' + fmtM(UI.metric === "cost" ? z.cost : z.tok) + "</td></tr>").join("") + "</table>" : "") + "</td></tr>";
    }
    return x;
  }).join("") + "</table>" : '<div class="mut">No use in this window.</div>';
}
function renderThreads(s) {
  const k = UI.metric;
  if (isLong()) { $("#threads").innerHTML = '<div class="mut">Threads are kept for 7 days.</div>'; return; }
  let arr = ((BAR ? BAR.threads : s.usage.threads[UI.win]) || []).slice();
  const one = provs().length === 1 ? UI.prov : null;
  if (one) arr = arr.filter((t) => t.by_prov[one] > 0).sort((a, b) => b.by_prov[one] - a.by_prov[one]);
  const val = (t) => (k === "cost" ? (one ? t.by_prov[one] : t.cost) : t.tok);
  const all = arr.reduce((a, t) => a + val(t), 0) || 1;
  $("#threads").innerHTML = arr.length ? "<table>" + arr.slice(0, 12).map((t) => {
    const id = "t:" + t.host + ":" + t.title, open = openRows.has(id);
    let x = '<tr class="click' + (open ? " open" : "") + '" data-id="' + esc(id) + '"><td><div class="title" data-tip="' + esc(t.title) + '">' + Object.keys(t.by_prov).filter((p) => t.by_prov[p] > 0).map(PIC).join("") + " " + esc(t.title) + '</div><div class="dim small">' + esc(t.project) + (t.sub ? " / " + esc(t.sub) : "") + " · " + esc(t.client) + " · " + esc(t.host) + " · " + rel(t.last - s.now) +
      "</div></td><td class=n>" + fmtM(val(t)) + '</td><td class="n mut">' + Math.round((100 * val(t)) / all) + "%</td></tr>";
    if (open) x += '<tr class="exp"><td colspan="3">' + modelTable(provFilter(t.by_model), k) + '<div class="dim small" style="margin-top:6px">' + t.sessions + " sessions, subagents included</div></td></tr>";
    return x;
  }).join("") + "</table>" : '<div class="mut">No threads in this window.</div>';
}
document.addEventListener("click", (e) => {
  const tr = e.target.closest("tr.click"); if (!tr) return;
  const id = tr.dataset.id; openRows.has(id) ? openRows.delete(id) : openRows.add(id);
  renderUsage(STATE);
});

function renderUsage(s) {
  document.querySelectorAll(".seg").forEach((seg) => seg.querySelectorAll("button").forEach((b) => b.classList.toggle("on", UI[seg.dataset.k] === b.dataset.v)));
  if (HIST) rankModels(s.usage);
  renderBurn(s); renderCharts(s); renderLists(s);
}

// ---------------------------------------------------------------- main
function render() {
  const s = STATE; if (!s) return;
  document.title = s.meta.title; $("#title").textContent = s.meta.title; $("#demo").hidden = !s.meta.demo;
  FIXED = Object.assign({ system: "#5c6068" }, s.meta.project_colors);
  const tot7 = Object.entries(s.usage.series).map(([p, pv]) => [p, Object.values(pv).reduce((a, x) => a + x.cost.reduce((b, c) => b + c, 0), 0)]);
  RANK = {}; tot7.filter((e) => !FIXED[e[0]]).sort((a, b) => b[1] - a[1]).forEach((e, i) => (RANK[e[0]] = i));
  const used = new Set(Object.values(FIXED)); let k = 0;
  for (const p of Object.keys(RANK)) { while (used.has(PALETTE[(RANK[p] + k) % PALETTE.length]) && k < PALETTE.length) k++; RANK[p] += k; }
  rankModels(s.usage);
  const ps = Object.keys(PROV());
  for (const seg of document.querySelectorAll(".provseg")) if (seg.dataset.k2 !== ps.join()) { seg.dataset.k2 = ps.join(); seg.innerHTML = (ps.length > 1 ? '<button data-v="all">All</button>' : "") + ps.map((p) => '<button data-v="' + p + '">' + PIC(p) + esc(pname(p)) + "</button>").join(""); }
  if (!ps.includes(UI.prov)) UI.prov = ps.length > 1 ? "all" : ps[0] || "all";
  renderTop(s); renderPools(s); renderHosts(s); renderMatrix(s);
  document.querySelectorAll(".acctd").forEach((el) => (el.ontoggle = () => { el.open ? openHosts.add("__acct") : openHosts.delete("__acct"); localStorage.setItem("fc-open", JSON.stringify([...openHosts])); document.querySelectorAll(".acctd").forEach((o) => (o.open = el.open)); })); renderUsage(s);
}
function tickAge() { if (STATE) $("#age").textContent = "updated " + rel(STATE.now - Date.now() / 1000); }
// The server serves api/state. A static copy (the hosted demo) serves state.json; its times are moved to now.
async function load() {
  try {
    let s = null;
    if (!STATIC) try { const r = await fetch("api/state", { cache: "no-store" }); if (r.ok) s = await r.json(); } catch (e) {}
    if (!s || !s.hosts) {
      const r = await fetch("state.json", { cache: "no-store" }); if (!r.ok) throw new Error();
      const j = await r.json(); s = shiftTimes(j, Date.now() / 1000 - j.now); STATIC = true;
      $("#refresh").hidden = true;
    }
    RAW = s; STATE = UI.private ? privatize(RAW) : RAW; render();
  } catch (e) { console.error(e); if (!RAW) $("#age").textContent = "server not answering"; }
}
function shiftTimes(o, d) {
  if (Array.isArray(o)) return o.map((x) => shiftTimes(x, d));
  if (o && typeof o === "object") { const r = {}; for (const [k, v] of Object.entries(o)) r[/^1[6-9]\d{8}$/.test(k) ? String(Math.round(+k + d)) : k] = shiftTimes(v, d); return r; }
  return typeof o === "number" && o > 1.6e9 && o < 2.2e9 ? o + d : o;
}

// ---------------------------------------------------------------- hide names (for screenshots)
// Replaces machine, account, project, sub-project, user and thread names with made-up ones, everywhere in the
// state (issue texts, paths and tooltips too). Command lines are cut to the program name.
const FAKE = {
  host: ["atlas", "borealis", "cobalt", "dynamo", "ember", "falcon", "granite", "helix", "ion", "juno", "kepler", "lumen", "meridian", "nimbus"],
  acct: ["work", "personal", "team", "lab", "side", "alt", "ops", "research"],
  proj: ["api-server", "web-app", "ml-pipeline", "mobile", "infra", "docs-site", "search", "billing", "analytics", "cli-tools", "data-lake", "design-system", "notifications", "payments", "auth-service", "edge-cache"],
  sub: ["core", "worker", "ui", "eval", "ingest", "jobs", "gateway", "sync", "admin", "export"],
  title: ["Fix flaky checkout test", "Migrate auth to OAuth 2.1", "Speed up search indexing", "Train ranking model v3", "Eval harness for ranker",
    "Dark mode for dashboard", "Move infra to new region", "Write API reference", "Debug memory leak in worker", "Billing: proration edge cases",
    "Push notifications", "Refactor data loaders", "Upgrade to React 20", "Rate limiter for public API", "Nightly backup job", "Investigate p99 latency"],
};
function privatize(raw) {
  const words = new Map(), titles = new Map(), keep = new Set(["system", "other", "", "?", "-"]);
  const put = (real, fake) => { if (real && !keep.has(real) && !words.has(real)) words.set(real, fake); };
  const pick = (list, i) => list[i % list.length] + (i >= list.length ? "-" + (1 + Math.floor(i / list.length)) : "");
  raw.hosts.forEach((h, i) => {
    const f = pick(FAKE.host, i);
    put(h.name, f); put(h.label, f); put(h.hostname, f);
    const ssh = (h.kill_prefix || "").match(/^ssh (\S+)/); if (ssh) put(ssh[1], f);
  });
  [...new Set(raw.accounts.map((a) => a.label))].forEach((l, i) => { put(l, pick(FAKE.acct, i) + "@example.com"); if (l.includes("@")) put(l.split("@")[0], pick(FAKE.acct, i)); });
  const u = raw.usage, cost = {};
  for (const [p, pv] of Object.entries(u.series)) cost[p] = Object.values(pv).reduce((a, x) => a + x.cost.reduce((b, c) => b + c, 0), 0);
  for (const h of raw.hosts) for (const p of h.projects || []) cost[p.project] = cost[p.project] || 0;
  Object.keys(cost).sort((a, b) => cost[b] - cost[a]).filter((p) => !keep.has(p)).forEach((p, i) => put(p, pick(FAKE.proj, i)));
  const subs = new Set();
  for (const w of Object.values(u.subs || {})) for (const d of Object.values(w)) Object.keys(d).forEach((s) => subs.add(s));
  for (const w of Object.values(u.threads)) w.forEach((t) => subs.add(t.sub));
  for (const h of raw.hosts) for (const p of [...(h.procs || []), ...(h.mem_top || [])]) subs.add(p.sub);
  [...subs].forEach((s, i) => put(s, pick(FAKE.sub, i)));
  const users = new Set(); JSON.stringify(raw).replace(/\/(?:Users|home)\/([^\/\s"\\]+)/g, (m, n) => users.add(n));
  users.forEach((n) => put(n, "dev"));
  let ti = 0; for (const w of Object.values(u.threads)) for (const t of w) if (!titles.has(t.title)) titles.set(t.title, pick(FAKE.title, ti++));
  PRIV = words;
  const esc2 = (x) => x.replace(/[.*+?^\${}()|[\]\\]/g, "\\$&");
  const rx = words.size ? new RegExp("(?<![\\w-])(" + [...words.keys()].sort((a, b) => b.length - a.length).map(esc2).join("|") + ")(?![\\w-])", "g") : null;
  const str = (v) => (titles.has(v) ? titles.get(v) : rx ? v.replace(rx, (m) => words.get(m)) : v);
  const walk = (o) => {
    if (Array.isArray(o)) return o.map(walk);
    if (!o || typeof o !== "object") return typeof o === "string" ? str(o) : o;
    // Rename keys only in maps keyed by names (every key is a name). Records keep their field names,
    // even when a project has the same name as a field (for example "projects").
    const ks = Object.keys(o), byName = ks.every((k) => words.has(k) || titles.has(k) || keep.has(k));
    const r = {};
    for (const [k, v] of Object.entries(o)) r[byName ? (words.get(k) || titles.get(k) || k) : k] = walk(v);
    if ("cmd" in o && "comm" in o) r.cmd = r.comm;
    if (o.user) r.user = "dev";
    if ("cwd" in o) r.cwd = "project" in r && !keep.has(r.project) ? "~/src/" + r.project + (r.sub ? "/" + r.sub : "") : "";
    return r;
  };
  return walk(raw);
}
document.querySelectorAll(".seg").forEach((seg) => seg.addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  if (seg.dataset.k === "win") { selBar = null; BAR = null; }
  UI[seg.dataset.k] = b.dataset.v; localStorage.setItem("fc-ui", JSON.stringify(UI)); renderUsage(STATE);
}));
$("#refresh").onclick = async () => { $("#refresh").textContent = "Refreshing"; await fetch("api/refresh"); setTimeout(() => { $("#refresh").textContent = "Refresh"; load(); }, 8000); };
load(); setInterval(() => !STATIC && load(), 15000); setInterval(tickAge, 1000);
