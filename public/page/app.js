"use strict";
const $ = (id) => document.getElementById(id);
const ORDER = ["openai", "anthropic", "google", "xai", "other"], DELAY = 600; // the counter runs 10 minutes behind, on real numbers
const FALL = { other: { name: "Other", color: "#52525b" } };
let D = null, range = "30d", unit = "tok", bars = [];

const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const short = (n) => { for (const [d, u] of [[1e12, "T"], [1e9, "B"], [1e6, "M"], [1e3, "K"]]) if (n >= d) return (n / d).toFixed(n / d < 10 ? 2 : n / d < 100 ? 1 : 0) + u; return String(Math.round(n)); };
const money = (n) => "$" + (n >= 1e4 ? (n / 1e3).toFixed(n >= 1e5 ? 0 : 1) + "K" : n >= 10 ? Math.round(n).toLocaleString("en-US") : n.toFixed(2));
const fmt = (n) => (unit === "cost" ? money(n) : short(n));
const prov = (p) => D.providers[p] || FALL.other;
const day = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
const date = (t, o) => new Date(t).toLocaleDateString("en-US", o);
const add = (a, b) => { for (const k in b) a[k] = (a[k] || 0) + b[k]; return a; };
const sum = (o) => Object.values(o).reduce((a, b) => a + b, 0);

function label(m) {
  if (m === "other") return "Other models";
  if (m === "gemini-pro-orchestrator-neon") return "Gemini 4 Neon";
  const v = m.replace(/(\d)-(?=\d)/g, "$1.").split("-");
  if (v[0] === "gpt") return "GPT-" + v[1] + v.slice(2).map((x) => " " + x[0].toUpperCase() + x.slice(1)).join("");
  return v.map((x) => x[0].toUpperCase() + x.slice(1)).join(" ");
}

// One bar: { t, end, by: { provider: { tok, cost } } }
function series(r) {
  const out = [];
  const put = (i, t, end, p, tok, cost) => { const b = (out[i] ??= { t, end, by: {} }); add((b.by[p] ??= { tok: 0, cost: 0 }), { tok, cost }); };
  if (r === "24h" || r === "7d") {
    const s = r === "24h" ? { ...D.live, g: 6 } : { ...D.hours, step: 3600, g: 3 };
    for (const x of Object.values(s.by)) {
      const n = x.tok.length, g = s.g * s.step, off = new Date().getTimezoneOffset() * 60, slot = (t) => Math.floor((t - off) / g);
      const first = slot(s.end - n * s.step);
      x.tok.forEach((k, i) => { const j = slot(s.end - (n - i) * s.step); put(j - first, (j * g + off) * 1e3, ((j + 1) * g + off) * 1e3, x.p, k, x.cost[i]); });
    }
    return out;
  }
  const last = day(D.days.at(-1)), g = r === "30d" ? 1 : 7;
  const first = r === "30d" ? new Date(last.getFullYear(), last.getMonth(), last.getDate() - 29) : day(D.days[0]);
  const pos = D.days.map((d) => Math.round((day(d) - first) / 864e5));
  const at = (i) => +new Date(first.getFullYear(), first.getMonth(), first.getDate() + i * g);
  for (let i = 0; i <= Math.floor(pos.at(-1) / g); i++) out[i] = { t: at(i), end: at(i + 1), by: {} };
  for (const [d, m, tok, cost] of D.model_rows) if (pos[d] >= 0) { const i = Math.floor(pos[d] / g); put(i, 0, 0, D.models[m][1], tok, cost); }
  return out;
}

// [{ name, by: { provider: value }, sum }], largest first
function ranked(kind, r) {
  const o = {}, put = (n, p, x) => { (o[n] ??= {})[p] = (o[n][p] || 0) + x; }, k = unit === "tok" ? 2 : 3;
  if (kind === "projects") for (const row of D.spans[r]) put(row[0], row[1], row[k]);
  else if (r === "24h" || r === "7d") for (const [m, x] of Object.entries((r === "24h" ? D.live : D.hours).by)) put(label(m), x.p, x[unit].reduce((a, b) => a + b, 0));
  else {
    const from = r === "30d" ? +day(D.days.at(-1)) - 29.5 * 864e5 : 0;
    for (const row of D.model_rows) if (+day(D.days[row[0]]) > from) put(label(D.models[row[1]][0]), D.models[row[1]][1], row[k]);
  }
  const all = Object.entries(o).map(([name, by]) => ({ name, by, sum: sum(by) })).filter((x) => x.sum > 0);
  const rest = (x) => /^Other/.test(x.name);
  return all.sort((a, b) => rest(a) - rest(b) || b.sum - a.sum);
}

function list(id, rows, max) {
  const all = rows.reduce((a, r) => a + r.sum, 0) || 1, big = Math.max(...rows.map((r) => r.sum), 1e-9);
  if (rows.length > max) {
    const by = {};
    rows.slice(max - 1).forEach((r) => add(by, r.by));
    rows = [...rows.slice(0, max - 1), { name: id === "models" ? "Other models" : "Other", by, sum: sum(by) }];
  }
  $(id).innerHTML = rows.map((r) => {
    const seg = ORDER.filter((p) => r.by[p]).map((p) => '<i style="width:' + (100 * r.by[p] / Math.max(big, r.sum)).toFixed(2) + "%;background:" + prov(p).color + '"></i>').join("");
    const pc = 100 * r.sum / all;
    return '<div class="row"><span>' + esc(r.name) + "</span><b>" + fmt(r.sum) + "</b><b>" + (pc < 1 ? "<1" : Math.round(pc)) + "%</b><s>" + seg + "</s></div>";
  }).join("");
}

function nice(v) { const e = 10 ** Math.floor(Math.log10(v || 1)); return [1, 2, 3, 4, 5, 6, 8, 10].find((k) => k * e >= v) * e; }

function chart() {
  const el = $("chart"), W = el.clientWidth, H = el.clientHeight, L = 46, B = 22, T = 6;
  bars = series(range);
  const val = (b) => ORDER.reduce((a, p) => a + (b.by[p]?.[unit] || 0), 0);
  const max = nice(Math.max(...bars.map(val), 1e-9)), w = (W - L) / bars.length, y = (v) => T + (H - B - T) * (1 - v / max);
  let s = "";
  for (const f of [0, 0.5, 1]) s += '<line x1="' + L + '" x2="' + W + '" y1="' + y(max * f) + '" y2="' + y(max * f) + '"/><text x="' + (L - 8) + '" y="' + (y(max * f) + 4) + '" text-anchor="end">' + (f ? fmt(max * f).replace(/\.0+(?=[KMBT])/, "").replace(/(\.\d)0(?=[KMBT])/, "$1") : "0") + "</text>";
  const gap = w > 5 ? Math.min(3, w * 0.2) : 0.5;
  bars.forEach((b, i) => {
    let v = 0;
    for (const p of ORDER) { const k = b.by[p]?.[unit]; if (!k) continue; s += '<rect x="' + (L + i * w + gap / 2).toFixed(2) + '" width="' + (w - gap).toFixed(2) + '" y="' + y(v + k).toFixed(2) + '" height="' + (y(v) - y(v + k)).toFixed(2) + '" fill="' + prov(p).color + '"/>'; v += k; }
    s += '<rect class="hit" data-i="' + i + '" x="' + (L + i * w).toFixed(2) + '" width="' + w.toFixed(2) + '" y="' + T + '" height="' + (H - B - T) + '"/>';
  });
  // about one label per 90 px, on round times
  const name = (b) => (range === "24h" ? new Date(b.t).toLocaleTimeString("en-US", { hour: "numeric" }) : date(b.t, range === "all" ? { month: "short" } : { month: "short", day: "numeric" }));
  const mark = bars.map((b, i) => { const d = new Date(b.t); return range === "24h" ? d.getMinutes() < 30 && d.getHours() % 4 === 0 : range === "all" ? !i || name(b) !== name(bars[i - 1]) : range === "7d" ? d.getHours() < 3 : (bars.length - 1 - i) % 5 === 0; });
  let lastX = -1e9;
  mark.forEach((on, i) => { const x = L + (i + 0.5) * w; if (!on || x - lastX < (range === "all" ? 40 : 58) || x > W - 18 || x < L + 14) return; lastX = x; s += '<text x="' + x.toFixed(1) + '" y="' + (H - 5) + '" text-anchor="middle">' + name(bars[i]) + "</text>"; });
  el.innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '">' + s + "</svg>";
  const tot = {};
  for (const b of bars) for (const p in b.by) add(tot, { [p]: b.by[p][unit] });
  $("legend").innerHTML = ORDER.filter((p) => tot[p] > 0).map((p) => '<span><i class="sw" style="background:' + prov(p).color + '"></i>' + esc(prov(p).name) + " " + fmt(tot[p]) + "</span>").join("");
}

function tip(ev) {
  const hit = ev.target.closest?.(".hit"), t = $("tip");
  document.querySelector(".hit.on")?.classList.remove("on");
  if (!hit) return void (t.hidden = true);
  hit.classList.add("on");
  const b = bars[hit.dataset.i], clock = { hour: "numeric", minute: "2-digit" }, md = { month: "short", day: "numeric" };
  const when = range === "24h" || range === "7d" ? date(b.t, { weekday: "short" }) + " " + new Date(b.t).toLocaleTimeString("en-US", clock) + " – " + new Date(b.end).toLocaleTimeString("en-US", clock)
    : range === "all" ? date(b.t, md) + " – " + date(b.end - 432e5, { ...md, year: "numeric" }) : date(b.t, { weekday: "short", ...md });
  const all = ORDER.reduce((a, p) => add(a, b.by[p] || {}), { tok: 0, cost: 0 });
  t.innerHTML = "<div>" + when + "</div>" + ORDER.filter((p) => b.by[p]?.tok).map((p) => '<div><span><i class="sw" style="background:' + prov(p).color + '"></i>' + esc(prov(p).name) + "</span><span>" + fmt(b.by[p][unit]) + "</span></div>").join("") +
    "<div><span>Total</span><span>" + short(all.tok) + " · " + money(all.cost) + "</span></div>";
  t.hidden = false;
  t.style.left = Math.max(8, Math.min(innerWidth - t.offsetWidth - 8, ev.clientX + 14)) + "px";
  t.style.top = Math.max(8, ev.clientY - t.offsetHeight - 12) + "px";
}

function draw() {
  for (const [id, v] of [["range", range], ["unit", unit]]) for (const b of $(id).children) b.classList.toggle("on", b.dataset.v === v);
  chart();
  list("models", ranked("models", range), 9);
  list("projects", ranked("projects", range), 9);
}

let total = 0, flow = [], shown = 0;
function load(d) {
  D = d;
  total = d.model_rows.reduce((a, r) => a + r[2], 0);
  const n = 86400 / d.live.step;
  flow = Array(n).fill(0);
  for (const x of Object.values(d.live.by)) x.tok.forEach((t, i) => (flow[i] += t));
  const stat = (name, r) => { const a = series(r).reduce((s, b) => { for (const p in b.by) add(s, b.by[p]); return s; }, { tok: 0, cost: 0 }); return "<div><span>" + name + "</span><b>" + short(a.tok) + "</b><em>" + money(a.cost) + "</em></div>"; };
  $("stats").innerHTML = stat("24 hours", "24h") + stat("7 days", "7d") + stat("30 days", "30d") + stat("all time", "all");
  $("since").textContent = date(day(d.days[0]), { month: "long", year: "numeric" });
  const q = ORDER.filter((p) => d.providers[p]?.left != null);
  $("quota-box").hidden = !q.length;
  $("quota").innerHTML = q.map((p) => { const x = d.providers[p]; return '<div class="q">' + esc(x.name) + "<b>" + x.left + '%</b><s><i style="width:' + x.left + "%;background:" + x.color + '"></i></s></div>'; }).join("");
  const a = d.all;
  $("facts").textContent = short(a.out) + " output tokens in " + short(a.req) + " requests. " + (100 * a.cached / (a.in + a.cached + a.out)).toFixed(0) + "% of all tokens are cache reads.";
  $("msg").hidden = true;
  document.querySelector("main").hidden = false;
  draw();
}

function tick() {
  if (!D) return;
  // total, minus the use in the 5-minute steps that the delayed clock has not reached
  const now = Date.now() / 1e3, t = Math.min(now - DELAY, D.at), s0 = D.live.end - flow.length * D.live.step;
  let v = total;
  for (let i = flow.length - 1; i >= 0; i--) {
    const a = s0 + i * D.live.step, b = Math.min(a + D.live.step, D.at);
    if (b <= t) break;
    v -= flow[i] * Math.min(1, (b - t) / Math.max(1, b - a));
  }
  shown = Math.max(shown, Math.round(v));
  $("count").textContent = shown.toLocaleString("en-US");
  const age = now - D.at, old = age > 1500;
  $("dot").classList.toggle("old", old);
  $("age").textContent = old ? "last update " + (age > 172800 ? Math.round(age / 86400) + " days" : age > 7200 ? Math.round(age / 3600) + " h" : Math.round(age / 60) + " min") + " ago" : "live";
}

async function get() {
  try {
    const r = await fetch("api/stats");
    if (!r.ok) throw 0;
    load(await r.json());
  } catch {
    if (!D) $("msg").textContent = "no data right now";
  }
}

for (const [id, set] of [["range", (v) => (range = v)], ["unit", (v) => (unit = v)]]) $(id).onclick = (e) => { if (e.target.dataset.v) { set(e.target.dataset.v); draw(); } };
$("chart").addEventListener("pointermove", tip);
$("chart").addEventListener("pointerdown", tip);
$("chart").addEventListener("pointerleave", () => tip({ target: document.body }));
addEventListener("resize", () => D && chart());
get();
// New data comes every 5 minutes. A tab in the background asks for nothing.
let asked = Date.now();
const refresh = () => { if (!document.hidden && Date.now() - asked > 15e4) { asked = Date.now(); get(); } };
setInterval(refresh, 1e4);
document.addEventListener("visibilitychange", refresh);
setInterval(tick, 100);
